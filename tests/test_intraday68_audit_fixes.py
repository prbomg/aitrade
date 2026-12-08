# -*- coding: utf-8 -*-
"""Regression tests for 2026.11.29-intraday.68 post-v67 audit fixes."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

from aitrade.agents.debate_council import MultiAgentDebateCouncil
from aitrade.booster.deposit_booster import DepositBoosterManager
from aitrade.booster.ml_calibrator import AdaptiveMLCalibrator
from aitrade.dashboard.live_server import DEFAULT_RELEASE_VERSION
from aitrade.execution.smart_position_manager import SmartPositionManager
from aitrade.strategies.base import TradeSignal


class TestIntraday68AuditFixes(unittest.TestCase):
    def test_version_is_68(self):
        self.assertGreaterEqual(DEFAULT_RELEASE_VERSION, "2026.11.29-intraday.68")

    def test_p1_2_debate_council_exempts_4h_t1_from_15m_vwap_antichase(self):
        council = MultiAgentDebateCouncil({})
        sig = TradeSignal(
            symbol="BTCUSDT",
            strategy_id="T1_DONCHIAN_TSMOM",
            strategy_name="T1",
            timeframe="240",
            side="Buy",
            order_type="Market",
            entry_price=100.0,
            stop_loss=95.0,
            take_profit_1=110.0,
            take_profit_2=140.0,
            base_winrate_est=0.45,
            passed_ml_filter=True,
            features={"vwap_zscore": 3.1},
        )
        ctx = SimpleNamespace(
            micro=SimpleNamespace(liquidity_behavior_index=0.9, weighted_obi_top5=0.1, smoothed_obi=0.1, toxic_flow_score=0.1, vpin_proxy=0.2, vpin_tof=0.1, spoofing_flags=[]),
            screener=SimpleNamespace(mtf_bias="BULLISH_TREND", adx_1h=28.0, funding_rate=0.0001, rvol=1.5, natr_pct=1.2),
            vwap_bands=SimpleNamespace(vwap=100.0, std=1.0),
            candles_15m=[SimpleNamespace(timestamp=1_700_000_000_000, close=103.1)],
        )
        out = council.conduct_debate(sig, ctx)
        self.assertEqual(out.debate_verdict, "APPROVED")

    def test_p2_2_maker_tp_decimal_precision_exact_one_tick_inside(self):
        spm = SmartPositionManager("k", "s", "https://api-demo.bybit.com")
        spm.get_spec = MagicMock(return_value={"tick_size": 0.1, "qty_step": 0.01, "min_qty": 0.01})
        captured = {}

        def fake_post(path, body):
            captured["body"] = body
            return {"retCode": 0, "result": {"orderId": "mtp-dec-1"}}

        spm.signed_post = fake_post
        # In binary float, 100.3 - 0.1 = 100.19999999999999 -> ROUND_DOWN would wrongly give 100.1!
        # With Decimal, it must be exact 100.2.
        res = spm.place_maker_tp_limit("ETHUSDT", "Buy", 1.0, 100.3, 0, "mtp-dec-link")
        self.assertTrue(res["ok"])
        self.assertEqual(captured["body"]["price"], "100.2")

    def test_p1_8_reset_challenge_preserves_virtual_compounding_enabled(self):
        with tempfile.TemporaryDirectory() as td:
            mgr = DepositBoosterManager(Path(td))
            mgr.state["virtual_compounding_enabled"] = True
            mgr._save(mgr.state)
            st = mgr.reset_challenge(start_equity=1000.0, target_equity=10000.0)
            self.assertTrue(st["virtual_compounding_enabled"])

            # Exact 0.0 and negative live_equity must never fall back to 1000.0 or produce negative qty_coins
            q = mgr.calculate_order_qty(100.0, 98.0, {"effective_risk_usd": 18.0, "recommended_leverage": 4, "live_equity": -50.0})
            self.assertEqual(q["qty_coins"], 0.0)
            q0 = mgr.calculate_order_qty(100.0, 98.0, {"effective_risk_usd": 0.0, "recommended_leverage": 4, "live_equity": 0.0})
            self.assertEqual(q0["qty_coins"], 0.0)

    def test_p1_5_calibrator_clears_shadow_trades_on_quarantine_release(self):
        with tempfile.TemporaryDirectory() as td:
            cal = AdaptiveMLCalibrator(Path(td))
            cal.state["enabled"] = True
            # 25 losing trades to push B6 into quarantine (pf < 0.75)
            closed = [
                {"strategy_id": "BOOSTER:B6_EMA_PULLBACK_TREND", "closedPnl": -10.0, "updatedTime": 1_700_000_000_000 + i * 60_000, "entry_intent_id": f"i-{i}"}
                for i in range(25)
            ]
            cal.calibrate_from_closed_pnl(closed, force=True, now_ts=1_700_002_000.0)
            self.assertEqual(cal.get_strategy_modifier("B6_EMA_PULLBACK_TREND")["status"], "QUARANTINE")

            # Feed winning shadow trades to trigger shadow recovery
            for _ in range(10):
                cal.record_shadow_trade("B6_EMA_PULLBACK_TREND", 15.0)
            cal.calibrate_from_closed_pnl(closed, force=False, now_ts=1_700_002_100.0)
            self.assertEqual(cal.get_strategy_modifier("B6_EMA_PULLBACK_TREND")["status"], "COOLING")
            # Shadow trades must be cleared on release so stale shadow wins don't loop forever
            self.assertEqual(cal.state.get("shadow_trades", {}).get("B6_EMA_PULLBACK_TREND", []), [])

    def test_v69_debate_preserves_entry_drift_reason(self):
        council = MultiAgentDebateCouncil({})
        sig = TradeSignal(
            symbol="ETHUSDT",
            strategy_id="B4_ORB_SESSION_BREAKOUT",
            strategy_name="B4",
            timeframe="15",
            side="Buy",
            order_type="Market",
            entry_price=100.0,
            stop_loss=98.0,
            take_profit_1=105.0,
            take_profit_2=105.0,
            base_winrate_est=0.45,
            passed_ml_filter=True,
            debate_verdict="REJECTED",
            debate_summary="[EntryDrift: цена ушла на +0.50R от сигнала]",
            features={},
        )
        ctx = SimpleNamespace(
            micro=SimpleNamespace(liquidity_behavior_index=0.9, weighted_obi_top5=0.1, smoothed_obi=0.1, toxic_flow_score=0.1, vpin_proxy=0.2, vpin_tof=0.1, spoofing_flags=[]),
            screener=SimpleNamespace(mtf_bias="BULLISH_TREND", adx_1h=28.0, funding_rate=0.0001, rvol=1.5, natr_pct=1.2),
            vwap_bands=SimpleNamespace(vwap=100.0, std=1.0),
            candles_15m=[SimpleNamespace(timestamp=1_700_000_000_000, close=100.5)],
        )
        out = council.conduct_debate(sig, ctx)
        self.assertEqual(out.debate_verdict, "REJECTED")
        self.assertIn("EntryDrift", out.debate_summary)


if __name__ == "__main__":
    unittest.main()
