"""
Уровень 2 ИИ-комбайна (AItrade 2026): Реальный Meta-Labeling с разметкой Triple Barrier,
Purged K-Fold + Embargo (1%), вероятностной калибровкой (Platt / CalibratedClassifierCV)
и честным Cost-Aware Execution Filter без захардкоженных констант base_winrate_est.
"""

from __future__ import annotations

import json
import math
from typing import Any, Dict, List, Optional, Tuple

from aitrade.exchange.bybit_v5 import Candle
from aitrade.features.indicators import calc_atr_series
from aitrade.strategies.base import MarketContext, TradeSignal

try:
    import numpy as np  # type: ignore
    from sklearn.calibration import CalibratedClassifierCV  # type: ignore
    from sklearn.linear_model import LogisticRegression  # type: ignore
    from sklearn.preprocessing import StandardScaler  # type: ignore

    SKLEARN_AVAILABLE = True
except Exception:
    np = None  # type: ignore
    CalibratedClassifierCV = None  # type: ignore
    LogisticRegression = None  # type: ignore
    StandardScaler = None  # type: ignore
    SKLEARN_AVAILABLE = False

try:
    from lightgbm import LGBMClassifier  # type: ignore

    LIGHTGBM_AVAILABLE = True
except Exception:
    LGBMClassifier = None  # type: ignore
    LIGHTGBM_AVAILABLE = False


def purged_kfold_splits(
    intervals: List[Tuple[int, int]],
    n_splits: int = 5,
    embargo_pct: float = 0.01,
) -> List[Tuple[List[int], List[int]]]:
    """
    Purged K-Fold / CPCV:
    - Удаляет из train любые наблюдения, чей интервал [start_ms, end_ms] пересекается с test-фолдом.
    - Добавляет буфер embargo (по умолчанию 1% выборки) сразу после test-фолда.
    """
    n = len(intervals)
    if n < max(4, n_splits):
        return []
    fold_size = n // n_splits
    embargo = max(1, int(math.ceil(n * embargo_pct)))
    splits: List[Tuple[List[int], List[int]]] = []

    for f in range(n_splits):
        t_start = f * fold_size
        t_end = (f + 1) * fold_size if f < n_splits - 1 else n
        test_idx = list(range(t_start, t_end))
        if not test_idx:
            continue
        test_min_ms = min(intervals[i][0] for i in test_idx)
        test_max_ms = max(intervals[i][1] for i in test_idx)
        embargo_end = min(n, t_end + embargo)

        train_idx: List[int] = []
        for i in range(n):
            if t_start <= i < embargo_end:
                continue
            s_ms, e_ms = intervals[i]
            # Purging: исключаем любое перекрытие по времени с тестовым фолдом
            if e_ms >= test_min_ms and s_ms <= test_max_ms:
                continue
            train_idx.append(i)
        if train_idx and test_idx:
            splits.append((train_idx, test_idx))
    return splits


def _sigmoid(z: float) -> float:
    if z >= 35.0:
        return 1.0
    if z <= -35.0:
        return 0.0
    return 1.0 / (1.0 + math.exp(-z))


