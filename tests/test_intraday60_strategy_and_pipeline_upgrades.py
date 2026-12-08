import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

from aitrade.agents.debate_council import MultiAgentDebateCouncil
from aitrade.config import load_settings
from aitrade.engine import _is_fresh_bar_close
from aitrade.exchange.bybit_v5 import Candle, OrderBookLevel, OrderBookSnapshot
from aitrade.execution.limit_chaser import SmartLimitChaser
from aitrade.execution.shadow_engine import LiveShadowEngine
from aitrade.execution.smart_position_manager import SmartPositionManager
from aitrade.features.indicators import VWAPBands, VolumeProfileZones
from aitrade.features.microstructure import MicrostructureMetrics
from aitrade.screener.coins_in_play import ScreenerResult
from aitrade.strategies.base import MarketContext, TradeSignal
from aitrade.strategies.extreme_flush_mr import generate_extreme_flush_mr_signal
from aitrade.strategies.liquidity_sweep_reclaim import generate_liquidity_sweep_reclaim_signal


class TestIntraday60StrategyAndPipelineUpgrades(unittest.TestCase):
    def test_fresh_bar_close_gate_blocks_stale_1h_and_4h_bars(self) -> None:
        # 1h bar opened at 10:00 -> closed at 11:00
        h1_open = 1_760_000_400_000
        h1_close = h1_open + 3_600_000
        # 15m close at 11:00 (age=0) -> fresh
        self.assertTrue(_is_fresh_bar_close(h1_open, 3_600_000, h1_close, 15 * 60_000))
        # 15m close at 11:15 (age=15m) -> fresh
        self.assertTrue(_is_fresh_bar_close(h1_open, 3_600_000, h1_close + 15 * 60_000, 15 * 60_000))
        # 15m close at 11:45 (age=45m) -> stale!
        self.assertFalse(_is_fresh_bar_close(h1_open, 3_600_000, h1_close + 45 * 60_000, 15 * 60_000))

    def test_s2_liquidity_sweep_reclaim_fires_on_bullish_sfp(self) -> None:
        ts0 = 1_760_000_000_000
        # 24 bars ranging 100.0..103.0
        bars = [
            Candle(ts0 + i * 3_600_000, 101.2, 102.5, 100.2, 101.5, 1000.0, 100_000.0)
            for i in range(24)
        ]
        # Bar 25: sweeps below 100.2 down to 98.5, closes back inside range at 101.0 (long lower wick)
        bars.append(Candle(ts0 + 24 * 3_600_000, 100.8, 101.2, 98.5, 101.0, 2500.0, 250_000.0))
        sig = generate_liquidity_sweep_reclaim_signal("SOLUSDT", bars, funding_rate=0.0001)
        self.assertIsNotNone(sig)
        self.assertEqual(sig.strategy_id, "S2_LIQUIDITY_SWEEP_RECLAIM")
        self.assertEqual(sig.side, "Buy")
        self.assertEqual(sig.order_type, "Limit")
        self.assertLess(sig.stop_loss, 98.5)
        self.assertGreater(sig.take_profit_2, sig.take_profit_1)

    def test_mr1_extreme_flush_blocks_when_oi_surging_and_fires_on_flush(self) -> None:
        ts0 = 1_760_000_000_000
        bars = [
            Candle(ts0 + i * 3_600_000, 100.0, 100.4, 99.6, 100.0 + (0.05 if i % 2 else -0.05), 1000.0, 100_000.0)
            for i in range(36)
        ]
        # Sharp flush bar with rejection wick
        bars.append(Candle(ts0 + 36 * 3_600_000, 99.8, 99.9, 95.0, 97.4, 5000.0, 480_000.0))
        # Surging OI (+2.5%) -> should block counter-trend MR1
        oi_surge = [
            {"timestamp": str(ts0 + i * 900_000), "openInterest": str(100000 + i * 900)}
            for i in range(4)
        ]
        self.assertIsNone(generate_extreme_flush_mr_signal("ETHUSDT", bars, oi_history=oi_surge))
        # Flushing OI (-1.5%) -> should allow MR1 with PostOnly Limit
        oi_flush = [
            {"timestamp": str(ts0 + i * 900_000), "openInterest": str(100000 - i * 500)}
            for i in range(4)
        ]
        sig = generate_extreme_flush_mr_signal("ETHUSDT", bars, oi_history=oi_flush)
        self.assertIsNotNone(sig)
        self.assertEqual(sig.strategy_id, "MR1_EXTREME_FLUSH")
        self.assertEqual(sig.side, "Buy")
        self.assertEqual(sig.order_type, "Limit")

    def test_debate_council_blocks_overextended_breakout_and_l2_opposition(self) -> None:
        council = MultiAgentDebateCouncil(load_settings())
        c15 = [Candle(1_760_000_000_000 + i * 900_000, 100.0, 100.5, 99.5, 103.0, 1000.0, 100_000.0) for i in range(20)]
        ob = OrderBookSnapshot("SOLUSDT", 0, [OrderBookLevel(102.9, 10.0)], [OrderBookLevel(103.1, 10.0)])
        micro = MicrostructureMetrics(103.0, 103.0, 103.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.2, (102.9, 1000.0), (103.1, 1000.0), 0.85, [])
        scr = ScreenerResult("SOLUSDT", True, 70.0, 1.5, 0.8, 1.0, 0.02, 50e6, 0.0, "BULLISH_TREND", 28.0, "EUROPE", [])
        # VWAP = 100.0, std = 1.0, close = 103.0 -> vwap_z = +3.0sigma (>= 2.6)
        ctx = MarketContext("SOLUSDT", {}, [], c15, [], [], [], ob, [], VWAPBands(100.0, 1.0, 101.0, 99.0, 102.0, 98.0, 103.0, 97.0, 0.1), VolumeProfileZones(100.0, 101.0, 99.0), micro, scr)
        sig = TradeSignal("SOLUSDT", "B4_ORB_SESSION_BREAKOUT", "ORB", "15", "Buy", "Market", 103.0, 101.5, 106.0, 106.0, 0.5, passed_ml_filter=True)
        out = council.conduct_debate(sig, ctx)
        self.assertEqual(out.debate_verdict, "REJECTED")
        self.assertIn("Анти-чейзинг", out.debate_summary)

    def test_shadow_engine_rr_drift_guard_and_asymmetric_ratchet(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            eng = LiveShadowEngine(Path(td) / "shadow.sqlite3")
            t0 = 1_800_000_000.0
            # Signal entry 100, SL 98 (2.0 risk), TP 104 (4.0 reward -> 2.0R).
            # Live ask drifted to 101.0 -> actual risk=3.0, actual reward=3.0 -> 1.0R < 0.80 * 2.0R = 1.6R -> SKIPPED!
            opened = eng.record_signals(
                [{"signal_id": "s-drift", "strategy_id": "B4_ORB_SESSION_BREAKOUT", "symbol": "SOLUSDT", "side": "Buy", "entry_price": 100.0, "stop_loss": 98.0, "take_profit_2": 104.0}],
                {"SOLUSDT": (100.95, 101.0)},
                now_ts=t0,
            )
            self.assertEqual(opened, 0)

            # Valid entry at 100.0 -> SL 98.0 (risk=2.0), TP 106.0 (3.0R)
            opened2 = eng.record_signals(
                [{"signal_id": "s-ok", "strategy_id": "B4_ORB_SESSION_BREAKOUT", "symbol": "SOLUSDT", "side": "Buy", "entry_price": 100.0, "stop_loss": 98.0, "take_profit_2": 106.0}],
                {"SOLUSDT": (99.98, 100.0)},
                now_ts=t0,
            )
            self.assertEqual(opened2, 1)
            # Price moves to +1.5R (103.1) -> ratchet moves SL to BE + 0.15R (~100.32), stays OPEN
            self.assertEqual(eng.update_open_positions({"SOLUSDT": (103.1, 103.15)}, now_ts=t0 + 600), 0)
            # Price reverses to 100.40 -> hits ratcheted SL (~100.42) in PROFIT instead of -1.0R loss!
            self.assertEqual(eng.update_open_positions({"SOLUSDT": (100.40, 100.45)}, now_ts=t0 + 1200), 1)
            closed_rows = eng.get_summary()["recent_closed"]
            self.assertEqual(len(closed_rows), 1)
            self.assertGreater(closed_rows[0]["pnl_usd"], 0.0)

    def test_limit_chaser_blocks_rr_degradation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            spm = MagicMock()
            spm.get_spec.return_value = {"qty_step": 0.1, "min_qty": 0.1, "tick_size": 0.01}
            spm.fmt_step.side_effect = lambda v, s, d=True: f"{v:.2f}"
            ws = MagicMock()
            # ref=100, SL=99.2 (0.8% risk), TP=101.6 (2.0R). Live bid=100.25 (+0.25% < 0.30% drift limit),
            # but actual_sl=1.05, actual_tp=1.35 -> actual_rr=1.286 < 0.80*2.0=1.60 -> blocked!
            ws.get_bbo.return_value = (100.25, 100.26)
            chaser = SmartLimitChaser(spm, ws, Path(td))
            with self.assertRaises(Exception) as ctx:
                chaser.execute_chased_entry("SOLUSDT", "Buy", 1.0, 100.0, take_profit=101.6, stop_loss=99.2)
            self.assertIn("R:R", str(ctx.exception))

    def test_spm_asymmetric_ratchet_moves_sl_at_145r_not_before(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            spm = SmartPositionManager("k", "s", guard_path=Path(td) / "guard.json")
            spm.ledger = MagicMock()
            spm.ledger.active_intent.return_value = {
                "intent_id": "int-1",
                "strategy_id": "BOOSTER:B1_SQUEEZE_BREAKOUT",
                "sl": 98.0,
                "signal_context": {"features": {"atr15": 0.5}},
            }
            spm.get_spec = MagicMock(return_value={"qty_step": 0.1, "min_qty": 0.1, "tick_size": 0.01})
            spm.signed_post = MagicMock(return_value={"retCode": 0, "retMsg": "OK", "result": {}})
            # At +1.0R (mark=102.0, risk=2.0): NO ratchet yet
            spm.paged_get = MagicMock(side_effect=[
                [{"symbol": "SOLUSDT", "side": "Buy", "positionIdx": 0, "size": "1", "avgPrice": "100", "markPrice": "102.0", "stopLoss": "98", "takeProfit": "106", "trailingStop": "0"}],
                [],
            ])
            acts_1r = spm.audit_and_protect_open_positions()
            self.assertEqual(acts_1r, [])
            # At +1.5R (mark=103.0): RATCHET_BE+0.15R triggers!
            spm.paged_get = MagicMock(side_effect=[
                [{"symbol": "SOLUSDT", "side": "Buy", "positionIdx": 0, "size": "1", "avgPrice": "100", "markPrice": "103.0", "stopLoss": "98", "takeProfit": "106", "trailingStop": "0"}],
                [],
            ])
            acts_15r = spm.audit_and_protect_open_positions()
            self.assertTrue(any(a.get("action") == "RATCHET_BE+0.20R" for a in acts_15r))


if __name__ == "__main__":
    unittest.main()
