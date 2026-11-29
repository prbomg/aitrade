# -*- coding: utf-8 -*-
from __future__ import annotations

import io
import json
import pathlib
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock

from aitrade.booster.deposit_booster import DepositBoosterManager
from aitrade.booster.ml_calibrator import AdaptiveMLCalibrator
from aitrade.booster.regime_correlation_guard import RegimeAndCorrelationGuard
from aitrade.config import BASE_DIR, load_settings
from aitrade.dashboard.live_server import (
    DEFAULT_RELEASE_VERSION,
    STRATEGY_CATALOG,
    BybitV5DirectController,
    ControlCenterState,
    create_wsgi_app,
)
from aitrade.exchange.bybit_v5 import Candle
from aitrade.engine import AITradeCombineEngine
from aitrade.execution.audit_metrics import compute_live_strategy_metrics
from aitrade.execution.limit_chaser import SmartLimitChaser
from aitrade.execution.shadow_engine import LiveShadowEngine
from aitrade.execution.smart_position_manager import SmartPositionManager
from aitrade.ml.meta_labeler import WalkForwardMetaLabeler
from aitrade.storage import Ledger
from aitrade.strategies.base import TradeSignal
from aitrade.strategies.extreme_flush_mr import generate_extreme_flush_mr_signal
from aitrade.strategies.oi_trend_expansion import generate_oi_trend_expansion_signal


def _make_candles(n: int, base_ts: int, step_ms: int, close_fn) -> list[Candle]:
    out = []
    for i in range(n):
        c_val = float(close_fn(i))
        o_val = float(close_fn(i - 1)) if i > 0 else c_val
        hi = max(o_val, c_val) * 1.003
        lo = min(o_val, c_val) * 0.997
        out.append(
            Candle(
                timestamp=base_ts + i * step_ms,
                open=o_val,
                high=hi,
                low=lo,
                close=c_val,
                volume=1000.0 * (2.2 if i == n - 1 else 1.0),
                turnover=1000.0 * c_val * (2.2 if i == n - 1 else 1.0),
            )
        )
    return out


