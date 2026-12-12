# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import math
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Tuple

from aitrade.storage import atomic_json


class DepositBoosterManager:
    """
    Менеджер капитала Модуля 1 «Разгон» ($1,000 -> $10,000):
    - В изолированном субаккаунте (`isolated_subaccount=True`):
      * Снимается искусственный потолок $1,000 — риск считается от текущего `current_equity`.
      * Дробный Келли: `kelly_risk_pct` = 4.0% (настраиваемо 3.5%–4.5%).
      * Авто-демпфер: при просадке >= 20% от `high_water_mark` риск режется вдвое (2.0%).
      * Сейф-храповик (Ratchet Vault): фиксация 35% прибыли в `vault_usd` на каждом шаге +50%.
      * Лимиты: макс. 2 позиции, плечо до 5x, дневной Kill-Switch -8%, стоп цикла -35% от HWM.
    - В режиме общего демо-счёта (`isolated_subaccount=False`):
      * Сохраняется консервативный потолок риск-капитала $1,000 и риск <= 0.5% ($5).
    """

    PHASES = [
        {"phase": 1, "name": "Фаза 1: Старт и подушка (v2.1 ATR)", "min_eq": 0.0, "max_eq": 1500.0, "floor": 920.0, "base_risk_pct": 4.0, "max_lev": 5, "max_pos": 2},
        {"phase": 2, "name": "Фаза 2: Разгон на профит", "min_eq": 1500.0, "max_eq": 3000.0, "floor": 1350.0, "base_risk_pct": 4.0, "max_lev": 5, "max_pos": 2},
        {"phase": 3, "name": "Фаза 3: Масштабирование", "min_eq": 3000.0, "max_eq": 6000.0, "floor": 2700.0, "base_risk_pct": 4.0, "max_lev": 5, "max_pos": 2},
        {"phase": 4, "name": "Фаза 4: Финишная фиксация", "min_eq": 6000.0, "max_eq": 100000.0, "floor": 5400.0, "base_risk_pct": 3.5, "max_lev": 4, "max_pos": 2},
    ]

    def __init__(self, data_dir: Path, isolated_subaccount: bool = False) -> None:
        self._lock = threading.RLock()
        self.file_path = data_dir / "booster_state.json"
        self.state = self._load(isolated_subaccount=isolated_subaccount)

    def _default_state(self, isolated_subaccount: bool = False) -> Dict[str, Any]:
        now_ms = int(time.time() * 1000)
        return {
            "enabled": True,
            "auto_pyramid": False,
            "strict_isolation": True,
            "isolated_subaccount": bool(isolated_subaccount),
            "virtual_compounding_enabled": False,
            "virtual_risk_pct": 1.8,
            "training_unlimited_mode": False,
            "cooldown_minutes": 60,
            "start_equity": 1000.0,
            "target_equity": 10000.0,
            "started_at_ms": now_ms,
            "limits_reset_at_ms": now_ms,
            "started_at_str": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "manual_adjustment_usd": 0.0,
            "high_water_mark": 1000.0,
            "active_high_water_mark": 1000.0,
            "daily_loss_limit_pct": 8.0 if isolated_subaccount else 3.0,
            "virtual_daily_loss_limit_pct": 4.5,
            "kelly_risk_pct": 4.0,
            "drawdown_damper_pct": 20.0 if isolated_subaccount else 8.0,
            "cycle_stop_dd_pct": 35.0,
            "vault_usd": 0.0,
            "ratchet_base_equity": 1000.0,
            "ratchet_step_mult": 1.5,
            "ratchet_skim_pct": 0.35 if isolated_subaccount else 0.25,
            "ratchet_events": [],
            "house_money_share": 0.0,
            "booster_symbols": [],
            "symbol_cooldowns": {},
            "state_version": 2,
        }

    def _load(self, isolated_subaccount: bool = False) -> Dict[str, Any]:
        if self.file_path.exists():
            try:
                data = json.loads(self.file_path.read_text(encoding="utf-8"))
                d = self._default_state(isolated_subaccount=isolated_subaccount)
                d.update(data)
                if isolated_subaccount:
                    d["isolated_subaccount"] = True
                if "limits_reset_at_ms" not in d:
                    d["limits_reset_at_ms"] = d.get("started_at_ms", int(time.time() * 1000))
                # Миграция устаревших дефолтов v63 -> v64+ (virtual_risk_pct 2.8 -> 1.8, drawdown_damper 20 -> 8)
                migrated = False
                if int(data.get("state_version", 1) or 1) < 2:
                    if not d.get("isolated_subaccount"):
                        if float(d.get("virtual_risk_pct", 1.8) or 1.8) >= 2.75:
                            d["virtual_risk_pct"] = 1.8
                        if float(d.get("drawdown_damper_pct", 8.0) or 8.0) >= 19.5:
                            d["drawdown_damper_pct"] = 8.0
                    d["state_version"] = 2
                    migrated = True
                if migrated:
                    self._save(d)
                return d
            except Exception:
                pass
        d = self._default_state(isolated_subaccount=isolated_subaccount)
        self._save(d)
        return d

    def _save(self, st: Dict[str, Any]) -> None:
        atomic_json(self.file_path, st)

    def register_booster_symbol(self, symbol: str) -> None:
        with self._lock:
            syms = set(self.state.get("booster_symbols", []) or [])
            syms.add(str(symbol))
            self.state["booster_symbols"] = sorted(list(syms))
            self._save(self.state)

    def reset_challenge(self, start_equity: float = 1000.0, target_equity: float = 10000.0) -> Dict[str, Any]:
        with self._lock:
            keep_iso = bool(self.state.get("isolated_subaccount", False))
            keep_vcomp = bool(self.state.get("virtual_compounding_enabled", False))
            self.state = self._default_state(isolated_subaccount=keep_iso)
            self.state["virtual_compounding_enabled"] = keep_vcomp
            self.state["start_equity"] = float(start_equity or 1000.0)
            self.state["target_equity"] = float(target_equity or 10000.0)
            self.state["high_water_mark"] = self.state["start_equity"]
            self.state["active_high_water_mark"] = self.state["start_equity"]
            self.state["ratchet_base_equity"] = self.state["start_equity"]
            self.state["training_unlimited_mode"] = False
            self._save(self.state)
            return dict(self.state)

    def unlock_limits_only(self) -> Dict[str, Any]:
        with self._lock:
            now_ms = int(time.time() * 1000)
            self.state["limits_reset_at_ms"] = now_ms
            self.state["symbol_cooldowns"] = {}
            self._save(self.state)
            return dict(self.state)

    def toggle_training_mode(self, enabled: bool) -> Dict[str, Any]:
        with self._lock:
            self.state["training_unlimited_mode"] = bool(enabled)
            if enabled:
                self.state["limits_reset_at_ms"] = int(time.time() * 1000)
                self.state["symbol_cooldowns"] = {}
            self._save(self.state)
            return dict(self.state)

    def update_config(
        self,
        enabled: bool,
        auto_pyramid: bool,
        daily_loss_limit_pct: float,
        isolated_subaccount: bool | None = None,
        kelly_risk_pct: float | None = None,
    ) -> Dict[str, Any]:
        with self._lock:
            self.state["enabled"] = bool(enabled)
            self.state["auto_pyramid"] = bool(auto_pyramid)
            self.state["daily_loss_limit_pct"] = float(daily_loss_limit_pct or 3.0)
            if isolated_subaccount is not None:
                iso_val = bool(isolated_subaccount)
                if iso_val != bool(self.state.get("isolated_subaccount", False)):
                    self.state["drawdown_damper_pct"] = 20.0 if iso_val else 8.0
                    self.state["ratchet_skim_pct"] = 0.35 if iso_val else 0.25
                self.state["isolated_subaccount"] = iso_val
            if kelly_risk_pct is not None:
                self.state["kelly_risk_pct"] = max(1.0, min(4.5, float(kelly_risk_pct)))
            self._save(self.state)
            return dict(self.state)

    def set_symbol_cooldown(self, symbol: str, minutes: int = 180) -> None:
        """Устанавливает кулдаун на повторный вход по символу (например, после Stagnation Cut)."""
        sym = str(symbol or "").strip()
        if not sym or minutes <= 0:
            return
        with self._lock:
            cd_map = dict(self.state.get("symbol_cooldowns", {}) or {})
            until_ts = time.time() + float(minutes) * 60.0
            if until_ts > float(cd_map.get(sym, 0.0) or 0.0):
                cd_map[sym] = until_ts
                self.state["symbol_cooldowns"] = cd_map
                self._save(self.state)

    def is_symbol_on_cooldown(self, symbol: str) -> Tuple[bool, int]:
        with self._lock:
            if bool(self.state.get("training_unlimited_mode", False)):
                return False, 0
            cd_map = self.state.get("symbol_cooldowns", {}) or {}
            until_ts = float(cd_map.get(symbol, 0) or 0)
        now = time.time()
        if until_ts > now:
            left_min = max(1, int(math.ceil((until_ts - now) / 60.0)))
            return True, left_min
        return False, 0

    def compute_metrics(self, closed_pnl_list: List[Dict[str, Any]], open_positions: List[Dict[str, Any]]) -> Dict[str, Any]:
        with self._lock:
            return self._compute_metrics_locked(closed_pnl_list, open_positions)

    def _compute_metrics_locked(self, closed_pnl_list: List[Dict[str, Any]], open_positions: List[Dict[str, Any]]) -> Dict[str, Any]:
        start_ms = int(self.state.get("started_at_ms", 0) or 0)
        utc_midnight_ms = int(datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0).timestamp() * 1000)
        reset_ms = int(self.state.get("limits_reset_at_ms", 0) or 0)
        limits_ms = max(utc_midnight_ms, reset_ms, start_ms)
        start_eq = float(self.state.get("start_equity", 1000.0) or 1000.0)
        target_eq = float(self.state.get("target_equity", 10000.0) or 10000.0)
        cd_minutes = int(self.state.get("cooldown_minutes", 60) or 60)
        training_mode = bool(self.state.get("training_unlimited_mode", False))
        isolated = bool(self.state.get("isolated_subaccount", False))

        def belongs(item: Dict[str, Any]) -> bool:
            if not str(item.get("strategy_id", "")).startswith("BOOSTER:"):
                return False
            if item.get("campaign_id") is not None:
                return str(item["campaign_id"]) == str(start_ms)
            return int(item.get("entry_created_ms") or item.get("opened_ms") or item.get("updatedTime") or 0) >= start_ms

        realized_total = 0.0
        realized_today = 0.0
        realized_since_limit_reset = 0.0
        wins = 0
        total_trades = 0

        cd_map = dict(self.state.get("symbol_cooldowns", {}) or {})
        now_sec = time.time()
        state_dirty = False

        grouped_trades: List[Dict[str, Any]] = []
        by_iid: Dict[str, Dict[str, Any]] = {}
        for item in closed_pnl_list:
            if not belongs(item):
                continue
            iid_b = str(item.get("entry_intent_id") or "").strip()
            sym = str(item.get("symbol", ""))
            upd_ms = int(item.get("updatedTime", 0) or item.get("createdTime", 0) or 0)
            pnl = float(item.get("closedPnl", 0) or 0)
            if iid_b:
                g = by_iid.get(iid_b)
                if g is None:
                    g = {"symbol": sym, "upd_ms": upd_ms, "pnl": pnl}
                    by_iid[iid_b] = g
                    grouped_trades.append(g)
                else:
                    g["pnl"] += pnl
                    g["upd_ms"] = max(g["upd_ms"], upd_ms)
            else:
                grouped_trades.append({"symbol": sym, "upd_ms": upd_ms, "pnl": pnl})

        for g_tr in grouped_trades:
            sym = g_tr["symbol"]
            upd_ms = g_tr["upd_ms"]
            pnl = g_tr["pnl"]

            if not training_mode and upd_ms >= limits_ms and pnl <= -1.0 and upd_ms > 0:
                loss_ts = upd_ms / 1000.0
                if (now_sec - loss_ts) < (cd_minutes * 60):
                    new_until = loss_ts + (cd_minutes * 60)
                    if new_until > float(cd_map.get(sym, 0) or 0):
                        cd_map[sym] = new_until
                        state_dirty = True

            realized_total += pnl
            total_trades += 1
            if pnl > 0:
                wins += 1
            if upd_ms >= limits_ms:
                realized_since_limit_reset += pnl
                realized_today += pnl

        active_cd_list: List[str] = []
        if training_mode:
            if cd_map:
                cd_map = {}
                state_dirty = True
        else:
            for s_k, u_ts in list(cd_map.items()):
                if float(u_ts) <= now_sec:
                    del cd_map[s_k]
                    state_dirty = True
                else:
                    left_m = max(1, int(math.ceil((float(u_ts) - now_sec) / 60.0)))
                    active_cd_list.append(f"{s_k} ({left_m}м)")

        unrealized = sum(float(p.get("unrealisedPnl", 0) or 0) for p in open_positions if belongs(p))
        vault_usd = float(self.state.get("vault_usd", 0.0) or 0.0)
        gross_eq = round(start_eq + realized_total + float(self.state.get("manual_adjustment_usd", 0.0)), 2)

        # Сейф-храповик (Ratchet Vault) активен в изолированном контуре ИЛИ в режиме виртуального компаундинга
        virtual_comp = (not isolated) and bool(self.state.get("virtual_compounding_enabled", False))
        use_vault = isolated or virtual_comp
        r_base = float(self.state.get("ratchet_base_equity", start_eq) or start_eq)
        r_mult = float(self.state.get("ratchet_step_mult", 1.5) or 1.5)
        r_skim = float(self.state.get("ratchet_skim_pct", 0.25 if virtual_comp else 0.35) or 0.25)
        next_ratchet_eq = round(r_base * r_mult, 2)

        active_eq = round(gross_eq - vault_usd, 2)
        ratchet_triggered = False
        if use_vault and active_eq >= next_ratchet_eq and active_eq > r_base:
            skim = round((active_eq - r_base) * r_skim, 2)
            if skim > 0:
                vault_usd = round(vault_usd + skim, 2)
                active_eq = round(gross_eq - vault_usd, 2)
                r_base = active_eq
                next_ratchet_eq = round(r_base * r_mult, 2)
                self.state["vault_usd"] = vault_usd
                self.state["ratchet_base_equity"] = r_base
                self.state["active_high_water_mark"] = active_eq
                ratchet_triggered = True
                events = list(self.state.get("ratchet_events", []) or [])
                events.append({
                    "ts": datetime.now(timezone.utc).isoformat(),
                    "skim_usd": skim,
                    "vault_total_usd": vault_usd,
                    "new_active_equity": active_eq,
                })
                self.state["ratchet_events"] = events[-20:]
                state_dirty = True

        current_eq = active_eq if use_vault else gross_eq
        live_eq = round(current_eq + unrealized, 2)

        curve = [start_eq + float(self.state.get("manual_adjustment_usd", 0.0))]
        for row in sorted(closed_pnl_list, key=lambda r: (int(r.get("updatedTime") or 0), str(r.get("orderId") or ""))):
            if belongs(row):
                curve.append(curve[-1] + float(row.get("closedPnl") or 0))
        prev_total_hwm = float(self.state.get("high_water_mark", start_eq) or start_eq)
        total_hwm = max(max(curve), gross_eq, prev_total_hwm) if use_vault else max(max(curve), current_eq)
        prev_active_hwm = float(self.state.get("active_high_water_mark", start_eq) or start_eq)
        active_hwm = active_eq if ratchet_triggered else max(prev_active_hwm, active_eq)
        hwm = active_hwm if use_vault else total_hwm
        goal_reached = (current_eq + vault_usd) >= target_eq
        campaign_complete = goal_reached and not any(belongs(p) for p in open_positions)
        if total_hwm != self.state.get("high_water_mark", start_eq):
            self.state["high_water_mark"] = total_hwm
            state_dirty = True
        if use_vault and active_hwm != self.state.get("active_high_water_mark", start_eq):
            self.state["active_high_water_mark"] = active_hwm
            state_dirty = True

        if state_dirty:
            self.state["symbol_cooldowns"] = cd_map
            self._save(self.state)

        phase_info = self.PHASES[0]
        for ph in self.PHASES:
            if total_hwm >= ph["min_eq"]:
                phase_info = ph

        dd_from_hwm_pct = round(max(0.0, ((hwm - live_eq) / max(hwm, 1.0)) * 100.0), 2)

        if isolated:
            # Дробный Келли (3.5%-4.5%) от текущего баланса изолированного субаккаунта + демпфер при -20% DD
            kelly_pct = max(3.5, min(4.5, float(self.state.get("kelly_risk_pct", 4.0) or 4.0)))
            damper_dd = float(self.state.get("drawdown_damper_pct", 20.0) or 20.0)
            cycle_stop_dd = float(self.state.get("cycle_stop_dd_pct", 35.0) or 35.0)
            damper_active = dd_from_hwm_pct >= damper_dd
            base_risk_pct = round(kelly_pct * 0.5, 2) if damper_active else kelly_pct
            risk_capital_usd = max(0.0, current_eq)
            effective_risk_usd = round(risk_capital_usd * (base_risk_pct / 100.0), 2)
            effective_risk_pct = round((effective_risk_usd / max(current_eq, 1.0)) * 100.0, 2)
            floor_usd = round(hwm * (1.0 - cycle_stop_dd / 100.0), 2)
            near_floor = damper_active
            daily_limit_pct = float(self.state.get("daily_loss_limit_pct", 8.0) or 8.0)
            daily_limit_usd = round(current_eq * (daily_limit_pct / 100.0), 2)
            max_positions = 2
            rec_lev = min(5, int(phase_info["max_lev"]))
            cap_model = "isolated booster subaccount; fractional Kelly + Ratchet Vault"
        elif virtual_comp:
            # Режим виртуального компаундинга Разгона ($1k -> $10k) на общем Demo (v64):
            # риск 1.8% от текущего active_eq (потолок 2.8%, при просадке >= 8% от HWM режется вдвое), сейф 25% каждые +50%
            v_risk_pct = max(1.0, min(2.8, float(self.state.get("virtual_risk_pct", 1.8) or 1.8)))
            damper_dd = float(self.state.get("drawdown_damper_pct", 8.0) or 8.0)
            cycle_stop_dd = float(self.state.get("cycle_stop_dd_pct", 35.0) or 35.0)
            damper_active = dd_from_hwm_pct >= damper_dd
            base_risk_pct = round(v_risk_pct * 0.5, 2) if damper_active else v_risk_pct
            risk_capital_usd = max(0.0, current_eq)
            effective_risk_usd = round(risk_capital_usd * (base_risk_pct / 100.0), 2)
            effective_risk_pct = round((effective_risk_usd / max(current_eq, 1.0)) * 100.0, 2)
            floor_usd = round(hwm * (1.0 - cycle_stop_dd / 100.0), 2)
            near_floor = damper_active
            daily_limit_pct = float(self.state.get("virtual_daily_loss_limit_pct", 4.5) or 4.5)
            daily_limit_usd = round(current_eq * (daily_limit_pct / 100.0), 2)
            max_positions = 4
            rec_lev = 3
            cap_model = "virtual compounding booster; dynamic equity + 25% Ratchet Vault + DD damper"
        else:
            # Консервативный режим общего счёта (обратная совместимость с safety-тестами)
            floor_usd = max(phase_info["floor"] * (start_eq / 1000.0), hwm * 0.92)
            near_floor = (not training_mode) and (
                live_eq <= (floor_usd + (current_eq - floor_usd) * 0.25) or live_eq <= floor_usd * 1.03
            )
            base_risk_pct = 0.25 if near_floor else 0.5
            risk_capital_usd = max(0.0, min(1000.0, current_eq))
            effective_risk_usd = round(min(current_eq * 0.022, risk_capital_usd * (base_risk_pct / 100.0)), 2)
            effective_risk_pct = round((effective_risk_usd / max(current_eq, 1.0)) * 100.0, 2)
            daily_limit_pct = float(self.state.get("daily_loss_limit_pct", 3.0) or 3.0)
            daily_limit_usd = round(current_eq * (daily_limit_pct / 100.0), 2)
            max_positions = 2
            rec_lev = 3
            cap_model = "virtual campaign; account shared; risk capital capped at 1000 USDT"

        circuit_breaker_tripped = (not training_mode) and (
            (realized_since_limit_reset + min(0.0, unrealized) <= -daily_limit_usd)
            or live_eq <= floor_usd
        )

        progress_pct = round(max(0.0, min(100.0, (((live_eq + vault_usd) - start_eq) / max(1.0, target_eq - start_eq)) * 100.0)), 1)
        growth_mult = round((live_eq + vault_usd) / max(1.0, start_eq), 2)

        return {
            "enabled": bool(self.state.get("enabled", True)),
            "auto_pyramid": bool(self.state.get("auto_pyramid", False)) if isolated else False,
            "goal_reached": goal_reached,
            "campaign_status": "completed" if campaign_complete else ("target_reached_waiting_for_exits" if goal_reached else "collecting"),
            "equity_curve": [round(x, 2) for x in curve],
            "campaign_id": str(start_ms),
            "capital_model": cap_model,
            "exchange_isolation": isolated,
            "isolated_subaccount": isolated,
            "virtual_compounding": virtual_comp,
            "risk_capital_usd": round(risk_capital_usd, 2),
            "vault_usd": round(vault_usd, 2),
            "next_ratchet_equity": next_ratchet_eq,
            "ratchet_skim_pct": r_skim,
            "dd_from_hwm_pct": dd_from_hwm_pct,
            "training_unlimited_mode": training_mode,
            "started_at_str": self.state.get("started_at_str", "—"),
            "start_equity": start_eq,
            "target_equity": target_eq,
            "current_equity": current_eq,
            "live_equity": live_eq,
            "unrealized_pnl": round(unrealized, 2),
            "realized_total_usd": round(realized_total, 2),
            "realized_today_usd": round(realized_today, 2),
            "account_realized_since_reset_usd": round(realized_since_limit_reset, 2),
            "high_water_mark": round(hwm, 2),
            "phase_num": phase_info["phase"],
            "phase_name": phase_info["name"],
            "floor_usd": floor_usd,
            "near_floor_protection": near_floor,
            "base_risk_pct": base_risk_pct,
            "effective_risk_pct": effective_risk_pct,
            "effective_risk_usd": effective_risk_usd,
            "house_money_bonus_usd": 0.0,
            "recommended_leverage": rec_lev,
            "max_positions": max_positions,
            "daily_loss_limit_pct": daily_limit_pct,
            "daily_loss_limit_usd": daily_limit_usd,
            "circuit_breaker_tripped": circuit_breaker_tripped,
            "cooldown_active_list": active_cd_list,
            "progress_pct": progress_pct,
            "growth_multiple": growth_mult,
            "compound_steps_left": None,
            "trades_count": total_trades,
            "win_rate_pct": round((wins / total_trades) * 100.0, 1) if total_trades > 0 else 0.0,
        }

    def calculate_order_qty(self, entry_price: float, stop_loss: float, metrics: Dict[str, Any]) -> Dict[str, Any]:
        if entry_price <= 0:
            raise ValueError("Нет достоверной цены для расчёта позиции")
        raw_risk = metrics.get("effective_risk_usd")
        risk_usd = max(0.0, float(10.0 if raw_risk is None else raw_risk))
        lev = int(metrics.get("recommended_leverage", 4) or 4)
        raw_eq = metrics.get("live_equity")
        live_eq = max(0.0, float(1000.0 if raw_eq is None else raw_eq))

        sl_dist_pct = abs(entry_price - stop_loss) / entry_price if stop_loss > 0 else 0.014
        if stop_loss <= 0 or sl_dist_pct <= 0:
            raise ValueError("Нет допустимого стопа")

        effective_loss_pct = sl_dist_pct + 0.0054
        raw_notional = risk_usd / effective_loss_pct
        max_notional = live_eq * lev * 0.70
        safe_notional = min(raw_notional, max_notional)
        qty_coins = safe_notional / entry_price
        return {
            "qty_coins": round(qty_coins, 6),
            "notional_usd": round(safe_notional, 2),
            "risk_usd": round(risk_usd, 2),
            "leverage": lev,
            "sl_dist_pct": round(sl_dist_pct * 100.0, 2),
        }
