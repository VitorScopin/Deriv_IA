"""Motor que roda no servidor: coleta ticks/velas e sincroniza operações fechadas.

Etapa 1 só observa e registra. Ele não envia ordens de compra.
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Callable

from .auth import AuthError, check_mode_allowed, get_ws_url
from .candles import CandleBuilder
from .config import CANDLE_GRANULARITIES, Settings
from .deriv_ws import DerivWS
from .predict import Predictor
from .trader import Trader
from .storage import Storage

log = logging.getLogger("deriv_ia.engine")
PEEK_SECONDS = 5.0


class Engine:
    def __init__(self, settings: Settings, storage: Storage, ws_factory: Callable[..., DerivWS] = DerivWS, url_provider=get_ws_url):
        self.settings = settings
        self.storage = storage
        self._ws_factory = ws_factory
        self._url_provider = url_provider
        self._task: asyncio.Task | None = None
        self._ws: DerivWS | None = None
        self._builders: dict[tuple[str, int], CandleBuilder] = {}
        self.mode = settings.mode
        self.symbols = list(settings.symbols)
        self.account = ""
        self.state = "parado"
        self.last_error = ""
        self.last_tick: dict[str, dict[str, Any]] = {}
        self.ticks_saved = 0
        self.trades_synced = 0
        self.started_at: float | None = None
        self.predictors: dict[str, Predictor] = {}
        self.time_predictors: dict[tuple[str, int, int], Predictor] = {}  # (ativo, granularidade, horizonte)
        self._loading: dict[tuple[str, int, int], asyncio.Future] = {}
        self._last_peek: dict[tuple, float] = {}
        self._watched: dict[tuple, float] = {}  # prazos que a interface está mostrando
        self.reconnects = 0  # quantas vezes a conexão foi refeita sozinha
        self.offline_since: float | None = None  # desde quando está sem conexão
        self.next_retry_at: float | None = None
        self._last_msg = 0.0  # última vez que chegou um tick (vigia de conexão muda)
        self.trader = Trader(self)

    # ---- controle ----
    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    def start(self, mode: str | None = None, symbols: list[str] | None = None) -> None:
        if self.running:
            raise RuntimeError("O motor já está rodando")
        mode = (mode or self.mode).lower()
        check_mode_allowed(mode, self.settings)
        self.mode = mode
        if symbols:
            self.symbols = [s for s in symbols if s]
        self.last_error = ""
        self.started_at = time.time()
        self._task = asyncio.create_task(self._run_forever())

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task:
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass
        if self._ws:
            await self._ws.close()
        self.save_models()
        self.state = "parado"

    def save_models(self) -> None:
        for symbol, pred in self.predictors.items():
            rows, pred.resolved_log = pred.resolved_log, []
            self.storage.add_predictions(symbol, pred.horizon, rows)
            if pred.epochs:
                self.storage.save_model(symbol, pred.state(), int(pred.epochs[-1]))
        for key, pred in self.time_predictors.items():
            pred.resolved_log = []
            if pred.epochs:
                self.storage.save_model(self._model_key(key), pred.state(), int(pred.epochs[-1]))

    async def watch(self, symbol: str) -> None:
        """Passa a acompanhar (e prever) mais um ativo. Liga o motor em modo público se estiver parado."""
        symbol = symbol.strip()
        if not symbol:
            return
        if not self.running:
            self.start(self.mode if self.mode in ("public", "demo") else "public", [*self.symbols, symbol] if symbol not in self.symbols else None)
            return
        if symbol in self.symbols:
            return
        self.symbols.append(symbol)
        ws = self._ws
        if ws and self.state == "coletando" and not ws.closed.is_set():
            await self._backfill(ws, symbol)
            await ws.request({"ticks": symbol, "subscribe": 1})

    async def request(self, payload: dict[str, Any]) -> dict[str, Any]:
        ws = self._ws
        if ws is None or ws.closed.is_set() or self.state != "coletando":
            raise ConnectionError("Motor sem conexão com a Deriv")
        return await ws.request(payload)

    async def ensure_time_predictor(self, symbol: str, granularity: int, horizon: int) -> Predictor:
        """Previsor por tempo: trabalha com fechamentos de velas e prevê `horizon` velas à frente."""
        key = (symbol, granularity, horizon)
        pred = self.time_predictors.get(key)
        if pred is None:
            task = self._loading.get(key)
            if task is None:
                task = self._loading[key] = asyncio.ensure_future(self._load_time_predictor(key))
            try:
                return await asyncio.shield(task)
            finally:
                self._loading.pop(key, None)
        return pred

    async def _load_time_predictor(self, key: tuple[str, int, int]) -> Predictor:
        symbol, granularity, horizon = key
        pred = Predictor(symbol, horizon=horizon, window=12, bars_mode=True)
        pred.load_state(self.storage.load_model(self._model_key(key)))
        candles = self.storage.recent_candles(symbol, granularity, 5000)[:-1]  # a última ainda está aberta
        rows = [(c["epoch"], c["close"], (c["open"], c["high"], c["low"])) for c in candles]
        await asyncio.to_thread(pred.warm_up, rows, 1500)
        self.time_predictors[key] = pred
        return pred

    @staticmethod
    def time_key(symbol: str, minutes: int) -> tuple[str, int, int]:
        g = 60 if minutes <= 10 else 300
        return symbol, g, max(1, minutes * 60 // g)

    @staticmethod
    def _model_key(key: tuple[str, int, int]) -> str:
        return f"{key[0]}@{key[1]}s{key[2]}"

    def predictor(self, symbol: str) -> Predictor | None:
        return self.predictors.get(symbol)

    def status(self) -> dict[str, Any]:
        return {
            "running": self.running,
            "state": self.state,
            "mode": self.mode,
            "account": self.account,
            "symbols": self.symbols,
            "last_tick": self.last_tick,
            "ticks_saved": self.ticks_saved,
            "trades_synced": self.trades_synced,
            "last_error": self.last_error,
            "started_at": self.started_at,
            "reconnects": self.reconnects,
            "offline_since": self.offline_since,
            "next_retry_at": self.next_retry_at,
            "trading": bool(getattr(self, "trader", None) and self.trader.active),
        }

    # ---- laço principal com reconexão ----
    STALE_SECONDS = 45.0  # sem nenhum tick por este tempo = conexão muda: reconecta

    async def _run_forever(self) -> None:
        """Reconecta sozinho, para sempre, com espera crescente (2 s, 4 s, 8 s... até 60 s).
        Só desiste quando o token ou a conta estão errados (não adianta insistir)."""
        delay = 2.0
        while True:
            had_session = False
            try:
                await self._session()
            except asyncio.CancelledError:
                raise
            except AuthError as e:
                self.last_error = str(e)
                log.error("Autenticação: %s", e)
                if e.status in (400, 401, 403, 404, 503):
                    self.state = "erro"
                    self.trader.on_connection("erro", str(e))
                    return  # token ou conta inválidos: precisa de você nas Configurações
                delay = max(delay, 10.0)  # Deriv ou internet fora do ar: tenta de novo com calma
            except Exception as e:  # queda de rede, erro da API, conexão muda etc.
                self.last_error = f"{type(e).__name__}: {e}"
                log.warning("Sessão caiu: %s", self.last_error)
            had_session = self.state == "coletando"
            if had_session:
                delay = 2.0
            if self.offline_since is None:
                self.offline_since = time.time()
            self.state = "reconectando"
            self.next_retry_at = time.time() + delay
            self.trader.on_connection("reconectando", self.last_error)
            await asyncio.sleep(delay)
            self.reconnects += 1
            delay = min(delay * 2, 60.0)

    async def _session(self) -> None:
        self.state = "conectando"
        url, self.account = await self._url_provider(self.mode, self.settings)
        ws = self._ws_factory(url, on_message=self._on_message)
        self._ws = ws
        await ws.connect()
        try:
            for symbol in self.symbols:
                await self._backfill(ws, symbol)
                await ws.request({"ticks": symbol, "subscribe": 1})
            self.state = "coletando"
            self._last_msg = time.time()
            if self.offline_since is not None:
                self.trader.on_connection("coletando", f"{time.time() - self.offline_since:.0f} s fora do ar")
            self.offline_since = self.next_retry_at = None
            check = min(self.settings.sync_interval, 15)
            last_sync = 0.0
            while not ws.closed.is_set():
                if self.mode != "public" and time.time() - last_sync >= self.settings.sync_interval:
                    last_sync = time.time()
                    await self.sync_trades(ws)
                if time.time() - self._last_msg > self.STALE_SECONDS:
                    raise ConnectionError(f"Nenhum tick há {time.time() - self._last_msg:.0f} s")
                try:
                    await asyncio.wait_for(ws.closed.wait(), check)
                except asyncio.TimeoutError:
                    pass
            raise ConnectionError("Conexão com a Deriv encerrada")
        finally:
            await ws.close()

    async def _backfill(self, ws: DerivWS, symbol: str) -> None:
        count = max(1, min(self.settings.history_count, 5000))
        hist = await ws.request({"ticks_history": symbol, "end": "latest", "count": count, "style": "ticks"})
        h = hist.get("history") or {}
        rows = list(zip(h.get("times") or [], h.get("prices") or []))
        self.ticks_saved += self.storage.add_ticks(symbol, rows)
        if symbol not in self.predictors:  # prepara o previsor com o histórico guardado + o recém-baixado
            pred = Predictor(symbol, horizon=self.settings.horizon)
            try:
                pred.pip_size = int(hist.get("pip_size") or 2)
            except (TypeError, ValueError):
                pass
            pred.load_state(self.storage.load_model(symbol))
            stored = [(r["epoch"], r["quote"]) for r in self.storage.recent_ticks(symbol, 5000)]
            await asyncio.to_thread(pred.warm_up, stored)
            self.predictors[symbol] = pred
        else:  # reconexão: passa para a IA os ticks perdidos enquanto estava fora do ar
            pred = self.predictors[symbol]
            last = pred.epochs[-1] if pred.epochs else 0
            gap = [(int(e), float(q)) for e, q in rows if int(e) > last]
            if gap:
                await asyncio.to_thread(lambda: [pred.on_tick(e, q) for e, q in gap])
        for g in CANDLE_GRANULARITIES:
            res = await ws.request({"ticks_history": symbol, "end": "latest", "count": count, "style": "candles", "granularity": g})
            candles = res.get("candles") or []
            self.storage.upsert_candles(symbol, g, ((c["epoch"], c["open"], c["high"], c["low"], c["close"]) for c in candles))
            if candles:  # continua a última vela (ainda aberta) a partir dos ticks ao vivo
                last = candles[-1]
                b = CandleBuilder(g)
                b.add(int(last["epoch"]), float(last["open"]))
                b.current.high, b.current.low, b.current.close = float(last["high"]), float(last["low"]), float(last["close"])
                self._builders[(symbol, g)] = b

    # ---- mensagens ao vivo ----
    def _on_message(self, msg: dict[str, Any]) -> None:
        if msg.get("msg_type") != "tick":
            return
        tick = msg.get("tick") or {}
        symbol, epoch, quote = tick.get("symbol"), tick.get("epoch"), tick.get("quote")
        if symbol is None or epoch is None or quote is None:
            return
        epoch, quote = int(epoch), float(quote)
        self._last_msg = time.time()
        self.ticks_saved += self.storage.add_ticks(symbol, [(epoch, quote)])
        self.last_tick[symbol] = {"epoch": epoch, "quote": quote}
        pred = self.predictors.get(symbol)
        if pred is not None and (not pred.epochs or epoch > pred.epochs[-1]):
            p = pred.on_tick(epoch, quote)
            if p is not None:
                self.trader.on_prediction(symbol, p)
            if len(pred.resolved_log) >= 25:
                rows, pred.resolved_log = pred.resolved_log, []
                self.storage.add_predictions(symbol, pred.horizon, rows)
                self.storage.save_model(symbol, pred.state(), epoch)
        for g in CANDLE_GRANULARITIES:
            b = self._builders.setdefault((symbol, g), CandleBuilder(g))
            closed, current = b.add(epoch, quote)
            rows = [closed] if closed else []
            if closed:
                for key, tp in self.time_predictors.items():
                    if key[0] == symbol and key[1] == g:
                        p = tp.on_tick(closed.epoch, closed.close, ohlc=(closed.open, closed.high, closed.low))
                        if p is not None:
                            self.trader.on_prediction(symbol, p, key)
            rows.append(current)
            self.storage.upsert_candles(symbol, g, ((c.epoch, c.open, c.high, c.low, c.close) for c in rows))
        self._peek_time_predictors(symbol)

    def _peek_time_predictors(self, symbol: str) -> None:
        """Na operação por tempo, reavalia com a vela em formação a cada poucos segundos."""
        now = time.monotonic()
        for key, tp in self.time_predictors.items():
            if key[0] != symbol or now - self._last_peek.get(key, 0) < PEEK_SECONDS:
                continue
            if self.trader._pred_key != key and now - self._watched.get(key, 0) > 10:
                continue  # ninguém olhando este prazo agora
            b = self._builders.get((symbol, key[1]))
            if b is None or b.current is None:
                continue
            self._last_peek[key] = now
            c = b.current
            p = tp.peek(c.epoch, c.close, (c.open, c.high, c.low))
            if p is not None:
                self.trader.on_prediction(symbol, p, key)

    def mark_watched(self, key: tuple) -> None:
        self._watched[key] = time.monotonic()

    # ---- operações fechadas (manuais ou futuras automáticas) ----
    async def sync_trades(self, ws: DerivWS) -> int:
        since = self.storage.last_sell_time(self.mode, self.account)
        payload: dict[str, Any] = {"profit_table": 1, "description": 1, "limit": 500, "sort": "ASC"}
        if since:
            payload["date_from"] = str(since)
        total, offset = 0, 0
        while True:
            res = await ws.request({**payload, "offset": offset})
            txs = (res.get("profit_table") or {}).get("transactions") or []
            for tx in txs:
                if self.storage.upsert_trade(self.mode, self.account, tx):
                    total += 1
            if len(txs) < 500:
                break
            offset += 500
        self.trades_synced += total
        return total
