import math
import random

import numpy as np

from bot.predict import Predictor
from bot.predict.indicators import bollinger_b, rsi
from bot.predict.patterns import pattern_forecast


def test_indicators_basic():
    up = np.linspace(1, 2, 100)
    assert rsi(up) == 100.0
    assert bollinger_b(up) > 0.9


def test_pattern_finds_repeating_cycle():
    # ciclo determinístico: o padrão sempre se repete
    r = np.tile([0.001, 0.002, -0.001, -0.002, 0.0015, -0.0005, 0.001, -0.002], 200).astype(float)
    p_up, path, k = pattern_forecast(r[:-3], window=16, horizon=1)
    assert k > 0
    assert (p_up > 0.5) == (r[-3] > 0)


def test_predictor_learns_on_predictable_series_and_stays_humble_on_noise():
    rng = random.Random(1)
    # série com tendência persistente em blocos: dá para aprender
    price, rows, drift = 100.0, [], 0.0006
    for i in range(3000):
        if i % 150 == 0:
            drift = -drift
        price *= math.exp(drift + rng.gauss(0, 0.0003))
        rows.append((i, price))
    p = Predictor("TEST", horizon=5)
    p.warm_up(rows, train_last=2500)
    assert p.scores["conjunto"].view()["accuracy"] > 0.6
    snap = p.snapshot()
    assert snap["ready"] and len(snap["path"]) == 5 and abs(sum(m["weight"] for m in snap["methods"]) - 1) < 1e-9

    # passeio aleatório puro: não deve "inventar" vantagem
    price, rows = 100.0, []
    for i in range(3000):
        price *= math.exp(rng.gauss(0, 0.0005))
        rows.append((i, price))
    q = Predictor("NOISE", horizon=5)
    q.warm_up(rows, train_last=2500)
    assert 0.44 < q.scores["conjunto"].view()["accuracy"] < 0.56


def test_state_roundtrip():
    p = Predictor("X")
    p.weights = {k: 1 / len(p.weights) for k in p.weights}
    p.coef[1] = 0.5
    q = Predictor("X")
    q.load_state(p.state())
    assert q.coef[1] == 0.5
