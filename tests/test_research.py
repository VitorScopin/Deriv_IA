import math

import numpy as np

from bot.backtest import run_backtest
from bot.predict import stats_models as sm
from bot.predict.factors import N_FACTORS, factors
from bot.predict.predictor import Predictor
from bot.predict.trees import TreeModel
from bot.trader import PROFILES


def _walk(n, drift=0.0, seed=1):
    rng = np.random.default_rng(seed)
    return 100 * np.exp(np.cumsum(drift + 0.001 * rng.standard_normal(n)))


def test_factors_shape_and_finite():
    c = _walk(200)
    o, h, l = c * 0.999, c * 1.001, c * 0.998
    f = factors(o, h, l, c)
    assert len(f) == N_FACTORS
    assert all(math.isfinite(v) for v in f)


def test_stats_models_follow_trend():
    c = _walk(300, drift=0.002)
    for path in (sm.theta(c, 5), sm.holt(c, 5), sm.ar(c, 5)[0]):
        assert len(path) == 5
    assert sm.theta(c, 5)[-1] > 0 and sm.holt(c, 5)[-1] > 0


def test_tree_learns_and_flags_out_of_distribution():
    rng = np.random.default_rng(0)
    t = TreeModel(min_samples=400, retrain_every=400, background=False)
    for _ in range(800):
        x = rng.standard_normal(4)
        t.add(list(x), x[0] > 0)
    p_hi, di, ood = t.predict([2.0, 0, 0, 0])
    p_lo, _, _ = t.predict([-2.0, 0, 0, 0])
    assert p_hi > 0.7 and p_lo < 0.3 and di is not None and not ood
    assert t.predict([40.0, 40, 40, 40])[2]


def test_predictor_has_new_methods_and_meta():
    c = _walk(1500, seed=3)
    pr = Predictor("R_100", horizon=5)
    pr.warm_up([(i, float(v)) for i, v in enumerate(c)], train_last=600)
    s = pr.snapshot()
    ids = {m["id"] for m in s["methods"]}
    assert {"theta", "holt", "ar", "arvores"} <= ids
    assert 0 < s["meta"] < 1 and 0 < s["p_cal"] < 1
    assert pr.meta_n > 100
    st = pr.state()
    pr2 = Predictor("R_100", horizon=5)
    pr2.load_state(st)
    assert pr2.meta_coef == pr.meta_coef and pr2.platt == pr.platt


def test_backtest_runs_all_profiles():
    c = _walk(1500, seed=5)
    rows = [(i, float(v)) for i, v in enumerate(c)]
    for prof in PROFILES:
        r = run_backtest(rows, symbol="R_100", profile=prof, horizon=5, bars_mode=False, warm=200)
        assert r["wins"] + r["losses"] <= r["trades"] and r["predictions"] > 0
    agg = run_backtest(rows, symbol="R_100", profile="agressivo", horizon=5, bars_mode=False, warm=200)
    assert agg["trades"] > 0 and agg["equity"][-1]["value"] == agg["profit"]
