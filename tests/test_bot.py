import asyncio

import pytest

from bot.auth import AuthError, check_mode_allowed
from bot.candles import CandleBuilder
from bot.config import Settings
from bot.engine import Engine
from bot.storage import Storage


def test_candle_builder_rolls_over():
    b = CandleBuilder(60)
    closed, cur = b.add(120, 1.0)
    assert closed is None and cur.open == 1.0
    b.add(130, 3.0)
    b.add(150, 0.5)
    closed, cur = b.add(185, 2.0)
    assert (closed.epoch, closed.open, closed.high, closed.low, closed.close) == (120, 1.0, 3.0, 0.5, 0.5)
    assert cur.epoch == 180 and cur.open == 2.0
    b.add(170, 99.0)  # tick atrasado é ignorado
    assert b.current.high == 2.0


def test_storage_ticks_candles_trades():
    s = Storage(":memory:")
    assert s.add_ticks("R_100", [(1, 10.0), (2, 11.0)]) == 2
    assert s.add_ticks("R_100", [(2, 11.0)]) == 0
    s.upsert_candles("R_100", 60, [(0, 1, 2, 0.5, 1.5)])
    s.upsert_candles("R_100", 60, [(0, 1, 3, 0.4, 2.5)])
    assert s.recent_candles("R_100") == [{"epoch": 0, "open": 1, "high": 3, "low": 0.4, "close": 2.5}]
    tx = {"contract_id": 7, "buy_price": "10", "sell_price": "19.5", "contract_type": "CALL", "underlying_symbol": "R_100", "purchase_time": 100, "sell_time": 160}
    assert s.upsert_trade("demo", "DOT1", tx)
    assert s.upsert_trade("demo", "DOT1", tx)  # sem duplicar
    trades = s.recent_trades()
    assert len(trades) == 1 and trades[0]["profit"] == 9.5 and trades[0]["symbol"] == "R_100"
    assert s.last_sell_time("demo", "DOT1") == 160
    assert s.stats()["trades"][0]["wins"] == 1


def test_real_mode_blocked_by_default():
    with pytest.raises(AuthError):
        check_mode_allowed("real", Settings(enable_real=False))
    with pytest.raises(AuthError):
        check_mode_allowed("real", Settings(enable_real=True, real_max_order=0))
    check_mode_allowed("demo", Settings())


class FakeWS:
    instances = []

    def __init__(self, url, on_message=None):
        self.url, self.on_message = url, on_message
        self.closed = asyncio.Event()
        self.sent = []
        FakeWS.instances.append(self)

    async def connect(self):
        pass

    async def close(self):
        self.closed.set()

    async def request(self, p):
        self.sent.append(p)
        if p.get("style") == "ticks":
            return {"history": {"times": [60, 61, 62], "prices": [1.0, 1.1, 1.2]}}
        if p.get("style") == "candles":
            return {"candles": [{"epoch": 60, "open": 1.0, "high": 1.2, "low": 1.0, "close": 1.2}]}
        if "profit_table" in p:
            txs = [{"contract_id": 1, "buy_price": 1, "sell_price": 0, "sell_time": 70, "contract_type": "PUT"}] if p["offset"] == 0 else []
            return {"profit_table": {"transactions": txs}}
        if "ticks" in p:
            self.on_message({"msg_type": "tick", "tick": {"symbol": p["ticks"], "epoch": 63, "quote": 1.5}})
            self.on_message({"msg_type": "tick", "tick": {"symbol": p["ticks"], "epoch": 125, "quote": 1.3}})
            return {"subscription": {"id": "x"}}
        return {}


def test_engine_collects_and_syncs():
    async def scenario():
        FakeWS.instances.clear()
        s = Storage(":memory:")

        async def url(mode, settings):
            return "wss://fake", "DOT1"

        e = Engine(Settings(symbols=["R_100"], sync_interval=0.05), s, ws_factory=FakeWS, url_provider=url)
        e.start("demo")
        for _ in range(50):
            await asyncio.sleep(0.02)
            if e.trades_synced:
                break
        status = e.status()
        await e.stop()
        return s, status

    s, status = asyncio.run(scenario())
    assert status["state"] == "coletando" and status["trading"] is False
    assert [t["quote"] for t in s.recent_ticks("R_100")] == [1.0, 1.1, 1.2, 1.5, 1.3]
    candles = s.recent_candles("R_100", 60)
    assert candles[0] == {"epoch": 60, "open": 1.0, "high": 1.5, "low": 1.0, "close": 1.5}
    assert candles[1]["epoch"] == 120 and candles[1]["close"] == 1.3
    assert s.recent_trades()[0]["profit"] == -1
    assert not any("buy" in p for p in FakeWS.instances[0].sent)


def test_time_mode_decides_only_at_candle_close_and_resolves_by_ticks(monkeypatch):
    import bot.engine as eng_mod
    from bot.predict import Predictor

    monkeypatch.setattr(eng_mod, "PEEK_SECONDS", 0.0)
    s = Storage(":memory:")
    e = Engine(Settings(symbols=["R_100"]), s)
    key = ("R_100", 60, 1)
    rng = __import__("random").Random(2)
    rows, price = [], 100.0
    for i in range(300):
        price *= 1 + rng.gauss(0, 0.001)
        rows.append((i * 60, price, (price, price * 1.001, price * 0.999)))
    tp = Predictor("R_100", horizon=1, window=12, bars_mode=True, contract_seconds=60)
    tp.warm_up(rows, 50)
    e.time_predictors[key] = tp
    e.mark_watched(key)
    calls = []
    e.trader.on_prediction = lambda sym, p, k=None, ep=None: calls.append((k, p["epoch"]))
    t0 = 300 * 60
    for i in range(3):  # vela em formação: só a tela é atualizada, o robô não decide
        e._on_message({"msg_type": "tick", "tick": {"symbol": "R_100", "epoch": t0 + i * 2, "quote": price}})
    assert calls == [] and tp.live is not None
    e._on_message({"msg_type": "tick", "tick": {"symbol": "R_100", "epoch": t0 + 60, "quote": price}})  # fecha a vela
    assert calls and calls[-1][0] == key and len(tp.pending_ct) == 1
    n0 = tp.scores["conjunto"].total
    # entrada no tick seguinte; saída no tick do vencimento (entrada + 60 s)
    for k, q in ((t0 + 62, price), (t0 + 100, price * 1.01), (t0 + 122, price * 1.02)):
        e._on_message({"msg_type": "tick", "tick": {"symbol": "R_100", "epoch": k, "quote": q}})
    assert len(tp.pending_ct) <= 1 and tp.scores["conjunto"].total == n0 + 1
