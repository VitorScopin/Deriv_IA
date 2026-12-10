"""Modelo de árvores com reforço de gradiente, retreinado de tempos em tempos em segundo plano,
e índice de dissimilaridade — ideias do FreqAI (freqtrade, GPL-3.0), reimplementadas aqui
com scikit-learn. O índice de dissimilaridade avisa quando o mercado atual está muito diferente
de tudo que o modelo viu no treino; nesse caso a previsão merece menos confiança."""
from __future__ import annotations

import threading
from collections import deque

import numpy as np

try:  # scikit-learn é opcional: sem ele o método fica neutro
    from sklearn.ensemble import HistGradientBoostingClassifier
except Exception:  # noqa: BLE001
    HistGradientBoostingClassifier = None


class TreeModel:
    def __init__(self, min_samples: int = 600, retrain_every: int = 250, max_samples: int = 4000, background: bool = True):
        self.X: deque = deque(maxlen=max_samples)
        self.y: deque = deque(maxlen=max_samples)
        self.min_samples = min_samples
        self.retrain_every = retrain_every
        self.background = background
        self.model = None
        self.mu = self.sd = None
        self.di_threshold = None
        self._since = 0
        self._lock = threading.Lock()
        self._training = False
        self.trainings = 0

    @property
    def available(self) -> bool:
        return HistGradientBoostingClassifier is not None

    def add(self, x: list[float], up: bool) -> None:
        self.X.append(x)
        self.y.append(int(up))
        self._since += 1
        if self.available and len(self.X) >= self.min_samples and self._since >= self.retrain_every and not self._training:
            self._since = 0
            X, y = np.array(self.X, dtype=float), np.array(self.y)
            if self.background:
                self._training = True
                threading.Thread(target=self._fit, args=(X, y), daemon=True).start()
            else:
                self._fit(X, y)

    def _fit(self, X: np.ndarray, y: np.ndarray) -> None:
        try:
            if len(set(y.tolist())) < 2:
                return
            m = HistGradientBoostingClassifier(max_depth=3, max_iter=80, learning_rate=0.07, l2_regularization=1.0,
                                               min_samples_leaf=40, early_stopping=False)
            m.fit(X, y)
            mu, sd = X.mean(axis=0), X.std(axis=0)
            sd[sd == 0] = 1.0
            di = np.sqrt((((X - mu) / sd) ** 2).mean(axis=1))
            with self._lock:
                self.model, self.mu, self.sd = m, mu, sd
                self.di_threshold = float(np.quantile(di, 0.99))
                self.trainings += 1
        finally:
            self._training = False

    def predict(self, x: list[float]) -> tuple[float, float | None, bool]:
        """(probabilidade de alta, índice de dissimilaridade, fora do padrão?)"""
        with self._lock:
            m, mu, sd, thr = self.model, self.mu, self.sd, self.di_threshold
        if m is None:
            return 0.5, None, False
        v = np.asarray(x, dtype=float)[None, :]
        di = float(np.sqrt((((v - mu) / sd) ** 2).mean()))
        p = float(m.predict_proba(v)[0, 1])
        return p, di, bool(thr is not None and di > thr)
