"""Modelos estatísticos clássicos de previsão (ideia das bibliotecas StatsForecast e Darts,
Apache-2.0), reescritos de forma enxuta: Theta, Holt (suavização exponencial dupla) e AR(p).
Cada um devolve o caminho previsto de retorno acumulado (log) para os próximos `h` passos."""
from __future__ import annotations

import numpy as np


def _ses(y: np.ndarray, alpha: float) -> tuple[float, float]:
    ys = y.tolist()
    level, sse = ys[0], 0.0
    for v in ys[1:]:
        e = v - level
        sse += e * e
        level += alpha * e
    return level, sse


def theta(c: np.ndarray, h: int) -> np.ndarray | None:
    """Método Theta (Assimakopoulos & Nikolopoulos): suavização exponencial + metade da tendência linear."""
    y = np.log(c[-300:])
    if y.size < 30:
        return None
    level, _ = min((_ses(y, a) for a in (0.05, 0.1, 0.2, 0.3, 0.5, 0.7, 0.9)), key=lambda t: t[1])
    slope = float(np.polyfit(np.arange(y.size, dtype=float), y, 1)[0])
    steps = np.arange(1, h + 1, dtype=float)
    return level + 0.5 * slope * steps - y[-1]  # nível suavizado + meia tendência linear


def holt(c: np.ndarray, h: int) -> np.ndarray | None:
    """Suavização exponencial dupla (nível + tendência amortecida)."""
    y = np.log(c[-300:])
    if y.size < 30:
        return None
    best = None
    ys = y[-200:].tolist()
    for a in (0.1, 0.3, 0.5, 0.8):
        for b in (0.01, 0.05, 0.1):
            level, trend, sse = ys[0], ys[1] - ys[0], 0.0
            for v in ys[1:]:
                f = level + trend
                e = v - f
                sse += e * e
                new_level = f + a * e
                trend = 0.9 * trend + b * (new_level - level - trend)
                level = new_level
            if best is None or sse < best[0]:
                best = (sse, level, trend)
    _, level, trend = best
    phi = 0.9
    damp = np.cumsum(phi ** np.arange(1, h + 1))
    return level + trend * damp - y[-1]


def ar(c: np.ndarray, h: int, p: int = 5) -> tuple[np.ndarray, float] | None:
    """AR(p) nos retornos por mínimos quadrados; devolve (caminho, desvio do resíduo)."""
    r = np.diff(np.log(c[-800:]))
    if r.size < p * 20:
        return None
    X = np.column_stack([r[p - i - 1:r.size - i - 1] for i in range(p)] + [np.ones(r.size - p)])
    yv = r[p:]
    coef, *_ = np.linalg.lstsq(X, yv, rcond=None)
    resid_sd = float(np.std(yv - X @ coef)) or 1e-12
    hist = list(r[-p:])
    path, acc = [], 0.0
    for _ in range(h):
        nxt = float(np.dot(coef[:p], hist[::-1][:p]) + coef[p])
        hist.append(nxt)
        acc += nxt
        path.append(acc)
    return np.array(path), resid_sd
