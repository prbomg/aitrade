# Аудит релиза 2026.11.19-intraday.5 и ТЗ на исправление P0 / P1

## 1. Общий статус релиза

### Что сделано хорошо и ОБЯЗАТЕЛЬНО сохранить
- Сохранены все инварианты безопасности: `aitrade/storage.py` (`Ledger`, `atomic_json`), `aitrade/exchange/transport.py`, `aitrade/exchange/ws_stream.py`, а также все тесты в `tests/test_safety.py` и `tests/test_intraday_release.py`.
- Добавлены пагинация свечей Bybit с кэшем, `PostOnly` для `S1`/`S3`/`B1`, `R:R >= 1.15` и `SL >= 0.80%` для `S3`, `Purged K-Fold` с калибровкой, исправлен вечный `QUARANTINE`, отключён `OISqueezeScanner` от автоторговли, очищен список пар в `config/settings.json`, добавлен `last_price` в скринер и починены 4 кнопки в UI.

### Почему релиз пока нельзя запускать на демо/боевой прогон
Выявлены **6 критических багов (P0)**, которые обнуляют бэктест «Разгона», ломают «Сейф-храповик» на серии побед, ветируют почти половину трендов смещённым Хёрстом, оставляют рассинхронизированной изоляцию субаккаунтов, кормят ML-фильтр `B1` фиктивными метками и вешают лимитки `S3` в стакане навсегда.

---

## 2. Критические баги (P0 — обязательны к исправлению)

### P0-1. `aitrade/backtest/walk_forward.py`: бэктестер блокирует 100% сделок «Разгона», сломаны `WFE` и `DSR`

**Проблемы:**
1. В `run_multi_strategy_wfa()` для `B1_SQUEEZE_BREAKOUT` и `S1_TREND_RETEST` передаётся `risk_per_trade_frac=0.04` ($40 от $1,000), но внутри `_portfolio()` жёстко зашит лимит совокупного риска `cap_base * 0.02` ($20) и плечо `3.0x`. Условие `sum(x[2] for x in active) + budget > cap_base * 0.02` срабатывает на первой же сделке — бэктестер молча пропускает 100% сделок B1 и S1 (`total_trades = 0`).
2. В `run_rolling_wfa()` формула `wfe = mean_ann_oos / mean_ann_is` при отрицательных `mean_ann_is = -25%` и `mean_ann_oos = -18%` даёт `WFE = +0.72` и ложно выставляет `wfe_passed = True`.
3. В `compute_daily_sharpe_and_dsr()` порог `sr_star` умножен на `math.sqrt(var_r)` (стандартное отклонение дневных доходностей ~0.008–0.01) вместо стандартной ошибки коэффициента Шарпа при нулевой гипотезе `1 / sqrt(n - 1)` (~0.075 при 180 днях). Это занижает поправку на множественное тестирование в ~8–10 раз (на `n=180`, `n_trials=100` случайный шум получает `DSR = 0.345` вместо `0.004`).
4. В `_simulate_s1_s3_replay_dual` и `_simulate_s1_s3_replay` по умолчанию остался старый `min_rr_s3 = 0.50` вместо `1.15`.
5. В `replay_signal` безубыток и трейлинг включаются только для `S1_TREND_RETEST`, но не для `B1_SQUEEZE_BREAKOUT`, что расходится с продакшен-логикой `SmartPositionManager`.