class TestIntraday62FullAuditFixes(unittest.TestCase):
    def test_release_version_and_strategy_catalog_sync(self) -> None:
        self.assertTrue(DEFAULT_RELEASE_VERSION.startswith("2026.11.29-intraday."))
        self.assertEqual(STRATEGY_CATALOG["B6_EMA_PULLBACK_TREND"]["order_type"], "Limit PostOnly")
        self.assertEqual(STRATEGY_CATALOG["C3_ENSEMBLE_VOTE_2OF3"]["order_type"], "Limit PostOnly")
        self.assertIn("2.4", STRATEGY_CATALOG["MR1_EXTREME_FLUSH"]["entry_rule"])
        self.assertIn("12-часового", STRATEGY_CATALOG["S2_LIQUIDITY_SWEEP_RECLAIM"]["desc"])

    def test_b5_and_mr1_parse_tuple_oi_history_from_bybit_client(self) -> None:
        base_ts = 1_700_000_000_000
        c15 = _make_candles(28, base_ts, 900_000, lambda i: 100.0 + (2.5 if i == 27 else (i % 3) * 0.1))
        oi_tuples = [(base_ts + i * 900_000, 1_000_000.0) for i in range(5)] + [(base_ts + 27 * 900_000, 1_025_000.0)]
        sig = generate_oi_trend_expansion_signal(
            symbol="SOLUSDT",
            bars_15m=c15,
            oi_history=oi_tuples,
            funding_rate=0.0001,
        )
        self.assertIsNotNone(sig)
        assert sig is not None
        self.assertGreaterEqual(sig.features["oi_delta_45m_pct"], 2.0)
        self.assertGreater(sig.features["atr15"], 0.0)

        # MR1 anti-surge block must trigger on tuple OI surge > +1.5%
        mr_candles = []
        for i in range(45):
            px = 100.0 if i < 44 else 91.5
            lo = px * 0.992 if i == 44 else px * 0.998
            hi = px * 1.003
            mr_candles.append(
                Candle(
                    timestamp=base_ts + i * 3_600_000,
                    open=100.0 if i == 44 else px,
                    high=hi,
                    low=lo,
                    close=px,
                    volume=5000.0 if i == 44 else 1000.0,
                    turnover=5000.0 * px,
                )
            )
        oi_surge = [(base_ts + j * 900_000, 1_000_000.0) for j in range(3)] + [(base_ts + 3_600_000, 1_030_000.0)]
        blocked = generate_extreme_flush_mr_signal(symbol="SOLUSDT", bars_1h=mr_candles, oi_history=oi_surge, funding_rate=0.0)
        self.assertIsNone(blocked)

    def test_dynamic_demo_lab_toggle_and_s3_wfa_block_above_100_samples(self) -> None:
        settings = load_settings()
        settings["exchange"]["mode"] = "demo"
        settings["demo_lab"]["enabled"] = True
        clf = WalkForwardMetaLabeler(settings)
        self.assertTrue(clf.demo_lab_enabled)
        settings["demo_lab"]["enabled"] = False
        self.assertFalse(clf.demo_lab_enabled)

        # Even if >= 100 samples are fed, WFA-blocked S3_VWAP_RANGE must stay blocked when not in Demo Lab
        clf.load_wfa_validation_status = lambda sid: False if sid == "S3_VWAP_RANGE" else True
        base_ts = 1_700_000_000_000
        c15 = _make_candles(60, base_ts, 900_000, lambda i: 100.0 + (i % 5) * 0.2)
        clf._load_ledger_closed_samples = lambda sid, side: (
            [[0.1] * 10 for _ in range(110)],
            [1.0 if i % 2 == 0 else 0.0 for i in range(110)],
            [1.2 if i % 2 == 0 else -0.8 for i in range(110)],
            [(base_ts + i * 900_000, base_ts + (i + 1) * 900_000) for i in range(110)],
        )
        clf._build_triple_barrier_dataset = lambda *a, **k: ([], [], [], [])
        sig = TradeSignal(
            symbol="ETHUSDT",
            strategy_id="S3_VWAP_RANGE",
            strategy_name="S3_VWAP_RANGE",
            timeframe="15",
            side="Buy",
            order_type="Limit",
            entry_price=100.0,
            stop_loss=99.0,
            take_profit_1=102.0,
            take_profit_2=102.0,
            base_winrate_est=0.55,
            rationale=["test"],
            invalidation_rule="test",
            features={"post_only": 1.0},
        )
        ctx = NS(candles_15m=c15, screener=NS(spread_pct=0.02))
        evaluated = clf.evaluate_signal(sig, ctx)
        self.assertFalse(evaluated.passed_ml_filter)
        self.assertEqual(evaluated.features.get("ml_calibration_status"), "BLOCKED_BY_WFA")

    def test_post_only_sell_clamps_above_bid_and_sets_hold_min_for_mr1_s2(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            c = BybitV5DirectController.__new__(BybitV5DirectController)
            c.base_url = "https://api-demo.bybit.com"
            c._entry_lock = threading.RLock()
            c.engine = NS(settings={"universe": {"core_pairs": ["BTCUSDT"]}, "demo_lab": {"enabled": True}})
            c.ledger = Ledger(p / "ledger.sqlite3")
            c.owner = NS(
                entry_paused=threading.Event(),
                core_max_positions=4,
                ws_hub=NS(get_bbo=lambda *a: (100.00, 100.02), get_summary=lambda: {"flow_window_complete": True}),
                regime_guard=NS(can_open_position=lambda *a, **k: (True, "ok")),
                funding_rates={"BTCUSDT": 0.0},
                funding_updated_at=time.time(),
            )
            c.get_positions = lambda: []
            c.get_open_orders = lambda: []
            c.get_account_summary = lambda: {"usdt_balance": 10000.0}
            c.get_closed_pnl = lambda: []
            spec = {"qty_step": 0.01, "min_qty": 0.01, "max_qty": 100.0, "min_notional": 5.0, "tick_size": 0.01}
            c.spm = NS(
                get_spec=lambda _: spec,
                fmt_step=SmartPositionManager.fmt_step,
                signed_post=Mock(return_value={"retCode": 0, "result": {"orderId": "ord-mr1"}}),
                paged_get=lambda *a: [{"positionIdx": 0}],
            )
            c.chaser = NS(enabled=False)
            # Signal entry_price 99.95 on Sell would cross bid=100.00 without clamping -> must clamp to >= 100.01
            r = c.place_order(
                symbol="BTCUSDT",
                side="Sell",
                order_type="Limit",
                qty=1.0,
                price=99.95,
                take_profit=97.50,
                stop_loss=101.20,
                leverage=3,
                enable_split_tp=False,
                strategy_id="CORE:MR1_EXTREME_FLUSH",
                signal_context={"features": {"post_only": 1.0}},
            )
            self.assertTrue(r["ok"], r)
            create_calls = [ca.args[1] for ca in c.spm.signed_post.call_args_list if ca.args[0] == "/v5/order/create"]
            self.assertEqual(len(create_calls), 1)
            self.assertEqual(create_calls[0]["timeInForce"], "PostOnly")
            self.assertEqual(create_calls[0]["slTriggerBy"], "MarkPrice")
            self.assertGreaterEqual(float(create_calls[0]["price"]), 100.01)
            with c.ledger.connect() as conn:
                raw_pl = json.loads(conn.execute("SELECT payload FROM intents WHERE id=?", (r["intent_id"],)).fetchone()[0])
            self.assertEqual(raw_pl["exit_plan"]["max_hold_minutes"], 720)

    def test_fmt_step_round_up_for_limit_chaser_sell(self) -> None:
        # 100.001 with tick 0.01 and round_up=True must format to 100.01 (not 100.00 which crosses bid=100.00)
        self.assertEqual(SmartPositionManager.fmt_step(100.001, 0.01, round_down=False, round_up=True), "100.01")
        self.assertEqual(SmartPositionManager.fmt_step(100.009, 0.01, round_down=True, round_up=False), "100.00")

    def test_ml_calibrator_and_booster_isolate_legacy_and_core_trades(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            cal = AdaptiveMLCalibrator(p)
            now_ms = int(time.time() * 1000)
            res = cal.calibrate_from_closed_pnl([
                {"symbol": "XRPUSDT", "closedPnl": "-45.0", "updatedTime": str(now_ms - 5000), "strategy_id": "BOOSTER:SHORT SQUEEZE BREAKOUT"},
                {"symbol": "ETHUSDT", "closedPnl": "-20.0", "updatedTime": str(now_ms - 4000), "strategy_id": "CORE:S3_VWAP_RANGE"},
                {"symbol": "SOLUSDT", "closedPnl": "18.5", "updatedTime": str(now_ms - 1000), "strategy_id": "BOOSTER:B6_EMA_PULLBACK_TREND", "entry_intent_id": "i-b6"},
                {"symbol": "SOLUSDT", "closedPnl": "6.5", "updatedTime": str(now_ms - 500), "strategy_id": "BOOSTER:B6_EMA_PULLBACK_TREND", "entry_intent_id": "i-b6"},
            ])
            # Legacy SQUEEZE and S3 must not pollute portfolio_stats; two partial fills with same intent_id count as 1 position (+25.0)
            self.assertEqual(res["portfolio_stats"]["total_trades"], 1)
            self.assertAlmostEqual(res["portfolio_stats"]["net_pnl_usd"], 25.0, places=2)

            booster = DepositBoosterManager(p)
            after_start_ms = int(booster.state["started_at_ms"]) + 1000
            bm = booster.compute_metrics(
                [
                    {"symbol": "ADAUSDT", "closedPnl": "-50.0", "updatedTime": after_start_ms, "strategy_id": "CORE:T2_RS_BTC_BREAKOUT"},
                    {"symbol": "SOLUSDT", "closedPnl": "12.0", "updatedTime": after_start_ms, "strategy_id": "BOOSTER:B6_EMA_PULLBACK_TREND"},
                ],
                [{"symbol": "ADAUSDT", "unrealisedPnl": "-40.0", "strategy_id": "CORE:T2_RS_BTC_BREAKOUT"}],
            )
            self.assertFalse(bm["circuit_breaker_tripped"])
            self.assertAlmostEqual(bm["realized_today_usd"], 12.0, places=2)
            on_cd, _ = booster.is_symbol_on_cooldown("ADAUSDT")
            self.assertFalse(on_cd)

    def test_ml_sample_counts_dict_schema_and_js_contract_keys(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            sample_file = p / "ml_samples_v2.json"
            sample_file.write_text(
                json.dumps(
                    {
                        "MR1_EXTREME_FLUSH:Buy:BTCUSDT:1700000000000": {"strategy_id": "MR1_EXTREME_FLUSH", "label": 1},
                        "S2_LIQUIDITY_SWEEP_RECLAIM:Sell:ETHUSDT:1700000000000": {"strategy_id": "S2_LIQUIDITY_SWEEP_RECLAIM", "label": 0},
                    }
                ),
                encoding="utf-8",
            )
            st = ControlCenterState.__new__(ControlCenterState)
            st._ml_samples_cache = {}
            st._ml_samples_ts = 0.0
            st._live_metrics_cache = {"strategies": {"B6_EMA_PULLBACK_TREND": {"trades": 12}}}
            orig_base = ControlCenterState._load_ml_sample_counts.__globals__["BASE_DIR"]
            p_data = p / "data"
            p_data.mkdir(exist_ok=True)
            (p_data / "ml_samples_v2.json").write_text(sample_file.read_text(encoding="utf-8"), encoding="utf-8")
            try:
                ControlCenterState._load_ml_sample_counts.__globals__["BASE_DIR"] = p
                counts = st._load_ml_sample_counts()
            finally:
                ControlCenterState._load_ml_sample_counts.__globals__["BASE_DIR"] = orig_base
            self.assertEqual(counts["by_strategy"]["MR1_EXTREME_FLUSH"], 1)
            self.assertEqual(counts["by_strategy"]["S2_LIQUIDITY_SWEEP_RECLAIM"], 1)
            self.assertEqual(counts["by_strategy"]["B6_EMA_PULLBACK_TREND"], 12)

        js_src = (BASE_DIR / "dashboard_app.js").read_text(encoding="utf-8")
        self.assertIn("sc.coarse_regime_gate", js_src)
        self.assertIn("annualized_apr_pct", js_src)
        self.assertIn("avg_funding_3_8h", js_src)
        self.assertIn("window._activeStrategySet.has(cleanS)", js_src)


if __name__ == "__main__":
    unittest.main()
