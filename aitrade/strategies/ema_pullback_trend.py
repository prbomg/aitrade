"""
B6_EMA_PULLBACK_TREND — вход на откате к EMA21 по направлению сильного 4h-тренда (15m/1h).
Ортогонален пробойным стратегиям: покупает коррекцию в аптренде (или продаёт отскок в даунтренде)
при развороте RSI(14) обратно по тренду. Pure SL/TP (3.0R, до 12ч).
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, List, Optional

from aitrade.exchange.bybit_v5 import Candle
from aitrade.features.indicators import calc_adx, calc_atr_series, calc_ema, calc_rsi
from aitrade.strategies.base import TradeSignal


def generate_ema_pullback_signal(
    symbol: str,
    bars_15m: List[Candle],
    bars_1h: List[Candle],
    bars_4h: List[Candle],
    funding_rate: float = 0.0,
    reference_open_px: Optional[float] = None,
    tp_rr: float = 3.0,
    max_hold_hours: int = 12,
    oi_history: Optional[List[Any]] = None,
) -> Optional[TradeSignal]:
    if len(bars_15m) < 40 or len(bars_1h) < 30 or len(bars_4h) < 52:
        return None

    c4 = [c.close for c in bars_4h]
    e20_4h = calc_ema(c4, 20)[-1]
    e50_4h = calc_ema(c4, 50)[-1]
    adx_1h, di_plus_1h, di_minus_1h = calc_adx(bars_1h, 14)
    if adx_1h < 20.0:
        return None

    trend_4h = 1 if e20_4h > e50_4h * 1.002 else (-1 if e20_4h < e50_4h * 0.998 else 0)
    if trend_4h == 0:
        return None

    # Защита от инерции 4h EMA при развороте рынка: обязательное согласование с 1h структурой и DI+/DI-
    c1 = [c.close for c in bars_1h]
    ema9_1h = calc_ema(c1, 9)[-1]
    ema21_1h = calc_ema(c1, 21)[-1]
    if trend_4h > 0 and not (c1[-1] > ema21_1h and ema9_1h >= ema21_1h and di_plus_1h >= di_minus_1h):
        return None
    if trend_4h < 0 and not (c1[-1] < ema21_1h and ema9_1h <= ema21_1h and di_minus_1h >= di_plus_1h):
        return None

    c15 = [c.close for c in bars_15m]
    ema21 = calc_ema(c15, 21)[-1]
    rsi_s = calc_rsi(bars_15m, 14)
    rsi_now, rsi_prev = rsi_s[-1], rsi_s[-2]
    last_bar = bars_15m[-1]
    prev_bar = bars_15m[-2]
    # Запрет неликвидных окон 21:00–23:59 UTC и Азии 00:00–06:59 UTC (в Азии PF=0.57, -$177 vs PF=2.36/1.41, +$231 в Европе+США 07:00–20:59 UTC)
    if int(getattr(last_bar, "timestamp", 0) or 0) > 0:
        bar_hour_utc = datetime.fromtimestamp(int(last_bar.timestamp) / 1000.0, tz=timezone.utc).hour
        if bar_hour_utc < 7 or 21 <= bar_hour_utc <= 23:
            return None
    atr_15m = float(calc_atr_series(bars_15m, 14)[-1])
    entry = float(reference_open_px if (reference_open_px and reference_open_px > 0) else last_bar.close)
    if entry <= 0 or atr_15m <= 0:
        return None
    atr_15m_pct = (atr_15m / entry) * 100.0
    # Фильтр живой волатильности: в штиле (<0.30% ATR15) откаты пилят стопы
    if atr_15m_pct < 0.30:
        return None

    # Матрица Цена+OI: запрещаем вход в откат, если OI стремительно падает (< -1.5% за ~1ч — закрытие позиций/шорт-сквиз без новых денег)
    oi_chg_1h_pct = 0.0
    if oi_history and len(oi_history) >= 5:
        try:
            def _oi_val(item: Any) -> float:
                if isinstance(item, dict):
                    return float(item.get("openInterest") or item.get("value") or 0.0)
                if isinstance(item, (tuple, list)) and len(item) >= 2:
                    return float(item[1] or 0.0)
                return float(item or 0.0)
            oi_now = _oi_val(oi_history[-1])
            oi_prev = _oi_val(oi_history[-5])
            if oi_prev > 0 and oi_now > 0:
                oi_chg_1h_pct = ((oi_now - oi_prev) / oi_prev) * 100.0
                if oi_chg_1h_pct < -1.5:
                    return None
        except Exception:
            pass

    # Касание/близость к EMA21 на текущей или прошлой свече + разворот RSI по тренду
    side: Optional[str] = None
    if (
        trend_4h > 0
        and (last_bar.low <= ema21 * 1.003 or prev_bar.low <= ema21 * 1.003)
        and last_bar.close > ema21
        and last_bar.close > last_bar.open
        and rsi_prev < 52.0
        and rsi_now > rsi_prev
    ):
        if funding_rate > 0.0005:
            return None
        side = "Buy"
    elif (
        trend_4h < 0
        and (last_bar.high >= ema21 * 0.997 or prev_bar.high >= ema21 * 0.997)
        and last_bar.close < ema21
        and last_bar.close < last_bar.open
        and rsi_prev > 48.0
        and rsi_now < rsi_prev
    ):
        if funding_rate < -0.0005:
            return None
        side = "Sell"

    if side is None:
        return None

    # Структурный стоп строго за локальный экстремум отката (последние 2 свечи) + буфер 0.2*ATR
    if side == "Buy":
        pullback_extreme = min(last_bar.low, prev_bar.low)
        struct_dist = max(0.0, entry - (pullback_extreme - 0.2 * atr_15m))
    else:
        pullback_extreme = max(last_bar.high, prev_bar.high)
        struct_dist = max(0.0, (pullback_extreme + 0.2 * atr_15m) - entry)

    stop_dist = max(atr_15m * 1.4, entry * 0.0095, struct_dist)
    stop_pct = stop_dist / entry
    if stop_pct > 0.035:
        return None

    entry_px = entry * 0.9997 if side == "Buy" else entry * 1.0003
    sl = entry_px - stop_dist if side == "Buy" else entry_px + stop_dist
    tp1 = entry_px + stop_dist * 1.5 if side == "Buy" else entry_px - stop_dist * 1.5
    tp2 = entry_px + stop_dist * min(tp_rr, 2.6) if side == "Buy" else entry_px - stop_dist * min(tp_rr, 2.6)
    if sl <= 0 or tp1 <= 0 or tp2 <= 0:
        return None

    return TradeSignal(
        symbol=symbol,
        strategy_id="B6_EMA_PULLBACK_TREND",
        strategy_name="EMA21 Structural Pullback 15m (PostOnly)",
        timeframe="15",
        side=side,
        order_type="Limit",
        entry_price=round(entry_px, 6),
        stop_loss=round(sl, 6),
        take_profit_1=round(tp1, 6),
        take_profit_2=round(tp2, 6),
        base_winrate_est=0.52,
        rationale=[
            f"Структурный откат к EMA21 в 4h-тренде (ADX1h={adx_1h:.1f}, RSI {rsi_prev:.1f}->{rsi_now:.1f})",
            f"PostOnly Limit, SL за экстремум отката ({stop_pct * 100:.2f}%), TP1=1.5R / TP2={min(tp_rr, 2.6):.1f}R, Hold<={max_hold_hours}ч",
        ],
        invalidation_rule=f"SL за экстремум отката; 40% Maker TP1 на +1.4R; Ratchet BE+0.20R (+1.35R) / +1.0R (+1.80R); MaxHold={max_hold_hours}ч",
        features={
            "post_only": 1.0,
            "retest_ttl_bars": 2.0,
            "max_hold_bars": float(max_hold_hours * 4),
            "adx_1h": round(adx_1h, 2),
            "rsi_14": round(rsi_now, 2),
            "atr15": round(atr_15m, 6),
            "atr_15m_pct": round((atr_15m / entry_px) * 100.0, 3),
            "oi_chg_1h_pct": round(oi_chg_1h_pct, 3),
        },
    )
