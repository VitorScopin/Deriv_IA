"""Combina vários métodos de previsão e aprende com cada resultado.

Cada método dá uma probabilidade de o preço estar mais alto daqui a `horizon` ticks.
Quando esse prazo passa, o resultado real é conferido e:
- os pesos do conjunto são ajustados (método Hedge: quem erra perde peso);
- o modelo de aprendizado online (regressão logística) é treinado com o resultado.
"""
from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field
from statistics import NormalDist
from typing import Any

import numpy as np

from . import indicators as ind
from .patterns import pattern_forecast

METHODS = {
    "padroes": "Busca de padrões",
    "tendencia": "Tendência (médias EMA 9/21)",
    "macd": "MACD",
    "rsi": "RSI (reversão)",
    "bollinger": "Bandas de Bollinger",
    "estocastico": "Estocástico",
    "aprendizado": "Aprendizado online",
}
N_FEATURES = 9
NORMAL = NormalDist()


def _sigmoid(z: float) -> float:
    return 1.0 / (1.0 + math.exp(-max(-30.0, min(30.0, z))))


def _clip(p: float, lo: float = 0.02, hi: float = 0.98) -> float:
    return max(lo, min(hi, p))


@dataclass
class Score:
    total: int = 0
    hits: int = 0
    brier: float = 0.0

    def add(self, p: float, up: bool) -> None:
        self.total += 1
        self.hits += int((p > 0.5) == up) if p != 0.5 else 0
        self.brier += (p - float(up)) ** 2

    def view(self) -> dict:
        return {"total": self.total, "hits": self.hits, "accuracy": (self.hits / self.total) if self.total else None,
                "brier": (self.brier / self.total) if self.total else None}


@dataclass
class Pending:
    index: int  # posição do tick em que a previsão foi feita
    price: float
    probs: dict[str, float]
    ensemble: float
    features: list[float]
    epoch: int


