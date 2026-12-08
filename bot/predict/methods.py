"""Repertório de análise. Cada método devolve a probabilidade de o preço estar mais alto
ao fim do prazo da operação. Os parâmetros se ajustam ao tempo: em ticks a análise usa
micro-velas de alguns ticks; por tempo, velas reais; prazos longos usam períodos maiores."""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from . import indicators as ind
from . import stats_models as sm
from .factors import factors as price_factors
from .patterns import analogs

# id: (nome, grupo, tipo) — tipo "trend" ganha força em mercado com tendência, "reversion" em mercado lateral
METHODS: dict[str, tuple[str, str, str]] = {
    "padroes": ("Busca de padrões (histórico parecido)", "Padrões e estatística", "neutral"),
    "markov": ("Cadeia de Markov (sequência de altas/baixas)", "Padrões e estatística", "neutral"),
    "regressao": ("Regressão linear (inclinação)", "Tendência", "trend"),
    "tendencia": ("Médias móveis EMA rápida/lenta", "Tendência", "trend"),
    "macd": ("MACD", "Tendência", "trend"),
    "adx": ("ADX / DMI (força e direção)", "Tendência", "trend"),
    "ichimoku": ("Ichimoku (Tenkan/Kijun e nuvem)", "Tendência", "trend"),
    "sar": ("Parabolic SAR", "Tendência", "trend"),
    "heikin": ("Heikin-Ashi", "Tendência", "trend"),
    "mtf": ("Múltiplos tempos (tempo maior confirma)", "Tendência", "trend"),
    "rompimento": ("Rompimento de canal (Donchian)", "Tendência", "trend"),
    "rsi": ("RSI (sobrecompra/sobrevenda)", "Osciladores", "reversion"),
    "bollinger": ("Bandas de Bollinger", "Osciladores", "reversion"),
    "estocastico": ("Estocástico", "Osciladores", "reversion"),
    "williams": ("Williams %R", "Osciladores", "reversion"),
    "cci": ("CCI", "Osciladores", "reversion"),
    "zscore": ("Desvio da média (z-score)", "Osciladores", "reversion"),
    "niveis": ("Suporte e resistência (pivôs)", "Velas e níveis", "reversion"),
    "velas": ("Padrões de candlestick", "Velas e níveis", "neutral"),
    "theta": ("Método Theta (estilo StatsForecast)", "Modelos estatísticos", "neutral"),
    "holt": ("Suavização exponencial de Holt", "Modelos estatísticos", "neutral"),
    "ar": ("Autorregressivo AR(5)", "Modelos estatísticos", "neutral"),
    "aprendizado": ("Aprendizado online (combina tudo)", "Aprendizado", "neutral"),
    "arvores": ("Árvores com gradiente + fatores Qlib (estilo FreqAI)", "Aprendizado", "neutral"),
}
LEARNED = ("aprendizado", "arvores")
BASE_METHODS = [m for m in METHODS if m not in LEARNED]
N_FEATURES = len(BASE_METHODS) + 4


def _phi(z: float) -> float:
    return 0.5 * (1 + math.erf(max(-6.0, min(6.0, z)) / math.sqrt(2)))


def sigmoid(z: float) -> float:
    return 1.0 / (1.0 + math.exp(-max(-30.0, min(30.0, z))))


@dataclass
class Bars:
    o: np.ndarray
    h: np.ndarray
    l: np.ndarray
    c: np.ndarray


def micro_bars(prices: np.ndarray, size: int) -> Bars:
    """Agrupa ticks em velas de `size` ticks (para indicadores que pedem máxima/mínima)."""
    n = prices.size // size * size
    x = prices[-n:].reshape(-1, size)
    return Bars(x[:, 0], x.max(axis=1), x.min(axis=1), x[:, -1])