**Что исправить:**
- Добавить в `_portfolio()`, `_summarize()` и `run_rolling_wfa()` параметры `max_total_risk_frac: float = 0.02`, `max_leverage: float = 3.0`, `max_positions: int = 3`, `allow_compounding: bool = False`. Для `B1` и `S1` в `run_multi_strategy_wfa()` передавать `risk_per_trade_frac=0.04`, `max_total_risk_frac=0.07`, `max_leverage=5.0`, `max_positions=2`, `allow_compounding=True`.
- В `run_rolling_wfa()` считать `wfe` только при `mean_ann_is > 0`; условие приёмки: `wfe_passed = (mean_ann_is > 0 and mean_ann_oos > 0 and wfe is not None and wfe >= 0.50)`.
- В `compute_daily_sharpe_and_dsr()` заменить `math.sqrt(var_r)` в формуле `sr_star` на `1.0 / math.sqrt(max(1, n - 1))` (или корректную оценку `std(SR)` по числу попыток `n_trials`).
- Заменить дефолт `min_rr_s3=0.50` на `1.15` в `_simulate_s1_s3_replay_dual` и `_simulate_s1_s3_replay`.
- В `replay_signal` и `_resolve_trade` поддержать для `B1_SQUEEZE_BREAKOUT` и `S1_TREND_RETEST` перенос в безубыток на `+1.2R` и волатильностный трейлинг `max(1.5%, 1.8 * atr15_pct)` после `+1.8R`, полностью синхронизировав replay с `SmartPositionManager`.

**Обязательные юнит-тесты:**
- Тест `_portfolio()` с `risk_per_trade_frac=0.04`, `max_total_risk_frac=0.07`, `max_leverage=5.0`: сделки B1/S1 не отбрасываются.
- Тест `run_rolling_wfa()` на заведомо убыточной стратегии: `wfe_passed` строго `False`.
- Тест `compute_daily_sharpe_and_dsr()`: при `n=180`, `n_trials=100` и слабом шумовом `sr_daily` значение `DSR < 0.05`.

---

### P0-2. `aitrade/booster/deposit_booster.py`: «Сейф-храповик» сам останавливает бота на серии побед

**Проблема:**
При `isolated_subaccount=True` возникает конфликт баз расчёта:
- `live_eq` считается от `active_eq = gross_eq - vault_usd`;
- `curve` и `high_water_mark` считаются от валового `gross_eq` (без вычета `vault_usd`).

В итоге каждый вывод 35% прибыли в сейф создаёт фиктивную просадку `(gross_hwm - active_eq) / gross_hwm`:
- Шаг 1 (+55%): Gross `$1,550`, Vault `$192`, Active `$1,358`, фиктивная DD = `12.4%`.
- Шаг 3: Gross `$3,310`, Vault `$809`, Active `$2,502`, фиктивная DD = `24.4%` -> **демпфер ошибочно режет риск вдвое!**
- Шаг 5: Gross `$6,554`, Vault `$1,944`, Active `$4,610`, фиктивная DD = `29.7%` -> далее при `>= 35%` срабатывает **полная остановка цикла на выигрышной серии!**

**Что исправить:**
- Хранить и обновлять в состоянии `active_high_water_mark` (от `active_eq`) отдельно от `total_high_water_mark` (от `gross_eq = active_eq + vault_usd`).
- При каждом срабатывании `Ratchet Vault` (списании `skim` в `vault_usd`) сбрасывать `active_high_water_mark = active_eq` (так как деньги не потеряны, а переведены в сейф).
- Считать `dd_from_hwm_pct`, `floor_usd`, демпфер `-20%` и стоп цикла `-35%` строго от `active_high_water_mark` против `live_eq` (или считать просадку строго по `total_wealth = live_eq + vault_usd` против `total_high_water_mark`, без смешивания баз).

**Обязательный юнит-тест:**
- Симуляция 6 последовательных прибыльных шагов по `+55%` с включённым `isolated_subaccount=True`: `vault_usd` монотонно растёт, `dd_from_hwm_pct == 0.0`, `near_floor_protection == False`, `circuit_breaker_tripped == False`, `base_risk_pct == 4.0`.

---

### P0-3. `aitrade/features/indicators.py` + `aitrade/strategies/regime_router.py`: смещённый Хёрст ветирует 43.5% реальных трендов

