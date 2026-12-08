# -*- coding: utf-8 -*-
from __future__ import annotations

import pathlib
import tempfile
import unittest
from unittest.mock import MagicMock

from aitrade.booster.regime_correlation_guard import RegimeAndCorrelationGuard
from aitrade.dashboard.live_server import (
    DEFAULT_RELEASE_VERSION,
    STRATEGY_CATALOG,
    BybitV5DirectController,
)
from aitrade.execution.shadow_engine import LiveShadowEngine
from aitrade.execution.smart_position_manager import SmartPositionManager


class TestIntraday66RegimeRouterAndRR(unittest.TestCase):
    def test_l1_major_and_l2_modular_sectors_do_not_block_each_other(self) -> None:
        g = RegimeAndCorrelationGuard()
        g.max_same_sector = 1
        g.max_same_direction_total = 2
        g.update_btc_regime = lambda *a, **k: {"allow_long": True, "allow_short": True, "reason": "ok"}

        self.assertEqual(g.get_sector("SEIUSDT"), "L1_MAJOR")
        self.assertEqual(g.get_sector("ARBUSDT"), "L2_MODULAR")

        # Открытая позиция по SEIUSDT (L1_MAJOR) НЕ должна блокировать ARBUSDT (L2_MODULAR)
        ok, _ = g.can_open_position(
            "ARBUSDT", "Sell", [{"symbol": "SEIUSDT", "side": "Sell"}], {}, strategy_id="BOOSTER:B6_EMA_PULLBACK_TREND"
        )
        self.assertTrue(ok)

    def test_ratchet_waits_until_135r_and_b6_stagnation_waits_8h(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            spm = SmartPositionManager("k", "s", guard_path=p / "guard.json")
            spm.ledger = MagicMock()
            spm.ledger.active_intent.return_value = {
                "intent_id": "int-b6-rr",
                "strategy_id": "BOOSTER:B6_EMA_PULLBACK_TREND",
                "sl": 98.0,
                "signal_context": {"features": {"atr15": 0.4}},
            }
            spm.get_spec = MagicMock(return_value={"qty_step": 0.1, "min_qty": 0.1, "tick_size": 0.01})
            spm.signed_post = MagicMock(return_value={"retCode": 0, "retMsg": "OK", "result": {}})

            # At +1.20R (mark=102.4): must NOT prematurely trigger BE ratchet (threshold is now +1.35R)
            spm.paged_get = MagicMock(side_effect=[
                [{"symbol": "SOLUSDT", "side": "Buy", "positionIdx": 0, "size": "1", "avgPrice": "100", "markPrice": "102.4", "stopLoss": "98", "takeProfit": "105.2", "trailingStop": "0"}],
                [],
            ])
            self.assertEqual(spm.audit_and_protect_open_positions(), [])

            # Shadow B6 must NOT cut flat trade at 5h (300m), but MUST cut at 8.1h (486m)
            sh = LiveShadowEngine(p / "sh.sqlite3")
            t0 = 1_700_000_000.0
            sh.record_signals(
                [{
                    "signal_id": "sig-b6-8h",
                    "signal_created_ms": int(t0 * 1000),
                    "strategy_id": "B6_EMA_PULLBACK_TREND",
                    "symbol": "SUIUSDT",
                    "side": "Buy",
                    "entry_price": 100.0,
                    "stop_loss": 98.0,
                    "take_profit": 105.2,
                }],
                {"SUIUSDT": (99.95, 100.0)},
                now_ts=t0,
            )
            self.assertEqual(sh.update_open_positions({"SUIUSDT": (100.2, 100.25)}, now_ts=t0 + 300 * 60.0), 0)
            self.assertEqual(sh.update_open_positions({"SUIUSDT": (100.2, 100.25)}, now_ts=t0 + 486 * 60.0), 1)

    def test_t2_returned_to_core_and_release_version_v66(self) -> None:
        self.assertGreaterEqual(DEFAULT_RELEASE_VERSION, "2026.11.29-intraday.66")
        self.assertNotIn("T2_RS_BTC_BREAKOUT", BybitV5DirectController.CANDLE_BOOSTER_STRATEGIES)
        self.assertEqual(STRATEGY_CATALOG["T2_RS_BTC_BREAKOUT"]["contour"], "Автотрейдинг (Core)")


if __name__ == "__main__":
    unittest.main()