def analyse(closes: np.ndarray, bars: Bars, horizon_bars: float, horizon: int, window: int) -> dict:
    """Roda todos os métodos. `closes` é a série usada para padrões/Markov (ticks ou velas);
    `bars` são as velas para os indicadores; `horizon_bars` é o prazo medido em velas."""
    o, h, l, c = bars.o, bars.h, bars.l, bars.c
    r = np.diff(np.log(closes))
    sigma = ind.ewma_vol(r)
    f = min(2.0, max(1.0, math.sqrt(max(horizon_bars, 1) / 3)))  # prazo longo -> períodos maiores
    P = lambda base: max(3, int(round(base * f)))  # noqa: E731
    price = float(c[-1])
    bar_r = np.diff(np.log(c))
    bar_sigma = float(np.std(bar_r[-100:])) or 1e-12
    scale = max(price * bar_sigma, 1e-12)
    out: dict[str, float] = {}

    pat = analogs(r, window, horizon)
    out["padroes"] = pat["p_up"] if pat else 0.5

    # Markov: estado = sinais dos 3 últimos movimentos; resultado = sinal do movimento no prazo
    s = np.sign(r[-3000:])
    if s.size > horizon + 50:
        states = (s[:-horizon - 0][:-2] > 0) * 4 + (s[1:-horizon][:-1] > 0) * 2 + (s[2:-horizon] > 0)
        fut = np.convolve(r[-3000:], np.ones(horizon), "valid")[3:]
        m = min(states.size, fut.size)
        states, fut = states[:m], fut[:m]
        cur = (s[-3] > 0) * 4 + (s[-2] > 0) * 2 + (s[-1] > 0)
        sel = fut[states == cur]
        out["markov"] = (float((sel > 0).sum()) + 1) / (float((sel != 0).sum()) + 2) if sel.size else 0.5
    else:
        out["markov"] = 0.5

    out["regressao"] = sigmoid(0.35 * ind.linreg_slope_t(c, P(20)))
    e_f, e_s = ind.ema(c[-P(120):], P(9))[-1], ind.ema(c[-P(120):], P(21))[-1]
    out["tendencia"] = sigmoid(1.2 * math.tanh((e_f - e_s) / scale / 3))
    out["macd"] = sigmoid(1.2 * math.tanh(ind.macd_hist(c, P(12), P(26), P(9)) / scale / 2))
    adx_v, pdi, mdi = ind.adx(h, l, c, P(14))
    out["adx"] = sigmoid((pdi - mdi) / 25 * min(1.5, adx_v / 25))
    tk, above, below = ind.ichimoku(h, l, c, P(9), P(26), P(52))
    cloud = 1 if above > 0 else (-1 if below < 0 else 0)
    out["ichimoku"] = sigmoid(0.5 * math.tanh(tk / scale) + 0.4 * cloud)
    out["sar"] = sigmoid(0.4 * ind.parabolic_sar_side(h, l))
    out["heikin"] = sigmoid(0.6 * ind.heikin_ashi_trend(o, h, l, c))
    # tempo maior: agrega 5 velas em 1 e confere a tendência lá
    big = c[::-1][::5][::-1]
    if big.size > 30:
        b_f, b_s = ind.ema(big[-60:], 9)[-1], ind.ema(big[-60:], 21)[-1]
        htf = math.tanh((b_f - b_s) / scale / 6)
        ltf = math.tanh((e_f - e_s) / scale / 3)
        out["mtf"] = sigmoid(1.2 * htf * (1.0 if htf * ltf > 0 else 0.3))
    else:
        out["mtf"] = 0.5
    pos = ind.donchian_pos(h, l, c, P(20))
    out["rompimento"] = sigmoid(1.5 * (max(0, pos - 1) * 3 - max(0, -pos) * 3) + 0.2 * (pos - 0.5))

    out["rsi"] = sigmoid(-(ind.rsi(c, P(14)) - 50) / 50)
    out["bollinger"] = sigmoid(-1.5 * (ind.bollinger_b(c, P(20)) - 0.5))
    out["estocastico"] = sigmoid(-0.8 * (ind.stochastic_k(c, P(14)) - 50) / 50)
    out["williams"] = sigmoid(-0.8 * (ind.williams_r(h, l, c, P(14)) + 50) / 50)
    out["cci"] = sigmoid(-0.4 * math.tanh(ind.cci(h, l, c, P(20)) / 150) * 2)
    w = c[-P(20):]
    z = 0.0 if w.std() == 0 else float((c[-1] - w.mean()) / w.std())
    out["zscore"] = sigmoid(-0.5 * z)
    sup, res = ind.pivot_levels(h, l, c, P(120))
    if sup is not None and res is not None and res > sup:
        rel = (price - sup) / (res - sup)
        out["niveis"] = 0.5 + 0.3 * (0.5 - rel)
    elif sup is not None:
        out["niveis"] = 0.55 if (price - sup) < 2 * scale else 0.5
    elif res is not None:
        out["niveis"] = 0.45 if (res - price) < 2 * scale else 0.5
    else:
        out["niveis"] = 0.5
    cs, names = ind.candle_patterns(o, h, l, c)
    out["velas"] = sigmoid(0.6 * cs)

    # modelos estatísticos: probabilidade pelo fim do caminho previsto vs. incerteza do prazo
    sd_h = max(sigma * math.sqrt(horizon), 1e-12)
    stats_paths = {}
    for name, fn in (("theta", sm.theta), ("holt", sm.holt)):
        pth = fn(closes, horizon)
        stats_paths[name] = pth
        out[name] = 0.5 if pth is None else _phi(float(pth[-1]) / sd_h)
    arr = sm.ar(closes, horizon)
    if arr is None:
        out["ar"], stats_paths["ar"] = 0.5, None
    else:
        stats_paths["ar"] = arr[0]
        out["ar"] = _phi(float(arr[0][-1]) / max(arr[1] * math.sqrt(horizon), 1e-12))

    # regime de mercado: Hurst + ADX
    hu = ind.hurst(closes)
    strength = max(-1.0, min(1.0, (hu - 0.5) * 4 + (adx_v - 20) / 30))
    for k in out:
        kind = METHODS[k][2]
        if kind == "trend":
            out[k] = 0.5 + (out[k] - 0.5) * (1 + 0.5 * strength)
        elif kind == "reversion":
            out[k] = 0.5 + (out[k] - 0.5) * (1 - 0.5 * strength)
        out[k] = float(max(0.02, min(0.98, out[k])))
    last = r[-3:] / max(sigma, 1e-12)
    features = [(out[m] - 0.5) * 2 for m in BASE_METHODS] + [math.tanh(v / 2) for v in last] + [strength]
    regime = "tendência" if strength > 0.25 else ("lateral" if strength < -0.25 else "indefinido")
    return {
        "probs": out, "features": features, "sigma": sigma,
        "neighbors": pat["k"] if pat else 0,
        "analogs": pat,
        "stats_paths": stats_paths,
        "factors": price_factors(o, h, l, c),
        "context": {"regime": regime, "hurst": round(hu, 3), "adx": round(adx_v, 1), "strength": round(strength, 2),
                    "candles": names, "support": None if sup is None else float(sup),
                    "resistance": None if res is None else float(res)},
    }
