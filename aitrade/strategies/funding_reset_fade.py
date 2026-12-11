# -*- coding: utf-8 -*-
"""
F1_FUNDING_RESET_FADE — Торговля цикла расчёта фандинга 8h (Bybit 00:00 / 08:00 / 16:00 UTC).

Идея:
- Когда ставка фандинга перегрета (|FR| >= 0.025% за 8ч ≈ >=27% годовых), за 2ч до клиринга
  и в течение 2ч после него перегруженная сторона массово фиксируется/сбрасывает плечи.
- Заходим СТРОГО ПО СТОРОНЕ ПОЛОЖИТЕЛЬНОЙ ВЫПЛАТЫ ФАНДИНГА (получаем funding cashflow)
  после 15m-свечи истощения импульса, через Limit PostOnly (Maker 0.02%).
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import List, Optional

from aitrade.exchange.bybit_v5 import Candle
from aitrade.features.indicators import calc_adx, calc_atr_series, calc_rsi
from aitrade.strategies.base import TradeSignal

# Активные окна вокруг 8-часовых клирингов Bybit (00:00, 08:00, 16:00 UTC): ±2 часа
FUNDING_CYCLE_HOURS_UTC = {22, 23, 0, 1, 6, 7, 8, 9, 14, 15, 16, 17}


def generate_funding_reset_fade_signal(
    symbol: str,
    bars_15m: List[Candle],
    bars_1h: List[Candle],
    funding_rate: float = 0.0,
    reference_open_px: Optional[float] = None,
    min_abs_funding: float = 0.00025,
    tp_rr: float = 2.4,
    max_hold_hours: int = 10,
) -> Optional[TradeSignal]:
    if abs(funding_rate) < min_abs_funding:
        return None
    if not bars_15m or len(bars_15m) < 30 or not bars_1h or len(bars_1h) < 25:
        return None

    last = bars_15m[-1]
    ts_ms = int(getattr(last, "timestamp", 0) or 0)
    if ts_ms > 0:
        utc_h = datetime.fromtimestamp(ts_ms / 1000.0, tz=timezone.utc).hour
        if utc_h not in FUNDING_CYCLE_HOURS_UTC:
            return None

    adx_1h, _, _ = calc_adx(bars_1h, 14)
    # В сверхсильном тренде (ADX > 42) входим только при экстремальном фандинге >= 0.05%
    if adx_1h > 42.0 and abs(funding_rate) < 0.0005:
        return None

    rsi_s = calc_rsi(bars_15m, 14)
    rsi_now, rsi_prev = float(rsi_s[-1]), float(rsi_s[-2])
    bar_range = max(last.high - last.low, 1e-9)
    upper_wick = (last.high - max(last.open, last.close)) / bar_range
    lower_wick = (min(last.open, last.close) - last.low) / bar_range

    side: Optional[str] = None
    if funding_rate >= min_abs_funding:
        # Перегруженные лонги платят шортам -> ищем истощение для Шорта
        exhausted = (rsi_prev >= 60.0 and rsi_now < rsi_prev) or rsi_now >= 64.0
        price_confirm = (last.close < last.open) or (upper_wick >= 0.30)
        if exhausted and price_confirm:
            side = "Sell"
    elif funding_rate <= -min_abs_funding:
        # Перегруженные шорты платят лонгам -> ищем истощение для Лонга
        exhausted = (rsi_prev <= 40.0 and rsi_now > rsi_prev) or rsi_now <= 36.0
        price_confirm = (last.close > last.open) or (lower_wick >= 0.30)
        if exhausted and price_confirm:
            side = "Buy"

    if side is None:
        return None

    atr_15m = float(calc_atr_series(bars_15m, 14)[-1])
    entry = float(reference_open_px if (reference_open_px and reference_open_px > 0) else last.close)
    if entry <= 0 or atr_15m <= 0:
        return None

    sl_dist = max(entry * 0.011, 1.8 * atr_15m)
    sl_pct = sl_dist / entry
    if sl_pct > 0.040:
        return None

    entry_px = entry * 0.9997 if side == "Buy" else entry * 1.0003
    sl = entry_px - sl_dist if side == "Buy" else entry_px + sl_dist
    tp1 = entry_px + sl_dist * 1.5 if side == "Buy" else entry_px - sl_dist * 1.5
    tp2 = entry_px + sl_dist * tp_rr if side == "Buy" else entry_px - sl_dist * tp_rr
    if sl <= 0 or tp1 <= 0 or tp2 <= 0:
        return None
    if not (sl < entry_px < tp2 if side == "Buy" else tp2 < entry_px < sl):
        return None

    fr_bps = funding_rate * 10000.0
    return TradeSignal(
        symbol=symbol,
        strategy_id="F1_FUNDING_RESET_FADE",
        strategy_name=f"Funding Reset Fade 8h ({'Long' if side == 'Buy' else 'Short'})",
        timeframe="15",
        side=side,
        order_type="Limit",
        entry_price=round(entry_px, 6),
        stop_loss=round(sl, 6),
        take_profit_1=round(tp1, 6),
        take_profit_2=round(tp2, 6),
        base_winrate_est=0.52,
        rationale=[
            f"Перегретый фандинг FR={fr_bps:+.2f} bps в окне 8h-клиринга + истощение 15m (RSI {rsi_prev:.1f}->{rsi_now:.1f})",
            f"Вход по стороне выплаты фандинга, Limit PostOnly, SL={sl_pct * 100:.2f}%, TP={tp_rr:.1f}R, Hold<={max_hold_hours}ч",
        ],
        invalidation_rule=f"SL={sl_pct * 100:.2f}%; Ratchet BE+0.20R при +1.35R; MaxHold={max_hold_hours}ч",
        features={
            "post_only": 1.0,
            "funding_rate_bps": round(fr_bps, 3),
            "rsi_14": round(rsi_now, 2),
            "adx_1h": round(adx_1h, 2),
            "atr15": round(atr_15m, 6),
            "atr_15m_pct": round((atr_15m / entry_px) * 100.0, 4),
            "max_hold_bars": float(max_hold_hours * 4),
        },
    )