**Проблема:**
В `calc_hurst_exponent()` используется дисперсия перекрывающихся разностей на коротком окне (`window=100`, `max_lag=20`) с вычитанием выборочного среднего `mean_d`. Это даёт сильное смещение вниз:
- На чистом случайном блуждании (истинный `H = 0.50`) функция даёт среднее `H = 0.401`, и в `61.5%` случаев выдаёт `H < 0.45` (ложный голос за `RANGE`).
- На 200 симуляциях сильного крипто-тренда (+30% за 5 дней с реалистичным шумом) только `29.5%` прошли как `TREND_UP`, а `43.5%` имели одновременно `ADX > 25` и `ATR% > 60` (`trend_votes = 2`), но были заблокированы в `NO_REGIME`, потому что смещённый Хёрст выдал `< 0.45` (`range_votes = 1`).

**Что исправить:**
- Переписать `calc_hurst_exponent(closes, window=160)` на несмещённую оценку: использовать лог-доходности (не перекрывающиеся длинные лаги с вычитанием выборочного дрейфа) — например, несмещённый **Variance-Ratio / Aggregated Variance** по неперекрывающимся блокам `m = 2, 4, 8, 16` (без вычитания выборочного дрейфа из разностей) или классический **DFA / R/S с поправкой Аниса–Ллойда**, с окном `>= 150–200` баров.
- Откалибровать и проверить на 100 случайных блужданиях: среднее значение `H` должно лежать в диапазоне `[0.47, 0.53]`, а доля ложных `H < 0.45` не должна заваливать нормальные тренды.
- В `engine.py` поднять загрузку 1h свечей с `limit=120` до `limit=220` (чтобы хватало для окна Хёрста `160–200` баров).

**Обязательные юнит-тесты:**
- Тест на 100 сидах чистого случайного блуждания (`len=200`): среднее `H` в `[0.47, 0.53]`.
- Тест на 100 сидах зашумлённого GBM-тренда (+30% за 120–200 1h баров): `classify_regime` классифицирует как `TREND_UP` не менее `65%` траекторий.

---

### P0-4. `aitrade/dashboard/live_server.py`: изоляция субаккаунтов (`booster_bybit` и `autotrade_ledger`) подключена наполовину

**Проблема:**
1. `self.autotrade_ledger` создаётся в `ControlCenterState.__init__`, но нигде не используется (`self.bybit.ledger` остаётся старым `execution_ledger.sqlite3`).
2. `save_subaccount_keys` для `autotrade` нигде не применяется — ни при старте сервера, ни при сохранении через `/api/env_control`.
3. Когда для `booster` заданы отдельные ключи и создаётся `self.booster_bybit`, ордера Разгона уходят в `self.booster_bybit`, но:
   - `_run_scan()` берёт `positions` и `closed_pnl` для `b_metrics` и проверки слотов/корреляции только из `self.bybit`;
   - `get_full_state()` читает баланс, позиции, ордера и историю только из `self.bybit` (UI не видит изолированный Разгон);
   - `_smart_guard_loop()` вызывает `audit_and_protect_open_positions()` для обоих контроллеров, но TTL отмена лимиток, `max_hold_minutes`, News Guard и Time-Stop работают только по `self.bybit`;
   - `/api/booster_trade`, `emergency_stop`, `/api/close_all_positions`, `/api/cancel_all_orders` и `/api/booster_config` обращаются только к `state.bybit`.

**Что исправить:**
- При старте `ControlCenterState` и в `/api/env_control` (`save_subaccount_keys`) применять ключи **обоих** субаккаунтов (`autotrade` -> `self.bybit` с `self.autotrade_ledger` при `isolated=True`, `booster` -> `self.booster_bybit` с `self.booster_ledger` при `isolated=True`). При `shared_demo_account=True` без раздельных ключей сохранять обратную совместимость.
- В `_run_scan()`: для контура Разгона читать `b_positions = b_ctrl.get_positions()` и `b_closed = b_ctrl.get_closed_pnl()`, считать `b_metrics` по ним и передавать `b_positions` в `regime_guard.can_open_position()`.
- В `get_full_state()`: если `self.booster_bybit is not self.bybit`, собирать данные обоих контроллеров — возвращать `booster_account`, объединять (с меткой `account: "booster" | "autotrade"`) `positions`, `open_orders`, `closed_pnl` и считать `booster_metrics` по `b_closed` / `b_positions`.
- В `_smart_guard_loop()`: прогонять TTL отмену лимиток, `max_hold_minutes`, News Guard и Time-Stop в цикле `for ctrl in self._active_controllers():`.
- В `/api/booster_trade` и `/api/booster_config` использовать `state.booster_bybit`; в `emergency_stop`, `/api/close_all_positions`, `/api/cancel_all_orders` — обходить `state._active_controllers()`.

