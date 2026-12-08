"""Busca de padrões: encontra no histórico os trechos mais parecidos com o momento atual
(vizinhos mais próximos sobre retornos normalizados) e olha o que aconteceu depois deles."""
from __future__ import annotations

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view


def _znorm(a: np.ndarray) -> np.ndarray:
    m = a.mean(axis=-1, keepdims=True)
    s = a.std(axis=-1, keepdims=True)
    s[s == 0] = 1.0
    return (a - m) / s


def pattern_forecast(returns: np.ndarray, window: int = 20, horizon: int = 5, k: int = 40, exclude_recent: int = 0):
    """Retorna (p_subida, caminho_médio_de_retornos[horizon], n_vizinhos) ou None se não houver histórico."""
    a = analogs(returns, window, horizon, k, exclude_recent)
    return None if a is None else (a["p_up"], a["mean"], a["k"])


def analogs(returns: np.ndarray, window: int = 20, horizon: int = 5, k: int = 40, exclude_recent: int = 0):
    """Trechos do histórico mais parecidos com o momento atual e o que veio depois de cada um.
    Retorna p_subida, caminho médio, os caminhos acumulados de cada vizinho (k x horizon),
    os pesos e a ordem do mais parecido ao menos parecido."""
    n = returns.size
    if n < window + horizon + k + 10:
        return None
    query = _znorm(returns[-window:][None, :])[0]
    # trechos candidatos que já têm 'horizon' passos de futuro conhecido
    hist = returns[: n - horizon - exclude_recent]
    if hist.size < window + horizon:
        return None
    windows = sliding_window_view(hist[:-horizon] if horizon else hist, window)
    futures = sliding_window_view(returns[window: window + windows.shape[0] + horizon - 1], horizon)[: windows.shape[0]]
    dist = np.linalg.norm(_znorm(windows.copy()) - query, axis=1)
    kk = min(k, dist.size)
    idx = np.argpartition(dist, kk - 1)[:kk]
    fut = futures[idx]
    total = fut.sum(axis=1)
    weights = 1.0 / (dist[idx] + 1e-6)
    ups = float((weights * (total > 0)).sum())
    downs = float((weights * (total < 0)).sum())
    p_up = (ups + 1.0) / (ups + downs + 2.0)  # suavização de Laplace
    cum = np.cumsum(fut, axis=1)
    path = np.average(cum, axis=0, weights=weights)
    return {"p_up": p_up, "mean": path, "k": kk, "paths": cum, "weights": weights / weights.sum(),
            "order": np.argsort(dist[idx])}
