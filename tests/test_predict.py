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


def test_new_indicators_and_candle_patterns():
    from bot.predict import indicators as ind
    up = np.linspace(100, 120, 200)
    h, l = up + 0.5, up - 0.5
    adx_v, pdi, mdi = ind.adx(h, l, up)
    assert adx_v > 25 and pdi > mdi
    assert ind.parabolic_sar_side(h, l) == 1
    assert ind.linreg_slope_t(up) > 10
    assert ind.hurst(np.exp(np.cumsum(np.full(400, 0.001)) + np.random.default_rng(0).normal(0, 1e-5, 400))) > 0.6
    o = np.array([10, 10.5, 10.2, 9.8, 9.4]); c = np.array([10.5, 10.2, 9.8, 9.5, 10.0])
    hh, ll = np.maximum(o, c) + 0.05, np.minimum(o, c) - 0.05
    score, names = ind.candle_patterns(o, hh, ll, c)
    assert "engolfo de alta" in names and score > 0


def test_time_predictor_on_candles_learns_trend():
    rng = random.Random(5)
    price, rows, drift = 100.0, [], 0.002
    for i in range(2500):
        if i % 120 == 0:
            drift = -drift
        o = price
        price *= math.exp(drift + rng.gauss(0, 0.001))
        hi, lo = max(o, price) * 1.0005, min(o, price) * 0.9995
        rows.append((i * 60, price, (o, hi, lo)))
    p = Predictor("TEST", horizon=5, window=12, bars_mode=True)
    p.warm_up(rows, train_last=1500)
    snap = p.snapshot()
    assert snap["timeframe"] == "velas" and snap["path"][1]["epoch"] - snap["path"][0]["epoch"] == 60
    assert p.scores["conjunto"].view()["accuracy"] > 0.6
    assert {m["group"] for m in snap["methods"]} >= {"Tendência", "Osciladores", "Velas e níveis"}
    assert snap["context"]["regime"] in ("tendência", "lateral", "indefinido")


def test_old_state_with_fewer_methods_is_merged():
    q = Predictor("X")
    q.load_state({"weights": {"padroes": 0.5, "rsi": 0.5}, "coef": [0.0] * 3})
    assert abs(sum(q.weights.values()) - 1) < 1e-9 and "ichimoku" in q.weights


def test_peek_uses_forming_candle_without_changing_state():
    rng = random.Random(9)
    price, rows = 100.0, []
    for i in range(400):
        o = price
        price *= math.exp(rng.gauss(0, 0.001))
        rows.append((i * 60, price, (o, max(o, price), min(o, price))))
    p = Predictor("T", horizon=5, window=12, bars_mode=True, max_ticks=300)
    p.warm_up(rows, train_last=100)
    before = (list(p.prices), list(p.epochs), list(p.highs), p.count, len(p.pending))
    live = p.peek(400 * 60, price * 1.01, (price, price * 1.01, price))
    assert live is not None and live["epoch"] == 400 * 60
    assert (list(p.prices), list(p.epochs), list(p.highs), p.count, len(p.pending)) == before
    snap = p.snapshot()
    assert snap["live"] and snap["recent"][-1]["epoch"] == 400 * 60


def test_price_path_forecast_has_target_bands_and_calibrates():
    rng = random.Random(11)
    price, rows = 100.0, []
    for i in range(4000):
        price *= math.exp(rng.gauss(0, 0.0005))
        rows.append((i, price))
    p = Predictor("T", horizon=10)
    p.warm_up(rows, train_last=2500)
    snap = p.snapshot()
    tg = snap["target"]
    assert tg["low"] < tg["q25"] < tg["median"] < tg["q75"] < tg["high"]
    assert tg["exp_low"] <= tg["median"] <= tg["exp_high"]
    assert len(snap["path"]) == 10 and len(snap["scenarios"]) == 3
    st = snap["price_stats"]
    assert st["n"] >= 400 and 0.7 < st["coverage80"] < 0.9  # faixa de 80% acerta perto de 80%


def test_price_forecast_beats_standing_still_on_trend():
    rng = random.Random(4)
    price, rows, drift = 100.0, [], 0.0008
    for i in range(3500):
        if i % 300 == 0:
            drift = -drift
        price *= math.exp(drift + rng.gauss(0, 0.0003))
        rows.append((i, price))
    p = Predictor("T", horizon=5)
    p.warm_up(rows, train_last=2500)
    assert p.price_stats()["skill"] > 0.1  # erro menor que simplesmente repetir o último preço
