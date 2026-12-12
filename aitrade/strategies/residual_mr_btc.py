# -*- coding: utf-8 -*-
"""
R1_ALT_BTC_RESIDUAL_MR — Внутридневной Stat-Arb: возврат альта к BTC (1h, Limit PostOnly).

Идея:
- Считаем очищенную от BTC доходность альта (beta-adjusted residual):
    residual(t) = r_6h_alt(t) - beta * r_6h_btc(t)
- Когда альт улетает на |Z| >= 2.2σ от BTC БЕЗ подтверждения сильным притоком OI (<= +1.5% за 1ч —
  розничный шум / локальный перегрев на тонком стакане) и формирует 1h-свечу истощения (хвост/откат),
  заходим строго Limit PostOnly (Maker 0.02%) на возврат остатка к равновесию.
- Рыночно-нейтральна к боковику BTC: зарабатывает в те дни, когда трендовые стратегии пилятся во флэте.
"""

from __future__ import annotations

import math
from typing import Any, List, Optional

from aitrade.exchange.bybit_v5 import Candle
from aitrade.features.indicators import calc_adx, calc_atr_series
from aitrade.strategies.base import TradeSignal


def _extract_oi_chg_1h(oi_history: Optional[List[Any]]) -> float:
    if not oi_history or len(oi_history) < 5:
        return 0.0
    try:
        def _val(x: Any) -> float:
            if isinstance(x, dict):
                return float(x.get("openInterest") or x.get("value") or 0.0)
            if isinstance(x, (tuple, list)) and len(x) >= 2:
                return float(x[1] or 0.0)
            return float(x or 0.0)
        now_v = _val(oi_history[-1])
        prev_v = _val(oi_history[-5])
        if prev_v > 0 and now_v > 0:
            return ((now_v - prev_v) / prev_v) * 100.0
    except Exception:
        pass
    return 0.0


