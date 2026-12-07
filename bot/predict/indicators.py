"""Indicadores técnicos clássicos (fórmulas padrão), calculados com numpy."""
from __future__ import annotations

import numpy as np


def ema(x: np.ndarray, span: int) -> np.ndarray:
    alpha = 2.0 / (span + 1.0)
    out = np.empty_like(x, dtype=float)
    acc = float(x[0])
    for i, v in enumerate(x):
        acc = alpha * float(v) + (1 - alpha) * acc
        out[i] = acc
    return out


def rsi(x: np.ndarray, period: int = 14) -> float:
    """RSI de Wilder no último ponto (0 a 100)."""
    d = np.diff(x[-(period * 5 + 1):])
    if d.size < period:
        return 50.0
    gain, loss = np.clip(d, 0, None), np.clip(-d, 0, None)
    ag, al = gain[:period].mean(), loss[:period].mean()
    for g, l in zip(gain[period:], loss[period:]):
        ag = (ag * (period - 1) + g) / period
        al = (al * (period - 1) + l) / period
    if al == 0:
        return 100.0 if ag > 0 else 50.0
    return float(100 - 100 / (1 + ag / al))


def macd_hist(x: np.ndarray, fast: int = 12, slow: int = 26, signal: int = 9) -> float:
    tail = x[-(slow * 6):]
    line = ema(tail, fast) - ema(tail, slow)
    return float(line[-1] - ema(line, signal)[-1])


def bollinger_b(x: np.ndarray, period: int = 20, k: float = 2.0) -> float:
    """%B: 0 na banda de baixo, 1 na de cima."""
    w = x[-period:]
    m, s = w.mean(), w.std()
    if s == 0:
        return 0.5
    return float((x[-1] - (m - k * s)) / (2 * k * s))


def stochastic_k(x: np.ndarray, period: int = 14) -> float:
    w = x[-period:]
    lo, hi = w.min(), w.max()
    return 50.0 if hi == lo else float(100 * (x[-1] - lo) / (hi - lo))


def ewma_vol(returns: np.ndarray, lam: float = 0.94) -> float:
    """Volatilidade por tick no estilo RiskMetrics."""
    r = returns[-500:]
    if r.size == 0:
        return 0.0
    var = float(np.mean(r[: min(30, r.size)] ** 2))
    for v in r:
        var = lam * var + (1 - lam) * float(v) ** 2
    return float(np.sqrt(var))
