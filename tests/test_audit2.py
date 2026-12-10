"""Auditoria 2: cada teste reproduz um defeito encontrado e garante a correção."""
import asyncio

import numpy as np

from bot.backtest import run_backtest
from bot.config import Settings
from bot.engine import Engine
from bot.predict.predictor import METHODS, Predictor
from bot.storage import Storage
from bot.trader import Session, Trader, TraderConfig
from tests.test_trader import FakeEngine, FakePredictor


def _walk(n, seed=1):
    rng = np.random.default_rng(seed)
    return 100 + np.cumsum(rng.normal(0, 0.05, n))


def _make_prejudicial(pred, names):
    for m in names:  # muito ganho NEGATIVO de log-loss, com amostra grande
        pred.skill[m] = [-0.2 * 1000, 0.05 * 1000, 1000]


def test_all_methods_prejudicial_abstains_instead_of_fake_99pct_down():
    pred = Predictor("R_100", horizon=5)
    xs = _walk(400)
    for i, q in enumerate(xs[:-1]):
        pred.on_tick(i, float(q), predict=False)
    _make_prejudicial(pred, list(METHODS))
    p = pred.on_tick(1000, float(xs[-1]))
    # antes: média de lista vazia virava 0 e o recorte dava p_up = 1% (DESCE com 99%)
    assert p["abstain"] and p["p_up"] == 0.5 and p["p_cal"] == 0.5
    assert abs(p["p_win_call"] - p["p_win_put"]) < 1e-12
    snap = pred.snapshot()
    assert snap["direction"] is None and snap["abstain"]


def test_abstain_blocks_robot_and_ledger():
    eng = FakeEngine([])
    t = Trader(eng)
    t.config = TraderConfig(stake=1, target=5, profile="agressivo")
    assert t.decide({"p_up": 0.5, "abstain": True, "p_win_call": 0.5, "p_win_put": 0.5}, FakePredictor().scores) is None
    assert "absteve" in t.signal["reason"]


def test_duplicate_and_out_of_order_ticks_are_ignored():
    pred = Predictor("R_100", horizon=5)
    pred.on_tick(10, 1.0, predict=False)
    pred.on_tick(10, 1.0, predict=False)  # repetido
    pred.on_tick(9, 0.9, predict=False)  # fora de ordem
    assert list(pred.epochs) == [10] and pred.count == 1
    e = Engine(Settings(symbols=["R_100"]), Storage(":memory:"))
    tick = {"msg_type": "tick", "tick": {"symbol": "R_100", "epoch": 50, "quote": 1.0}}
    e._on_message(tick)
    e._on_message(tick)
    assert e.dup_ticks == 1 and len(e.storage.recent_ticks("R_100")) == 1


def test_stale_prediction_is_discarded():
    eng = FakeEngine([])
    t = Trader(eng)
    t.config = TraderConfig(stake=1, target=5)
    eng.last_tick = {"R_100": {"epoch": 1003, "quote": 1.0}}
    assert "atrasada" in t.signal_age(1000, None)  # o mercado já andou 3 s
    assert t.signal_age(1003, None) is None
    assert t.signal_age(1000, ("R_100", 60, 1)) is None  # por tempo: tolera 5 s
    assert t.signal_age(990, ("R_100", 60, 1))


def test_direction_follows_win_chance_not_raw_p_up():
    eng = FakeEngine([])
    t = Trader(eng)
    t.config = TraderConfig(stake=1, target=5, profile="agressivo")
    t._strengths.extend(abs(r["p_up"] - 0.5) for r in FakePredictor().results)
    # bruta diz SOBE 52%, mas a calibrada diz que DESCE ganha mais: a força fica negativa, não entra
    out = t.decide({"p_up": 0.52, "p_win_call": 0.47, "p_win_put": 0.51}, FakePredictor().scores)
    assert out is None and t.signal["direction"] == "DESCE"


def test_backtest_calibration_uses_contract_rules_and_win_chance():
    xs = _walk(900, seed=3)
    rows = [(i, float(q)) for i, q in enumerate(xs)]
    r = run_backtest(rows, symbol="R_100", profile="agressivo", horizon=5, bars_mode=False, warm=300)
    cal = r["calibration"]
    assert cal["n"] > 100
    # chance de ganhar pode ficar abaixo de 50% (empate perde): as faixas cobrem isso
    assert sum(b["n"] for b in cal["bins"]) == cal["n"]


def test_reconcile_skips_other_account_and_waits_for_open_contract():
    class Eng(FakeEngine):
        polls = 0

        async def request(self, p):
            if "proposal_open_contract" in p:
                Eng.polls += 1
                sold = Eng.polls >= 2
                return {"proposal_open_contract": {"is_sold": int(sold), "status": "won" if sold else "open", "profit": 0.9}}
            return await super().request(p)

    async def go():
        import bot.trader as mod
        orig = mod.asyncio.sleep

        async def fast(s):
            await orig(0)
        mod.asyncio.sleep = fast
        try:
            eng = Eng([])
            eng.storage.add_open_contract(7, "demo", "OUTRA", "R_100", 1, {})
            eng.storage.add_open_contract(8, "demo", "DOT1", "R_100", 1, {})
            t = Trader(eng)
            t.config = TraderConfig(stake=1, target=5)
            t.session = Session(state="preparando", started_at=1)
            ok = await t._reconcile()
            return ok, eng.storage.open_contracts("demo")
        finally:
            mod.asyncio.sleep = orig
    ok, left = asyncio.run(go())
    assert ok and [c["contract_id"] for c in left] == [7]  # o da outra conta fica para depois, sem travar


