# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import random
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from aitrade.storage import atomic_json


class AdaptiveMLCalibrator:
    """
    Калибратор весов стратегий (AItrade 2026):
    - Никакого вечного QUARANTINE по 3 стопам подряд.
    - Активация снижения весов только при trades >= 20 (COOLING 0.50x при PF < 0.90 или streak <= -5).
    - QUARANTINE (0.0x, блок входов) только при trades >= 25 и PF < 0.75.
    - Автовыход из QUARANTINE в COOLING (0.50x) через 48ч ИЛИ при PF >= 1.10 на последних 10 теневых сделках.
    - Байесовское распределение весов через Thompson Sampling (Beta-Binomial posterior) для активных стратегий.
    - Запись на диск только при фактическом появлении новых закрытых сделок (без паразитных fsync каждые 5с).
    """

    DEFAULT_STRATEGIES = [
        "T1_DONCHIAN_TSMOM",
        "B1_SQUEEZE_BREAKOUT",
        "MR1_EXTREME_FLUSH",
        "R1_ALT_BTC_RESIDUAL_MR",
        "F1_FUNDING_RESET_FADE",
        "S2_LIQUIDITY_SWEEP_RECLAIM",
        "B2_DONCHIAN_INTRADAY",
        "B4_ORB_SESSION_BREAKOUT",
        "B5_OI_TREND_EXPANSION",
        "B6_EMA_PULLBACK_TREND",
        "B7_FUNDING_SQUEEZE_MOMENTUM",
        "T2_RS_BTC_BREAKOUT",
        "T3_KELTNER_TREND_4H",
        "C2_MTF_COMBO_BREAKOUT",
        "C3_ENSEMBLE_VOTE_2OF3",
        "S1_TREND_RETEST",
    ]
    ACTIVE_CALIBRATED_STRATEGIES = frozenset(DEFAULT_STRATEGIES)
    SESSIONS = ("ASIA", "EUROPE", "US_OVERLAP")
    QUARANTINE_TTL_SEC = 48 * 3600
    THOMPSON_PRIOR_ALPHA = 2.0
    THOMPSON_PRIOR_BETA = 2.0

    def __init__(self, data_dir: Path) -> None:
        self._lock = threading.RLock()
        self.file_path = data_dir / "ml_calibration.json"
        self.state = self._load()
        self._last_closed_sig: Optional[Tuple[int, int, float]] = None

    @staticmethod
    def detect_session_utc(timestamp_ms: Optional[int] = None) -> str:
        if timestamp_ms and int(timestamp_ms) > 0:
            dt = datetime.fromtimestamp(int(timestamp_ms) / 1000.0, tz=timezone.utc)
        else:
            dt = datetime.now(tz=timezone.utc)
        h = dt.hour
        if 8 <= h < 13:
            return "EUROPE"
        if 13 <= h < 21:
            return "US_OVERLAP"
        return "ASIA"

    def _default_state(self) -> Dict[str, Any]:
        return {
            "enabled": True,
            "base_ml_threshold_pct": 58.0,
            "recommended_ml_threshold_pct": 58.0,
            "active_session_utc": self.detect_session_utc(),
            "symbol_strategy_map": {},
            "processed_trades": {},
            "quarantine_timers": {},
            "quarantine_released_at_trades": {},
            "shadow_trades": {},
            "last_calibrated_at": "—",
            "portfolio_stats": {
                "total_trades": 0,
                "wins": 0,
                "losses": 0,
                "win_rate_pct": 0.0,
                "profit_factor": 1.0,
                "net_pnl_usd": 0.0,
            },
            "session_stats": {},
            "strategies": {},
        }

    def _load(self) -> Dict[str, Any]:
        if self.file_path.exists():
            try:
                data = json.loads(self.file_path.read_text(encoding="utf-8"))
                d = self._default_state()
                d.update(data)
                return d
            except Exception:
                pass
        d = self._default_state()
        self._save(d)
        return d

    def _save(self, st: Dict[str, Any]) -> None:
        atomic_json(self.file_path, st)

    def register_entry(self, symbol: str, strategy_name: str) -> None:
        if not symbol or not strategy_name:
            return
        clean_name = str(strategy_name).strip()
        with self._lock:
            self.state.setdefault("symbol_strategy_map", {})[symbol] = clean_name
            self._save(self.state)

    def record_shadow_trade(self, strategy_name: str, pnl_usd: float) -> None:
        """Фиксирует виртуальную (теневую) сделку для автовыхода стратегии из QUARANTINE."""
        clean = strategy_name.split(":", 1)[1].strip() if ":" in strategy_name else strategy_name.strip()
        with self._lock:
            shadows = self.state.setdefault("shadow_trades", {}).setdefault(clean, [])
            shadows.append(float(pnl_usd))
            self.state["shadow_trades"][clean] = shadows[-20:]
            self._save(self.state)

    def reset_calibration(self, base_threshold_pct: float = 58.0) -> Dict[str, Any]:
        with self._lock:
            sym_map = self.state.get("symbol_strategy_map", {})
            self.state = self._default_state()
            self.state["base_ml_threshold_pct"] = float(base_threshold_pct or 58.0)
            self.state["recommended_ml_threshold_pct"] = float(base_threshold_pct or 58.0)
            self.state["symbol_strategy_map"] = sym_map
            self._last_closed_sig = None
            self._save(self.state)
            return self.state

    def set_enabled(self, enabled: bool, base_threshold_pct: float = 58.0) -> None:
        with self._lock:
            self.state["enabled"] = bool(enabled)
            self.state["base_ml_threshold_pct"] = float(base_threshold_pct or 58.0)
            self._save(self.state)

    def _infer_strategy_for_symbol(self, symbol: str, index_hint: int = 0) -> str:
        return "UNATTRIBUTED"

    @staticmethod
    def _calc_bucket_metrics(pnls: List[float]) -> Dict[str, Any]:
        cnt = len(pnls)
        wins = sum(1 for p in pnls if p > 0)
        losses = sum(1 for p in pnls if p < 0)
        wr = round((wins / cnt) * 100.0, 1) if cnt > 0 else 0.0
        gp = sum(p for p in pnls if p > 0)
        gl = sum(abs(p) for p in pnls if p < 0)
        pf = round(gp / max(0.01, gl), 2) if gl > 0 else None
        avg_win = (gp / wins) if wins > 0 else 0.0
        avg_loss = (gl / losses) if losses > 0 else 0.0
        payoff = round(avg_win / max(0.01, avg_loss), 2) if avg_loss > 0 else (2.0 if avg_win > 0 else 1.0)
        return {
            "trades": cnt,
            "wins": wins,
            "losses": losses,
            "win_rate_pct": wr,
            "profit_factor": pf,
            "payoff_ratio": payoff,
            "net_pnl_usd": round(gp - gl, 2),
        }

    def _shadow_recovered(self, strategy_name: str) -> bool:
        shadows = (self.state.get("shadow_trades") or {}).get(strategy_name) or []
        if len(shadows) < 10:
            return False
        m = self._calc_bucket_metrics(shadows[-10:])
        return m["profit_factor"] is None or m["profit_factor"] >= 1.10

    QUARANTINE_GRACE_TRADES = 5

    def calibrate_from_closed_pnl(
        self,
        closed_pnl_list: List[Dict[str, Any]],
        force: bool = False,
        now_ts: Optional[float] = None,
    ) -> Dict[str, Any]:
        with self._lock:
            return self._calibrate_locked(closed_pnl_list, force=force, now_ts=now_ts)

    def _calibrate_locked(
        self,
        closed_pnl_list: List[Dict[str, Any]],
        force: bool = False,
        now_ts: Optional[float] = None,
    ) -> Dict[str, Any]:
        now = float(now_ts if now_ts is not None else time.time())
        rows = closed_pnl_list or []
        last_upd = max((int(r.get("updatedTime", 0) or 0) for r in rows), default=0)
        pnl_sum = round(sum(float(r.get("closedPnl", 0) or 0) for r in rows), 4)
        shadow_total = sum(len(v or []) for v in (self.state.get("shadow_trades") or {}).values())
        sig = (len(rows), last_upd, pnl_sum, shadow_total)

        # Не перезаписываем JSON на диск, если закрытые сделки не менялись и не истёк таймер карантина
        q_timers = self.state.setdefault("quarantine_timers", {})
        q_released = self.state.setdefault("quarantine_released_at_trades", {})
        any_expired = any(float(ts or 0) > 0 and now >= float(ts) for ts in q_timers.values())
        if not force and self._last_closed_sig == sig and not any_expired:
            return self.get_summary()
        self._last_closed_sig = sig

        strat_buckets: Dict[str, List[float]] = {name: [] for name in self.DEFAULT_STRATEGIES}
        strat_session_buckets: Dict[str, Dict[str, List[float]]] = {
            name: {s: [] for s in self.SESSIONS} for name in self.DEFAULT_STRATEGIES
        }
        global_session_buckets: Dict[str, List[float]] = {s: [] for s in self.SESSIONS}

        ordered = sorted(rows, key=lambda r: int(r.get("updatedTime", 0) or 0))
        total_wins = 0
        total_losses = 0
        gross_profit_all = 0.0
        gross_loss_all = 0.0

        # Агрегируем частичные закрытия одной позиции по entry_intent_id (если присутствует),
        # чтобы частичный выход + финальный стоп/тейк не раздували число сделок и серии побед/поражений
        grouped_items: List[Dict[str, Any]] = []
        by_intent: Dict[str, Dict[str, Any]] = {}
        for raw_it in ordered:
            iid = str(raw_it.get("entry_intent_id") or "").strip()
            if iid:
                if iid not in by_intent:
                    agg = dict(raw_it)
                    agg["closedPnl"] = float(raw_it.get("closedPnl", 0) or 0)
                    by_intent[iid] = agg
                    grouped_items.append(agg)
                else:
                    by_intent[iid]["closedPnl"] = float(by_intent[iid]["closedPnl"]) + float(raw_it.get("closedPnl", 0) or 0)
                    by_intent[iid]["updatedTime"] = max(int(by_intent[iid].get("updatedTime") or 0), int(raw_it.get("updatedTime") or 0))
            else:
                grouped_items.append(raw_it)

        for item in grouped_items:
            pnl = float(item.get("closedPnl", 0) or 0)
            if abs(pnl) < 1e-9:
                continue
            raw_s = str(item.get("strategy_id") or "UNATTRIBUTED")
            s_name = raw_s.split(":", 1)[1].strip() if ":" in raw_s else raw_s.strip()
            # Строго изолируем старые legacy, архивные (S3/B3) и ручные сделки от калибровки и порога ML
            if not s_name or s_name not in self.ACTIVE_CALIBRATED_STRATEGIES:
                continue
            ts_ms = int(item.get("entry_created_ms") or item.get("createdTime") or item.get("updatedTime") or 0)
            sess = self.detect_session_utc(ts_ms)

            strat_buckets.setdefault(s_name, []).append(pnl)
            strat_session_buckets.setdefault(s_name, {s: [] for s in self.SESSIONS}).setdefault(sess, []).append(pnl)
            global_session_buckets.setdefault(sess, []).append(pnl)

            if pnl > 0:
                total_wins += 1
                gross_profit_all += pnl
            else:
                total_losses += 1
                gross_loss_all += abs(pnl)

        total_cnt = total_wins + total_losses
        port_wr = round((total_wins / total_cnt) * 100.0, 1) if total_cnt > 0 else 0.0
        port_pf = round(gross_profit_all / max(0.01, gross_loss_all), 2) if gross_loss_all > 0 else None
        net_pnl = round(gross_profit_all - gross_loss_all, 2)

        self.state["active_session_utc"] = self.detect_session_utc()
        self.state["portfolio_stats"] = {
            "total_trades": total_cnt,
            "wins": total_wins,
            "losses": total_losses,
            "win_rate_pct": port_wr,
            "profit_factor": port_pf,
            "net_pnl_usd": net_pnl,
        }
        self.state["session_stats"] = {
            s: self._calc_bucket_metrics(pnls) for s, pnls in global_session_buckets.items()
        }

        base_thr = float(self.state.get("base_ml_threshold_pct", 58.0) or 58.0)
        rec_thr = base_thr
        if total_cnt >= 50 and port_pf is not None:
            if port_pf >= 1.45 and port_wr >= 56.0:
                rec_thr = max(54.0, round(base_thr - 2.0, 1))
            elif port_pf >= 1.20:
                rec_thr = max(55.0, round(base_thr - 1.0, 1))
            elif port_pf < 0.85 or port_wr < 42.0:
                rec_thr = min(66.0, round(base_thr + 4.0, 1))
            elif port_pf < 1.0:
                rec_thr = min(64.0, round(base_thr + 2.0, 1))

        self.state["recommended_ml_threshold_pct"] = rec_thr

        strategies_out: Dict[str, Any] = {}
        for s_name, pnls in strat_buckets.items():
            # Скользящее окно последних 30 сделок для расчёта актуального статуса
            recent_pnls = pnls[-30:]
            m = self._calc_bucket_metrics(recent_pnls)
            cnt = m["trades"]
            wins = m["wins"]
            losses = m["losses"]
            wr = m["win_rate_pct"]
            pf = m["profit_factor"]
            payoff = m["payoff_ratio"]
            net_s = m["net_pnl_usd"]

            # Байесовский Beta-Binomial posterior для Thompson Sampling
            ts_alpha = round(self.THOMPSON_PRIOR_ALPHA + float(wins), 3)
            ts_beta = round(self.THOMPSON_PRIOR_BETA + float(losses), 3)
            ts_mean = round(ts_alpha / max(1e-9, ts_alpha + ts_beta), 4)
            ts_ev = round(ts_mean * float(payoff) - (1.0 - ts_mean), 4)

            streak = 0
            for p in reversed(recent_pnls):
                if p > 0:
                    if streak >= 0:
                        streak += 1
                    else:
                        break
                elif p < 0:
                    if streak <= 0:
                        streak -= 1
                    else:
                        break

            weight = 1.0
            status = "NORMAL"
            badge = "⚖️ НОРМА (1.0x)"
            prob_bonus_pct = 0.0
            q_until = float(q_timers.get(s_name, 0.0) or 0.0)

            if s_name != "UNATTRIBUTED" and pf is not None:
                if cnt >= 25 and pf < 0.75:
                    # Грейс-окно после выхода из карантина: минимум QUARANTINE_GRACE_TRADES новых сделок в COOLING
                    released_at = q_released.get(s_name)
                    in_grace = released_at is not None and (len(pnls) - int(released_at)) < self.QUARANTINE_GRACE_TRADES
                    if in_grace or (q_until > 0 and now >= q_until) or self._shadow_recovered(s_name):
                        weight = 0.50
                        status = "COOLING"
                        badge = "⚠️ ВЫХОД ИЗ КАРАНТИНА (0.50x)"
                        prob_bonus_pct = -3.0
                        q_timers[s_name] = 0.0
                        if not in_grace:
                            q_released[s_name] = len(pnls)
                            # Очищаем использованные shadow-сделки, чтобы при провале грейс-окна не было вечного перевыпуска
                            shadow_map = self.state.setdefault("shadow_trades", {})
                            if s_name in shadow_map:
                                shadow_map[s_name] = []
                    else:
                        if q_until <= 0:
                            q_until = now + self.QUARANTINE_TTL_SEC
                            q_timers[s_name] = q_until
                        q_released.pop(s_name, None)
                        weight = 0.0
                        status = "QUARANTINE"
                        badge = "🥶 КАРАНТИН (0.0x / 48ч)"
                        prob_bonus_pct = -6.0
                elif cnt >= 20 and (pf < 0.90 or streak <= -5):
                    weight = 0.50
                    status = "COOLING"
                    badge = "⚠️ ОХЛАЖДЕНИЕ (0.50x)"
                    prob_bonus_pct = -3.0
                    q_timers[s_name] = 0.0
                    q_released.pop(s_name, None)
                elif cnt >= 20 and pf >= 1.50 and wr >= 55.0 and payoff >= 0.85:
                    # Плавная байесовская корректировка в коридоре BOOST [1.20, 1.35]
                    weight = round(max(1.20, min(1.35, 1.15 + 0.35 * max(0.0, ts_mean - 0.50) * min(1.5, payoff))), 2)
                    status = "BOOST"
                    badge = f"🚀 БУСТ ЛИДЕРА ({weight:.2f}x)"
                    prob_bonus_pct = 3.5
                    q_timers[s_name] = 0.0
                    q_released.pop(s_name, None)
                elif cnt >= 20 and (pf >= 1.20 or (streak >= 2 and pf >= 1.05)) and payoff >= 0.85:
                    weight = round(max(1.05, min(1.25, 1.05 + 0.30 * max(0.0, ts_mean - 0.45))), 2)
                    status = "BOOST"
                    badge = f"🟢 ПОВЫШЕН ({weight:.2f}x)"
                    prob_bonus_pct = 2.0
                    q_timers[s_name] = 0.0
                    q_released.pop(s_name, None)
                elif cnt >= 20:
                    # Плавный байесовский сдвиг внутри NORMAL [0.85, 1.10] вместо ступеньки
                    weight = round(max(0.85, min(1.10, 1.0 + 0.40 * (ts_mean - 0.50))), 2)
                    badge = f"⚖️ НОРМА ({weight:.2f}x)"
                    q_released.pop(s_name, None)
                else:
                    q_released.pop(s_name, None)

            sess_map: Dict[str, Any] = {}
            for s_key, s_pnls in strat_session_buckets.get(s_name, {}).items():
                sm = self._calc_bucket_metrics(s_pnls[-30:])
                s_mult = 1.0
                if sm["trades"] >= 8 and s_name != "UNATTRIBUTED" and sm["profit_factor"] is not None:
                    if sm["profit_factor"] < 0.85 or sm["payoff_ratio"] < 0.70:
                        s_mult = 0.65
                    elif sm["profit_factor"] >= 1.35 and sm["payoff_ratio"] >= 0.90:
                        s_mult = 1.15
                sm["session_multiplier"] = s_mult
                sess_map[s_key] = sm

            strategies_out[s_name] = {
                "strategy_name": s_name,
                "trades": cnt,
                "wins": wins,
                "losses": losses,
                "win_rate_pct": wr,
                "profit_factor": pf,
                "payoff_ratio": payoff,
                "net_pnl_usd": net_s,
                "streak": streak,
                "streak_str": ("+" + str(streak) + "W") if streak > 0 else ((str(streak) + "L") if streak < 0 else "0"),
                "weight_multiplier": weight,
                "prob_adjustment_pct": prob_bonus_pct,
                "status": status,
                "badge": badge,
                "quarantine_until_ts": q_timers.get(s_name, 0.0),
                "thompson_alpha": ts_alpha,
                "thompson_beta": ts_beta,
                "thompson_mean": ts_mean,
                "thompson_ev": ts_ev,
                "sessions": sess_map,
            }

        self.state["strategies"] = strategies_out
        self.state["last_calibrated_at"] = datetime.now().strftime("%H:%M:%S")
        self._save(self.state)
        return self.get_summary()

    def sample_thompson_weights(
        self,
        seed: Optional[int] = None,
        min_weight: float = 0.40,
        max_weight: float = 1.40,
    ) -> Dict[str, float]:
        """
        Выполняет байесовскую выборку Thompson Sampling (Beta(alpha, beta)) для плавного
        перераспределения риска между активными стратегиями.
        Стратегии в QUARANTINE всегда получают 0.0, в COOLING — не выше 0.50.
        """
        with self._lock:
            strats = dict(self.state.get("strategies", {}))
        if not strats:
            return {}
        rng = random.Random(seed)
        raw_draws: Dict[str, float] = {}
        active_draws: List[float] = []
        for name, info in strats.items():
            st = str(info.get("status", "NORMAL"))
            if st == "QUARANTINE":
                raw_draws[name] = 0.0
                continue
            alpha = max(1.0, float(info.get("thompson_alpha", self.THOMPSON_PRIOR_ALPHA) or self.THOMPSON_PRIOR_ALPHA))
            beta = max(1.0, float(info.get("thompson_beta", self.THOMPSON_PRIOR_BETA) or self.THOMPSON_PRIOR_BETA))
            payoff = max(0.5, min(2.5, float(info.get("payoff_ratio", 1.0) or 1.0)))
            draw = rng.betavariate(alpha, beta) * (0.7 + 0.3 * payoff)
            raw_draws[name] = draw
            if st != "COOLING":
                active_draws.append(draw)

        mean_active = (sum(active_draws) / len(active_draws)) if active_draws else 0.5
        out: Dict[str, float] = {}
        for name, info in strats.items():
            st = str(info.get("status", "NORMAL"))
            if st == "QUARANTINE":
                out[name] = 0.0
            elif st == "COOLING":
                scaled = (raw_draws[name] / max(1e-6, mean_active)) * 0.50
                out[name] = round(max(0.25, min(0.50, scaled)), 3)
            else:
                scaled = raw_draws[name] / max(1e-6, mean_active)
                out[name] = round(max(min_weight, min(max_weight, scaled)), 3)
        return out

    def get_strategy_modifier(self, strategy_name: str, session_utc: Optional[str] = None) -> Dict[str, Any]:
        with self._lock:
            if not self.state.get("enabled", True):
                return {"weight": 1.0, "prob_adj": 0.0, "status": "NORMAL", "badge": "⚖️ 1.0x", "session": "ALL"}
            strats = dict(self.state.get("strategies", {}))
        cur_sess = session_utc or self.detect_session_utc()
        raw_q = str(strategy_name)
        clean_q = raw_q.split(":", 1)[1].strip() if ":" in raw_q else raw_q.strip()
        clean_l = clean_q.lower()
        matched = next(((k, v) for k, v in strats.items() if k.lower() == clean_l), None)
        if matched is None and len(clean_l) >= 4:
            matched = next(((k, v) for k, v in strats.items() if k.lower() in clean_l or clean_l in k.lower()), None)
        for k, v in ([matched] if matched else []):
            base_w = float(v.get("weight_multiplier", 1.0))
            status = v.get("status", "NORMAL")
            if status == "QUARANTINE" or base_w <= 0.0:
                return {
                    "weight": 0.0,
                    "prob_adj": float(v.get("prob_adjustment_pct", 0.0)) / 100.0,
                    "status": "QUARANTINE",
                    "badge": v.get("badge", "🥶 КАРАНТИН (0.0x)"),
                    "session": cur_sess,
                }
            sess_info = (v.get("sessions") or {}).get(cur_sess) or {}
            sess_mult = float(sess_info.get("session_multiplier", 1.0) or 1.0)
            eff_w = round(max(0.30, min(1.40, base_w * sess_mult)), 2)
            badge = v.get("badge", "⚖️ 1.0x")
            if sess_mult != 1.0:
                badge = f"{badge} [{cur_sess} {sess_mult}x]"
            return {
                "weight": eff_w,
                "prob_adj": float(v.get("prob_adjustment_pct", 0.0)) / 100.0,
                "status": status,
                "badge": badge,
                "session": cur_sess,
            }
        return {"weight": 1.0, "prob_adj": 0.0, "status": "NORMAL", "badge": "⚖️ 1.0x", "session": cur_sess}

    def get_summary(self) -> Dict[str, Any]:
        with self._lock:
            s_list = list(self.state.get("strategies", {}).values())
            s_list.sort(key=lambda x: (x.get("weight_multiplier", 1.0), x.get("net_pnl_usd", 0.0)), reverse=True)
            return {
                "enabled": bool(self.state.get("enabled", True)),
                "active_session_utc": self.state.get("active_session_utc", self.detect_session_utc()),
                "base_ml_threshold_pct": float(self.state.get("base_ml_threshold_pct", 58.0)),
                "recommended_ml_threshold_pct": float(self.state.get("recommended_ml_threshold_pct", 58.0)),
                "last_calibrated_at": self.state.get("last_calibrated_at", "—"),
                "portfolio_stats": dict(self.state.get("portfolio_stats", {})),
                "session_stats": dict(self.state.get("session_stats", {})),
                "strategy_list": s_list,
            }
