"""Forex: prazos aceitos pela Deriv, mercado fechado e recusa de cotação sem derrubar o robô."""
import asyncio

from bot.config import Settings
from bot.deriv_ws import DerivError
from bot.engine import Engine, can_close, parse_rise_fall_limits
from bot.storage import Storage
from bot.trader import Session, Trader, TraderConfig, allowed_durations, duration_problem
from tests.test_bot import FakeWS
from tests.test_trader import FakeEngine

# formato das linhas de contracts_for (Sobe/Desce = CALL/PUT, barrier_category euro_atm)
FOREX_ROWS = [
    {"contract_type": "CALL", "barrier_category": "euro_atm", "expiry_type": "intraday", "start_type": "spot",
     "min_contract_duration": "15m", "max_contract_duration": "1d"},
    {"contract_type": "PUT", "barrier_category": "euro_atm", "expiry_type": "intraday", "start_type": "spot",
     "min_contract_duration": "15m", "max_contract_duration": "1d"},
    {"contract_type": "CALL", "barrier_category": "euro_atm", "expiry_type": "daily", "start_type": "spot",
     "min_contract_duration": "1d", "max_contract_duration": "365d"},
    {"contract_type": "CALL", "barrier_category": "euro_non_atm", "expiry_type": "intraday",  # Maior/Menor: ignora
     "min_contract_duration": "1m", "max_contract_duration": "1d"},
]
SYNTH_ROWS = [
    {"contract_type": "CALL", "barrier_category": "euro_atm", "min_contract_duration": "1t", "max_contract_duration": "10t"},
    {"contract_type": "CALL", "barrier_category": "euro_atm", "min_contract_duration": "15s", "max_contract_duration": "1d"},
]


def test_limits_parse_forex_without_ticks():
    lim = parse_rise_fall_limits(FOREX_ROWS)
    assert lim["ticks"] is None and lim["min_s"] == 900
    assert allowed_durations(lim) == [15, 30, 60]
    why = duration_problem(lim, 0)
    assert "ticks" in why and "15 min" in why
    assert duration_problem(lim, 5) and duration_problem(lim, 15) is None


def test_limits_parse_synthetic_accepts_everything():
    lim = parse_rise_fall_limits(SYNTH_ROWS)
    assert allowed_durations(lim) == [0, 1, 2, 3, 5, 10, 15, 30, 60]
    assert duration_problem(None, 0) is None  # sem consulta não bloqueia


def test_proposal_refused_does_not_stop_robot():
    class Refusing(FakeEngine):
        async def request(self, p):
            if "proposal" in p and "contract_id" not in p:
                self.sent.append(p)
                raise DerivError("MarketIsClosed", "This market is presently closed.")
            return await super().request(p)

    async def go():
        eng = Refusing([])
        t = Trader(eng)
        t.config = TraderConfig(symbol="frxEURUSD", stake=1, target=5, stop_loss=5, duration=15, profile="agressivo")
        t.session = Session(state="operando", started_at=1)
        await t._consider({"p_up": 0.8}, ("CALL", 0.8, 0.99))
        return t, eng
    t, eng = asyncio.run(go())
    assert t.session.state == "operando"
    assert "fechado" in t.signal["reason"] and not any("buy" in p for p in eng.sent)


def test_trader_refuses_tick_duration_on_forex_with_clear_reason():
    class ForexEngine(FakeEngine):
        async def contract_limits(self, symbol):
            return parse_rise_fall_limits(FOREX_ROWS)

    async def go():
        eng = ForexEngine([])
        eng.symbols = ["frxEURUSD"]
        t = Trader(eng)
        await t.start(TraderConfig(symbol="frxEURUSD", stake=1, target=5, duration=0))
        for _ in range(20):
            await asyncio.sleep(0.6)
            if not t.active:
                break
        return t
    t = asyncio.run(go())
    assert t.session.state == "erro" and "ticks" in t.session.reason and "15 min" in t.session.reason


class ClosedForexWS(FakeWS):
    async def request(self, p):
        if p.get("ticks", "").startswith("frx"):
            self.sent.append(p)
            raise DerivError("MarketIsClosed", "This market is presently closed.")
        return await super().request(p)


def test_closed_forex_does_not_break_connection():
    async def scenario():
        FakeWS.instances.clear()

        async def url(mode, settings):
            return "wss://fake", "DOT1"

        e = Engine(Settings(symbols=["R_100", "frxEURUSD"], sync_interval=0.05), Storage(":memory:"),
                   ws_factory=ClosedForexWS, url_provider=url)
        e.start("demo")
        for _ in range(50):
            await asyncio.sleep(0.02)
            if e.state == "coletando":
                break
        await asyncio.sleep(0.2)
        st = e.status()
        await e.stop()
        return st
    st = asyncio.run(scenario())
    assert st["state"] == "coletando" and st["reconnects"] == 0
    assert "fechado" in st["symbol_issues"]["frxEURUSD"] and st["live"] == ["R_100"]


def test_only_market_hours_symbols_can_go_quiet():
    assert can_close("frxEURUSD") and not can_close("R_100") and not can_close("1HZ100V")


def test_silent_forex_is_marked_closed_but_silent_synthetic_reconnects():
    import pytest

    async def go():
        e = Engine(Settings(symbols=["frxEURUSD", "R_100"]), Storage(":memory:"))
        ws = FakeWS("wss://fake", e._on_message)
        e.live = {"frxEURUSD", "R_100"}
        await e._handle_silent(ws, ["frxEURUSD"])
        assert e.live == {"R_100"} and "fechado" in e.symbol_issues["frxEURUSD"]
        with pytest.raises(ConnectionError):
            await e._handle_silent(ws, ["R_100"])
    asyncio.run(go())


def _decide(practice, mode="demo"):
    from tests.test_trader import FakePredictor
    eng = FakeEngine([])
    t = Trader(eng)
    t.enforce_proof = True
    t.config = TraderConfig(stake=1, target=5, profile="agressivo", practice=practice, mode=mode)
    t.session = Session(state="operando", started_at=1)
    t._payout_ratio = 0.86  # empate em 53,8%
    pred_ = FakePredictor()
    t._strengths.extend(abs(r["p_up"] - 0.5) for r in pred_.results)
    pred = {"p_up": 0.6, "p_win_call": 0.502, "p_win_put": 0.39}
    return t, t.decide(pred, pred_.scores)


def test_practice_mode_trades_without_edge_only_on_demo():
    import pytest
    t, choice = _decide(False)
    assert choice is None and "Sem oportunidade" in t.signal["reason"]
    t, choice = _decide(True)
    assert choice and choice[0] == "CALL" and "treino" in t.signal["reason"]
    with pytest.raises(ValueError):
        t.validate(TraderConfig(stake=1, target=5, practice=True, mode="real"))