@dataclass
class Predictor:
    symbol: str
    horizon: int = 5
    window: int = 20
    max_ticks: int = 5000
    eta: float = 0.5  # velocidade de ajuste dos pesos
    lr: float = 0.02  # taxa de aprendizado da regressão logística
    pip_size: int = 2
    prices: deque = field(default_factory=lambda: deque(maxlen=5000))
    epochs: deque = field(default_factory=lambda: deque(maxlen=5000))
    count: int = 0
    weights: dict[str, float] = field(default_factory=lambda: {m: 1.0 / len(METHODS) for m in METHODS})
    coef: list[float] = field(default_factory=lambda: [0.0] * (N_FEATURES + 1))
    scores: dict[str, Score] = field(default_factory=lambda: {m: Score() for m in [*METHODS, "conjunto"]})
    pending: deque = field(default_factory=deque)
    last: dict[str, Any] | None = None
    resolved_log: list[dict] = field(default_factory=list)  # resultados ainda não gravados no banco
    results: deque = field(default_factory=lambda: deque(maxlen=300))  # últimos acertos/erros para o gráfico

    def __post_init__(self):
        self.prices = deque(self.prices, maxlen=self.max_ticks)
        self.epochs = deque(self.epochs, maxlen=self.max_ticks)

    # ---- estado salvo no banco ----
    def state(self) -> dict:
        return {"weights": self.weights, "coef": self.coef, "scores": {k: vars(v) for k, v in self.scores.items()}}

    def load_state(self, state: dict | None) -> None:
        if not state:
            return
        w = state.get("weights") or {}
        if set(w) == set(METHODS):
            self.weights = {k: float(v) for k, v in w.items()}
        c = state.get("coef") or []
        if len(c) == N_FEATURES + 1:
            self.coef = [float(v) for v in c]
        for k, v in (state.get("scores") or {}).items():
            if k in self.scores:
                self.scores[k] = Score(int(v.get("total", 0)), int(v.get("hits", 0)), float(v.get("brier", 0)))

    # ---- fluxo de ticks ----
    def on_tick(self, epoch: int, quote: float, learn: bool = True) -> dict | None:
        self.prices.append(float(quote))
        self.epochs.append(int(epoch))
        self.count += 1
        if learn:
            self._resolve()
        pred = self._predict()
        if pred is not None:
            self.pending.append(Pending(self.count, float(quote), pred["probs"], pred["p_up"], pred["features"], int(epoch)))
            self.last = pred
        return pred

    def warm_up(self, rows: list[tuple[int, float]], train_last: int = 1500) -> None:
        """Carrega histórico; treina só nos últimos `train_last` ticks para não demorar."""
        cut = max(0, len(rows) - train_last)
        for epoch, quote in rows[:cut]:
            self.prices.append(float(quote))
            self.epochs.append(int(epoch))
            self.count += 1
        for epoch, quote in rows[cut:]:
            self.on_tick(epoch, quote)
        self.resolved_log.clear()  # o aquecimento não vai para o banco

    # ---- previsão ----
    def _features(self, x: np.ndarray, r: np.ndarray, sigma: float, p_pattern: float) -> list[float]:
        price = x[-1]
        e9, e21 = ind.ema(x[-120:], 9)[-1], ind.ema(x[-120:], 21)[-1]
        scale = max(price * sigma, 1e-12)
        last = r[-3:] / max(sigma, 1e-12)
        return [
            float(np.tanh((e9 - e21) / scale / 3)),
            float(np.tanh(ind.macd_hist(x) / scale / 2)),
            (ind.rsi(x) - 50) / 50,
            ind.bollinger_b(x) - 0.5,
            (ind.stochastic_k(x) - 50) / 50,
            (p_pattern - 0.5) * 2,
            *[float(np.tanh(v / 2)) for v in last],
        ]

    def _predict(self) -> dict | None:
        if len(self.prices) < max(60, self.window + self.horizon + 50):
            return None
        x = np.fromiter(self.prices, dtype=float)
        r = np.diff(np.log(x))
        sigma = ind.ewma_vol(r)
        pat = pattern_forecast(r, self.window, self.horizon)
        p_pattern = pat[0] if pat else 0.5
        f = self._features(x, r, sigma, p_pattern)
        probs = {
            "padroes": p_pattern,
            "tendencia": _sigmoid(1.2 * f[0]),
            "macd": _sigmoid(1.2 * f[1]),
            "rsi": _sigmoid(-1.0 * f[2]),
            "bollinger": _sigmoid(-1.5 * f[3]),
            "estocastico": _sigmoid(-0.8 * f[4]),
            "aprendizado": _sigmoid(self.coef[0] + sum(c * v for c, v in zip(self.coef[1:], f))),
        }
        probs = {k: _clip(v) for k, v in probs.items()}
        total_w = sum(self.weights.values()) or 1.0
        p_up = _clip(sum(self.weights[m] * probs[m] for m in METHODS) / total_w, 0.01, 0.99)
        # caminho previsto: deriva coerente com a probabilidade, faixa de 95% pela volatilidade
        price = float(x[-1])
        drift = sigma * math.sqrt(self.horizon) * NORMAL.inv_cdf(p_up)
        step = self._tick_interval()
        path = []
        for i in range(1, self.horizon + 1):
            mu = drift * i / self.horizon
            band = 1.96 * sigma * math.sqrt(i)
            path.append({"epoch": int(self.epochs[-1] + round(step * i)), "value": price * math.exp(mu),
                         "low": price * math.exp(mu - band), "high": price * math.exp(mu + band)})
        return {"symbol": self.symbol, "epoch": int(self.epochs[-1]), "price": price, "horizon": self.horizon,
                "p_up": p_up, "probs": probs, "features": f, "sigma": sigma, "path": path,
                "neighbors": pat[2] if pat else 0}

    def _tick_interval(self) -> float:
        if len(self.epochs) < 3:
            return 1.0
        e = list(self.epochs)[-50:]
        return max(0.5, (e[-1] - e[0]) / (len(e) - 1))

    # ---- aprendizado ----
    def _resolve(self) -> None:
        price = self.prices[-1]
        while self.pending and self.count - self.pending[0].index >= self.horizon:
            p = self.pending.popleft()
            if price == p.price:
                continue  # empate: não ensina nada
            up = price > p.price
            for m, prob in p.probs.items():
                self.scores[m].add(prob, up)
                loss = -math.log(prob if up else 1 - prob)
                self.weights[m] *= math.exp(-self.eta * (loss - math.log(2)) / 10)
            s = sum(self.weights.values())
            self.weights = {m: max(w / s, 0.01) for m, w in self.weights.items()}
            s = sum(self.weights.values())
            self.weights = {m: w / s for m, w in self.weights.items()}
            self.scores["conjunto"].add(p.ensemble, up)
            # regressão logística: um passo de gradiente
            err = float(up) - p.probs["aprendizado"]
            self.coef[0] += self.lr * err
            for i, v in enumerate(p.features):
                self.coef[i + 1] = self.coef[i + 1] * (1 - 1e-4) + self.lr * err * v
            self.results.append({"epoch": p.epoch, "p_up": p.ensemble, "up": up, "hit": (p.ensemble >= 0.5) == up})
            self.resolved_log.append({"epoch": p.epoch, "price": p.price, "outcome_price": price, "up": up,
                                      "p_up": p.ensemble, "probs": p.probs})

    # ---- resumo para a interface ----
    def digits(self, n: int = 1000) -> dict:
        last = list(self.prices)[-n:]
        counts = [0] * 10
        for q in last:
            counts[int(round(q * 10 ** self.pip_size)) % 10] += 1
        total = sum(counts) or 1
        return {"freq": [c / total for c in counts], "total": len(last),
                "last": int(round(last[-1] * 10 ** self.pip_size)) % 10 if last else None}

    def snapshot(self, recent: int = 300) -> dict:
        pred = self.last or {}
        methods = [{"id": m, "label": label, "p_up": (pred.get("probs") or {}).get(m), "weight": self.weights[m],
                    **self.scores[m].view()} for m, label in METHODS.items()]
        p_up = pred.get("p_up")
        return {
            "symbol": self.symbol,
            "ready": bool(pred),
            "epoch": pred.get("epoch"),
            "price": pred.get("price"),
            "horizon": self.horizon,
            "p_up": p_up,
            "direction": None if p_up is None else ("SOBE" if p_up >= 0.5 else "DESCE"),
            "confidence": None if p_up is None else abs(p_up - 0.5) * 2,
            "path": pred.get("path", []),
            "neighbors": pred.get("neighbors", 0),
            "methods": methods,
            "ensemble": self.scores["conjunto"].view(),
            "digits": self.digits(),
            "recent": [{"epoch": e, "quote": q} for e, q in list(zip(self.epochs, self.prices))[-recent:]],
            "results": list(self.results)[-120:],
        }
