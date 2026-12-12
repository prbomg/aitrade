# -*- coding: utf-8 -*-
"""Regression tests for 2026.11.29-intraday.72 deep post-v71 audit fixes."""

from datetime import datetime, timezone
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

from aitrade.agents.debate_council import MultiAgentDebateCouncil
from aitrade.booster.deposit_booster import DepositBoosterManager
from aitrade.booster.regime_correlation_guard import RegimeAndCorrelationGuard
from aitrade.dashboard.live_server import DEFAULT_RELEASE_VERSION
from aitrade.exchange.bybit_v5 import Candle
from aitrade.execution.smart_position_manager import SmartPositionManager
from aitrade.storage import Ledger
from aitrade.strategies.base import TradeSignal
from aitrade.strategies.ema_pullback_trend import generate_ema_pullback_signal


class TestIntraday72FullAuditFixes(unittest.TestCase):
    def test_version_is_72(self):
        self.assertEqual(DEFAULT_RELEASE_VERSION, "2026.11.29-intraday.72")

    def test_p0_1_active_or_partial_intent_preserves_partial_close_and_fresh_fill(self):
        with tempfile.TemporaryDirectory() as td:
            ledger = Ledger(Path(td) / "ledger.sqlite3", environment="demo")
            ledger.intent("at-fresh-1", "SOLUSDT", "BOOSTER:B6_EMA_PULLBACK_TREND", 12.0, {"side": "Buy", "qty": 10.0, "requestedQty": 10.0, "sl": 98.0})
            # 1) Fresh fill before executions sync: strict active_intent is None, active_or_partial_intent resolves it
            self.assertIsNone(ledger.active_intent("SOLUSDT", "Buy", 10.0))
            fresh = ledger.active_or_partial_intent("SOLUSDT", "Buy", 10.0)
            self.assertIsNotNone(fresh)
            self.assertEqual(fresh["intent_id"], "at-fresh-1")

            # 2) Sync entry execution (10.0), then 40% TP1 fills on exchange (remaining size = 6.0) before executions sync
            ledger.put_records(
                "executions",
                [{"execId": "e1", "orderLinkId": "at-fresh-1", "symbol": "SOLUSDT", "side": "Buy", "execQty": "10.0", "closedSize": "0", "execTime": "1700000000000", "seq": 1}],
                "execId",
            )
            self.assertIsNone(ledger.active_intent("SOLUSDT", "Buy", 6.0))
            part = ledger.active_or_partial_intent("SOLUSDT", "Buy", 6.0)
            self.assertIsNotNone(part)
            self.assertEqual(part["intent_id"], "at-fresh-1")
            self.assertEqual(part["strategy_id"], "BOOSTER:B6_EMA_PULLBACK_TREND")

    def test_p0_2_spm_resizes_60pct_maker_tp_to_100pct_when_b6_tp1_cancelled(self):
        with tempfile.TemporaryDirectory() as td:
            spm = SmartPositionManager("k", "s", "https://api-demo.bybit.com")
            spm.guard_path = Path(td) / "guard.json"
            spm.maker_tp_enabled = True
            spm.get_spec = MagicMock(return_value={"tick_size": 0.1, "qty_step": 0.1, "min_qty": 0.1})

            # Pre-seed guard: b6_tp1_order was cancelled (empty) and price is already near +1.4R (mark=102.75 -> tp1_far=False),
            # while maker_tp_order is stuck at 6.0 (60%) on a 10.0 position!
            key = "https://api-demo.bybit.com:SOLUSDT:0:at-b6-1"
            spm.guard_path.write_text(
                '{"' + key + '": {"b6_tp1_order": "", "b6_tp1_done": false, "maker_tp_order": "mtp-60", "maker_tp_link": "mtp-l1", "initial_sl": 98.0}}',
                encoding="utf-8",
            )
            calls = []

            def fake_post(path, body):
                calls.append((path, body))
                return {"retCode": 0, "result": {"orderId": "mtp-100"}}

            spm.signed_post = fake_post
            spm.paged_get = MagicMock(side_effect=[
                [{"symbol": "SOLUSDT", "side": "Buy", "positionIdx": 0, "size": "10.0", "avgPrice": "100.0", "markPrice": "102.75", "stopLoss": "98.0", "takeProfit": "105.2", "liqPrice": "70.0"}],
                [{"symbol": "SOLUSDT", "positionIdx": 0, "orderId": "mtp-60", "orderLinkId": "mtp-l1", "orderType": "Limit", "reduceOnly": True, "qty": "6.0", "leavesQty": "6.0"}],
            ])
            spm.ledger = MagicMock()
            spm.ledger.active_intent.return_value = {
                "intent_id": "at-b6-1",
                "strategy_id": "BOOSTER:B6_EMA_PULLBACK_TREND",
                "sl": 98.0,
                "signal_context": {"features": {"atr15": 0.5}},
            }
            spm.audit_and_protect_open_positions()
            cancel_calls = [c for c in calls if c[0] == "/v5/order/cancel"]
            create_calls = [c for c in calls if c[0] == "/v5/order/create"]
            self.assertEqual(len(cancel_calls), 1)
            self.assertEqual(len(create_calls), 1)
            self.assertEqual(create_calls[0][1]["qty"], "10.0")

    def test_p1_booster_aggregates_partial_closes_without_false_cooldown(self):
        with tempfile.TemporaryDirectory() as td:
            mgr = DepositBoosterManager(Path(td))
            now_ms = int(time.time() * 1000)
            mgr.state["started_at_ms"] = now_ms - 60_000
            mgr.state["limits_reset_at_ms"] = now_ms - 60_000
            # B6 split exit: +$8.00 on 40% TP1, -$1.50 on 60% runner -> net +$6.50 WIN (must NOT trigger loss cooldown!)
            closed = [
                {"symbol": "APTUSDT", "strategy_id": "BOOSTER:B6_EMA_PULLBACK_TREND", "entry_intent_id": "at-split-1", "closedPnl": 8.0, "updatedTime": now_ms - 2000},
                {"symbol": "APTUSDT", "strategy_id": "BOOSTER:B6_EMA_PULLBACK_TREND", "entry_intent_id": "at-split-1", "closedPnl": -1.5, "updatedTime": now_ms - 1000},
            ]
            m = mgr.compute_metrics(closed, [])
            self.assertEqual(m["trades_count"], 1)
            self.assertEqual(m["win_rate_pct"], 100.0)
            on_cd, _ = mgr.is_symbol_on_cooldown("APTUSDT")
            self.assertFalse(on_cd)

    def test_p1_debate_exempts_post_only_limit_from_single_snapshot_obi(self):
        council = MultiAgentDebateCouncil({})
        sig = TradeSignal(
            symbol="SEIUSDT",
            strategy_id="F1_FUNDING_RESET_FADE",
            strategy_name="F1",
            timeframe="15",
            side="Buy",
            order_type="Limit",
            entry_price=0.30,
            stop_loss=0.295,
            take_profit_1=0.308,
            take_profit_2=0.312,
            base_winrate_est=0.52,
            passed_ml_filter=True,
            features={"post_only": 1.0, "vwap_zscore": -1.2},
        )
        ctx = SimpleNamespace(
            micro=SimpleNamespace(liquidity_behavior_index=0.9, weighted_obi_top5=-0.65, smoothed_obi=-0.2, toxic_flow_score=0.1, vpin_proxy=0.2, vpin_tof=0.1, spoofing_flags=[]),
            screener=SimpleNamespace(mtf_bias="BULLISH_TREND", adx_1h=24.0, funding_rate=-0.0004, rvol=1.3, natr_pct=1.4),
            vwap_bands=SimpleNamespace(vwap=0.305, std=0.004),
            candles_15m=[SimpleNamespace(timestamp=1_700_034_300_000, close=0.30)],
        )
        out = council.conduct_debate(sig, ctx)
        self.assertEqual(out.debate_verdict, "APPROVED")

    def test_p1_core_4h_swing_capped_at_4_same_direction_in_demo_lab(self):
        guard = RegimeAndCorrelationGuard()
        guard.demo_lab_enabled = True
        guard.update_btc_regime = MagicMock(return_value={"allow_long": True, "allow_short": True, "reason": "OK"})
        pos = [
            {"symbol": "SOLUSDT", "side": "Sell", "strategy_id": "CORE:T1_DONCHIAN_TSMOM"},
            {"symbol": "ARBUSDT", "side": "Sell", "strategy_id": "CORE:T1_DONCHIAN_TSMOM"},
            {"symbol": "AAVEUSDT", "side": "Sell", "strategy_id": "CORE:T3_KELTNER_TREND_4H"},
            {"symbol": "DOGEUSDT", "side": "Sell", "strategy_id": "CORE:T1_DONCHIAN_TSMOM"},
        ]
        ok, _ = guard.can_open_position("LTCUSDT", "Sell", pos, {}, strategy_id="CORE:T1_DONCHIAN_TSMOM")
        self.assertFalse(ok)


if __name__ == "__main__":
    unittest.main()
