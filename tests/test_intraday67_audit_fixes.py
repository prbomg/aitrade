# -*- coding: utf-8 -*-
"""Regression tests for 2026.11.29-intraday.67 full audit fix pack (P0 + P1)."""

import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock

from aitrade.booster.deposit_booster import DepositBoosterManager
from aitrade.booster.regime_correlation_guard import RegimeAndCorrelationGuard
from aitrade.dashboard.live_server import DEFAULT_RELEASE_VERSION
from aitrade.execution.shadow_engine import LiveShadowEngine
from aitrade.execution.smart_position_manager import ExchangeError, SmartPositionManager
from aitrade.ml.meta_labeler import WalkForwardMetaLabeler
from aitrade.exchange.bybit_v5 import Candle
from aitrade.strategies.base import TradeSignal
from aitrade.storage import Ledger
from aitrade.strategies.donchian_tsmom import generate_donchian_tsmom_signal


class TestIntraday67AuditFixes(unittest.TestCase):
    def test_version_bumped(self):
        self.assertGreaterEqual(DEFAULT_RELEASE_VERSION, "2026.11.29-intraday.67")

    def test_p0_2_core_positions_do_not_starve_booster_guard(self):
        guard = RegimeAndCorrelationGuard()
        guard.demo_lab_enabled = True
        guard.update_btc_regime = MagicMock(return_value={"allow_long": True, "allow_short": True, "reason": "OK"})
        ws_sum = {"BTCUSDT": {"price": 100000.0, "change_1h_pct": 0.2, "change_4h_pct": 0.5}}
        # 2 Core Longs (including L1_MAJOR SOLUSDT) must NOT block Booster Long on BTCUSDT/ETHUSDT
        core_positions = [
            {"symbol": "SOLUSDT", "side": "Buy", "strategy_id": "CORE:T1_DONCHIAN_TSMOM"},
            {"symbol": "AVAXUSDT", "side": "Buy", "strategy_id": "CORE:T1_DONCHIAN_TSMOM"},
        ]
        ok, msg = guard.can_open_position(
            "ETHUSDT", "Buy", core_positions, ws_sum, strategy_id="BOOSTER:B6_EMA_PULLBACK_TREND"
        )
        self.assertTrue(ok, msg)

        # Same symbol must still be blocked globally (one-way account)
        ok_dup, _ = guard.can_open_position(
            "SOLUSDT", "Buy", core_positions, ws_sum, strategy_id="BOOSTER:B6_EMA_PULLBACK_TREND"
        )
        self.assertFalse(ok_dup)

        # 2 Booster Longs still enforce Booster's own max_dir = 2
        booster_positions = [
            {"symbol": "SOLUSDT", "side": "Buy", "strategy_id": "BOOSTER:B6_EMA_PULLBACK_TREND"},
            {"symbol": "ARBUSDT", "side": "Buy", "strategy_id": "BOOSTER:B4_ORB_SESSION_BREAKOUT"},
        ]
        ok_b, _ = guard.can_open_position(
            "DOGEUSDT", "Buy", booster_positions, ws_sum, strategy_id="BOOSTER:B1_SQUEEZE_BREAKOUT"
        )
        self.assertFalse(ok_b)

    def test_p0_1_ledger_today_count_filters_by_strategy_prefix(self):
        with tempfile.TemporaryDirectory() as td:
            ledger = Ledger(Path(td) / "ledger.sqlite3", environment="demo")
            for i in range(8):
                ledger.intent(f"core-{i}", f"SYM{i}USDT", "CORE:T1_DONCHIAN_TSMOM", 10.0, {})
            ledger.intent("boost-1", "ETHUSDT", "BOOSTER:B6_EMA_PULLBACK_TREND", 10.0, {})

            self.assertEqual(ledger.today_count(), 9)
            self.assertEqual(ledger.today_count(strategy_prefix="BOOSTER:"), 1)
            self.assertEqual(ledger.today_count(strategy_prefix="CORE:"), 8)

    def test_p1_7_pending_exit_orders_skips_resting_postonly_maker_tp(self):
        with tempfile.TemporaryDirectory() as td:
            ledger = Ledger(Path(td) / "ledger.sqlite3", environment="demo")
            payload = {
                "symbol": "ETHUSDT",
                "orderType": "Limit",
                "timeInForce": "PostOnly",
                "reduceOnly": True,
                "orderLinkId": "mtp-resting-1",
            }
            ledger.prepare_order(payload, intent_id="i1")
            # While SUBMITTING (unconfirmed), it MUST still appear in pending_exit_orders
            self.assertEqual(len(ledger.pending_exit_orders()), 1)
            # Once confirmed as New/SUBMITTED, resting PostOnly Maker TP is skipped from 5s polling
            ledger.order_result("mtp-resting-1", "New", {"orderId": "ord-1"})
            self.assertEqual(len(ledger.pending_exit_orders()), 0)
            self.assertEqual(len(ledger.pending_exit_orders(include_resting_maker_tp=True)), 1)

    def test_p0_3_maker_tp_placed_one_tick_inside_market_tp(self):
        spm = SmartPositionManager("k", "s", "https://api-demo.bybit.com")
        spm.get_spec = MagicMock(return_value={"tick_size": 0.1, "qty_step": 0.01, "min_qty": 0.01})
        captured = {}

        def fake_post(path, body):
            captured["body"] = body
            return {"retCode": 0, "result": {"orderId": "mtp-id-1"}}

        spm.signed_post = fake_post
        # Long position: close_side=Sell, Market TP=100.0 -> Maker TP must be 99.9 (1 tick inside)
        res = spm.place_maker_tp_limit("ETHUSDT", "Buy", 1.0, 100.0, 0, "mtp-link-1")
        self.assertTrue(res["ok"])
        self.assertEqual(captured["body"]["price"], "99.9")

        # Short position: close_side=Buy, Market TP=100.0 -> Maker TP must be 100.1 (1 tick inside)
        res_s = spm.place_maker_tp_limit("ETHUSDT", "Sell", 1.0, 100.0, 0, "mtp-link-2")
        self.assertTrue(res_s["ok"])
        self.assertEqual(captured["body"]["price"], "100.1")

    def test_p0_4_and_p0_5_t1_fresh_breakout_and_positive_short_tp2(self):
        # Build 90 bars with flat range 100..102, then TWO consecutive breakout bars (bar -2 and bar -1).
        # Bar -2 broke out (105), bar -1 continues higher (108): NOT a fresh breakout!
        bars = []
        ts0 = 1_700_000_000_000
        for i in range(88):
            bars.append(Candle(ts0 + i * 14_400_000, 100.0, 102.0, 99.0, 101.0, 1000.0, 100000.0))
        bars.append(Candle(ts0 + 88 * 14_400_000, 101.0, 106.0, 101.0, 105.0, 2000.0, 210000.0))  # prev already broke > 102
        bars.append(Candle(ts0 + 89 * 14_400_000, 105.0, 109.0, 104.5, 108.0, 2000.0, 216000.0))  # continuation bar
        sig_cont = generate_donchian_tsmom_signal("BTCUSDT", bars, reference_open_px=108.0, horizons=(20, 40, 80))
        self.assertIsNone(sig_cont)

        # Extreme volatility short breakdown (ATR_4h > 5% of price): tp2 must NEVER be <= 0
        bars_vol = []
        for i in range(89):
            bars_vol.append(Candle(ts0 + i * 14_400_000, 100.0, 112.0, 90.0, 98.0, 1000.0, 100000.0))
        bars_vol.append(Candle(ts0 + 89 * 14_400_000, 95.0, 96.0, 82.0, 85.0, 3000.0, 255000.0))
        sig_short = generate_donchian_tsmom_signal("WIFUSDT", bars_vol, reference_open_px=85.0, horizons=(20, 40, 80))
        if sig_short is not None:
            self.assertGreater(sig_short.take_profit_1, 0.0)
            self.assertGreater(sig_short.take_profit_2, 0.0)

    def test_p1_1_meta_labeler_reads_booster_min_win_probability(self):
        ml = WalkForwardMetaLabeler({"ml_filter": {"min_win_probability": 0.60, "booster_min_win_probability": 0.52}})
        self.assertAlmostEqual(ml.booster_min_win_prob, 0.52)

    def test_p1_3_stagnation_cooldown_and_state_migration(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "booster_state.json"
            # Legacy v63 state with stale 2.8% risk and 20% damper
            p.write_text('{"virtual_risk_pct": 2.8, "drawdown_damper_pct": 20.0, "isolated_subaccount": false}', encoding="utf-8")
            mgr = DepositBoosterManager(Path(td))
            self.assertAlmostEqual(mgr.state["virtual_risk_pct"], 1.8)
            self.assertAlmostEqual(mgr.state["drawdown_damper_pct"], 8.0)

            mgr.set_symbol_cooldown("PENDLEUSDT", minutes=180)
            on_cd, left = mgr.is_symbol_on_cooldown("PENDLEUSDT")
            self.assertTrue(on_cd)
            self.assertGreaterEqual(left, 179)

    def test_p1_8_shadow_stagnation_cut_respects_breakeven(self):
        with tempfile.TemporaryDirectory() as td:
            se = LiveShadowEngine(Path(td) / "shadow.sqlite3")
            t0 = time.time() - 9 * 3600  # 9h ago (> 8h B6 stagnation limit)
            sig = {
                "strategy_id": "B6_EMA_PULLBACK_TREND",
                "symbol": "ETHUSDT",
                "side": "Buy",
                "entry_price": 100.0,
                "stop_loss": 98.0,
                "take_profit_2": 105.2,
                "signal_id": "sig-stag-be",
                "signal_created_ms": int(t0 * 1000),
            }
            opened = se.record_signals([sig], {"ETHUSDT": (99.99, 100.0)}, now_ts=t0)
            self.assertEqual(opened, 1)
            # First move price to +1.4R (102.8) so Ratchet moves SL to BE+0.20R (> 100.0)
            se.update_open_positions({"ETHUSDT": (102.8, 102.81)}, now_ts=t0 + 3600)
            # Then price pulls back to +0.25R (100.50) at 9h: must NOT be closed by Stagnation Cut because is_be=True!
            closed = se.update_open_positions({"ETHUSDT": (100.50, 100.51)}, now_ts=time.time())
            self.assertEqual(closed, 0)


if __name__ == "__main__":
    unittest.main()
