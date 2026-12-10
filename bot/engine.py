"""Motor que roda no servidor: coleta ticks/velas e sincroniza operações fechadas.

Etapa 1 só observa e registra. Ele não envia ordens de compra.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from typing import Any, Callable

from .auth import AuthError, check_mode_allowed, get_ws_url
from .candles import CandleBuilder
from .config import CANDLE_GRANULARITIES, Settings
from .deriv_ws import DerivError, DerivWS, market_message
from .predict import Predictor
from .ledger import Ledger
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
        self._tick_time: dict[str, float] = {}  # último tick de cada ativo (relógio local)
        self.live: set[str] = set()  # ativos com assinatura de ticks ativa nesta conexão
        self.symbol_issues: dict[str, str] = {}  # ativo -> motivo (ex.: mercado fechado)
        self._subs: dict[str, str] = {}  # id da assinatura de ticks de cada ativo
        self.dup_ticks = 0  # ticks repetidos ou fora de ordem descartados
        self._sub_failed: set[str] = set()  # assinatura recusada pela Deriv: tentar de novo
        self._limits: dict[str, tuple[float, dict]] = {}  # cache de contracts_for
        self.trader = Trader(self)
        self.ledger = Ledger(storage)
        storage.drop_unsettled_signals()
        self._queues: dict[str, list] = {}
        self._workers: dict[str, asyncio.Task] = {}
        self.backlog: dict[str, int] = {}
        self._blob_saved: dict[str, float] = {}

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
        for symbol, pred in list(self.predictors.items()):
            with pred.lock:  # o processamento roda em outra thread: tudo lido de uma vez, sob o cadeado
                rows, pred.resolved_log = pred.resolved_log, []
                snap = (pred.state(), int(pred.epochs[-1]), pred.blobs()) if pred.epochs else None
            self.storage.add_predictions(symbol, pred.horizon, rows)
            if snap:
                self.storage.save_model(symbol, snap[0], snap[1])
                self.storage.save_blob(symbol, snap[2])
        for key in list(self.time_predictors):
            self._save_time_predictor(key)

    def _save_time_predictor(self, key: tuple) -> None:
        pred = self.time_predictors.get(key)
        if pred is None:
            return
        with pred.lock:
            pred.resolved_log = []
            if not pred.epochs:
                return
            state, epoch, blob = pred.state(), int(pred.epochs[-1]), pred.blobs()
        self.storage.save_model(self._model_key(key), state, epoch)
        self.storage.save_blob(self._model_key(key), blob)

    async def watch(self, symbol: str) -> None:
        """Passa a acompanhar (e prever) mais um ativo. Liga o motor em modo público se estiver parado."""
        symbol = symbol.strip()
        if not symbol:
            return
        if not self.running:
            self.start(self.mode if self.mode in ("public", "demo") else "public", [*self.symbols, symbol] if symbol not in self.symbols else None)
            return
        if symbol in self.symbols:
            self.symbols.remove(symbol)  # vai para o fim: é o mais recente
            self.symbols.append(symbol)
            return
        self.symbols.append(symbol)
        ws = self._ws
        await self._trim_symbols(ws)
        if ws and self.state == "coletando" and not ws.closed.is_set():
            await self._add_symbol(ws, symbol)

    MAX_SYMBOLS = 4  # cada ativo acompanhado roda a IA a cada tick: navegar pela lista não pode acumular sem fim

    async def _trim_symbols(self, ws: DerivWS | None) -> None:
        keep = self.trader.config.symbol if (self.trader.active or self.trader.session.open_contract) else None
        while len(self.symbols) > self.MAX_SYMBOLS:
            old = next((x for x in self.symbols if x != keep), None)
            if old is None:
                return
            self.symbols.remove(old)
            self.live.discard(old)
            self._sub_failed.discard(old)
            self.symbol_issues.pop(old, None)
            sub = self._subs.pop(old, None)
            if sub and ws and not ws.closed.is_set():
                try:
                    await ws.request({"forget": sub})
                except Exception:  # noqa: BLE001
                    pass
            self.ledger.discard(old)
            pred = self.predictors.get(old)
            if pred is not None:  # guarda o que aprendeu; volta de onde parou se for aberto de novo
                with pred.lock:
                    rows, pred.resolved_log = pred.resolved_log, []
                    snap = (pred.state(), int(pred.epochs[-1]), pred.blobs()) if pred.epochs else None
                self.storage.add_predictions(old, pred.horizon, rows)
                if snap:
                    self.storage.save_model(old, snap[0], snap[1])
                    self.storage.save_blob(old, snap[2])
                del self.predictors[old]
            for key in [k for k in list(self.time_predictors) if k[0] == old]:
                self._save_time_predictor(key)
                del self.time_predictors[key]

    async def _handle_silent(self, ws: DerivWS, silent: list[str]) -> None:
        """Ativos sem ticks há mais de STALE_SECONDS. Sintéticos cotam 24 h: silêncio = assinatura
        morta, reconecta. Forex e afins fecham (noite de sexta, fim de semana): se a conexão
        responde ao ping, o ativo só fica marcado como sem cotações, sem derrubar nada."""
        if any(not can_close(x) for x in silent):
            raise ConnectionError(f"Nenhum tick há {time.time() - self._last_msg:.0f} s")
        try:
            await ws.request({"ping": 1})
        except Exception as e:  # noqa: BLE001
            raise ConnectionError(f"Sem resposta da Deriv: {e}") from None
        for x in silent:
            self.live.discard(x)
            self.symbol_issues[x] = "Sem cotações agora (mercado fechado?)"

    async def _add_symbol(self, ws: DerivWS, symbol: str) -> bool:
        """Baixa o histórico e assina os ticks de um ativo. Erro da Deriv (ex.: mercado de Forex
        fechado no fim de semana) não derruba a conexão: o ativo fica marcado e é tentado de novo."""
        try:
            await self._backfill(ws, symbol)
        except DerivError as e:
            log.warning("Histórico de %s indisponível: %s", symbol, e)
        try:
            res = await ws.request({"ticks": symbol, "subscribe": 1})
            sub = (res.get("subscription") or {}).get("id")
            if sub:
                self._subs[symbol] = sub
        except DerivError as e:
            if e.code != "AlreadySubscribed":
                self.symbol_issues[symbol] = market_message(e)
                self.live.discard(symbol)
                self._sub_failed.add(symbol)
                log.warning("Ticks de %s indisponíveis: %s", symbol, e)
                return False
        self._sub_failed.discard(symbol)
        self.symbol_issues.pop(symbol, None)
        self.live.add(symbol)
        self._tick_time[symbol] = time.time()
        return True

    async def request(self, payload: dict[str, Any]) -> dict[str, Any]:
        ws = self._ws
        if ws is None or ws.closed.is_set() or self.state != "coletando":
            raise ConnectionError("Motor sem conexão com a Deriv")
        return await ws.request(payload)

    async def contract_limits(self, symbol: str) -> dict | None:
        """Prazos aceitos pela Deriv para Sobe/Desce (CALL/PUT) neste ativo, via contracts_for.
        None quando não deu para consultar (sem conexão): quem chama não deve bloquear por isso."""
        hit = self._limits.get(symbol)
        if hit and time.time() - hit[0] < 3600:
            return hit[1]
        try:
            res = await self.request({"contracts_for": symbol})
        except DerivError as e:
            lim = {"ticks": None, "min_s": None, "max_s": None, "error": market_message(e), "rows": 0}
            return lim
        except Exception:  # noqa: BLE001
            return None
        lim = parse_rise_fall_limits((res.get("contracts_for") or {}).get("available") or [])
        self._limits[symbol] = (time.time(), lim)
        return lim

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
        pred = Predictor(symbol, horizon=horizon, window=12, bars_mode=True, contract_seconds=granularity * horizon)
        pred.load_state(self.storage.load_model(self._model_key(key)))
        pred.load_blobs(self.storage.load_blob(self._model_key(key)))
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
            "backlog": dict(self.backlog),
            "offline_since": self.offline_since,
            "next_retry_at": self.next_retry_at,
            "trading": bool(getattr(self, "trader", None) and self.trader.active),
            "live": sorted(self.live),
            "dup_ticks": self.dup_ticks,
            "symbol_issues": dict(self.symbol_issues),
        }

    # ---- laço principal com reconexão ----
    STALE_SECONDS = 45.0  # sem nenhum tick por este tempo = conexão muda: reconecta
    RETRY_CLOSED_SECONDS = 300.0  # tenta de novo os ativos de mercado fechado a cada 5 min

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
            self.live.clear()
            self._sub_failed.clear()
            for symbol in list(self.symbols):
                await self._add_symbol(ws, symbol)
            self.state = "coletando"
            self._last_msg = time.time()
            if self.offline_since is not None:
                self.trader.on_connection("coletando", f"{time.time() - self.offline_since:.0f} s fora do ar")
            self.offline_since = self.next_retry_at = None
            check = min(self.settings.sync_interval, 15)
            last_sync = 0.0
            last_retry = time.time()
            while not ws.closed.is_set():
                if self.mode != "public" and time.time() - last_sync >= self.settings.sync_interval:
                    last_sync = time.time()
                    await self.sync_trades(ws)
                now = time.time()
                silent = [x for x in self.live if now - self._tick_time.get(x, now) > self.STALE_SECONDS]
                if silent:
                    await self._handle_silent(ws, silent)
                if now - last_retry >= self.RETRY_CLOSED_SECONDS:
                    last_retry = now
                    for x in [x for x in self.symbols if x in self._sub_failed]:
                        await self._add_symbol(ws, x)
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
        first_time = symbol not in self.predictors
        if rows and first_time:  # o primeiro tick ao vivo pode repetir o último do histórico
            le = (self.last_tick.get(symbol) or {}).get("epoch")
            if le is None or int(rows[-1][0]) > int(le):
                self.last_tick[symbol] = {"epoch": int(rows[-1][0]), "quote": float(rows[-1][1])}
        if first_time:  # prepara o previsor com o histórico guardado + o recém-baixado
            pred = Predictor(symbol, horizon=self.settings.horizon)
            try:
                pred.pip_size = int(hist.get("pip_size") or 2)
            except (TypeError, ValueError):
                pass
            pred.load_state(self.storage.load_model(symbol))
            pred.load_blobs(self.storage.load_blob(symbol))
            stored = [(r["epoch"], r["quote"]) for r in self.storage.recent_ticks(symbol, 5000)]
            await asyncio.to_thread(pred.warm_up, stored)
            self.predictors[symbol] = pred
        else:  # reconexão: passa para a IA os ticks perdidos enquanto estava fora do ar
            pred = self.predictors[symbol]
            last = pred.epochs[-1] if pred.epochs else 0
            gap = [(int(e), float(q)) for e, q in rows if int(e) > last]
            if gap and len(gap) == len(rows):
                self.ledger.discard(symbol)  # o buraco pode ser maior que o histórico baixado: sinais abertos sem conferência segura
            for e, q in gap:  # sinais e contratos abertos são conferidos com os ticks reais perdidos
                self.ledger.on_tick(symbol, e, q)
            if gap:  # o fluxo ao vivo continua daqui: nada é contado duas vezes
                self.last_tick[symbol] = {"epoch": gap[-1][0], "quote": gap[-1][1]}
            if gap:
                def catch_up():
                    with pred.lock:
                        for e, q in gap:
                            pred.on_tick(e, q, predict=False)
                    for key, tp in list(self.time_predictors.items()):
                        if key[0] == symbol:
                            with tp.lock:
                                for e, q in gap:
                                    tp.on_contract_tick(e, q)
                await asyncio.to_thread(catch_up)
        for g in CANDLE_GRANULARITIES:
            res = await ws.request({"ticks_history": symbol, "end": "latest", "count": count, "style": "candles", "granularity": g})
            candles = res.get("candles") or []
            self.storage.upsert_candles(symbol, g, ((c["epoch"], c["open"], c["high"], c["low"], c["close"]) for c in candles))
            for key, tp in list(self.time_predictors.items()):  # velas fechadas durante a queda
                if key[0] == symbol and key[1] == g and candles:
                    with tp.lock:
                        last_e = tp.epochs[-1] if tp.epochs else 0
                        for c in candles[:-1]:
                            if int(c["epoch"]) > last_e:
                                tp.on_tick(int(c["epoch"]), float(c["close"]),
                                           ohlc=(float(c["open"]), float(c["high"]), float(c["low"])), predict=False)
            if candles:  # continua a última vela (ainda aberta) a partir dos ticks ao vivo
                last = candles[-1]
                b = CandleBuilder(g)
                b.add(int(last["epoch"]), float(last["open"]))
                b.current.high, b.current.low, b.current.close = float(last["high"]), float(last["low"]), float(last["close"])
                self._builders[(symbol, g)] = b

    # ---- mensagens ao vivo ----
    def _on_message(self, msg: dict[str, Any]) -> None:
        """Chega um tick: grava, confere sinais e contratos, monta velas (tudo leve) e entrega o
        processamento pesado da IA a uma fila por ativo, fora do laço da conexão."""
        if msg.get("msg_type") != "tick":
            return
        tick = msg.get("tick") or {}
        symbol, epoch, quote = tick.get("symbol"), tick.get("epoch"), tick.get("quote")
        if symbol is None or epoch is None or quote is None or symbol not in self.symbols:
            return
        epoch, quote = int(epoch), float(quote)
        self._last_msg = self._tick_time[symbol] = time.time()
        last = self.last_tick.get(symbol)
        if last is not None and epoch <= int(last["epoch"]):
            self.dup_ticks += 1  # repetido (reassinatura/reconexão) ou fora de ordem: ignora em tudo
            return
        if symbol not in self.live and symbol in self.symbols:
            self.live.add(symbol)
            self.symbol_issues.pop(symbol, None)
        self.ticks_saved += self.storage.add_ticks(symbol, [(epoch, quote)])
        self.last_tick[symbol] = {"epoch": epoch, "quote": quote}
        self.ledger.on_tick(symbol, epoch, quote)
        closed_bars = []
        for g in CANDLE_GRANULARITIES:
            b = self._builders.setdefault((symbol, g), CandleBuilder(g))
            closed, current = b.add(epoch, quote)
            rows = [closed] if closed else []
            if closed:
                closed_bars.append((g, closed))
            rows.append(current)
            self.storage.upsert_candles(symbol, g, ((c.epoch, c.open, c.high, c.low, c.close) for c in rows))
        item = (epoch, quote, closed_bars)
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        if loop is None:  # sem laço (testes): processa na hora
            self._deliver(symbol, self._process(symbol, [item]))
            return
        q = self._queues.setdefault(symbol, [])
        q.append(item)
        w = self._workers.get(symbol)
        if w is None or w.done():
            self._workers[symbol] = loop.create_task(self._worker(symbol))

    async def _worker(self, symbol: str) -> None:
        while self._queues.get(symbol):
            batch, self._queues[symbol] = self._queues[symbol], []
            self.backlog[symbol] = len(batch)
            try:
                out = await asyncio.to_thread(self._process, symbol, batch)
            except Exception:  # noqa: BLE001
                log.exception("Falha ao processar ticks de %s", symbol)
                continue
            self._deliver(symbol, out)

    def _process(self, symbol: str, batch: list) -> list:
        """Roda em outra thread. Aprende com todos os ticks do lote, mas só prevê no último
        (se a IA atrasou, alcança sem prever cada tick velho). Devolve as previsões para entregar."""
        out = []
        pred = self.predictors.get(symbol)
        last_i = len(batch) - 1
        for i, (epoch, quote, closed_bars) in enumerate(batch):
            if pred is not None and (not pred.epochs or epoch > pred.epochs[-1]):
                with pred.lock:
                    p = pred.on_tick(epoch, quote, predict=(i == last_i))
                if p is not None:
                    out.append((None, p, epoch))
            for key, tp in list(self.time_predictors.items()):
                if key[0] != symbol:
                    continue
                with tp.lock:
                    tp.on_contract_tick(epoch, quote)
                    for g, c in closed_bars:
                        if key[1] == g:
                            p = tp.on_tick(c.epoch, c.close, ohlc=(c.open, c.high, c.low), decision_epoch=epoch)
                            if p is not None:
                                out.append((key, p, epoch))
        if pred is not None and len(pred.resolved_log) >= 25:
            with pred.lock:
                rows, pred.resolved_log = pred.resolved_log, []
                state = pred.state()
            self.storage.add_predictions(symbol, pred.horizon, rows)
            self.storage.save_model(symbol, state, batch[-1][0])
        if pred is not None and time.time() - self._blob_saved.get(symbol, 0) > 600:  # árvores/HMM a cada 10 min
            self._blob_saved[symbol] = time.time()
            with pred.lock:
                blob = pred.blobs()
            self.storage.save_blob(symbol, blob)
            for key in [k for k in list(self.time_predictors) if k[0] == symbol]:  # previsores por tempo também
                self._save_time_predictor(key)
        self._peek_time_predictors(symbol)
        return out

    def _deliver(self, symbol: str, out: list) -> None:
        for key, p, epoch in out:
            spec = f"t{self.settings.horizon}" if key is None else f"m{key[1] * key[2] // 60}"
            label = "ticks" if key is None else f"{key[1] * key[2] // 60} min"
            pay, src = self.payout_for(symbol, label, "CALL")
            pay_put, _ = self.payout_for(symbol, label, "PUT")
            le = (self.last_tick.get(symbol) or {}).get("epoch")
            fresh = le is None or (le <= epoch if key is None else le - epoch <= self.trader.MAX_SIGNAL_AGE_SECONDS)
            if p.get("abstain") or not fresh:
                # abstenção não é sinal; previsão atrasada não entra no livro (o robô também a descarta)
                self.trader.on_prediction(symbol, p, key, epoch)
                continue
            try:
                self.ledger.record(symbol, spec, epoch, float(p.get("p_win_call") or 0), float(p.get("p_win_put") or 0),
                                   pay, src, payout_put=pay_put)
            except Exception:  # noqa: BLE001
                log.exception("Falha ao registrar sinal")
            self.trader.on_prediction(symbol, p, key, epoch)

    def payout_for(self, symbol: str, label: str, direction: str | None = None) -> tuple[float, str]:
        q = self.storage.payout_ratio(symbol, label, contract_type=direction)
        if q:
            return q["median"], f"mediana de {q['n']} cotações reais"
        return 0.95, "presumido (95%, sem cotações salvas)"

    def _peek_time_predictors(self, symbol: str) -> None:
        """Previsão provisória com a vela em formação, SÓ para mostrar na tela. O robô decide no
        fechamento da vela, que é o mesmo estado em que a IA foi treinada e avaliada."""
        now = time.monotonic()
        for key, tp in list(self.time_predictors.items()):
            if key[0] != symbol or now - self._last_peek.get(key, 0) < PEEK_SECONDS:
                continue
            if now - self._watched.get(key, 0) > 10:
                continue  # ninguém olhando este prazo agora
            b = self._builders.get((symbol, key[1]))
            if b is None or b.current is None:
                continue
            self._last_peek[key] = now
            c = b.current
            with tp.lock:
                tp.peek(c.epoch, c.close, (c.open, c.high, c.low))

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


_UNIT_S = {"s": 1, "m": 60, "h": 3600, "d": 86400}


def _parse_duration(v: Any) -> tuple[int, str] | None:
    m = re.fullmatch(r"\s*(\d+)\s*([tsmhd])\s*", str(v or ""))
    return (int(m.group(1)), m.group(2)) if m else None


def parse_rise_fall_limits(rows: list[dict]) -> dict:
    """Lê as linhas de contracts_for e resume os prazos de Sobe/Desce (CALL/PUT sem barreira,
    início imediato). ticks: (mín, máx) em ticks ou None; min_s/max_s: faixa em segundos."""
    ticks: list[tuple[int, int]] = []
    secs: list[tuple[int, int]] = []
    n = 0
    for r in rows:
        if str(r.get("contract_type", "")).upper() not in ("CALL", "PUT"):
            continue
        if r.get("barrier_category") not in (None, "", "euro_atm") or r.get("start_type") == "forward":
            continue
        lo, hi = _parse_duration(r.get("min_contract_duration")), _parse_duration(r.get("max_contract_duration"))
        if not lo or not hi:
            continue
        n += 1
        if lo[1] == "t" and hi[1] == "t":
            ticks.append((lo[0], hi[0]))
        elif lo[1] != "t" and hi[1] != "t":
            secs.append((lo[0] * _UNIT_S[lo[1]], hi[0] * _UNIT_S[hi[1]]))
    return {
        "ticks": (min(a for a, _ in ticks), max(b for _, b in ticks)) if ticks else None,
        "min_s": min(a for a, _ in secs) if secs else None,
        "max_s": max(b for _, b in secs) if secs else None,
        "rows": n,
        "error": None if n else "A Deriv não oferece Sobe/Desce neste ativo",
    }


def can_close(symbol: str) -> bool:
    """Ativos com horário de mercado (Forex, índices de bolsa, commodities). Sintéticos cotam 24 h."""
    return symbol.startswith(("frx", "OTC_", "WLD"))
