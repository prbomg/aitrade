# -*- coding: utf-8 -*-
from __future__ import annotations

import unittest
from datetime import datetime, timezone

from aitrade.dashboard.live_server import (
    DEFAULT_RELEASE_VERSION,
    STRATEGY_CATALOG,
    BybitV5DirectController,
    ControlCenterState,
)
from aitrade.exchange.bybit_v5 import Candle
from aitrade.strategies.ema_pullback_trend import generate_ema_pullback_signal


def _build_valid_b6_bars(last_ts_ms: int, half_range: float = 0.35):
    ts0_4h = last_ts_ms - 59 * 14_400_000
    bars_4h = [
        Candle(ts0_4h + i * 14_400_000, 90.0 + i * 0.4, 91.0 + i * 0.4, 89.5 + i * 0.4, 90.6 + i * 0.4, 1000.0, 100_000.0)
        for i in range(60)
    ]
    ts0_1h = last_ts_ms - 34 * 3_600_000
    bars_1h = [
        Candle(ts0_1h + i * 3_600_000, 100.0 + i * 0.35, 100.8 + i * 0.35, 99.7 + i * 0.35, 100.4 + i * 0.35, 1000.0, 100_000.0)
        for i in range(35)
    ]
    ts0_15m = last_ts_ms - 39 * 900_000
    bars_15m = []
    px = 110.0
    for i in range(35):
        px += 0.12 if i < 28 else -0.25
        bars_15m.append(Candle(ts0_15m + i * 900_000, px - 0.05, px + half_range, px - half_range, px, 1000.0, 100_000.0))
    for i in range(35, 39):
        px -= 0.15
        bars_15m.append(Candle(ts0_15m + i * 900_000, px + 0.05, px + half_range, px - half_range, px, 1000.0, 100_000.0))
    bars_15m.append(Candle(last_ts_ms, px - 0.05, px + max(1.2, half_range), px - half_range, px + 1.1, 2000.0, 220_000.0))
    return bars_15m, bars_1h, bars_4h


class TestIntraday65BoosterQualityFilters(unittest.TestCase):
    def test_b6_blocks_dead_late_utc_window_21_to_23(self) -> None:
        late_ts = int(datetime(2026, 12, 5, 22, 15, tzinfo=timezone.utc).timestamp() * 1000)
        b15, b1h, b4h = _build_valid_b6_bars(late_ts, half_range=0.35)
        self.assertIsNone(generate_ema_pullback_signal("SOLUSDT", b15, b1h, b4h))

        # То же самое в ликвидное окно США (15:15 UTC) должно давать валидный сигнал с SL >= 0.95%
        us_ts = int(datetime(2026, 12, 5, 15, 15, tzinfo=timezone.utc).timestamp() * 1000)
        b15_u, b1h_u, b4h_u = _build_valid_b6_bars(us_ts, half_range=0.35)
        sig = generate_ema_pullback_signal("SOLUSDT", b15_u, b1h_u, b4h_u)
        self.assertIsNotNone(sig)
        assert sig is not None
        self.assertGreaterEqual(abs(sig.entry_price - sig.stop_loss) / sig.entry_price, 0.0094)

    def test_b6_blocks_low_volatility_chop_below_040_atr(self) -> None:
        us_ts = int(datetime(2026, 12, 5, 14, 0, tzinfo=timezone.utc).timestamp() * 1000)
        # Крошечный диапазон свечей (half_range=0.05 на цене 110 -> ATR15 ~0.10% < 0.40%)
        b15, b1h, b4h = _build_valid_b6_bars(us_ts, half_range=0.05)
        self.assertIsNone(generate_ema_pullback_signal("SOLUSDT", b15, b1h, b4h))

    def test_t2_routed_to_booster_and_release_version(self) -> None:
        self.assertEqual(DEFAULT_RELEASE_VERSION, "2026.11.29-intraday.65")
        self.assertIn("T2_RS_BTC_BREAKOUT", BybitV5DirectController.CANDLE_BOOSTER_STRATEGIES)
        self.assertEqual(STRATEGY_CATALOG["T2_RS_BTC_BREAKOUT"]["contour"], "Разгон (Booster)")
        self.assertAlmostEqual(ControlCenterState._booster_tier_multiplier("T2_RS_BTC_BREAKOUT"), 1.15, places=2)


if __name__ == "__main__":
    unittest.main()
