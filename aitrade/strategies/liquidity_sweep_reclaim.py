# -*- coding: utf-8 -*-
"""
S2_LIQUIDITY_SWEEP_RECLAIM — ложный вынос ликвидности за 12h/24h экстремум (SFP / Liquidity Sweep)
и подтверждённый возврат цены внутрь диапазона на закрытом 1h баре:
- Вместо убыточного рыночного пробоя 12h-хая (который в 70%+ случаев оказывается сбором стопов),
  S2 ждёт прокол 12h/24h экстремума тенью свечи и возврат закрытия обратно внутрь диапазона
  с выраженной отбойной тенью (>= 35% диапазона свечи).
- Пассивный лимитный вход PostOnly, структурный SL за хвост выноса, TP1 = 1.4R, TP2 = 2.4R, MaxHold = 18ч.
"""

from __future__ import annotations

from typing import List, Optional

from aitrade.exchange.bybit_v5 import Candle
from aitrade.features.indicators import calc_atr_series
from aitrade.strategies.base import TradeSignal


def generate_liquidity_sweep_reclaim_signal(
    symbol: str,
    bars_1h: List[Candle],
    funding_rate: float = 0.0,
    reference_open_px: Optional[float] = None,
    lookback_hours: int = 12,
    min_wick_ratio: float = 0.35,
    tp1_rr: float = 1.4,
    tp2_rr: float = 2.4,
    max_hold_hours: int = 18,
) -> Optional[TradeSignal]:
    """Генерирует сигнал ложного пробоя и возврата в диапазон (SFP / Sweep Reclaim) на закрытых 1h барах."""
    if len(bars_1h) < max(lookback_hours + 6, 24):
        return None

    last = bars_1h[-1]
    prev_window = bars_1h[-(lookback_hours + 1) : -1]
    hi_win = max(c.high for c in prev_window)
    lo_win = min(c.low for c in prev_window)
    rng_win = hi_win - lo_win
    bar_rng = max(last.high - last.low, 1e-12)
    if rng_win <= 0:
        return None

    atr_1h = float(calc_atr_series(bars_1h[-30:], 14)[-1])
    ref_px = float(reference_open_px if (reference_open_px and reference_open_px > 0) else last.close)
    if ref_px <= 0 or atr_1h <= 0:
        return None

    lower_wick_ratio = (min(last.open, last.close) - last.low) / bar_rng
    upper_wick_ratio = (last.high - max(last.open, last.close)) / bar_rng

    side: Optional[str] = None
    entry_px = 0.0
    sl_px = 0.0

    # Бычий SFP: прокол ниже lo_win тенью, но закрытие вернулось внутрь диапазона (> lo_win)
    if last.low < lo_win and last.close > lo_win and lower_wick_ratio >= min_wick_ratio:
        if funding_rate > 0.0003:
            return None
        side = "Buy"
        entry_px = ref_px * 0.9997
        min_sl = max(entry_px * 0.0085, 1.2 * atr_1h)
        struct_sl = last.low - 0.30 * atr_1h
        sl_px = min(entry_px - min_sl, struct_sl)

    # Медвежий SFP: прокол выше hi_win тенью, но закрытие вернулось внутрь диапазона (< hi_win)
    elif last.high > hi_win and last.close < hi_win and upper_wick_ratio >= min_wick_ratio:
        if funding_rate < -0.0002:
            return None
        side = "Sell"
        entry_px = ref_px * 1.0003
        min_sl = max(entry_px * 0.0085, 1.2 * atr_1h)
        struct_sl = last.high + 0.30 * atr_1h
        sl_px = max(entry_px + min_sl, struct_sl)

    if side is None or entry_px <= 0:
        return None

    stop_dist = abs(entry_px - sl_px)
    stop_pct = stop_dist / entry_px
    if stop_dist <= 0 or stop_pct > 0.045:
        return None

    if side == "Buy":
        tp1 = entry_px + stop_dist * tp1_rr
        tp2 = entry_px + stop_dist * tp2_rr
    else:
        tp1 = entry_px - stop_dist * tp1_rr
        tp2 = entry_px - stop_dist * tp2_rr

    if sl_px <= 0 or tp1 <= 0 or tp2 <= 0:
        return None

    wick_pct = (lower_wick_ratio if side == "Buy" else upper_wick_ratio) * 100.0
    return TradeSignal(
        symbol=symbol,
        strategy_id="S2_LIQUIDITY_SWEEP_RECLAIM",
        strategy_name="S2: Liquidity Sweep Reclaim 1h (SFP)",
        timeframe="60",
        side=side,
        order_type="Limit",
        entry_price=round(entry_px, 6),
        stop_loss=round(sl_px, 6),
        take_profit_1=round(tp1, 6),
        take_profit_2=round(tp2, 6),
        base_winrate_est=0.58,
        rationale=[
            f"Ложный вынос {lookback_hours}h экстремума (SFP) + возврат в диапазон (тень {wick_pct:.0f}%)",
            f"PostOnly Limit, SL за хвост ({stop_pct * 100:.2f}%), TP1={tp1_rr:.1f}R / TP2={tp2_rr:.1f}R, Hold<={max_hold_hours}ч",
        ],
        invalidation_rule=f"SL за хвост свипа; Ratchet BE +0.15R при +1.45R; MaxHold={max_hold_hours}ч",
        features={
            "post_only": 1.0,
            "retest_ttl_bars": 2.0,
            "max_hold_bars": float(max_hold_hours),
            "sweep_wick_ratio": round(wick_pct / 100.0, 3),
            "atr_1h_pct": round((atr_1h / entry_px) * 100.0, 3),
            "funding_rate": float(funding_rate),
        },
    )
