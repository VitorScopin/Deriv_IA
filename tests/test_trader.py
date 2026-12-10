import asyncio

import pytest

from bot.config import Settings
from bot.predict.predictor import Score
from bot.storage import Storage
from bot.trader import Trader, TraderConfig


class FakePredictor:
    horizon = 5

    def __init__(self, total=1000, hits=600):
        self.scores = {"conjunto": Score(total, hits, 0.0)}
        # sinais recentes entre 50% e 54%: 53% já é forte, 51% é fraco
        self.results = [{"p_up": 0.5 + (i % 40) / 1000, "exposed": 0.5 + (i % 40) / 1000} for i in range(200)]


class FakeEngine:
    def __init__(self, outcomes):
        self.settings = Settings(enable_real=False)
        self.storage = Storage(":memory:")
        self.account = "DOT1"
        self.mode = "demo"
        self.state = "coletando"
        self.running = True
        self.symbols = ["R_100"]
        self.outcomes = list(outcomes)
        self.sent = []
        self.pred = FakePredictor()
        self.n = 0
        self.last_tick = {"R_100": {"epoch": 1000, "quote": 1234.5}}
        self.time_predictors = {}

    @staticmethod
    def time_key(symbol, minutes):
        return symbol, 60, minutes

    async def ensure_time_predictor(self, symbol, g, h):
        self.time_predictors[(symbol, g, h)] = FakePredictor(hits=self.pred.scores["conjunto"].hits)
        return self.time_predictors[(symbol, g, h)]

    def predictor(self, symbol):
        return self.pred

    async def watch(self, symbol):
        pass

    async def request(self, p):
        self.sent.append(p)
        if "balance" in p:
            return {"balance": {"currency": "USD", "balance": 10000}}
        if "proposal" in p and "contract_id" not in p:
            return {"proposal": {"id": "pid", "ask_price": p["amount"], "payout": round(p["amount"] * 1.95, 2)}}
        if "buy" in p:
            self.n += 1
            self.last_price = p["price"]
            return {"buy": {"contract_id": self.n, "buy_price": p["price"]}}
        if "proposal_open_contract" in p:
            win = self.outcomes.pop(0)
            stake = getattr(self, "last_price", 1.0)
            return {"proposal_open_contract": {"is_sold": 1, "status": "won" if win else "lost",
                                               "profit": round(stake * 0.95, 2) if win else -stake, "buy_price": stake,
                                               "entry_spot": 1234.5, "entry_tick_time": 1001,
                                               "exit_tick": 1235.0 if win else 1234.0, "exit_tick_time": 1011}}
        return {}


def run_trader(outcomes, cfg, p_up=0.8, rounds=20, key=None, hits=600):
    async def scenario():
        eng = FakeEngine(outcomes)
        eng.pred = FakePredictor(hits=hits)
        t = Trader(eng)
        t.enforce_proof = False  # a prova por backtest tem teste próprio
        await t.start(cfg)
        await asyncio.sleep(0.6)  # _wait_ready
        for _ in range(rounds):
            if t.session.state != "operando":
                break
            t._last_trade = 0
            t.on_prediction("R_100", {"p_up": p_up}, key)
            for _ in range(40):
                await asyncio.sleep(0.05)
                if not t._busy:
                    break
        return t, eng

    import bot.trader as mod
    orig = asyncio.sleep

    async def fast_sleep(s):  # o robô espera 1 s entre consultas; aqui acelera
        await orig(min(s, 0.01) if s >= 1 else s)

    mod.asyncio.sleep = fast_sleep
    try:
        return asyncio.run(scenario())
    finally:
        mod.asyncio.sleep = orig


def test_stops_at_target():
    t, eng = run_trader([True] * 20, TraderConfig(profile="moderado", stake=1, target=2.5, stop_loss=10))
    assert t.session.state == "meta" and t.session.wins == 3 and t.session.profit >= 2.5
    assert len(eng.storage.recent_trades()) == 3


def test_stops_on_loss_streak_and_never_martingale():
    t, eng = run_trader([False] * 20, TraderConfig(profile="moderado", stake=1, target=50, stop_loss=100))
    assert t.session.state == "stop" and t.session.losses == 5
    stakes = [p["amount"] for p in eng.sent if "proposal" in p and "amount" in p]
    assert set(stakes) == {1}


