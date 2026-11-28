"""
B7_FUNDING_SQUEEZE_MOMENTUM — вход по импульсу против перегретого фандинга (1h).
Если толпа перегружена в шортах (funding <= -0.015%) и цена пробивает 4-часовой хай вверх —
вход в лонг на шорт-сквиз. Зеркально при перегретом лонг-фандинге (>= +0.035%) и пробое вниз.
Pure SL/TP (3.5R, до 18ч).
"""

from __future__ import annotations

from typing import List, Optional

from aitrade.exchange.bybit_v5 import Candle
from aitrade.features.indicators import calc_atr_series
from aitrade.strategies.base import TradeSignal


def generate_funding_squeeze_signal(
    symbol: str,
    bars_1h: List[Candle],
    funding_rate: float,
    reference_open_px: Optional[float] = None,
    short_squeeze_funding: float = -0.00015,
    long_squeeze_funding: float = 0.00035,
    tp_rr: float = 3.5,
    max_hold_hours: int = 18,
) -> Optional[TradeSignal]:
    if len(bars_1h) < 20:
        return None

    fr = float(funding_rate or 0.0)
    last_bar = bars_1h[-1]
    prev_bar = bars_1h[-2]
    # Требуем пробой 8-часового диапазона (вместо шумных 4h) + подтверждение объёма (>= 1.2x среднего)
    prev_8h = bars_1h[-9:-1]
    hi_8h = max(c.high for c in prev_8h)
    lo_8h = min(c.low for c in prev_8h)
    prev_8h_prior = bars_1h[-10:-2]
    hi_8h_prev = max(c.high for c in prev_8h_prior)
    lo_8h_prev = min(c.low for c in prev_8h_prior)
    avg_vol_8h = sum(c.volume for c in prev_8h) / max(len(prev_8h), 1)
    if avg_vol_8h > 0 and last_bar.volume < 1.2 * avg_vol_8h:
        return None

    side: Optional[str] = None
    if fr <= short_squeeze_funding and last_bar.close > hi_8h and prev_bar.close <= hi_8h_prev and last_bar.close > last_bar.open:
        side = "Buy"
    elif fr >= long_squeeze_funding and last_bar.close < lo_8h and prev_bar.close >= lo_8h_prev and last_bar.close < last_bar.open:
        side = "Sell"

    if side is None:
        return None

    entry = float(reference_open_px if (reference_open_px and reference_open_px > 0) else last_bar.close)
    atr_1h = float(calc_atr_series(bars_1h, 14)[-1])
    if entry <= 0 or atr_1h <= 0:
        return None

    stop_dist = max(atr_1h * 1.5, entry * 0.0085)
    stop_pct = stop_dist / entry
    if stop_pct > 0.045:
        return None

    sl = entry - stop_dist if side == "Buy" else entry + stop_dist
    tp1 = entry + stop_dist * 1.6 if side == "Buy" else entry - stop_dist * 1.6
    tp2 = entry + stop_dist * min(tp_rr, 2.8) if side == "Buy" else entry - stop_dist * min(tp_rr, 2.8)
    if sl <= 0 or tp1 <= 0 or tp2 <= 0:
        return None

    return TradeSignal(
        symbol=symbol,
        strategy_id="B7_FUNDING_SQUEEZE_MOMENTUM",
        strategy_name="Funding Squeeze Momentum 1h (8h Break + Vol)",
        timeframe="60",
        side=side,
        order_type="Market",
        entry_price=round(entry, 6),
        stop_loss=round(sl, 6),
        take_profit_1=round(tp1, 6),
        take_profit_2=round(tp2, 6),
        base_winrate_est=0.50,
        rationale=[
            f"Сквиз перегретого фандинга ({fr * 100:+.4f}%) + объёмный пробой 8h диапазона",
            f"SL={stop_pct * 100:.2f}%, TP1=1.6R / TP2={min(tp_rr, 2.8):.1f}R, Hold<={max_hold_hours}ч",
        ],
        invalidation_rule=f"Ratchet BE +0.15R при +1.45R; MaxHold={max_hold_hours}ч",
        features={
            "post_only": 0.0,
            "max_hold_bars": float(max_hold_hours),
            "funding_rate_bps": round(fr * 10000.0, 2),
            "atr_1h_pct": round((atr_1h / entry) * 100.0, 3),
        },
    )