class _PurePythonCalibratedLogReg:
    """
    Zero-dependency L2-регуляризованная логистическая регрессия + Platt-калибровка (a*logit + b)
    на out-of-fold прогнозах Purged K-Fold.
    """

    def __init__(self, l2: float = 0.5, lr: float = 0.08, epochs: int = 180) -> None:
        self.l2 = l2
        self.lr = lr
        self.epochs = epochs
        self.means: List[float] = []
        self.stds: List[float] = []
        self.weights: List[float] = []
        self.bias: float = 0.0
        self.platt_a: float = 1.0
        self.platt_b: float = 0.0

    def _fit_standardizer(self, X: List[List[float]]) -> List[List[float]]:
        dim = len(X[0])
        n = len(X)
        self.means = [sum(r[d] for r in X) / n for d in range(dim)]
        self.stds = [
            max(1e-6, math.sqrt(sum((r[d] - self.means[d]) ** 2 for r in X) / n))
            for d in range(dim)
        ]
        return [[(r[d] - self.means[d]) / self.stds[d] for d in range(dim)] for r in X]

    def _transform(self, x: List[float]) -> List[float]:
        return [(x[d] - self.means[d]) / self.stds[d] for d in range(len(self.means))]

    @staticmethod
    def _recency_weights(n: int, alpha: float = 0.5) -> List[float]:
        if n <= 1:
            return [1.0] * n
        denom = max(1e-6, alpha * n)
        raw = [math.exp(-(n - 1 - i) / denom) for i in range(n)]
        s = sum(raw) or 1.0
        return [w * n / s for w in raw]

    @staticmethod
    def _fit_raw_logreg(
        Xs: List[List[float]], y: List[float], l2: float, lr: float, epochs: int, recency_alpha: float = 0.5
    ) -> Tuple[List[float], float]:
        dim = len(Xs[0])
        n = len(Xs)
        sw = _PurePythonCalibratedLogReg._recency_weights(n, alpha=recency_alpha)
        w = [0.0] * dim
        b = 0.0
        for _ in range(epochs):
            gw = [0.0] * dim
            gb = 0.0
            for row, label, wi_s in zip(Xs, y, sw):
                p = _sigmoid(sum(wi * xi for wi, xi in zip(w, row)) + b)
                err = (p - label) * wi_s
                gb += err
                for d in range(dim):
                    gw[d] += err * row[d]
            inv_n = 1.0 / max(n, 1)
            b -= lr * gb * inv_n
            for d in range(dim):
                w[d] -= lr * (gw[d] * inv_n + l2 * w[d] * inv_n)
        return w, b

    @staticmethod
    def _standardize_fold(X_tr: List[List[float]], X_te: List[List[float]]) -> Tuple[List[List[float]], List[List[float]]]:
        dim = len(X_tr[0])
        n = len(X_tr)
        means = [sum(r[d] for r in X_tr) / n for d in range(dim)]
        stds = [max(1e-6, math.sqrt(sum((r[d] - means[d]) ** 2 for r in X_tr) / n)) for d in range(dim)]
        tr_s = [[(r[d] - means[d]) / stds[d] for d in range(dim)] for r in X_tr]
        te_s = [[(r[d] - means[d]) / stds[d] for d in range(dim)] for r in X_te]
        return tr_s, te_s

    def fit(
        self,
        X: List[List[float]],
        y: List[float],
        intervals: List[Tuple[int, int]],
    ) -> None:
        # Out-of-fold Platt-калибровка со стандартизацией строго внутри train каждого фолда (без утечки)
        splits = purged_kfold_splits(intervals, n_splits=5, embargo_pct=0.01)
        oof_logits: List[float] = []
        oof_y: List[float] = []
        for tr_idx, te_idx in splits:
            raw_tr = [X[i] for i in tr_idx]
            raw_te = [X[i] for i in te_idx]
            y_tr = [y[i] for i in tr_idx]
            if len(set(y_tr)) < 2:
                continue
            x_tr_s, x_te_s = self._standardize_fold(raw_tr, raw_te)
            w_f, b_f = self._fit_raw_logreg(x_tr_s, y_tr, self.l2, self.lr, self.epochs // 2)
            for row_te, i in zip(x_te_s, te_idx):
                oof_logits.append(sum(wi * xi for wi, xi in zip(w_f, row_te)) + b_f)
                oof_y.append(y[i])

        Xs = self._fit_standardizer(X)
        self.weights, self.bias = self._fit_raw_logreg(Xs, y, self.l2, self.lr, self.epochs)

        if len(oof_logits) >= 20 and len(set(oof_y)) >= 2:
            a, b_p = 1.0, 0.0
            n_oof = len(oof_logits)
            for _ in range(120):
                ga = 0.0
                gb = 0.0
                for z, lbl in zip(oof_logits, oof_y):
                    p = _sigmoid(a * z + b_p)
                    err = p - lbl
                    ga += err * z
                    gb += err
                a -= 0.05 * (ga / n_oof + 0.05 * (a - 1.0))
                b_p -= 0.05 * (gb / n_oof)
            self.platt_a = max(0.1, min(5.0, a))
            self.platt_b = max(-3.0, min(3.0, b_p))

    def predict_proba(self, x: List[float]) -> float:
        xs = self._transform(x)
        logit = sum(wi * xi for wi, xi in zip(self.weights, xs)) + self.bias
        return _sigmoid(self.platt_a * logit + self.platt_b)


class WalkForwardMetaLabeler:
    """
    Реальный ML-валидатор сигналов (Meta-Labeling):
    - Triple Barrier разметка (TP / SL / вертикальный барьер).
    - Purged K-Fold (с purging и 1% embargo) + вероятностная калибровка.
    - Честный холодный старт: при < 100 сэмплах статус WARMING_UP без вымышленного WR.
    - Строгий Cost-Aware Execution Filter по откалиброванной P_cal(win) и реальному R:R.
    """

    MIN_CALIBRATION_SAMPLES = 100
    WFA_VALIDATION_PATH: Optional[Any] = None
    PURE_TP2_STRATEGIES = frozenset({
        "T1_DONCHIAN_TSMOM",
        "T2_RS_BTC_BREAKOUT",
        "T3_KELTNER_TREND_4H",
        "MR1_EXTREME_FLUSH",
        "R1_ALT_BTC_RESIDUAL_MR",
        "F1_FUNDING_RESET_FADE",
        "S2_LIQUIDITY_SWEEP_RECLAIM",
        "B1_SQUEEZE_BREAKOUT",
        "B2_DONCHIAN_INTRADAY",
        "B4_ORB_SESSION_BREAKOUT",
        "B5_OI_TREND_EXPANSION",
        "B6_EMA_PULLBACK_TREND",
        "B7_FUNDING_SQUEEZE_MOMENTUM",
        "C2_MTF_COMBO_BREAKOUT",
        "C3_ENSEMBLE_VOTE_2OF3",
        "S1_TREND_RETEST",
    })
    WFA_APPROVED_STRATEGIES = {
        "T1_DONCHIAN_TSMOM",
        "S1_TREND_RETEST",
        "S3_VWAP_RANGE",
        "B1_SQUEEZE_BREAKOUT",
        "AUTOTRADE_MOMENTUM_FUNDING",
    }

    @classmethod
    def load_wfa_validation_status(cls, strategy_id: str) -> Optional[bool]:
        """Читает сохранённый артефакт WFA (data/wfa_validation.json), если он существует."""
        try:
            from pathlib import Path
            from aitrade.config import BASE_DIR

            val_path = Path(cls.WFA_VALIDATION_PATH) if cls.WFA_VALIDATION_PATH is not None else (BASE_DIR / "data" / "wfa_validation.json")
            if not val_path.exists():
                return None
            data = json.loads(val_path.read_text(encoding="utf-8"))
            entry = (data.get("strategies") or {}).get(strategy_id)
            if isinstance(entry, dict) and "wfe_passed" in entry:
                return bool(entry["wfe_passed"])
        except Exception:
            pass
        return None

    def __init__(self, settings: Dict[str, Any]) -> None:
        self._settings = settings if isinstance(settings, dict) else {}
        ml_cfg = self._settings.get("ml_filter", {})
        ex_cfg = self._settings.get("exchange", {})
        self.cost_lambda = float(ml_cfg.get("cost_selectivity_lambda", 1.5))
        self.di_threshold = float(ml_cfg.get("di_threshold", 1.25))
        self.min_win_prob = float(ml_cfg.get("min_win_probability", 0.58))
        self.booster_min_win_prob = float(ml_cfg.get("booster_min_win_probability", 0.52))
        self.min_samples = int(ml_cfg.get("min_training_samples", self.MIN_CALIBRATION_SAMPLES))
        self.label_horizon = int(ml_cfg.get("label_horizon_bars", 8))
        self.maker_fee = float(ex_cfg.get("maker_fee_rate", 0.0002))
        self.taker_fee = float(ex_cfg.get("taker_fee_rate", 0.00055))
        self._demo_lab_override: Optional[bool] = None
        self._demo_lab_strategies_override: Optional[set] = None
        self._candidate_samples: List[Dict[str, Any]] = []

    @property
    def demo_lab_enabled(self) -> bool:
        if self._demo_lab_override is not None:
            return bool(self._demo_lab_override)
        demo_lab = self._settings.get("demo_lab", {}) if isinstance(self._settings, dict) else {}
        ex_cfg = self._settings.get("exchange", {}) if isinstance(self._settings, dict) else {}
        is_demo_mode = str(ex_cfg.get("mode", "demo")).lower() == "demo"
        return bool(demo_lab.get("enabled", False) and is_demo_mode)

    @demo_lab_enabled.setter
    def demo_lab_enabled(self, val: Optional[bool]) -> None:
        self._demo_lab_override = None if val is None else bool(val)

    @property
    def demo_lab_strategies(self) -> set:
        if self._demo_lab_strategies_override is not None:
            return self._demo_lab_strategies_override
        demo_lab = self._settings.get("demo_lab", {}) if isinstance(self._settings, dict) else {}
        return set(demo_lab.get("admit_experimental_strategies") or [])

    @demo_lab_strategies.setter
    def demo_lab_strategies(self, val: Any) -> None:
        self._demo_lab_strategies_override = None if val is None else set(val)

    def _extract_historical_matrix(
        self, candles: List[Candle], direction_sign: float, strategy_id: Optional[str] = None
    ) -> Tuple[List[List[float]], List[float], List[float]]:
        """
        Строит историческую выборку признаков X, бинарных меток Triple Barrier y (1/0)
        и реализованных доходностей r_realized.
        """
        n = len(candles)
        if n < 45:
            return [], [], []

        # Кросс-секционная 1h, трендовая 4h и Demo Lab стратегии не обучаются на псевдо-сэмплах 15m ATR-барьеров
        if strategy_id in (
            "AUTOTRADE_MOMENTUM_FUNDING",
            "T1_DONCHIAN_TSMOM",
            "T2_RS_BTC_BREAKOUT",
            "T3_KELTNER_TREND_4H",
            "B2_DONCHIAN_INTRADAY",
            "B3_VWAP_MOMENTUM_IMPULSE",
            "B4_ORB_SESSION_BREAKOUT",
            "B5_OI_TREND_EXPANSION",
            "B6_EMA_PULLBACK_TREND",
            "B7_FUNDING_SQUEEZE_MOMENTUM",
            "C2_MTF_COMBO_BREAKOUT",
            "C3_ENSEMBLE_VOTE_2OF3",
            "MR1_EXTREME_FLUSH",
            "R1_ALT_BTC_RESIDUAL_MR",
            "F1_FUNDING_RESET_FADE",
            "S2_LIQUIDITY_SWEEP_RECLAIM",
        ):
            self._candidate_samples = []
            return [], [], []

        from aitrade.strategies.booster_breakout import generate_booster_breakout_signal
        from aitrade.strategies.regime_s1_s3 import generate_s1_s3_signal
        from aitrade.backtest.walk_forward import WalkForwardBacktester

        replay = WalkForwardBacktester(
            {"exchange": {"maker_fee_rate": self.maker_fee, "taker_fee_rate": self.taker_fee}}
        )
        atr_s = calc_atr_series(candles, 14)
        X: List[List[float]] = []
        y: List[float] = []
        returns_pct: List[float] = []
        self._candidate_samples = []

        intraday = strategy_id in ("S1_TREND_RETEST", "S3_VWAP_RANGE", "B1_SQUEEZE_BREAKOUT")
        start_idx = 219 if intraday else 18
        end_idx = n - (27 if intraday else self.label_horizon)
        last_exit = 0

        for i in range(start_idx, end_idx):
            hist = candles[max(0, i + 1 - 520) : i + 1]
            feat = self._feature_vector(hist)
            if intraday:
                if candles[i].timestamp < last_exit:
                    continue
                if strategy_id == "B1_SQUEEZE_BREAKOUT":
                    sig = generate_booster_breakout_signal("TRAIN", hist, reference_open_px=candles[i + 1].open)
                else:
                    sig = generate_s1_s3_signal(
                        "TRAIN", hist, reference_open_px=candles[i + 1].open, min_rr_s3=1.15
                    )
                if not sig or sig.strategy_id != strategy_id or (sig.side == "Buy") != (direction_sign > 0):
                    continue
                trade = replay.replay_signal(candles, i + 1, sig)
                if not trade:
                    continue
                realized = trade[1]
                last_exit = trade[4]
                end_ms = last_exit
            else:
                entry = candles[i].close
                target = max(0.0022, atr_s[i] / entry * 0.85)
                stop = target / 1.15
                sl = entry * (1.0 - stop * direction_sign)
                tp = entry * (1.0 + target * direction_sign)
                realized, _, used = replay._resolve_trade(
                    candles[i + 1 : i + 1 + self.label_horizon],
                    "Buy" if direction_sign > 0 else "Sell",
                    entry,
                    sl,
                    tp,
                    self.taker_fee + 0.0003,
                    self.taker_fee + 0.0003,
                    self.taker_fee + 0.0003,
                    False,
                )
                end_ms = int(candles[min(i + used, n - 1)].timestamp)

            # Triple Barrier label: 1 только если чистая доходность после издержек > 0
            label = 1.0 if realized > 0.0 else 0.0
            X.append(feat)
            y.append(label)
            returns_pct.append(realized)
            self._candidate_samples.append({
                "bar_ms": int(candles[i].timestamp),
                "end_ms": int(end_ms),
                "x": feat,
                "y": label,
                "ret": realized,
            })

        return X, y, returns_pct

    @staticmethod
    def _feature_vector(candles: List[Candle]) -> List[float]:
        from aitrade.strategies.regime_s1_s3 import _build_ml_features

        f = _build_ml_features(candles)
        return [
            max(-1.8, min(1.8, f["vwap_zscore"])),
            (f["rsi_14"] - 50.0) / 50.0,
            min(f["rvol"], 2.2) / 2.2,
            f["clv_proxy"],
        ]

    @staticmethod
    def _load_ledger_closed_samples(
        strategy_id: str, side: str
    ) -> Tuple[List[List[float]], List[float], List[float], List[Tuple[int, int]]]:
        """Загружает реально закрытые и атрибутированные сделки из execution_ledger.sqlite3."""
        try:
            from aitrade.config import BASE_DIR
            from aitrade.storage import Ledger

            db_names = (
                "execution_ledger.sqlite3",
                "execution_ledger_booster.sqlite3",
                "execution_ledger_autotrade.sqlite3",
            )
            lx: List[List[float]] = []
            ly: List[float] = []
            lr: List[float] = []
            li: List[Tuple[int, int]] = []
            seen_keys: set = set()
            for db_name in db_names:
                db_path = BASE_DIR / "data" / db_name
                if not db_path.exists():
                    continue
                ledger = Ledger(db_path)
                closed_rows = ledger.attribute(ledger.records("closed"))
                intents_map, _, _ = ledger._execution_lifecycles()
                grouped_by_iid: Dict[str, Dict[str, Any]] = {}
                for r in closed_rows:
                    iid = str(r.get("entry_intent_id") or "")
                    if not iid or iid not in intents_map:
                        continue
                    dedup_key = (iid, str(r.get("orderId") or r.get("updatedTime") or ""))
                    if dedup_key in seen_keys:
                        continue
                    seen_keys.add(dedup_key)
                    intent_obj = intents_map[iid]
                    raw_strat = str(intent_obj.get("strategy_id") or "")
                    clean_strat = raw_strat.split(":", 1)[1].strip() if ":" in raw_strat else raw_strat.strip()
                    if strategy_id and clean_strat != strategy_id and raw_strat != strategy_id:
                        continue
                    if side and str(intent_obj.get("side") or "") != str(side):
                        continue
                    feats = ((intent_obj.get("signal_context") or {}).get("features") or {})
                    if not isinstance(feats, dict) or "vwap_zscore" not in feats:
                        continue
                    pnl_part = float(r.get("closedPnl", 0.0) or 0.0)
                    qty_part = float(r.get("closedSize") or r.get("qty") or 0.0)
                    s_ms_part = int(r.get("entry_created_ms") or r.get("createdTime") or 0)
                    e_ms_part = int(r.get("updatedTime") or s_ms_part + 900_000)
                    agg = grouped_by_iid.get(iid)
                    if agg is None:
                        grouped_by_iid[iid] = {
                            "intent_obj": intent_obj,
                            "feats": feats,
                            "avg_entry_px": float(r.get("avgEntryPrice") or 0.0),
                            "pnl": pnl_part,
                            "qty": qty_part,
                            "s_ms": s_ms_part,
                            "e_ms": e_ms_part,
                        }
                    else:
                        agg["pnl"] += pnl_part
                        agg["qty"] += qty_part
                        if s_ms_part > 0:
                            agg["s_ms"] = min(agg["s_ms"], s_ms_part) if agg["s_ms"] > 0 else s_ms_part
                        agg["e_ms"] = max(agg["e_ms"], e_ms_part)

                for iid, agg in grouped_by_iid.items():
                    intent_obj = agg["intent_obj"]
                    feats = agg["feats"]
                    vec = [
                        max(-1.8, min(1.8, float(feats.get("vwap_zscore", 0.0)))),
                        (float(feats.get("rsi_14", 50.0)) - 50.0) / 50.0,
                        min(float(feats.get("rvol", 1.5)), 2.2) / 2.2,
                        max(-1.0, min(1.0, float(feats.get("clv_proxy", feats.get("obi_smoothed", 0.0))))),
                    ]
                    pnl = float(agg["pnl"])
                    entry_px = float(intent_obj.get("entry") or agg["avg_entry_px"] or 0.0)
                    qty = float(agg["qty"] or intent_obj.get("qty") or 0.0)
                    notional = max(entry_px * qty, 10.0)
                    ret_pct = (pnl / notional) * 100.0
                    s_ms = int(agg["s_ms"])
                    e_ms = int(agg["e_ms"] or s_ms + 900_000)
                    lx.append(vec)
                    ly.append(1.0 if pnl > 0 else 0.0)
                    lr.append(ret_pct)
                    li.append((s_ms, max(s_ms, e_ms)))
            return lx, ly, lr, li
        except Exception:
            return [], [], [], []

    def _compute_dissimilarity_index(
        self, X_train: List[List[float]], x_new: List[float]
    ) -> float:
        """DI_k = d_min(x_k, X_train) / d_bar(X_train) после нормализации MinMaxScaler(-1, 1)."""
        if len(X_train) < 5:
            return 0.45
        dim = len(x_new)
        mins = [min(row[d] for row in X_train) for d in range(dim)]
        maxs = [max(row[d] for row in X_train) for d in range(dim)]

        def scale(vec: List[float]) -> List[float]:
            out: List[float] = []
            for d in range(dim):
                span = maxs[d] - mins[d]
                out.append(0.0 if span <= 1e-9 else ((vec[d] - mins[d]) / span) * 2.0 - 1.0)
            return out

        scaled_train = [scale(r) for r in X_train[-128:]]
        scaled_new = scale(x_new)

        def euclid(a: List[float], b: List[float]) -> float:
            return math.sqrt(sum((x - y) ** 2 for x, y in zip(a, b)))

        m = len(scaled_train)
        pair_dists = [
            euclid(scaled_train[i], scaled_train[j])
            for i in range(m)
            for j in range(i + 1, m)
        ]
        d_bar = sum(pair_dists) / max(len(pair_dists), 1)
        if d_bar <= 1e-9:
            return 0.50
        d_min = min(euclid(scaled_new, row) for row in scaled_train)
        return round(d_min / d_bar, 3)

    def fit_predict_calibrated_prob(
        self,
        X_train: List[List[float]],
        y_train: List[float],
        intervals: List[Tuple[int, int]],
        x_new: List[float],
    ) -> Tuple[float, str]:
        """
        Обучает калиброванный мета-классификатор на X_train/y_train с Purged K-Fold.
        Возвращает (P_cal(win), backend_name).
        """
        if not X_train or len(y_train) != len(X_train):
            return 0.5, "empty"
        pos = sum(1 for v in y_train if v > 0.5)
        if pos == 0:
            return 0.05, "degenerate_all_loss"
        if pos == len(y_train):
            return 0.95, "degenerate_all_win"

        if SKLEARN_AVAILABLE:
            try:
                from sklearn.pipeline import Pipeline

                X_np = np.asarray(X_train, dtype=float)
                y_np = np.asarray([int(v > 0.5) for v in y_train], dtype=int)
                x_np = np.asarray([x_new], dtype=float)
                if LIGHTGBM_AVAILABLE:
                    base_clf = LGBMClassifier(
                        n_estimators=60,
                        max_depth=3,
                        learning_rate=0.05,
                        min_child_samples=10,
                        random_state=42,
                        verbose=-1,
                    )
                    backend = "lightgbm_calibrated"
                else:
                    base_clf = LogisticRegression(C=0.5, max_iter=300, random_state=42)
                    backend = "sklearn_logreg_calibrated"
                # Pipeline гарантирует, что StandardScaler обучается строго внутри каждого train-фолда (без leakage)
                pipe = Pipeline([("scaler", StandardScaler()), ("clf", base_clf)])
                splits = purged_kfold_splits(intervals, n_splits=5, embargo_pct=0.01)
                valid_cv = [(tr, te) for tr, te in splits if len(set(y_np[tr])) >= 2]
                if len(valid_cv) >= 2:
                    cal = CalibratedClassifierCV(pipe, method="sigmoid", cv=valid_cv)
                    cal.fit(X_np, y_np)
                    prob = float(cal.predict_proba(x_np)[0][1])
                else:
                    pipe.fit(X_np, y_np)
                    prob = float(pipe.predict_proba(x_np)[0][1])
                return round(max(0.02, min(0.98, prob)), 4), backend
            except Exception:
                pass

        clf = _PurePythonCalibratedLogReg()
        clf.fit(X_train, y_train, intervals)
        prob = clf.predict_proba(x_new)
        return round(max(0.02, min(0.98, prob)), 4), "pure_python_platt_logreg"

    def evaluate_signal(
        self,
        signal: TradeSignal,
        ctx: MarketContext,
        wfa_validated: Optional[bool] = None,
    ) -> TradeSignal:
        """
        Оценивает сигнал через реальный Meta-Labeling (без 0.68*base_winrate_est):
        - При < min_samples (100) возвращает статус WARMING_UP и пропускает только WFA-валидированные стратегии.
        - При >= min_samples применяет калиброванный классификатор + DI + строгий Cost-Aware Filter.
        """
        direction_sign = 1.0 if signal.side == "Buy" else -1.0
        X_train, y_train, ret_train = self._extract_historical_matrix(
            ctx.candles_15m, direction_sign, signal.strategy_id
        )
        intervals: List[Tuple[int, int]] = [
            (s["bar_ms"], s["end_ms"]) for s in self._candidate_samples
        ]

        if signal.strategy_id in ("S1_TREND_RETEST", "S3_VWAP_RANGE", "B1_SQUEEZE_BREAKOUT"):
            from aitrade.config import BASE_DIR
            from aitrade.storage import atomic_json

            path = BASE_DIR / "data" / "ml_samples_v2.json"
            saved: Dict[str, Any] = {}
            if path.exists():
                try:
                    raw_saved = json.loads(path.read_text(encoding="utf-8"))
                    if isinstance(raw_saved, dict):
                        saved = raw_saved
                except Exception:
                    saved = {}
            for sample in self._candidate_samples:
                key = f"{signal.strategy_id}:{signal.side}:{signal.symbol}:{sample['bar_ms']}"
                saved[key] = dict(sample, strategy=signal.strategy_id, side=signal.side, symbol=signal.symbol)
            saved = dict(sorted(saved.items(), key=lambda kv: kv[1]["end_ms"])[-4000:])
            atomic_json(path, saved)
            cutoff_ms = ctx.candles_15m[-1].timestamp + 900_000
            eligible = [
                v
                for v in saved.values()
                if v["strategy"] == signal.strategy_id
                and v["side"] == signal.side
                and v["end_ms"] <= cutoff_ms
            ][-1000:]
            X_train = [v["x"] for v in eligible]
            y_train = [v["y"] for v in eligible]
            ret_train = [v["ret"] for v in eligible]
            intervals = [(int(v["bar_ms"]), int(v["end_ms"])) for v in eligible]

        lx, ly, lr, li = self._load_ledger_closed_samples(signal.strategy_id, signal.side)
        if lx:
            combined = list(zip(X_train + lx, y_train + ly, ret_train + lr, intervals + li))
            combined.sort(key=lambda item: (item[3][0], item[3][1]))
            combined = combined[-1000:]
            X_train = [item[0] for item in combined]
            y_train = [item[1] for item in combined]
            ret_train = [item[2] for item in combined]
            intervals = [item[3] for item in combined]

        signal.features["ml_live_ledger_samples"] = len(lx)
        x_new = self._feature_vector(ctx.candles_15m)
        signal.features["ml_feature_version"] = 3
        signal.features["ml_training_samples"] = len(X_train)
        if len(X_train) >= 30:
            from aitrade.backtest.validation_gates import compute_feature_drift
            mid_i = len(X_train) // 2
            drift = compute_feature_drift(X_train[:mid_i], X_train[mid_i:])
            signal.features["ml_feature_psi"] = drift["max_psi"]
            signal.features["ml_feature_ks"] = drift["max_ks"]
            signal.features["ml_drift_status"] = drift["status"]

        di_value = self._compute_dissimilarity_index(X_train, x_new)
        is_post_only = bool(signal.features.get("post_only", 0.0)) or signal.order_type == "Limit"
        entry_fee_pct = (self.maker_fee if is_post_only else self.taker_fee) * 100.0
        exit_fee_pct = self.taker_fee * 100.0
        slip_pct = 0.02 if is_post_only else 0.06
        total_roundtrip_cost_pct = entry_fee_pct + exit_fee_pct + ctx.screener.spread_pct + slip_pct
        cost_threshold_pct = round(self.cost_lambda * total_roundtrip_cost_pct, 4)

        target_tp1_pct = (
            abs(signal.take_profit_1 - signal.entry_price) / max(signal.entry_price, 1e-9) * 100.0
        )
        eff_tp_px = (
            float(signal.take_profit_2)
            if (signal.strategy_id in self.PURE_TP2_STRATEGIES and float(signal.take_profit_2 or 0.0) > 0.0)
            else float(signal.take_profit_1)
        )
        ev_target_pct = (
            abs(eff_tp_px - signal.entry_price) / max(signal.entry_price, 1e-9) * 100.0
        )
        stop_pct = max(signal.stop_distance_pct, 0.01)

        # Порог P_cal по контуру: 0.50 для 4h TSMOM, booster_min_win_prob (0.52, или 0.45 для high-R:R B4/B6) для Разгона, 0.60 для прочих Core
        high_rr_booster_ids = ("B6_EMA_PULLBACK_TREND", "B4_ORB_SESSION_BREAKOUT")
        booster_ids = (
            "S1_TREND_RETEST", "S2_LIQUIDITY_SWEEP_RECLAIM", "MR1_EXTREME_FLUSH",
            "R1_ALT_BTC_RESIDUAL_MR", "F1_FUNDING_RESET_FADE",
            "B1_SQUEEZE_BREAKOUT", "B2_DONCHIAN_INTRADAY", "B4_ORB_SESSION_BREAKOUT",
            "B5_OI_TREND_EXPANSION", "B6_EMA_PULLBACK_TREND", "B7_FUNDING_SQUEEZE_MOMENTUM",
        )
        if signal.strategy_id in ("T1_DONCHIAN_TSMOM", "T3_KELTNER_TREND_4H"):
            req_prob = 0.50
        elif signal.strategy_id in high_rr_booster_ids:
            req_prob = min(self.booster_min_win_prob, 0.45)
        elif signal.strategy_id in booster_ids:
            req_prob = self.booster_min_win_prob
        elif signal.strategy_id in ("S3_VWAP_RANGE", "AUTOTRADE_MOMENTUM_FUNDING"):
            req_prob = 0.60
        else:
            req_prob = self.min_win_prob

        wfa_artifact_ok = self.load_wfa_validation_status(signal.strategy_id)

        # Холодный старт (< 100 реальных сэмплов): строгий fail-closed WFA Gatekeeper
        if len(X_train) < self.min_samples:
            emp_wr = round(sum(y_train) / len(y_train), 4) if y_train else 0.50
            exp_ret = round(
                emp_wr * ev_target_pct - (1.0 - emp_wr) * stop_pct - total_roundtrip_cost_pct, 3
            )
            if wfa_validated is not None:
                is_wfa_ok = bool(wfa_validated)
                cal_status = "WARMING_UP" if is_wfa_ok else "WARMING_UP_BLOCKED_BY_WFA"
            elif wfa_artifact_ok is not None:
                is_wfa_ok = bool(wfa_artifact_ok)
                cal_status = "WARMING_UP" if is_wfa_ok else "WARMING_UP_BLOCKED_BY_WFA"
                if not is_wfa_ok and self.demo_lab_enabled and signal.strategy_id in self.demo_lab_strategies:
                    is_wfa_ok = True
                    cal_status = "DEMO_LAB_EXPERIMENTAL"
            elif self.demo_lab_enabled and signal.strategy_id in self.demo_lab_strategies:
                is_wfa_ok = True
                cal_status = "DEMO_LAB_EXPERIMENTAL"
            else:
                # Fail-closed: без артефакта data/wfa_validation.json стратегия не допускается
                is_wfa_ok = False
                cal_status = "WFA_VALIDATION_UNAVAILABLE"
            signal.features["ml_calibration_status"] = cal_status
            signal.ml_win_probability = emp_wr
            signal.expected_return_pct = exp_ret
            signal.cost_threshold_pct = cost_threshold_pct
            signal.dissimilarity_index = di_value
            # Rolling 25-trade EV check with 48h cooldown auto-release (prevents permanent cold-start deadlock)
            cold_ev_ok = True
            if len(X_train) >= 25:
                y_rec = y_train[-25:]
                wr_rec = sum(y_rec) / len(y_rec)
                ev_rec = wr_rec * ev_target_pct - (1.0 - wr_rec) * stop_pct - total_roundtrip_cost_pct
                last_end_ms = max((iv[1] for iv in intervals[-25:]), default=0) if intervals else 0
                now_ref_ms = int(ctx.candles_15m[-1].timestamp + 900_000) if getattr(ctx, "candles_15m", None) else int(time.time() * 1000)
                cooling_expired = (last_end_ms > 0 and (now_ref_ms - last_end_ms) >= 48 * 3_600_000)
                cold_ev_ok = (ev_rec > 0.0) or cooling_expired
            signal.passed_ml_filter = bool(
                is_wfa_ok
                and cold_ev_ok
                and di_value <= self.di_threshold
                and ev_target_pct >= cost_threshold_pct
            )
            return signal

        # Даже при >= 100 сэмплах стратегия, явно заблокированная WFA (и не входящая в Demo Lab), не должна оживать
        if wfa_validated is False or (
            wfa_validated is None
            and (wfa_artifact_ok is False or (wfa_artifact_ok is None and signal.strategy_id not in self.WFA_APPROVED_STRATEGIES))
            and not (self.demo_lab_enabled and signal.strategy_id in self.demo_lab_strategies)
        ):
            signal.features["ml_calibration_status"] = "BLOCKED_BY_WFA"
            signal.ml_win_probability = 0.0
            signal.expected_return_pct = -total_roundtrip_cost_pct
            signal.cost_threshold_pct = cost_threshold_pct
            signal.dissimilarity_index = di_value
            signal.passed_ml_filter = False
            return signal

        p_cal, backend = self.fit_predict_calibrated_prob(X_train, y_train, intervals, x_new)
        expected_return_pct = round(
            p_cal * ev_target_pct - (1.0 - p_cal) * stop_pct - total_roundtrip_cost_pct,
            3,
        )

        passed_cost = expected_return_pct > 0.0 and (p_cal * ev_target_pct) >= cost_threshold_pct
        passed_di = di_value <= self.di_threshold
        passed_prob = p_cal >= req_prob

        signal.features["ml_calibration_status"] = backend
        signal.ml_win_probability = p_cal
        signal.expected_return_pct = expected_return_pct
        signal.cost_threshold_pct = cost_threshold_pct
        signal.dissimilarity_index = di_value
        signal.passed_ml_filter = bool(passed_cost and passed_di and passed_prob)
        return signal
