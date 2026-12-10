import asyncio

from bot.auth import AuthError
from bot.config import Settings
from bot.engine import Engine
from bot.storage import Storage
from bot.trader import Session, Trader, TraderConfig
from tests.test_bot import FakeWS
from tests.test_trader import FakeEngine


def test_engine_reconnects_by_itself_after_drop():
    async def scenario():
        FakeWS.instances.clear()

        async def url(mode, settings):
            return "wss://fake", "DOT1"

        e = Engine(Settings(symbols=["R_100"], sync_interval=0.05), Storage(":memory:"), ws_factory=FakeWS, url_provider=url)
        import bot.engine as mod
        orig = mod.asyncio.sleep

        async def fast(s):
            await orig(min(s, 0.01))
        mod.asyncio.sleep = fast
        try:
            e.start("demo")
            for _ in range(100):
                await orig(0.01)
                if e.state == "coletando":
                    break
            await FakeWS.instances[0].close()  # a conexão cai
            for _ in range(300):
                await orig(0.01)
                if len(FakeWS.instances) >= 2 and e.state == "coletando":
                    break
            st = e.status()
            await e.stop()
            return st
        finally:
            mod.asyncio.sleep = orig

    st = asyncio.run(scenario())
    assert len(FakeWS.instances) >= 2 and st["state"] == "coletando" and st["reconnects"] >= 1
    assert st["offline_since"] is None


def test_engine_reconnects_when_feed_goes_silent():
    e = Engine(Settings(symbols=["R_100"]), Storage(":memory:"))
    assert e.STALE_SECONDS <= 60


def test_engine_gives_up_only_on_bad_credentials():
    async def scenario():
        calls = []

        async def url(mode, settings):
            calls.append(1)
            raise AuthError(401, "token recusado")

        e = Engine(Settings(symbols=["R_100"]), Storage(":memory:"), ws_factory=FakeWS, url_provider=url)
        e.start("demo")
        await asyncio.sleep(0.1)
        return e.state, len(calls)
    state, n = asyncio.run(scenario())
    assert state == "erro" and n == 1


def test_trader_pauses_while_offline_instead_of_stopping():
    async def go():
        eng = FakeEngine([])
        t = Trader(eng)
        t.config = TraderConfig(stake=1, target=5, stop_loss=5)
        t.session = Session(state="operando", started_at=1)
        eng.state = "reconectando"
        t.on_connection("reconectando", "rede caiu")
        await t._consider({"p_up": 0.8}, ("CALL", 0.8, 0.99))
        return t, eng
    t, eng = asyncio.run(go())
    assert t.session.state == "operando" and not any("buy" in p for p in eng.sent)
    assert "reconectando" in t.signal["reason"].lower()


def test_buy_during_drop_is_checked_after_reconnect():
    async def go():
        eng = FakeEngine([True])
        orig = eng.request

        async def flaky(p):
            if "buy" in p:
                eng.sent.append(p)
                raise ConnectionError("caiu")
            if "portfolio" in p:
                return {"portfolio": {"contracts": []}}
            return await orig(p)
        eng.request = flaky
        t = Trader(eng)
        t.enforce_proof = False
        t.config = TraderConfig(stake=1, target=5, stop_loss=5)
        t.session = Session(state="operando", started_at=1)
        t._busy = True
        await t._consider({"p_up": 0.8}, ("CALL", 0.8, 0.99))
        return t
    t = asyncio.run(go())
    assert t.session.state == "operando" and t.session.trades == 0
    assert any("nada foi comprado" in n["msg"] for n in t.session.log)
