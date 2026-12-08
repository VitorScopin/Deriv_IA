"""Regime de volatilidade por modelo oculto de Markov de 2 estados (ideia do hmmlearn, BSD-3),
reescrito com numpy: um estado "calmo" e um "agitado", ambos com média zero e variâncias
diferentes. É reajustado de tempos em tempos (Baum-Welch) e filtrado a cada novo retorno."""
from __future__ import annotations

import math

import numpy as np


class VolHMM:
    def __init__(self, refit_every: int = 300, n_fit: int = 1500, iters: int = 15):
        self.refit_every = refit_every
        self.n_fit = n_fit
        self.iters = iters
        self.var = None  # (calmo, agitado)
        self.A = np.array([[0.98, 0.02], [0.05, 0.95]])
        self.pi = np.array([0.7, 0.3])
        self._since = refit_every

    @staticmethod
    def _lik(r: np.ndarray, var: np.ndarray) -> np.ndarray:
        return np.exp(-0.5 * r[:, None] ** 2 / var[None, :]) / np.sqrt(2 * math.pi * var[None, :]) + 1e-300

    def fit(self, r: np.ndarray) -> None:
        r = r[-self.n_fit:]
        if r.size < 200:
            return
        v = float(np.var(r)) or 1e-12
        var = np.array([v * 0.5, v * 2.0]) if self.var is None else self.var.copy()
        A, pi = self.A.copy(), self.pi.copy()
        T = r.size
        for _ in range(self.iters):
            B = self._lik(r, var)
            alpha = np.empty((T, 2)); c = np.empty(T)
            alpha[0] = pi * B[0]; c[0] = alpha[0].sum(); alpha[0] /= c[0]
            for t in range(1, T):
                alpha[t] = (alpha[t - 1] @ A) * B[t]; c[t] = alpha[t].sum(); alpha[t] /= c[t]
            beta = np.empty((T, 2)); beta[-1] = 1.0
            for t in range(T - 2, -1, -1):
                beta[t] = (A @ (B[t + 1] * beta[t + 1])) / c[t + 1]
            gamma = alpha * beta
            gamma /= gamma.sum(axis=1, keepdims=True)
            xi = (alpha[:-1, :, None] * A[None] * (B[1:] * beta[1:])[:, None, :]) / c[1:, None, None]
            A = xi.sum(axis=0) / gamma[:-1].sum(axis=0)[:, None]
            A /= A.sum(axis=1, keepdims=True)
            pi = gamma[0]
            var = np.maximum((gamma * r[:, None] ** 2).sum(axis=0) / gamma.sum(axis=0), 1e-16)
        order = np.argsort(var)  # estado 0 = calmo
        self.var, self.A, self.pi = var[order], A[np.ix_(order, order)], pi[order]

    def update(self, r: np.ndarray) -> float | None:
        """Probabilidade de o mercado estar no estado agitado agora (reajusta quando é hora)."""
        self._since += 1
        if self._since >= self.refit_every:
            self._since = 0
            try:
                self.fit(r)
            except (FloatingPointError, ValueError):
                pass
        if self.var is None or r.size < 20:
            return None
        if self.var[1] < 2.5 * self.var[0]:
            return 0.0  # os dois estados quase iguais: não há um regime agitado de verdade
        B = self._lik(r[-200:], self.var)
        a = self.pi.copy()
        for b in B:
            a = (a @ self.A) * b
            a /= a.sum()
        return float(a[1])
