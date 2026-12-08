"""Fatores de preço no estilo do conjunto Alpha158 do Microsoft Qlib (MIT), reescritos aqui
só com preço (sem volume). Servem de entrada para o modelo de árvores."""
from __future__ import annotations

import numpy as np

WINDOWS = (5, 10, 20, 30, 60)


def _slope_r2_resid(y: np.ndarray) -> tuple[float, float, float]:
    n = y.size
    x = np.arange(n, dtype=float)
    x -= x.mean()
    yc = y - y.mean()
    sxx = float((x * x).sum()) or 1.0
    b = float((x * yc).sum()) / sxx
    resid = yc - b * x
    sst = float((yc * yc).sum()) or 1e-12
    return b, 1 - float((resid * resid).sum()) / sst, float(resid[-1])


def factor_names() -> list[str]:
    names = ["KMID", "KLEN", "KUP", "KLOW"]
    for w in WINDOWS:
        names += [f"{k}{w}" for k in ("ROC", "MA", "STD", "BETA", "RSQR", "RESI", "MAX", "MIN", "QTLU", "QTLD",
                                      "RANK", "RSV", "IMAX", "IMIN", "CNTP", "SUMP")]
    return names


N_FACTORS = len(factor_names())


def factors(o: np.ndarray, h: np.ndarray, l: np.ndarray, c: np.ndarray) -> list[float]:
    """Fatores no último ponto, todos relativos ao preço (sem unidade), prontos para o modelo."""
    p = float(c[-1]) or 1e-12
    rng = max(float(h[-1] - l[-1]), 1e-12)
    out = [(c[-1] - o[-1]) / p, (h[-1] - l[-1]) / p, (h[-1] - max(o[-1], c[-1])) / rng, (min(o[-1], c[-1]) - l[-1]) / rng]
    d = np.diff(c)
    for w in WINDOWS:
        if c.size <= w + 1:
            out += [0.0] * 16
            continue
        cw, hw, lw, dw = c[-w:], h[-w:], l[-w:], d[-w:]
        b, r2, res = _slope_r2_resid(cw)
        hi, lo = float(hw.max()), float(lw.min())
        absd = float(np.abs(dw).sum()) or 1e-12
        out += [
            c[-w - 1] / p - 1, cw.mean() / p - 1, cw.std() / p, b / p, r2, res / p,
            hi / p - 1, lo / p - 1, np.quantile(cw, 0.8) / p - 1, np.quantile(cw, 0.2) / p - 1,
            float((cw < p).mean()), (p - lo) / max(hi - lo, 1e-12),
            float(np.argmax(hw)) / w, float(np.argmin(lw)) / w,
            float((dw > 0).mean()), float(np.clip(dw, 0, None).sum()) / absd,
        ]
    return [float(v) if np.isfinite(v) else 0.0 for v in out]
