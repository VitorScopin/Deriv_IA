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


# ---- indicadores com máxima/mínima (em ticks, usa a própria série como aproximação) ----
def true_range(h: np.ndarray, l: np.ndarray, c: np.ndarray) -> np.ndarray:
    prev = np.concatenate(([c[0]], c[:-1]))
    return np.maximum(h - l, np.maximum(np.abs(h - prev), np.abs(l - prev)))


def wilder(x: np.ndarray, period: int) -> np.ndarray:
    out = np.empty_like(x, dtype=float)
    acc = float(np.mean(x[:period])) if x.size >= period else float(np.mean(x))
    for i, v in enumerate(x):
        acc = acc if i < period - 1 else (acc * (period - 1) + float(v)) / period
        out[i] = acc
    return out


def adx(h: np.ndarray, l: np.ndarray, c: np.ndarray, period: int = 14) -> tuple[float, float, float]:
    """(ADX, +DI, -DI) no último ponto."""
    n = period * 6
    h, l, c = h[-n:], l[-n:], c[-n:]
    if c.size < period * 2:
        return 0.0, 0.0, 0.0
    up, down = np.diff(h, prepend=h[0]), -np.diff(l, prepend=l[0])
    pdm = np.where((up > down) & (up > 0), up, 0.0)
    mdm = np.where((down > up) & (down > 0), down, 0.0)
    atr = wilder(true_range(h, l, c), period)
    atr[atr == 0] = 1e-12
    pdi, mdi = 100 * wilder(pdm, period) / atr, 100 * wilder(mdm, period) / atr
    dx = 100 * np.abs(pdi - mdi) / np.maximum(pdi + mdi, 1e-12)
    return float(wilder(dx, period)[-1]), float(pdi[-1]), float(mdi[-1])


def cci(h, l, c, period: int = 20) -> float:
    tp = (h[-period:] + l[-period:] + c[-period:]) / 3
    md = np.mean(np.abs(tp - tp.mean()))
    return 0.0 if md == 0 else float((tp[-1] - tp.mean()) / (0.015 * md))


def williams_r(h, l, c, period: int = 14) -> float:
    hi, lo = h[-period:].max(), l[-period:].min()
    return -50.0 if hi == lo else float(-100 * (hi - c[-1]) / (hi - lo))


def parabolic_sar_side(h, l, step: float = 0.02, max_step: float = 0.2) -> int:
    """+1 se o SAR está abaixo do preço (alta), -1 se acima (baixa)."""
    h, l = h[-200:], l[-200:]
    if h.size < 5:
        return 0
    bull, af, ep, sar = True, step, h[0], l[0]
    for i in range(1, h.size):
        sar = sar + af * (ep - sar)
        if bull:
            sar = min(sar, l[i - 1], l[max(0, i - 2)])
            if l[i] < sar:
                bull, sar, ep, af = False, ep, l[i], step
            elif h[i] > ep:
                ep, af = h[i], min(af + step, max_step)
        else:
            sar = max(sar, h[i - 1], h[max(0, i - 2)])
            if h[i] > sar:
                bull, sar, ep, af = True, ep, h[i], step
            elif l[i] < ep:
                ep, af = l[i], min(af + step, max_step)
    return 1 if bull else -1


def ichimoku(h, l, c, tenkan: int = 9, kijun: int = 26, senkou: int = 52) -> tuple[float, float, float]:
    """(tenkan - kijun, preço - topo da nuvem, preço - base da nuvem), sem deslocamento."""
    mid = lambda p: (h[-p:].max() + l[-p:].min()) / 2  # noqa: E731
    t, k = mid(tenkan), mid(kijun)
    a, b = (t + k) / 2, mid(senkou)
    return float(t - k), float(c[-1] - max(a, b)), float(c[-1] - min(a, b))


def linreg_slope_t(c: np.ndarray, period: int = 20) -> float:
    """Inclinação da regressão linear dividida pelo erro padrão (estatística t)."""
    y = c[-period:]
    n = y.size
    if n < 5:
        return 0.0
    x = np.arange(n, dtype=float)
    x -= x.mean()
    slope = float((x * (y - y.mean())).sum() / (x * x).sum())
    resid = y - (y.mean() + slope * x)
    se = np.sqrt((resid ** 2).sum() / max(n - 2, 1) / (x * x).sum())
    return 0.0 if se == 0 else slope / float(se)


