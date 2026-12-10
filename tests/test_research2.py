import numpy as np

from bot.predict.drift import Adwin
from bot.predict.predictor import Predictor
from bot.predict.regime_hmm import VolHMM
from bot.risk import digit_test, kelly, metrics
from bot.trader import PROFILES, Trader


def test_adwin_detects_change_and_stays_quiet_when_stable():
    rng = np.random.default_rng(1)
    a = Adwin()
    assert not any(a.add(float(rng.random() < 0.5)) for _ in range(1500))
    hits = [a.add(float(rng.random() < 0.85)) for _ in range(800)]
    assert any(hits) and a.changes >= 1


def test_hmm_separates_calm_and_agitated():
    rng = np.random.default_rng(2)
    r = np.concatenate([0.001 * rng.standard_normal(1000), 0.005 * rng.standard_normal(300)])
    h = VolHMM(refit_every=1)
    p = h.update(r)
    assert h.var[1] > 5 * h.var[0] and p > 0.8
    h.refit_every = 10 ** 6  # só filtra, sem reajustar
    assert h.update(0.001 * rng.standard_normal(1300)) < 0.5
    assert VolHMM(refit_every=1).update(0.001 * rng.standard_normal(1300)) < 0.5


def test_risk_metrics_and_kelly():
    assert kelly(0.5, 0.95) == 0.0 and kelly(0.6, 1.0) > 0.19
    profits = [0.95, -1, 0.95, 0.95, -1, -1, -1, 0.95] * 5
    m = metrics(profits, [1] * len(profits), breakeven=1 / 1.95)
    assert m["max_loss_streak"] == 3 and len(m["folds"]) == 4 and 0 < m["p_value"] <= 1
    assert abs(m["profit_factor"] - (0.95 * 20) / 20) < 1e-9


def test_digit_test_flags_bias():
    assert digit_test([100] * 10)["p_value"] > 0.9
    assert digit_test([300] + [100] * 9)["p_value"] < 0.001


def test_trader_waits_after_drift():
    t = Trader(type("E", (), {})())
    t.config.profile = "moderado"
    t.proof = {"ok": True}
    t._strengths.extend([0.01] * 100)
    sc = {"conjunto": type("S", (), {"total": 1000, "hits": 520})()}
    pred = {"p_up": 0.7, "since_drift": 5}
    assert t.decide(pred, sc) is None and "mudou" in t.signal["reason"]
    pred["since_drift"] = PROFILES["moderado"].drift_wait
    assert t.decide(pred, sc) is not None


def test_predictor_context_has_new_fields():
    rng = np.random.default_rng(4)
    c = 100 * np.exp(np.cumsum(0.001 * rng.standard_normal(900)))
    pr = Predictor("R_100", horizon=5)
    pr.warm_up([(i, float(v)) for i, v in enumerate(c)], train_last=400)
    s = pr.snapshot()
    assert s["context"]["volatilidade"] in ("calmo", "agitado")
    assert "mudancas" in s["context"] and "p_value" in s["digits"]["test"]
