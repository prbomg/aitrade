# -*- coding: utf-8 -*-
from __future__ import annotations

import pathlib
import tempfile
import unittest

from aitrade.booster.deposit_booster import DepositBoosterManager
from aitrade.dashboard.live_server import (
    DEFAULT_RELEASE_VERSION,
    STRATEGY_CATALOG,
    BybitV5DirectController,
    ControlCenterState,
)
from aitrade.exchange.bybit_v5 import Candle
from aitrade.strategies.ema_pullback_trend import generate_ema_pullback_signal


class TestIntraday64BoosterDrawdownFixes(unittest.TestCase):
    def test_b6_blocks_short_when_4h_is_bearish_but_1h_reversed_up(self) -> None:
        ts0 = 1_760_000_000_000
        # 4h всё ещё медвежий (e20_4h < e50_4h)
        bars_4h = [
            Candle(ts0 + i * 14_400_000, 140.0 - i * 0.5, 141.0 - i * 0.5, 139.0 - i * 0.5, 139.5 - i * 0.5, 1000.0, 100_000.0)
            for i in range(60)
        ]
        # 1h уже развернулся вверх (close > EMA21_1h, EMA9_1h > EMA21_1h, DI+ > DI-)
        bars_1h = [
            Candle(ts0 + i * 3_600_000, 100.0 + i * 0.4, 100.8 + i * 0.4, 99.7 + i * 0.4, 100.5 + i * 0.4, 1000.0, 100_000.0)
            for i in range(35)
        ]
        # 15m имитирует медвежий отскок от EMA21
        bars_15m = []
        px = 115.0
        for i in range(39):
            px += -0.10 if i < 30 else 0.18
            bars_15m.append(Candle(ts0 + i * 900_000, px + 0.05, px + 0.25, px - 0.25, px, 1000.0, 100_000.0))
        bars_15m.append(Candle(ts0 + 39 * 900_000, px + 0.05, px + 0.3, px - 1.2, px - 1.0, 2000.0, 200_000.0))

        sig = generate_ema_pullback_signal("INJUSDT", bars_15m, bars_1h, bars_4h)
        self.assertIsNone(sig)

    def test_virtual_compounding_lower_risk_and_early_8pct_damper(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            b = DepositBoosterManager(pathlib.Path(td))
            b.state["virtual_compounding_enabled"] = True
            ts = int(b.state["started_at_ms"]) + 1000
            m0 = b.compute_metrics([], [])
            self.assertAlmostEqual(m0["base_risk_pct"], 1.8, places=2)
            # Просадка -9% ($1000 -> $910) должна сразу активировать демпфер (порог 8%) и срезать риск вдвое до 0.9%
            m_dd = b.compute_metrics(
                [{"symbol": "OPUSDT", "closedPnl": "-90.0", "updatedTime": ts, "strategy_id": "BOOSTER:B6_EMA_PULLBACK_TREND"}],
                [],
            )
            self.assertTrue(m_dd["near_floor_protection"])
            self.assertAlmostEqual(m_dd["base_risk_pct"], 0.9, places=2)

    def test_mr1_and_s2_routed_to_booster_contour_and_tier_sizing(self) -> None:
        self.assertTrue(DEFAULT_RELEASE_VERSION.startswith("2026.11.29-intraday."))
        self.assertIn("MR1_EXTREME_FLUSH", BybitV5DirectController.CANDLE_BOOSTER_STRATEGIES)
        self.assertIn("S2_LIQUIDITY_SWEEP_RECLAIM", BybitV5DirectController.CANDLE_BOOSTER_STRATEGIES)
        self.assertEqual(STRATEGY_CATALOG["MR1_EXTREME_FLUSH"]["contour"], "Разгон (Booster)")
        self.assertEqual(STRATEGY_CATALOG["S2_LIQUIDITY_SWEEP_RECLAIM"]["contour"], "Разгон (Booster)")
        self.assertAlmostEqual(ControlCenterState._booster_tier_multiplier("MR1_EXTREME_FLUSH"), 1.15, places=2)
        self.assertAlmostEqual(ControlCenterState._booster_tier_multiplier("S2_LIQUIDITY_SWEEP_RECLAIM"), 1.10, places=2)
        self.assertAlmostEqual(ControlCenterState._booster_tier_multiplier("B6_EMA_PULLBACK_TREND"), 1.15, places=2)


if __name__ == "__main__":
    unittest.main()
