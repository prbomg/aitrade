# -*- coding: utf-8 -*-
"""Тесты релиза 2026.11.29-intraday.61: редизайн KAIROS 2.0 (4 пространства, срез периода, авто-выводы, паспорта стратегий, отказ от ручных Лонг/Шорт)."""

import io
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

from aitrade.config import BASE_DIR
from aitrade.dashboard.live_server import (
    DEFAULT_RELEASE_VERSION,
    STRATEGY_CATALOG,
    ControlCenterState,
    create_wsgi_app,
)
from aitrade.execution.audit_metrics import compute_live_strategy_metrics
from aitrade.execution.shadow_engine import LiveShadowEngine
from aitrade.storage import Ledger


class TestIntraday61UxAnalyticsRedesign(unittest.TestCase):
    def test_html_and_js_enforce_four_workspaces_full_pause_and_no_manual_trade_buttons(self):
        html = (BASE_DIR / "dashboard_report.html").read_text(encoding="utf-8")
        js = (BASE_DIR / "dashboard_app.js").read_text(encoding="utf-8")

        # 1. Верхняя горизонтальная навигация из 4 пространств, аналитика — экран по умолчанию
        for ws_id in ("ws-analytics", "ws-execution", "ws-market", "ws-config"):
            self.assertIn(f'data-tab="{ws_id}"', html)
            self.assertIn(f'id="{ws_id}"', html)
        self.assertIn('id="ws-analytics" class="tab-content active"', html)

        # 2. Ручные кнопки Лонга/Шорта полностью убраны из таблиц и обработчиков
        for forbidden_action in ("ws_quick", "exec_sig", "booster_exec", "pyramid"):
            self.assertNotIn(f'data-action="{forbidden_action}"', html)
            self.assertNotIn(f'data-action="{forbidden_action}"', js)
        self.assertIn('id="btn-toggle-manual" class="btn-ghost btn-sm" style="display:none"', html)
        self.assertIn('id="drawer-manual" style="display:none"', html)

        # 3. Честная полная пауза стратегий (без старой подписи «Пауза в Demo»)
        self.assertNotIn("Пауза в Demo", html)
        self.assertNotIn("Пауза в Demo", js)
        self.assertIn("Полная пауза", html)
        self.assertIn("полностью остановлена (Real Demo + Live Shadow)", js)

        # 4. Наличие блока авто-выводов, фильтра периода и 4 карточек паспорта стратегии
        self.assertIn('id="period-filter-bar"', html)
        self.assertIn('id="auto-insights-grid"', html)
        self.assertIn('id="portfolio-compare-svg"', html)
        for pass_id in ("sd-pass-entry", "sd-pass-filters", "sd-pass-exit", "sd-pass-verdict"):
            self.assertIn(f'id="{pass_id}"', html)

    def test_strategy_catalog_covers_all_17_strategies_with_structured_passports(self):
        expected = {
            "T1_DONCHIAN_TSMOM",
            "B1_SQUEEZE_BREAKOUT",
            "MR1_EXTREME_FLUSH",
            "S2_LIQUIDITY_SWEEP_RECLAIM",
            "B6_EMA_PULLBACK_TREND",
            "B4_ORB_SESSION_BREAKOUT",
            "T2_RS_BTC_BREAKOUT",
            "B7_FUNDING_SQUEEZE_MOMENTUM",
            "C3_ENSEMBLE_VOTE_2OF3",
            "C2_MTF_COMBO_BREAKOUT",
            "T3_KELTNER_TREND_4H",
            "B5_OI_TREND_EXPANSION",
            "S1_TREND_RETEST",
            "B2_DONCHIAN_INTRADAY",
            "B3_VWAP_MOMENTUM_IMPULSE",
            "S3_VWAP_RANGE",
            "AUTOTRADE_MOMENTUM_FUNDING",
        }
        self.assertTrue(expected.issubset(set(STRATEGY_CATALOG.keys())))
        for sid in expected:
            entry = STRATEGY_CATALOG[sid]
            for field in ("contour", "tier", "timeframe", "max_hold", "order_type", "desc", "entry_rule", "filters_rule", "exit_rule", "target_profile"):
                self.assertTrue(str(entry.get(field) or "").strip(), f"Empty {field} in {sid}")

    def test_shadow_engine_period_filter_sparkline_and_ratchet_be_breakdown(self):
        with tempfile.TemporaryDirectory() as tmp:
            sh = LiveShadowEngine(Path(tmp) / "shadow.sqlite3")
            # Старая сделка (10 дней назад, SL в минус)
            t_old = 1_700_000_000.0
            sh.record_signals(
                [{
                    "signal_id": "sig-old",
                    "signal_created_ms": int(t_old * 1000),
                    "strategy_id": "B6_EMA_PULLBACK_TREND",
                    "symbol": "ETHUSDT",
                    "side": "Buy",
                    "entry_price": 100.0,
                    "stop_loss": 98.0,
                    "take_profit": 105.0,
                }],
                {"ETHUSDT": (99.9, 100.0)},
                now_ts=t_old,
            )
            sh.update_open_positions({"ETHUSDT": (97.5, 97.6)}, now_ts=t_old + 600.0)

            # Свежая сделка: прошла +1.5R -> стоп переведён Ratchet в БУ+0.20R -> закрылась по SL в плюс!
            t_new = t_old + 9 * 86400.0
            sh.record_signals(
                [{
                    "signal_id": "sig-ratchet",
                    "signal_created_ms": int(t_new * 1000),
                    "strategy_id": "S2_LIQUIDITY_SWEEP_RECLAIM",
                    "symbol": "SOLUSDT",
                    "side": "Buy",
                    "entry_price": 100.0,
                    "stop_loss": 98.0,
                    "take_profit": 106.0,
                }],
                {"SOLUSDT": (99.9, 100.0)},
                now_ts=t_new,
            )
            # Достижение +1.5R (цена 103.1 -> +1.55R) активирует Ratchet SL = 100 + 0.2*2 = 100.4
            sh.update_open_positions({"SOLUSDT": (103.1, 103.2)}, now_ts=t_new + 300.0)
            # Возврат к 100.35 закрывает сделку по подтянутому SL в плюс
            sh.update_open_positions({"SOLUSDT": (100.3, 100.4)}, now_ts=t_new + 600.0)

            sum_all = sh.get_summary()
            self.assertEqual(sum_all["total_closed"], 2)
            self.assertEqual(sum_all["exit_breakdown"]["RATCHET_BE"], 1)
            self.assertEqual(sum_all["exit_breakdown"]["SL"], 1)

            sum_recent = sh.get_summary(since_ts=t_old + 5 * 86400.0)
            self.assertEqual(sum_recent["total_closed"], 1)
            self.assertEqual(len(sum_recent["leaderboard"]), 1)
            row = sum_recent["leaderboard"][0]
            self.assertEqual(row["strategy_id"], "S2_LIQUIDITY_SWEEP_RECLAIM")
            self.assertGreater(row["net_pnl_usd"], 0.0)
            self.assertGreaterEqual(len(row["sparkline"]), 2)

            det_recent = sh.get_strategy_detail("B6_EMA_PULLBACK_TREND", since_ts=t_old + 5 * 86400.0)
            self.assertEqual(det_recent["closed_trades"], 0)

    def test_live_metrics_period_filter_and_wsgi_checkpoint_and_demo_lab_toggle(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            ledger = Ledger(tmp_path / "exec.sqlite3")
            # Старая закрытая сделка (t = 1000s) и новая закрытая сделка (t = 500_000s)
            ledger.intent("i-old", "BTCUSDT", "CORE:B6_EMA_PULLBACK_TREND", 15.0, {"side": "Buy", "qty": 1.0, "entry": 100.0, "sl": 98.0, "tp": 104.0})
            ledger.finish("i-old", "FILLED", {"orderId": "o-old"})
            ledger.put_records("executions", [{"execId": "e1", "orderId": "o-old", "orderLinkId": "i-old", "symbol": "BTCUSDT", "side": "Buy", "execQty": "1", "execPrice": "100", "closedSize": "0", "execTime": "1000000", "execType": "Trade"}], "execId")
            ledger.put_records("executions", [{"execId": "e2", "orderId": "c-old", "symbol": "BTCUSDT", "side": "Sell", "execQty": "1", "execPrice": "98", "closedSize": "1", "execTime": "1100000", "execType": "Trade"}], "execId")
            ledger.put_records("closed", [{"orderId": "c-old", "symbol": "BTCUSDT", "side": "Sell", "qty": "1", "closedSize": "1", "avgEntryPrice": "100", "avgExitPrice": "98", "closedPnl": "-20.0", "updatedTime": "1100000"}], "orderId")

            now_ms = int(time.time() * 1000)
            ledger.intent("i-new", "SOLUSDT", "CORE:MR1_EXTREME_FLUSH", 15.0, {"side": "Buy", "qty": 1.0, "entry": 100.0, "sl": 98.0, "tp": 104.0})
            ledger.finish("i-new", "FILLED", {"orderId": "o-new"})
            ledger.put_records("executions", [{"execId": "e3", "orderId": "o-new", "orderLinkId": "i-new", "symbol": "SOLUSDT", "side": "Buy", "execQty": "1", "execPrice": "100", "closedSize": "0", "execTime": str(now_ms - 60000), "execType": "Trade"}], "execId")
            ledger.put_records("executions", [{"execId": "e4", "orderId": "c-new", "symbol": "SOLUSDT", "side": "Sell", "execQty": "1", "execPrice": "104", "closedSize": "1", "execTime": str(now_ms - 30000), "execType": "Trade"}], "execId")
            ledger.put_records("closed", [{"orderId": "c-new", "symbol": "SOLUSDT", "side": "Sell", "qty": "1", "closedSize": "1", "avgEntryPrice": "100", "avgExitPrice": "104", "closedPnl": "38.5", "updatedTime": str(now_ms - 30000)}], "orderId")

            m_24h = compute_live_strategy_metrics([("autotrade", ledger)], since_ms=now_ms - 3600_000)
            self.assertEqual(m_24h["strategies"]["B6_EMA_PULLBACK_TREND"]["trades"], 0)
            self.assertEqual(m_24h["strategies"]["MR1_EXTREME_FLUSH"]["trades"], 1)
            self.assertAlmostEqual(m_24h["strategies"]["MR1_EXTREME_FLUSH"]["net_pnl_usd"], 38.5)

            # Проверяем WSGI срез периода, контрольную метку и переключение Demo Lab
            st = ControlCenterState.__new__(ControlCenterState)
            st.started_at = time.time() - 600
            st.release_manifest = {"version": DEFAULT_RELEASE_VERSION}
            st.release_built_ms = now_ms - 3600_000
            st._ml_samples_cache = {"total_samples": 12, "min_required_per_strategy": 20, "by_strategy": {"MR1_EXTREME_FLUSH": 5}}
            st._ml_samples_ts = time.time()
            st.settings = {"demo_lab": {"enabled": True, "admit_experimental_strategies": ["MR1_EXTREME_FLUSH"]}, "universe": {"core_pairs": ["BTCUSDT", "SOLUSDT"]}}
            st.bybit = NS(ledger=ledger, base_url="https://api-demo.bybit.com")
            st.booster_bybit = st.bybit
            st.shadow_engine = LiveShadowEngine(tmp_path / "sh.sqlite3")
            st.ws_hub = NS(get_summary=lambda: {"metrics": []})
            st.regime_guard = NS(demo_lab_enabled=True, enabled=True, max_same_sector=1, max_same_direction_total=2, time_stop_enabled=True, time_stop_minutes=45, time_stop_band_pct=0.25)
            st.autopilot_booster_enabled = False
            st.autopilot_core_enabled = False
            st.autopilot_interval_sec = 300
            st.booster_cycles_done = 0
            st.core_cycles_done = 0
            st._last_auto_ts = 0.0
            st.core_max_positions = 4
            st.core_min_prob_pct = 58.0
            st.max_leverage = 3
            st.smart_guard_enabled = True
            st.split_tp_enabled = True
            st.limit_chaser = NS(enabled=True, strict_post_only=False)
            st.sound_alerts_enabled = True
            st.autotrade_hwm = 1000.0
            st.position_sources = {}
            st.position_opened_ts = {}
            st.paused_strategies = []
            st.analytics_checkpoint_ms = 0
            st.analytics_checkpoint_label = ""
            st.manual_prefs = {}
            st.logs = []
            st._logs_lock = threading.Lock()
            st._state_save_lock = threading.RLock()
            st._snapshot_lock = threading.Lock()
            st._snapshot = {"timestamp": "2026-11-29 00:00:00", "wfa_validation": {"strategies": {}}, "strategy_funnel_24h": {"strategies": {}}, "live_strategy_metrics": compute_live_strategy_metrics([("autotrade", ledger)]), "shadow_lab": st.shadow_engine.get_summary()}
            st._snapshot_ts = time.time()
            st._snapshot_error = ""
            st.scan_status = {"running": False, "last_error": "", "last_success": time.time(), "last_attempt": time.time(), "heartbeat": time.time(), "failed_cycles": 0}
            st.guard_status = {"heartbeat": time.time(), "last_success": time.time(), "last_error": ""}
            st._autopilot_thread = NS(is_alive=lambda: True)
            st.entry_paused = threading.Event()
            st.entry_pause_reason = ""
            st._entry_pause_source = ""
            st.entry_paused_at = 0.0
            st.manual_task = {"id": "", "status": "idle", "error": ""}
            st.bybit.spm = NS(breakeven_trigger_pct=0.55, trailing_step_pct=0.40)

            with patch("aitrade.dashboard.live_server.STATE_FILE", tmp_path / "ui_state.json"), \
                 patch.dict("os.environ", {"KAIROS_AUTH_USER": "", "KAIROS_AUTH_PASSWORD": ""}, clear=False):
                app = create_wsgi_app(st)

                def call_wsgi(method: str, path: str, qs: str = "", body: dict | None = None):
                    raw = json.dumps(body).encode("utf-8") if body is not None else b""
                    env = {
                        "REQUEST_METHOD": method,
                        "PATH_INFO": path,
                        "QUERY_STRING": qs,
                        "CONTENT_TYPE": "application/json",
                        "CONTENT_LENGTH": str(len(raw)),
                        "HTTP_X_REQUESTED_WITH": "KAIROS",
                        "wsgi.input": io.BytesIO(raw),
                    }
                    status_holder = []
                    chunks = app(env, lambda s, h: status_holder.append(s))
                    return status_holder[0], json.loads(b"".join(chunks).decode("utf-8"))

                code, st_24h = call_wsgi("GET", "/api/state", "period=24h")
                self.assertTrue(code.startswith("200"))
                self.assertEqual(st_24h["analytics_meta"]["period"], "24h")
                self.assertEqual(st_24h["live_strategy_metrics"]["strategies"]["B6_EMA_PULLBACK_TREND"]["trades"], 0)
                self.assertEqual(st_24h["live_strategy_metrics"]["strategies"]["MR1_EXTREME_FLUSH"]["trades"], 1)

                code_sd, sd_mr1 = call_wsgi("GET", "/api/strategy_detail", "id=MR1_EXTREME_FLUSH&period=7d")
                self.assertTrue(code_sd.startswith("200"))
                self.assertIn("VWAP", sd_mr1["meta"]["entry_rule"])
                self.assertEqual(sd_mr1["meta"]["ml_samples_count"], 5)

                code_cp, res_cp = call_wsgi("POST", "/api/strategy_control", body={"mode": "set_checkpoint", "label": "v61-test"})
                self.assertTrue(code_cp.startswith("200"))
                self.assertTrue(res_cp["ok"])
                self.assertGreater(st.analytics_checkpoint_ms, 0)

                code_dl, res_dl = call_wsgi("POST", "/api/strategy_control", body={"mode": "toggle_demo_lab"})
                self.assertTrue(code_dl.startswith("200"))
                self.assertFalse(st.settings["demo_lab"]["enabled"])


if __name__ == "__main__":
    unittest.main()
