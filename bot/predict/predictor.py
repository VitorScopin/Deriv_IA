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
from . import methods as M

METHODS = {k: v[0] for k, v in M.METHODS.items()}
N_FEATURES = M.N_FEATURES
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
        if abs(p - 0.5) < 1e-6:
            return  # método neutro (sem sinal) não conta como acerto nem erro
        p = float(p)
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
    median: float = 0.0
    low: float = 0.0
    high: float = 0.0


@dataclass
class Predictor:
    symbol: str
    horizon: int = 5
    window: int = 20
    max_ticks: int = 5000
    eta: float = 0.5  # velocidade de ajuste dos pesos
    lr: float = 0.02  # taxa de aprendizado da regressão logística
    pip_size: int = 2
    bars_mode: bool = False  # True quando cada ponto é uma vela (previsão por tempo)
    prices: deque = field(default_factory=lambda: deque(maxlen=5000))
    opens: deque = field(default_factory=lambda: deque(maxlen=5000))
    highs: deque = field(default_factory=lambda: deque(maxlen=5000))
    lows: deque = field(default_factory=lambda: deque(maxlen=5000))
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
        self.opens = deque(self.opens, maxlen=self.max_ticks)
        self.highs = deque(self.highs, maxlen=self.max_ticks)
        self.lows = deque(self.lows, maxlen=self.max_ticks)
        self.context: dict = {}
        self.live: dict | None = None  # última previsão provisória (vela em formação)
        self.band_scale: float = 1.0  # ajusta a largura das faixas para cobrirem ~80% dos resultados
        self.price_err = deque(maxlen=500)  # (erro da previsão, erro de "ficar parado", dentro da faixa 80%)

    # ---- estado salvo no banco ----
    def state(self) -> dict:
        return {"weights": self.weights, "coef": self.coef, "scores": {k: vars(v) for k, v in self.scores.items()},
                "band_scale": self.band_scale}

    def price_stats(self) -> dict:
        e = list(self.price_err)
        if not e:
            return {"n": 0}
        mae = sum(a for a, _, _ in e) / len(e)
        naive = sum(b for _, b, _ in e) / len(e)
        return {"n": len(e), "mae": mae, "naive_mae": naive, "skill": (1 - mae / naive) if naive else None,
                "coverage80": sum(1 for *_, c in e if c) / len(e)}

    def load_state(self, state: dict | None) -> None:
        if not state:
            return
        w = {k: float(v) for k, v in (state.get("weights") or {}).items() if k in METHODS}
        if w:  # métodos novos entram com o peso médio
            avg = sum(w.values()) / len(w)
            merged = {m: w.get(m, avg) for m in METHODS}
            s = sum(merged.values())
            self.weights = {m: v / s for m, v in merged.items()}
        try:
            self.band_scale = min(4.0, max(0.25, float(state.get("band_scale", 1.0))))
        except (TypeError, ValueError):
            pass
        c = state.get("coef") or []
        if len(c) == N_FEATURES + 1:
            self.coef = [float(v) for v in c]
        for k, v in (state.get("scores") or {}).items():
            if k in self.scores:
                self.scores[k] = Score(int(v.get("total", 0)), int(v.get("hits", 0)), float(v.get("brier", 0)))

    # ---- fluxo de ticks ----
    def on_tick(self, epoch: int, quote: float, learn: bool = True, ohlc: tuple | None = None) -> dict | None:
        self.prices.append(float(quote))
        self.epochs.append(int(epoch))
        o, h, l = (ohlc[0], ohlc[1], ohlc[2]) if ohlc else (quote, quote, quote)
        self.opens.append(float(o)); self.highs.append(float(h)); self.lows.append(float(l))
        self.count += 1
        if learn:
            self._resolve()
        pred = self._predict()
        if pred is not None:
            tg = pred["target"]
            self.pending.append(Pending(self.count, float(quote), pred["probs"], pred["p_up"], pred["features"], int(epoch),
                                        tg["median"], tg["low"], tg["high"]))
            self.last = pred
        return pred

    def peek(self, epoch: int, quote: float, ohlc: tuple | None = None) -> dict | None:
        """Previsão provisória com a vela ainda em formação, sem aprender nem guardar nada.
        Usada na operação por tempo para reavaliar a cada poucos segundos, não só no fechamento."""
        if self.epochs and int(epoch) <= self.epochs[-1]:
            return self.live
        series = (self.prices, self.epochs, self.opens, self.highs, self.lows)
        o, h, l = ohlc if ohlc else (quote, quote, quote)
        dropped = [s[0] if len(s) == s.maxlen else None for s in series]
        for s, v in zip(series, (float(quote), int(epoch), float(o), float(h), float(l))):
            s.append(v)
        try:
            pred = self._predict()
        finally:
            for s, d in zip(series, dropped):
                s.pop()
                if d is not None:
                    s.appendleft(d)
        if pred is not None:
            self.live = pred
        return pred

    def warm_up(self, rows: list[tuple[int, float]], train_last: int = 1500) -> None:
        """Carrega histórico; treina só nos últimos `train_last` ticks para não demorar."""
        cut = max(0, len(rows) - train_last)
        for row in rows[:cut]:
            epoch, quote = row[0], row[1]
            ohlc = row[2] if len(row) > 2 else None
            self.prices.append(float(quote))
            self.epochs.append(int(epoch))
            o, h, l = ohlc if ohlc else (quote, quote, quote)
            self.opens.append(float(o)); self.highs.append(float(h)); self.lows.append(float(l))
            self.count += 1
        for row in rows[cut:]:
            self.on_tick(row[0], row[1], ohlc=row[2] if len(row) > 2 else None)
        self.resolved_log.clear()  # o aquecimento não vai para o banco

    # ---- previsão ----
    def _predict(self) -> dict | None:
        if len(self.prices) < max(80, self.window + self.horizon + 50):
            return None
        x = np.fromiter(self.prices, dtype=float)
        if self.bars_mode:
            bars = M.Bars(np.fromiter(self.opens, float), np.fromiter(self.highs, float), np.fromiter(self.lows, float), x)
            bar_size = 1
        else:  # em ticks: micro-velas proporcionais ao prazo
            bar_size = max(2, self.horizon // 2)
            bars = M.micro_bars(x[-3000:], bar_size)
        if bars.c.size < 40:
            return None
        a = M.analyse(x, bars, self.horizon / bar_size, self.horizon, self.window)
        probs, f, sigma = a["probs"], a["features"], a["sigma"]
        self.context = a["context"]
        probs["aprendizado"] = _clip(_sigmoid(self.coef[0] + sum(c * v for c, v in zip(self.coef[1:], f))))
        pat = (None, None, a["neighbors"]) if a["neighbors"] else None
        total_w = sum(self.weights.values()) or 1.0
        p_up = _clip(sum(self.weights[m] * probs[m] for m in METHODS) / total_w, 0.01, 0.99)
        price = float(x[-1])
        fc = self._forecast_path(price, p_up, sigma, a.get("analogs"))
        return {"symbol": self.symbol, "epoch": int(self.epochs[-1]), "price": price, "horizon": self.horizon,
                "p_up": p_up, "probs": probs, "features": f, "sigma": sigma, **fc,
                "neighbors": pat[2] if pat else 0}

    def _forecast_path(self, price: float, p_up: float, sigma: float, an: dict | None) -> dict:
        """Como o gráfico deve estar em cada passo até o fim do prazo.

        Centro: mistura a deriva coerente com a probabilidade do conjunto e o caminho médio dos
        trechos parecidos do histórico. Faixas: mistura a volatilidade recente com a dispersão
        real desses trechos, com largura calibrada pelo acerto das faixas anteriores."""
        H = self.horizon
        drift_total = sigma * math.sqrt(H) * NORMAL.inv_cdf(p_up)
        steps = np.arange(1, H + 1, dtype=float)
        center = drift_total * steps / H
        spread = sigma * np.sqrt(steps)
        scenarios = []
        if an is not None and an["paths"].shape[1] == H:
            w = an["weights"]
            paths = an["paths"]
            amean = (paths * w[:, None]).sum(axis=0)
            astd = np.sqrt(((paths - amean) ** 2 * w[:, None]).sum(axis=0))
            # mantém o ponto final coerente com a probabilidade do conjunto e usa o formato do caminho dos trechos parecidos
            center = center + 0.7 * (amean - amean[-1] * steps / H)
            spread = np.sqrt(0.5 * spread ** 2 + 0.5 * astd ** 2)
            # 3 cenários: os trechos mais parecidos, alinhados ao centro previsto no fim
            for j in an["order"][:3]:
                pth = paths[j] + (center[-1] - paths[j][-1]) * 0.5 * steps / H
                scenarios.append([float(price * math.exp(v)) for v in pth])
            hi_rel = float((np.maximum.accumulate(paths, axis=1)[:, -1] * w).sum())
            lo_rel = float((np.minimum.accumulate(paths, axis=1)[:, -1] * w).sum())
        else:
            hi_rel = float(center[-1] + 0.8 * spread[-1])
            lo_rel = float(center[-1] - 0.8 * spread[-1])
        spread = spread * self.band_scale
        z80, z50 = 1.2816, 0.6745
        step = self._tick_interval()
        last_epoch = int(self.epochs[-1])
        path = []
        for i in range(H):
            c, s = float(center[i]), float(spread[i])
            path.append({"epoch": int(last_epoch + round(step * (i + 1))), "value": price * math.exp(c),
                         "low": price * math.exp(c - z80 * s), "high": price * math.exp(c + z80 * s),
                         "q25": price * math.exp(c - z50 * s), "q75": price * math.exp(c + z50 * s)})
        end = path[-1]
        target = {"epoch": end["epoch"], "median": end["value"], "low": end["low"], "high": end["high"],
                  "q25": end["q25"], "q75": end["q75"], "change": end["value"] / price - 1,
                  "exp_high": price * math.exp(max(hi_rel, float(center[-1]))),
                  "exp_low": price * math.exp(min(lo_rel, float(center[-1])))}
        return {"path": path, "target": target,
                "scenarios": [[{"epoch": path[i]["epoch"], "value": v} for i, v in enumerate(sc)] for sc in scenarios]}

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
            if p.median:
                inside = p.low <= price <= p.high
                self.price_err.append((abs(price - p.median), abs(price - p.price), inside))
                self.band_scale = min(4.0, max(0.25, self.band_scale * math.exp(0.02 * ((0.0 if inside else 1.0) - 0.2))))
            if price == p.price:
                continue  # empate: não ensina nada
            up = price > p.price
            for m, prob in p.probs.items():
                self.scores[m].add(prob, up)
                loss = -math.log(prob if up else 1 - prob)
                self.weights[m] *= math.exp(-self.eta * (loss - math.log(2)) / 10)
            s = sum(self.weights.values())
            self.weights = {m: max(w / s, 0.005) for m, w in self.weights.items()}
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
        live = self.live if self.live and self.live.get("epoch", 0) > pred.get("epoch", 0) else None
        if live:
            pred = live
        methods = [{"id": m, "label": label, "group": M.METHODS[m][1], "p_up": (pred.get("probs") or {}).get(m),
                    "weight": self.weights[m], **self.scores[m].view()} for m, label in METHODS.items()]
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
            "target": pred.get("target"),
            "scenarios": pred.get("scenarios", []),
            "price_stats": self.price_stats(),
            "neighbors": pred.get("neighbors", 0),
            "methods": methods,
            "context": self.context,
            "timeframe": "velas" if self.bars_mode else "ticks",
            "ensemble": self.scores["conjunto"].view(),
            "digits": self.digits(),
            "recent": [{"epoch": e, "quote": q} for e, q in list(zip(self.epochs, self.prices))[-recent:]]
                      + ([{"epoch": live["epoch"], "quote": live["price"]}] if live else []),
            "live": bool(live),
            "results": list(self.results)[-120:],
        }