def donchian_pos(h, l, c, period: int = 20) -> float:
    """Posição do preço no canal de Donchian anterior: >1 rompeu para cima, <0 para baixo."""
    hi, lo = h[-period - 1:-1].max(), l[-period - 1:-1].min()
    return 0.5 if hi == lo else float((c[-1] - lo) / (hi - lo))


def hurst(c: np.ndarray, max_lag: int = 20) -> float:
    """Expoente de Hurst: >0,5 tendência persistente, <0,5 reversão, ~0,5 aleatório."""
    x = np.log(c[-400:])
    if x.size < max_lag * 4:
        return 0.5
    lags = np.arange(2, max_lag)
    tau = np.array([np.sqrt(np.mean((x[lag:] - x[:-lag]) ** 2)) for lag in lags])
    tau[tau == 0] = 1e-12
    return float(np.polyfit(np.log(lags), np.log(tau), 1)[0])


def heikin_ashi_trend(o, h, l, c, n: int = 3) -> float:
    """Média de sinais das últimas n velas Heikin-Ashi (+1 alta, -1 baixa)."""
    m = min(c.size, 60)
    o, h, l, c = o[-m:], h[-m:], l[-m:], c[-m:]
    hc = (o + h + l + c) / 4
    ho = np.empty_like(hc)
    ho[0] = (o[0] + c[0]) / 2
    for i in range(1, m):
        ho[i] = (ho[i - 1] + hc[i - 1]) / 2
    return float(np.sign(hc[-n:] - ho[-n:]).mean())


def candle_patterns(o, h, l, c) -> tuple[float, list[str]]:
    """Padrões clássicos de candlestick nas últimas velas. Retorna (pontuação -1..1, nomes)."""
    if c.size < 4:
        return 0.0, []
    found, score = [], 0.0
    body = c - o
    rng = np.maximum(h - l, 1e-12)
    b1, b2, b3 = body[-1], body[-2], body[-3]
    upper = h[-1] - max(o[-1], c[-1])
    lower = min(o[-1], c[-1]) - l[-1]
    trend = c[-2] - c[-min(6, c.size)]
    if b2 < 0 < b1 and o[-1] <= c[-2] and c[-1] >= o[-2]:
        found.append("engolfo de alta"); score += 1
    if b2 > 0 > b1 and o[-1] >= c[-2] and c[-1] <= o[-2]:
        found.append("engolfo de baixa"); score -= 1
    if lower > 2 * abs(b1) and upper < abs(b1) + 1e-12 and trend < 0:
        found.append("martelo"); score += 0.8
    if upper > 2 * abs(b1) and lower < abs(b1) + 1e-12 and trend > 0:
        found.append("estrela cadente"); score -= 0.8
    if abs(b1) < 0.1 * rng[-1]:
        found.append("doji")
        score += -0.3 if trend > 0 else 0.3
    if b1 > 0 and b2 > 0 and b3 > 0 and c[-1] > c[-2] > c[-3]:
        found.append("três soldados"); score += 0.6
    if b1 < 0 and b2 < 0 and b3 < 0 and c[-1] < c[-2] < c[-3]:
        found.append("três corvos"); score -= 0.6
    if b3 < 0 and abs(b2) < 0.3 * abs(b3) and b1 > 0 and c[-1] > (o[-3] + c[-3]) / 2:
        found.append("estrela da manhã"); score += 1
    if b3 > 0 and abs(b2) < 0.3 * abs(b3) and b1 < 0 and c[-1] < (o[-3] + c[-3]) / 2:
        found.append("estrela da noite"); score -= 1
    return float(np.clip(score, -1, 1)), found


def pivot_levels(h, l, c, lookback: int = 120, order: int = 3) -> tuple[float | None, float | None]:
    """Suporte e resistência mais próximos a partir de topos/fundos locais (pivôs)."""
    h, l = h[-lookback:], l[-lookback:]
    price = c[-1]
    highs = [h[i] for i in range(order, h.size - order) if h[i] == h[i - order:i + order + 1].max()]
    lows = [l[i] for i in range(order, l.size - order) if l[i] == l[i - order:i + order + 1].min()]
    res = min((x for x in highs if x > price), default=None)
    sup = max((x for x in lows if x < price), default=None)
    return sup, res