**Обязательный юнит-тест:**
- Интеграционный тест с раздельными мок-контроллерами `self.bybit` и `self.booster_bybit`: `run_scan(trade_booster=True)` читает позиции/PnL из `booster_bybit`, `emergency_stop` закрывает оба контура, `_smart_guard_loop` отменяет просроченные лимитки и применяет `max_hold` на `booster_bybit`.

---

### P0-5. `aitrade/ml/meta_labeler.py`: `B1_SQUEEZE_BREAKOUT` и `AUTOTRADE_MOMENTUM_FUNDING` обучаются на чужих скальп-метках

**Проблема:**
1. В `_extract_historical_matrix()` условие `intraday = strategy_id in ("S1_TREND_RETEST", "S3_VWAP_RANGE")` не включает `B1_SQUEEZE_BREAKOUT` и `AUTOTRADE_MOMENTUM_FUNDING`. Они проваливаются в `else` и на каждой свече генерируют фиктивные 8-барные скальп-метки (`target = 0.85 * ATR`), из-за чего `len(X_train)` сразу превышает 100, `WARMING_UP` не работает и пробойная стратегия `B1` фильтруется по шумовым скальп-меткам.
2. `_load_ledger_closed_samples()` читает только `execution_ledger.sqlite3`, игнорируя `execution_ledger_booster.sqlite3` и `execution_ledger_autotrade.sqlite3`.

**Что исправить:**
- Добавить в `_extract_historical_matrix()` ветку реальной генерации кандидатов для `B1_SQUEEZE_BREAKOUT` через `generate_booster_breakout_signal()`.
- Для `AUTOTRADE_MOMENTUM_FUNDING` (кросс-секционная стратегия на 1h) не генерировать фиктивные 15m-метки из `else`: пока реальных сделок `< min_samples`, стратегия должна оставаться в честном статусе `WARMING_UP`.
- В `_load_ledger_closed_samples()` объединять закрытые атрибутированные сделки из всех существующих баз: `execution_ledger.sqlite3`, `execution_ledger_booster.sqlite3`, `execution_ledger_autotrade.sqlite3` (с дедупликацией по `entry_intent_id` + `orderId`).

**Обязательный юнит-тест:**
- `evaluate_signal()` для `B1_SQUEEZE_BREAKOUT` и `AUTOTRADE_MOMENTUM_FUNDING` на 250 обычных барах без 100 реальных сделок возвращает `ml_calibration_status == "WARMING_UP"`, а не обучается на ветке `else`.

---

### P0-6. `aitrade/dashboard/live_server.py`: `PostOnly` лимитные ордера `S3` и `Momentum+Funding` висят в стакане вечно

**Проблема:**
В `_smart_guard_loop()` стоит:
```python
ttl_min = 45 if "S1_TREND_RETEST" in o_strat else (20 if o_strat.startswith("BOOSTER:") else 0)
```
Для `S3_VWAP_RANGE` и `AUTOTRADE_MOMENTUM_FUNDING` (которые переведены на `Limit PostOnly`) `ttl_min = 0`. Неисполненная лимитка висит в стакане бесконечно и навсегда блокирует 1 из 3 слотов Автотрейдинга.