def test_worse_live_quote_blocks_purchase():
    class Eng(FakeEngine):
        async def request(self, p):
            if "proposal" in p and "contract_id" not in p:
                self.sent.append(p)  # paga só 70%: empate em 58,8%
                return {"proposal": {"id": "pid", "ask_price": p["amount"], "payout": round(p["amount"] * 1.70, 2)}}
            return await super().request(p)

    async def go():
        eng = Eng([])
        t = Trader(eng)
        t.config = TraderConfig(stake=1, target=5, stop_loss=5, profile="agressivo")
        t.session = Session(state="operando", started_at=1)
        t.signal = {"p_win": 0.55}
        await t._consider({"p_up": 0.6}, ("CALL", 0.6, 0.99))
        return t, eng
    t, eng = asyncio.run(go())
    assert not any("buy" in p for p in eng.sent) and "pior" in t.signal["reason"]


def test_browsing_symbols_does_not_accumulate_forever():
    async def go():
        e = Engine(Settings(symbols=["R_100"]), Storage(":memory:"))
        e._task = asyncio.ensure_future(asyncio.sleep(60))  # finge motor ligado, sem conexão
        for s in ["R_10", "R_25", "R_50", "R_75", "1HZ100V"]:
            await e.watch(s)
        e._task.cancel()
        return e.symbols
    syms = asyncio.run(go())
    assert len(syms) == Engine.MAX_SYMBOLS and syms[-1] == "1HZ100V"


def test_engine_error_stops_idle_robot():
    async def go():
        eng = FakeEngine([])
        t = Trader(eng)
        t.config = TraderConfig(stake=1, target=5)
        t.session = Session(state="operando", started_at=1)
        t.on_connection("erro", "token recusado")
        await asyncio.sleep(0.05)
        return t
    t = asyncio.run(go())
    assert t.session.state == "erro"


def test_no_proof_button_skips_ledger_gate_in_any_profile_but_keeps_ev_filter():
    eng = FakeEngine([])
    eng.settings.real_skip_proof, eng.settings.daily_max_loss = True, 20
    t = Trader(eng)
    t.enforce_proof = True
    t._strengths.extend(abs(r["p_up"] - 0.5) for r in FakePredictor().results)
    pred = {"p_up": 0.6, "p_win_call": 0.58, "p_win_put": 0.40}
    t.config = TraderConfig(stake=1, target=5, profile="conservador", mode="real", accept_unproven=False)
    assert t.decide(pred, FakePredictor().scores) is None and "Livro" in t.signal["reason"]
    t.config = TraderConfig(stake=1, target=5, profile="conservador", mode="real", accept_unproven=True)
    assert t.decide(pred, FakePredictor().scores) is not None
    weak = {"p_up": 0.6, "p_win_call": 0.50, "p_win_put": 0.40}  # abaixo do empate de 51,3%: nunca entra
    assert t.decide(weak, FakePredictor().scores) is None


def test_old_bad_payout_does_not_lock_the_robot_forever():
    import time as _t
    eng = FakeEngine([])
    for _ in range(5):  # cotações antigas muito ruins (paga 40%)
        eng.storage.add_quote("R_100", "CALL", "ticks", 1.0, 1.40, 10, None)
    eng.payout_for = lambda sym, label, d=None: (eng.storage.payout_ratio(sym, label)["median"], "mediana")
    t = Trader(eng)
    t.config = TraderConfig(stake=1, target=5, profile="agressivo")
    t._strengths.extend(abs(r["p_up"] - 0.5) for r in FakePredictor().results)
    pred = {"p_up": 0.6, "p_win_call": 0.55, "p_win_put": 0.40}
    assert t.decide(pred, FakePredictor().scores) is not None and t.signal.get("probe")  # confere a cotação
    t._quote_at[t._quote_key("CALL")] = _t.monotonic()  # acabou de cotar e continuou ruim: espera
    assert t.decide(pred, FakePredictor().scores) is None and "Sem oportunidade" in t.signal["reason"]


def test_shadow_strengths_from_abstention_do_not_inflate_minimum():
    eng = FakeEngine([])
    # enquanto a IA se absteve, o conjunto sombra dava 98%/2%: isso não pode virar o "mínimo" de força
    eng.pred.results = [{"p_up": 0.02, "exposed": None} for _ in range(300)] + \
                       [{"p_up": 0.5 + (i % 40) / 1000, "exposed": 0.5 + (i % 40) / 1000} for i in range(100)]
    t = Trader(eng)
    t.config = TraderConfig(stake=1, target=5, profile="agressivo")
    t.session = Session(state="operando", started_at=1)
    async def go():
        t.on_prediction("R_100", {"p_up": 0.45, "p_win_call": 0.30, "p_win_put": 0.53, "epoch": 1000}, None, None)
        await asyncio.sleep(0)
    asyncio.run(go())
    assert t.signal["need"] is not None and t.signal["need"] < 0.6


def test_strength_uses_calibrated_chance_not_raw_extremes():
    eng = FakeEngine([])
    t = Trader(eng)
    t.config = TraderConfig(stake=1, target=5, profile="agressivo")
    t._strengths.extend([0.01] * 100)
    t.decide({"p_up": 0.95, "p_cal": 0.52, "p_win_call": 0.52, "p_win_put": 0.48}, FakePredictor().scores)
    assert t.signal["p"] == 0.52  # o bruto de 95% não aparece como força