def test_stop_loss():
    t, _ = run_trader([False] * 20, TraderConfig(profile="agressivo", stake=1, target=50, stop_loss=3), p_up=0.54)
    assert t.session.state == "stop" and t.session.profit <= -3


def test_weak_signal_does_not_trade():
    t, eng = run_trader([True] * 5, TraderConfig(profile="moderado", stake=1, target=5), p_up=0.51, rounds=3)
    assert t.session.trades == 0 and not any("buy" in p for p in eng.sent)
    assert "fraco" in t.signal["reason"]


def test_relative_signal_trades_even_when_ai_is_lukewarm():
    # 53,8% é um sinal "morno" em termos absolutos, mas está entre os mais fortes que a IA deu
    t, eng = run_trader([True] * 5, TraderConfig(profile="moderado", stake=1, target=1.5), p_up=0.538, rounds=5)
    assert t.session.trades >= 1


def test_conservative_requires_beating_payout_breakeven():
    # acerto 50% < empate 51,3%: conservador não entra mesmo com sinal forte
    async def noop():
        pass
    t, eng = run_trader([True] * 5, TraderConfig(profile="conservador", stake=1, target=5), p_up=0.6, rounds=3,
                        hits=500)
    assert t.session.trades == 0 and "empate" in t.signal["reason"]


def test_real_mode_blocked_by_default():
    t = Trader(FakeEngine([]))
    with pytest.raises(ValueError):
        t.validate(TraderConfig(mode="real", stake=1, target=5))


def test_time_duration_trades_in_minutes_and_report():
    key = ("R_100", 60, 5)
    t, eng = run_trader([True, False, True, True], TraderConfig(profile="moderado", stake=1, target=1.8, stop_loss=10, duration=5), key=key)
    props = [p for p in eng.sent if "proposal" in p and "amount" in p]
    assert props and all(p["duration"] == 5 and p["duration_unit"] == "m" for p in props)
    assert t.session.state == "meta"
    rep = t.last_report
    assert rep and rep["id"] and rep["summary"]["trades"] == 4 and rep["summary"]["wins"] == 3
    assert rep["summary"]["max_drawdown"] == 1.0 and rep["config"]["duration_label"] == "5 min"
    tr = rep["trades"][0]
    assert tr["entry_epoch"] == 1001 and tr["exit_epoch"] == 1011 and tr["exit_spot"] == 1235.0
    assert eng.storage.get_session(rep["id"])["summary"]["profit"] == rep["summary"]["profit"]


def test_tick_predictions_ignored_in_time_mode():
    t, eng = run_trader([True] * 3, TraderConfig(profile="moderado", stake=1, target=2, duration=5), rounds=3, key=None)
    assert t.session.trades == 0


def test_proof_gate_blocks_until_backtest_proves_edge():
    t = Trader(FakeEngine([]))
    t.config = TraderConfig(profile="moderado")
    t._strengths.extend([0.01] * 100)
    sc = {"conjunto": FakePredictor(hits=600).scores["conjunto"]}
    assert t.decide({"p_up": 0.8}, sc) is None and "backtest" in t.signal["reason"]
    t.proof = {"ok": False, "p_value": 0.4, "folds_positive": 2}
    assert t.decide({"p_up": 0.8}, sc) is None and "Sem vantagem" in t.signal["reason"]
    t.proof = {"ok": True}
    assert t.decide({"p_up": 0.8}, sc) is not None
    t.config = TraderConfig(profile="agressivo")
    t.proof = None
    assert t.decide({"p_up": 0.8}, sc) is not None


def test_proof_rules():
    from bot.backtest import proof
    good = {"trades": 200, "profit": 20.0, "win_rate": 0.6,
            "risk": {"p_value": 0.001, "folds_positive": 4}}
    assert proof(good)["ok"]
    assert not proof(good, tests=100)["ok"]  # correção por testar muitas combinações
    assert not proof({**good, "risk": {"p_value": 0.001, "folds_positive": 2}})["ok"]
    assert not proof({**good, "trades": 10})["ok"]