**Что исправить:**
Задать явный TTL для всех лимитных стратегий:
- `S1_TREND_RETEST` / `B1_SQUEEZE_BREAKOUT`: `45` мин (3 свечи 15m);
- `S3_VWAP_RANGE`: `30` мин (2 свечи 15m);
- `AUTOTRADE_MOMENTUM_FUNDING`: `90` мин (1.5 свечи 1h);
- Прочие `BOOSTER:*`: `20` мин.

---

## 3. Доработки среднего приоритета (P1)

1. **Не глушить ошибку `Isolated Margin` в `_place_checked`:**
   Убрать `try: self.spm.ensure_isolated_margin(...) except Exception: pass`. Для `is_isolated_booster` при `res["ok"] == False` отклонять 5x-вход с понятной ошибкой в лог (чтобы не открыть 5x позицию на кросс-марже); для `CORE` при отказе логировать предупреждение.
2. **Убрать блокирующий `x_radar.refresh_feed()` из `_run_scan()`:**
   `_news_loop` уже обновляет новости каждые 60 сек. В `_run_scan()` под `self._lock` использовать только кэшированный `self.x_radar.get_summary()`.
3. **Убрать захардкоженный лимит 10 сделок/день:**
   В `_place_checked` читать `max_daily_trades` из `self.engine.settings["risk"].get("max_daily_trades", 8)` (в `settings.json` уже задано `8`).
4. **Синхронизировать частичный тейк `TP1` для Разгона:**
   Проверить и выровнять в `SmartPositionManager` и `walk_forward.py` логику для `B1`/`S1`: либо оба делают `TP1 30%` на `+1.8R` + трейлинг после `+1.8R`, либо оба держат 100% под `BE +1.2R` и волатильностный трейлинг `1.8*ATR` до `TP2` (расхождение между бэктестом и продом недопустимо).
5. **Обновить `dashboard_report.html`:**
   - Добавить в `#drawer-env` выбор субаккаунта (`Общий` / `booster` / `autotrade`) и вызов `action: "save_subaccount_keys"`.
   - Вывести видимую компактную панель метрик Rolling WFA (`WFE`, `DSR`, `OOS WR/PF`, `2x Stress E[R]`, `MC P95 DD`) и таблицу `carry_opportunities` (Рукав C `Funding Carry`).
   - Исправить устаревшую подпись над таблицей OI Squeeze («Информационная панель, отключена от автоторговли; Автопилот Разгона торгует B1_SQUEEZE_BREAKOUT и S1_TREND_RETEST»).
6. **Удалить устаревшие патч-скрипты из корня репозитория:**
   Удалить `apply_full_upgrade.py` (он включает `training_unlimited_mode=True` и портит файлы), `apply_aitrade_fixes.py` и `update_all_final.py`. Обновить `release-manifest.json`.

---

## 4. Финальная приёмка и обязательный 180-дневный прогон WFA

После внесения всех правок P0 и P1:
1. Запустить полный набор юнит-тестов:
   ```bash
   python3 -m unittest discover -s tests -v
   ```
   Все тесты (включая старые `test_safety.py`, `test_intraday_release.py` и новые тесты на P0-1..P0-6) должны пройти без ошибок.
2. Выполнить реальный **180-дневный прогон `run_multi_strategy_wfa()`** на исторических свечах Bybit для корзины:
   `BTCUSDT`, `ETHUSDT`, `SOLUSDT`, `XRPUSDT`, `SUIUSDT`, `LINKUSDT`.
3. Вывести итоговую OOS-таблицу по всем 4 стратегиям (`B1_SQUEEZE_BREAKOUT`, `S1_TREND_RETEST`, `S3_VWAP_RANGE`, `AUTOTRADE_MOMENTUM_FUNDING`):
   - `Total Trades (OOS)`
   - `Win Rate (%)`
   - `Profit Factor`
   - `Net Return (%)`
   - `Avg R (1x)` и `Avg R (2x Stress)`
   - `WFE` и `wfe_passed`
   - `Sharpe` и `DSR`
   - `Max DD (%)` и `Monte Carlo P95 DD (%)`