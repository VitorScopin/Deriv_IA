"""Testes das correções da auditoria (Etapas 1 e 2)."""
import asyncio

import numpy as np

from bot.backtest import proof, run_backtest
from bot.predict.predictor import Predictor
from bot.trader import Session, Trader, TraderConfig
from tests.test_trader import FakeEngine


def _trader(profit=0.0, stop=5.0):
    t = Trader(FakeEngine([]))
    t.config = TraderConfig(stake=1.0, stop_loss=stop)
    t.session = Session(state="operando", profit=profit)
    return t


def test_stake_never_exceeds_remaining_stop():
    stake, _ = _trader(profit=-4.5)._risk_check(1.0)
    assert stake == 0.5
    stake, why = _trader(profit=-4.9)._risk_check(1.0)
    assert stake is None and "Stop" in why


def test_daily_loss_limit_counts_all_trades():
    t = _trader()
    t.engine.settings.daily_max_loss = 3.0
    import time
    now = int(time.time())
    t.engine.storage.upsert_trade("demo", "DOT1", {"contract_id": 1, "buy_price": 3, "profit": -2.8,
                                                   "sell_time": now, "purchase_time": now}, source="manual")
    stake, why = t._risk_check(1.0)
    assert stake is None and "diária" in why


def test_old_contract_settles_into_its_own_session():
    async def go():
        t = Trader(FakeEngine([True]))
        t.config = TraderConfig(stake=1.0, stop_loss=5, target=10)
        old = Session(state="aguardando", started_at=1)
        new = Session(state="operando", started_at=2)
        t.session = new
        await t._settle(1, "CALL", 0.6, {"buy_time": 1, "entry_epoch": 1, "entry_spot": 1}, old)
        return old, new
    old, new = asyncio.run(go())
    assert old.profit == 0.95 and new.profit == 0 and new.wins == 0


def test_start_refused_while_contract_open_and_pending_reconciled():
    async def go():
        eng = FakeEngine([True])
        t = Trader(eng)
        t.session.open_contract = {"contract_id": 9}
        try:
            await t.start(TraderConfig(stake=1, target=5))
            refused = False
        except RuntimeError:
            refused = True
        t.session = Session(state="preparando")
        eng.storage.add_open_contract(9, "demo", "DOT1", "R_100", 1.0, {"strategy": "x"})
        ok = await t._reconcile()
        return refused, ok, eng.storage.open_contracts("demo")
    refused, ok, left = asyncio.run(go())
    assert refused and ok and left == []


def test_no_duplicate_learning_after_restart():
    rng = np.random.default_rng(3)
    c = 100 * np.exp(np.cumsum(0.001 * rng.standard_normal(900)))
    rows = [(i, float(v)) for i, v in enumerate(c)]
    a = Predictor("R", horizon=5)
    a.warm_up(rows, train_last=500)
    total = a.scores["conjunto"].total
    b = Predictor("R", horizon=5)
    b.load_state(a.state())
    b.warm_up(rows, train_last=500)  # mesmos dados: não pode aprender de novo
    assert b.scores["conjunto"].total == total


def test_backtest_is_deterministic_and_follows_contract_rules():
    rng = np.random.default_rng(9)
    c = np.round(100 * np.exp(np.cumsum(0.001 * rng.standard_normal(1400))), 1)  # preços com empates
    rows = [(i, float(v)) for i, v in enumerate(c)]
    r1 = run_backtest(rows, symbol="R", profile="agressivo", horizon=5, bars_mode=False, warm=200)
    r2 = run_backtest(rows, symbol="R", profile="agressivo", horizon=5, bars_mode=False, warm=200)
    assert r1["profit"] == r2["profit"] and r1["trades"] == r2["trades"]
    for t in r1["last_trades"]:
        assert t["entry_epoch"] > t["signal_epoch"]  # entra no tick seguinte ao sinal
        assert t["exit_epoch"] - t["entry_epoch"] == 5
        if t["result"] == "empate":
            assert t["profit"] < 0  # empate perde
    assert r1["wins"] + r1["losses"] == r1["trades"]
    assert r1["calibration"]["n"] > 0 and "random" in r1


def test_proof_requires_beating_random():
    good = {"trades": 200, "profit": 20.0, "risk": {"p_value": 0.001, "folds_positive": 4}, "random": {"profit": 25.0}}
    assert not proof(good)["ok"]
    good["random"]["profit"] = -5.0
    assert proof(good)["ok"]


def test_real_mode_requires_proof_for_every_profile():
    t = Trader(FakeEngine([]))
    t.config = TraderConfig(profile="agressivo", mode="real")
    t._strengths.extend([0.01] * 100)
    sc = {"conjunto": type("S", (), {"total": 1000, "hits": 520})()}
    assert t.decide({"p_up": 0.8}, sc) is None
    t.config = TraderConfig(profile="agressivo", mode="demo")
    assert t.decide({"p_up": 0.8}, sc) is not None


def test_real_unproven_only_with_setting_confirmation_and_daily_limit():
    import pytest
    t = Trader(FakeEngine([]))
    s = t.engine.settings
    s.enable_real, s.real_max_order = True, 10
    cfg = TraderConfig(profile="agressivo", mode="real", stake=1, target=5, accept_unproven=True)
    with pytest.raises(ValueError):
        t.validate(cfg)  # opção desligada
    s.real_skip_proof = True
    with pytest.raises(ValueError):
        t.validate(cfg)  # sem limite diário
    s.daily_max_loss = 5
    with pytest.raises(ValueError):
        t.validate(TraderConfig(profile="agressivo", mode="real", stake=1, target=5, accept_unproven=True,
                                recovery="martingale_curto"))
    t.config = t.validate(cfg)
    t._strengths.extend([0.01] * 100)
    sc = {"conjunto": type("S", (), {"total": 1000, "hits": 520})()}
    assert t.decide({"p_up": 0.8}, sc) is not None  # liberado
    t.config = TraderConfig(profile="agressivo", mode="real", stake=1, target=5, accept_unproven=False)
    assert t.decide({"p_up": 0.8}, sc) is None  # sem a confirmação, continua exigindo prova
