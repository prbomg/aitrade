# -*- coding: utf-8 -*-
from __future__ import annotations

import pathlib
import tempfile
import time
import unittest
from unittest.mock import MagicMock

from aitrade.booster.deposit_booster import DepositBoosterManager
from aitrade.booster.regime_correlation_guard import RegimeAndCorrelationGuard
from aitrade.dashboard.live_server import ControlCenterState, DEFAULT_RELEASE_VERSION
from aitrade.execution.shadow_engine import LiveShadowEngine
from aitrade.execution.smart_position_manager import SmartPositionManager


class TestIntraday63BoosterAccelerator(unittest.TestCase):
    def test_virtual_compounding_with_vault_and_dd_damper(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            b = DepositBoosterManager(p)
            b.state["virtual_compounding_enabled"] = True
            b.state["virtual_risk_pct"] = 2.8
            b.state["ratchet_skim_pct"] = 0.25
            ts = int(b.state["started_at_ms"]) + 1000
            # Equity grows from $1,000 -> $1,600 (+60% >= +50% step -> 25% of $600 = $150 skimmed to vault, active=$1,450)
            m = b.compute_metrics(
                [{"symbol": "SOLUSDT", "closedPnl": "600.0", "updatedTime": ts, "strategy_id": "BOOSTER:B6_EMA_PULLBACK_TREND"}],
                [],
            )
            self.assertTrue(m["virtual_compounding"])
            self.assertAlmostEqual(m["vault_usd"], 150.0, places=2)
            self.assertAlmostEqual(m["current_equity"], 1450.0, places=2)
            self.assertEqual(m["max_positions"], 4)
            # 2.8% of $1,450 = $40.60 (true compounding, NOT capped at $15!)
            self.assertAlmostEqual(m["effective_risk_usd"], 40.60, places=2)

            # Drawdown >= 15% from active HWM ($1,450 -> $1,200) must halve risk to 1.4%
            m_dd = b.compute_metrics(
                [
                    {"symbol": "SOLUSDT", "closedPnl": "600.0", "updatedTime": ts, "strategy_id": "BOOSTER:B6_EMA_PULLBACK_TREND"},
                    {"symbol": "SUIUSDT", "closedPnl": "-250.0", "updatedTime": ts + 1000, "strategy_id": "BOOSTER:B4_ORB_SESSION_BREAKOUT"},
                ],
                [],
            )
            self.assertTrue(m_dd["near_floor_protection"])
            self.assertAlmostEqual(m_dd["base_risk_pct"], 1.4, places=2)

    def test_booster_correlation_guard_stays_strict_even_in_demo_lab(self) -> None:
        g = RegimeAndCorrelationGuard()
        g.demo_lab_enabled = True
        g.max_same_direction_total = 2
        g.max_same_sector = 1
        g.update_btc_regime = lambda *a, **k: {"allow_long": True, "allow_short": True, "reason": "ok"}
        open_pos = [
            {"symbol": "SOLUSDT", "side": "Buy"},
            {"symbol": "AAVEUSDT", "side": "Buy"},
        ]
        # 3rd Buy in BOOSTER must be blocked even with demo_lab_enabled=True
        ok, reason = g.can_open_position("DOGEUSDT", "Buy", open_pos, {}, strategy_id="BOOSTER:B4_ORB_SESSION_BREAKOUT")
        self.assertFalse(ok)
        self.assertIn("Корреляции", reason)

    def test_spm_maker_tp_limit_and_two_step_booster_ratchet(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            spm = SmartPositionManager("k", "s", guard_path=pathlib.Path(td) / "guard.json")
            spm.maker_tp_enabled = True
            spm.ledger = MagicMock()
            spm.ledger.active_intent.return_value = {
                "intent_id": "int-b6",
                "strategy_id": "BOOSTER:B6_EMA_PULLBACK_TREND",
                "sl": 98.0,
                "signal_context": {"features": {"atr15": 0.4}},
            }
            spm.get_spec = MagicMock(return_value={"qty_step": 0.1, "min_qty": 0.1, "tick_size": 0.01})
            spm.signed_post = MagicMock(return_value={"retCode": 0, "retMsg": "OK", "result": {"orderId": "mtp-1"}})
            # At +1.40R (mark=102.8, risk=2.0): Maker TP Limit + Step 1 RATCHET_BE+0.15R fire!
            spm.paged_get = MagicMock(side_effect=[
                [{"symbol": "SOLUSDT", "side": "Buy", "positionIdx": 0, "size": "1", "avgPrice": "100", "markPrice": "102.8", "stopLoss": "98", "takeProfit": "105.2", "trailingStop": "0"}],
                [],
            ])
            acts1 = spm.audit_and_protect_open_positions()
            act_names_1 = [a["action"] for a in acts1]
            self.assertIn("MAKER_TP_LIMIT", act_names_1)
            self.assertIn("RATCHET_BE+0.15R", act_names_1)

            # At +1.85R (mark=103.7): Step 2 RATCHET_LOCK+1.0R fires!
            spm.paged_get = MagicMock(side_effect=[
                [{"symbol": "SOLUSDT", "side": "Buy", "positionIdx": 0, "size": "1", "avgPrice": "100", "markPrice": "103.7", "stopLoss": "100.3", "takeProfit": "105.2", "trailingStop": "0"}],
                [],
            ])
            acts2 = spm.audit_and_protect_open_positions()
            self.assertTrue(any(a.get("action") == "RATCHET_LOCK+1.0R" for a in acts2))

    def test_shadow_early_stagnation_cut_and_tier_sizing_priority(self) -> None:
        self.assertTrue(DEFAULT_RELEASE_VERSION.startswith("2026.11.29-intraday."))
        self.assertLess(
            ControlCenterState._strategy_priority_rank("B6_EMA_PULLBACK_TREND"),
            ControlCenterState._strategy_priority_rank("B4_ORB_SESSION_BREAKOUT"),
        )
        self.assertGreater(ControlCenterState._booster_tier_multiplier("B6_EMA_PULLBACK_TREND"), 1.05)
        self.assertLess(ControlCenterState._booster_tier_multiplier("B4_ORB_SESSION_BREAKOUT"), 0.8)

        with tempfile.TemporaryDirectory() as td:
            sh = LiveShadowEngine(pathlib.Path(td) / "sh.sqlite3")
            t0 = 1_700_000_000.0
            sh.record_signals(
                [{
                    "signal_id": "sig-stag-1",
                    "signal_created_ms": int(t0 * 1000),
                    "strategy_id": "B4_ORB_SESSION_BREAKOUT",
                    "symbol": "SUIUSDT",
                    "side": "Buy",
                    "entry_price": 100.0,
                    "stop_loss": 98.0,
                    "take_profit": 105.0,
                }],
                {"SUIUSDT": (99.95, 100.0)},
                now_ts=t0,
            )
            # After 6.1h with flat price (+0.1R): early stagnation cut closes B4 trade
            closed = sh.update_open_positions({"SUIUSDT": (100.2, 100.25)}, now_ts=t0 + 366 * 60.0)
            self.assertEqual(closed, 1)


if __name__ == "__main__":
    unittest.main()
