import asyncio

import pytest

from bot.recovery import RecoveryState, compare, next_stake, replay, update
from bot.trader import Trader, TraderConfig
from tests.test_trader import FakeEngine, run_trader


def test_martingale_short_recovers_then_resets_and_respects_cap():
    st = RecoveryState()
    assert next_stake("martingale_curto", 1, st, 0.95, 2) == 1
    update("martingale_curto", st, -1, 2)
    s1 = next_stake("martingale_curto", 1, st, 0.95, 2)
    assert 2.0 < s1 <= 4.0  # recupera 1 + lucro de uma base
    update("martingale_curto", st, -s1, 2)
    assert next_stake("martingale_curto", 1, st, 0.95, 2) == 4.0  # teto de 4x
    update("martingale_curto", st, -4.0, 2)
    assert st.debt == 0 and st.cycles_lost == 1  # passou do limite: aceita a perda
    assert next_stake("martingale_curto", 1, st, 0.95, 2) == 1


def test_soros_only_risks_won_money():
    st = RecoveryState()
    update("soros", st, 0.95, 2)
    assert next_stake("soros", 1, st, 0.95, 2) == 1.95
    update("soros", st, -1.95, 2)
    assert next_stake("soros", 1, st, 0.95, 2) == 1


def test_partial_spreads_loss_with_2x_cap():
    st = RecoveryState()
    update("parcial", st, -1, 2)
    s = next_stake("parcial", 1, st, 0.95, 2)
    assert 1 < s < 1.5
    st.debt = 50
    assert next_stake("parcial", 1, st, 0.95, 2) == 2.0


def test_replay_never_passes_stop():
    r = replay([False] * 20, 1, 0.95, "martingale_curto", 3, stop_loss=5)
    assert r["profit"] >= -5 - 1e-9 and r["stopped"]
    assert [x["mode"] for x in compare([True, False] * 10, 1, 0.95)] == ["nenhuma", "soros", "martingale_curto", "parcial"]


def test_trader_recovery_increases_after_loss_and_obeys_stop():
    t, eng = run_trader([False, True, True], TraderConfig(stake=1, target=50, stop_loss=20, recovery="martingale_curto"), rounds=3)
    stakes = [p["price"] for p in eng.sent if "buy" in p]
    assert stakes[0] == 1 and stakes[1] > 2
    t, eng = run_trader([False] * 10, TraderConfig(stake=1, target=50, stop_loss=3, recovery="martingale_curto", recovery_levels=3), rounds=10)
    assert t.session.profit >= -3 - 1e-9


def test_invalid_recovery_rejected():
    t = Trader(FakeEngine([]))
    with pytest.raises(ValueError):
        t.validate(TraderConfig(stake=1, target=5, recovery="martingale_infinito"))
