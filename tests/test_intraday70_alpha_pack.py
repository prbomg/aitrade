# -*- coding: utf-8 -*-
"""Regression and strategy tests for 2026.11.29-intraday.70 alpha pack."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

from aitrade.dashboard.live_server import DEFAULT_RELEASE_VERSION
from aitrade.exchange.bybit_v5 import Candle
from aitrade.execution.smart_position_manager import SmartPositionManager
from aitrade.strategies.ema_pullback_trend import generate_ema_pullback_signal
from aitrade.strategies.funding_reset_fade import generate_funding_reset_fade_signal
from aitrade.strategies.residual_mr_btc import generate_alt_btc_residual_mr_signal


class TestIntraday70AlphaPack(unittest.TestCase):
    def test_version_is_70(self):
        self.assertGreaterEqual(DEFAULT_RELEASE_VERSION, "2026.11.29-intraday.70")

    def test_r1_alt_btc_residual_mr_generates_and_respects_oi_guard(self):
        ts0 = 1_700_000_000_000
        btc_bars = []
        alt_bars = []
        # 35 bars where BTC & ALT have realistic 0.8-1% 1h range, then ALT over-pumps +5% vs flat BTC
        for i in range(35):
            b_c = 100.0 + ((i % 5) - 2) * 0.25
            a_c = 10.0 + ((i % 7) - 3) * 0.04
            btc_bars.append(Candle(ts0 + i * 3_600_000, b_c - 0.1, b_c + 0.35, b_c - 0.35, b_c, 1000.0, 100000.0))
            alt_bars.append(Candle(ts0 + i * 3_600_000, a_c - 0.02, a_c + 0.05, a_c - 0.05, a_c, 1000.0, 10000.0))
        # Final 1h bar: ALT spikes +5% with upper rejection wick while BTC stays flat
        btc_bars.append(Candle(ts0 + 35 * 3_600_000, 100.0, 100.3, 99.8, 100.05, 1000.0, 100000.0))
        alt_bars.append(Candle(ts0 + 35 * 3_600_000, 10.2, 10.65, 10.18, 10.45, 2500.0, 26000.0))

        # BTCUSDT itself must be skipped
        self.assertIsNone(generate_alt_btc_residual_mr_signal("BTCUSDT", alt_bars, btc_bars))

        # Flat OI -> Sell fade generated
        oi_flat = [{"openInterest": 1000.0}] * 6
        sig = generate_alt_btc_residual_mr_signal("SOLUSDT", alt_bars, btc_bars, funding_rate=0.0001, oi_history=oi_flat)
        self.assertIsNotNone(sig)
        self.assertEqual(sig.strategy_id, "R1_ALT_BTC_RESIDUAL_MR")
        self.assertEqual(sig.side, "Sell")
        self.assertEqual(sig.order_type, "Limit")
        self.assertGreater(sig.stop_loss, sig.entry_price)
        self.assertLess(sig.take_profit_2, sig.entry_price)

        # Surging OI (+3%) in real Bybit tuple format (ts_ms, oi_val) -> institutional trend, must NOT fade
        oi_surge = [(ts0 + i * 900_000, 1000.0) for i in range(5)] + [(ts0 + 5 * 900_000, 1030.0)]
        sig_blocked = generate_alt_btc_residual_mr_signal("SOLUSDT", alt_bars, btc_bars, funding_rate=0.0001, oi_history=oi_surge)
        self.assertIsNone(sig_blocked)

    def test_f1_funding_reset_fade_window_and_direction(self):
        # 07:45 UTC (inside 08:00 UTC settlement window: hours 6,7,8,9)
        ts_in_win = 1_700_034_300_000  # 2023-11-15 07:45:00 UTC
        bars_15m = []
        for i in range(34):
            px = 100.0 + i * 0.25
            bars_15m.append(Candle(ts_in_win - (34 - i) * 900_000, px - 0.1, px + 0.3, px - 0.2, px + 0.2, 500.0, 50000.0))
        # Final bar: bearish exhaustion candle after high RSI
        bars_15m.append(Candle(ts_in_win, 109.0, 109.8, 108.4, 108.6, 800.0, 87000.0))

        bars_1h = [
            Candle(
                ts_in_win - (29 - i) * 3_600_000,
                100.0 + (0.4 if i % 2 == 0 else -0.4),
                100.8 + (0.4 if i % 2 == 0 else -0.4),
                99.2 + (0.4 if i % 2 == 0 else -0.4),
                100.0 + (-0.3 if i % 2 == 0 else 0.3),
                1000.0,
                100000.0,
            )
            for i in range(30)
        ]

        # Crowded longs (FR = +0.04%) -> Sell fade
        sig = generate_funding_reset_fade_signal("SUIUSDT", bars_15m, bars_1h, funding_rate=0.0004)
        self.assertIsNotNone(sig)
        self.assertEqual(sig.strategy_id, "F1_FUNDING_RESET_FADE")
        self.assertEqual(sig.side, "Sell")
        self.assertEqual(sig.order_type, "Limit")

        # Outside settlement window (03:00 UTC) -> None
        ts_out_win = 1_700_017_200_000  # 2023-11-15 03:00:00 UTC
        bars_out = [Candle(ts_out_win - (34 - i) * 900_000, c.open, c.high, c.low, c.close, c.volume, c.turnover) for i, c in enumerate(bars_15m)]
        self.assertIsNone(generate_funding_reset_fade_signal("SUIUSDT", bars_out, bars_1h, funding_rate=0.0004))

    def test_b6_partial_maker_tp1_40pct_and_60pct_tp2(self):
        with tempfile.TemporaryDirectory() as td:
            spm = SmartPositionManager("k", "s", "https://api-demo.bybit.com")
            spm.guard_path = Path(td) / "guard.json"
            spm.maker_tp_enabled = True
            spm.get_spec = MagicMock(return_value={"tick_size": 0.1, "qty_step": 0.1, "min_qty": 0.1})
            placed = []

            def fake_post(path, body):
                placed.append(body)
                return {"retCode": 0, "result": {"orderId": f"oid-{len(placed)}"}}

            spm.signed_post = fake_post
            spm.paged_get = MagicMock(side_effect=[
                # positions
                [{"symbol": "SOLUSDT", "side": "Buy", "positionIdx": 0, "size": "10.0", "avgPrice": "100.0", "markPrice": "100.2", "stopLoss": "98.0", "takeProfit": "105.2", "liqPrice": "70.0"}],
                # open orders
                [],
            ])
            spm.ledger = MagicMock()
            spm.ledger.active_intent.return_value = {
                "intent_id": "at-b6-1",
                "strategy_id": "BOOSTER:B6_EMA_PULLBACK_TREND",
                "sl": 98.0,
                "signal_context": {"features": {"atr15": 0.5}},
            }
            acts = spm.audit_and_protect_open_positions()
            act_names = [a["action"] for a in acts]
            self.assertIn("B6_MAKER_TP1_40%", act_names)
            self.assertIn("MAKER_TP_LIMIT", act_names)
            self.assertEqual(len(placed), 2)
            # First order = 40% (4.0) near +1.4R (102.8 - 0.1 = 102.7), Second order = 60% (6.0) at tp_full - 1 tick (105.1)
            self.assertEqual(placed[0]["qty"], "4.0")
            self.assertEqual(placed[1]["qty"], "6.0")
            self.assertEqual(placed[1]["price"], "105.1")


if __name__ == "__main__":
    unittest.main()