def generate_alt_btc_residual_mr_signal(
    symbol: str,
    bars_1h: List[Candle],
    btc_bars_1h: List[Candle],
    reference_open_px: Optional[float] = None,
    funding_rate: float = 0.0,
    oi_history: Optional[List[Any]] = None,
    z_threshold: float = 2.2,
    tp_rr: float = 2.2,
    max_hold_hours: int = 12,
) -> Optional[TradeSignal]:
    if symbol == "BTCUSDT":
        return None
    if not bars_1h or not btc_bars_1h or len(bars_1h) < 32 or len(btc_bars_1h) < 32:
        return None

    # Строгое выравнивание баров альта и BTC по timestamp (защита от 1-барного сдвига на границе часа)
    btc_by_ts = {int(c.timestamp): c for c in btc_bars_1h}
    paired = [(c, btc_by_ts[int(c.timestamp)]) for c in bars_1h if int(c.timestamp) in btc_by_ts]
    paired.sort(key=lambda pair: int(pair[0].timestamp))
    if len(paired) < 32:
        return None
    paired = paired[-48:]
    alt_sub = [p[0] for p in paired]
    btc_sub = [p[1] for p in paired]

    # 1h доходности для оценки rolling beta альта к BTC
    r_alt = [
        (alt_sub[i].close - alt_sub[i - 1].close) / max(alt_sub[i - 1].close, 1e-9)
        for i in range(1, len(alt_sub))
    ]
    r_btc = [
        (btc_sub[i].close - btc_sub[i - 1].close) / max(btc_sub[i - 1].close, 1e-9)
        for i in range(1, len(btc_sub))
    ]
    m_alt = sum(r_alt) / len(r_alt)
    m_btc = sum(r_btc) / len(r_btc)
    var_btc = sum((x - m_btc) ** 2 for x in r_btc)
    if var_btc <= 1e-12:
        beta = 1.0
    else:
        cov = sum((r_alt[i] - m_alt) * (r_btc[i] - m_btc) for i in range(len(r_alt)))
        beta = max(0.3, min(3.0, cov / var_btc))

    # 6-часовой кумулятивный residual = r_6h_alt - beta * r_6h_btc
    win = 6
    residuals: List[float] = []
    for i in range(win, len(alt_sub)):
        ra = (alt_sub[i].close - alt_sub[i - win].close) / max(alt_sub[i - win].close, 1e-9)
        rb = (btc_sub[i].close - btc_sub[i - win].close) / max(btc_sub[i - win].close, 1e-9)
        residuals.append(ra - beta * rb)

    if len(residuals) < 20:
        return None

    hist_res = residuals[:-1]
    cur_res = residuals[-1]
    mean_res = sum(hist_res) / len(hist_res)
    std_res = math.sqrt(sum((x - mean_res) ** 2 for x in hist_res) / len(hist_res))
    if std_res < 0.004:
        return None

    res_z = (cur_res - mean_res) / std_res
    if abs(res_z) < z_threshold:
        return None

    # Защита от истинного институционального тренда: не шортим/не лонгуем против резкого притока нового OI
    oi_chg_1h = _extract_oi_chg_1h(oi_history)
    if oi_chg_1h > 1.5:
        return None

    # Фильтр экстремального тренда по ADX 1h
    adx_1h, _, _ = calc_adx(alt_sub, 14)
    if adx_1h > 40.0 and abs(funding_rate) < 0.00025:
        return None

    last = alt_sub[-1]
    bar_range = max(last.high - last.low, 1e-9)
    upper_wick_ratio = (last.high - max(last.open, last.close)) / bar_range
    lower_wick_ratio = (min(last.open, last.close) - last.low) / bar_range
    clv = (last.close - last.low) / bar_range

    side: Optional[str] = None
    if res_z >= z_threshold:
        # Альт перегрелся относительно BTC -> шорт на возврат при реальной свече отторжения (верхняя тень >= 25% или медвежье закрытие)
        if funding_rate < -0.00025:
            return None
        if upper_wick_ratio >= 0.25 or last.close < last.open:
            side = "Sell"
    elif res_z <= -z_threshold:
        # Альт перепродан относительно BTC -> лонг на возврат при реальном откупе (нижняя тень >= 25% или бычье закрытие)
        if funding_rate > 0.00025:
            return None
        if lower_wick_ratio >= 0.25 or last.close > last.open:
            side = "Buy"

    if side is None:
        return None

    atr_1h = float(calc_atr_series(alt_sub, 14)[-1])
    entry = float(reference_open_px if (reference_open_px and reference_open_px > 0) else last.close)
    if entry <= 0 or atr_1h <= 0:
        return None

    sl_dist = max(entry * 0.012, 1.8 * atr_1h)
    sl_pct = sl_dist / entry
    if sl_pct > 0.045:
        return None

    entry_px = entry * 0.9996 if side == "Buy" else entry * 1.0004
    sl = entry_px - sl_dist if side == "Buy" else entry_px + sl_dist
    tp1 = entry_px + sl_dist * 1.5 if side == "Buy" else entry_px - sl_dist * 1.5
    tp2 = entry_px + sl_dist * tp_rr if side == "Buy" else entry_px - sl_dist * tp_rr
    if sl <= 0 or tp1 <= 0 or tp2 <= 0:
        return None
    if not (sl < entry_px < tp2 if side == "Buy" else tp2 < entry_px < sl):
        return None

    return TradeSignal(
        symbol=symbol,
        strategy_id="R1_ALT_BTC_RESIDUAL_MR",
        strategy_name=f"Residual Stat-Arb vs BTC 1h ({'Long' if side == 'Buy' else 'Short'})",
        timeframe="60",
        side=side,
        order_type="Limit",
        entry_price=round(entry_px, 6),
        stop_loss=round(sl, 6),
        take_profit_1=round(tp1, 6),
        take_profit_2=round(tp2, 6),
        base_winrate_est=0.53,
        rationale=[
            f"Остаточное отклонение от BTC Z={res_z:+.2f}σ (beta={beta:.2f}, dOI_1h={oi_chg_1h:+.2f}%)",
            f"Limit PostOnly (Maker 0.02%), SL={sl_pct * 100:.2f}%, TP={tp_rr:.1f}R, Hold<={max_hold_hours}ч",
        ],
        invalidation_rule=f"SL={sl_pct * 100:.2f}%; Ratchet BE+0.20R при +1.35R; MaxHold={max_hold_hours}ч",
        features={
            "post_only": 1.0,
            "res_z": round(res_z, 3),
            "beta_btc": round(beta, 3),
            "oi_chg_1h_pct": round(oi_chg_1h, 3),
            "adx_1h": round(adx_1h, 2),
            "atr1h": round(atr_1h, 6),
            "atr_15m_pct": round((atr_1h / entry_px) * 100.0 * 0.5, 4),
            "max_hold_bars": float(max_hold_hours * 4),
        },
    )
