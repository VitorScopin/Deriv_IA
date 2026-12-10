"""Cliente WebSocket assíncrono para a API Deriv Options."""
from __future__ import annotations

import asyncio
import json
from typing import Any, Awaitable, Callable

import websockets


class DerivError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(f"{code}: {message}")
        self.code = code


def market_message(e: Exception) -> str:
    code = getattr(e, "code", "") or ""
    text = str(e)
    if "closed" in text.lower() or code in ("MarketIsClosed", "MarketIsClosedTryVolatility"):
        return "Mercado fechado agora (Forex abre de segunda a sexta)"
    return text


Handler = Callable[[dict[str, Any]], Awaitable[None] | None]


class DerivWS:
    """Pedido/resposta por req_id e repasse de mensagens de assinatura ao handler."""

    def __init__(self, url: str, on_message: Handler | None = None, timeout: float = 20.0, connect=websockets.connect):
        self.url = url
        self.on_message = on_message
        self.timeout = timeout
        self._connect = connect
        self._ws = None
        self._seq = 0
        self._pending: dict[int, asyncio.Future] = {}
        self._tasks: list[asyncio.Task] = []
        self.closed = asyncio.Event()

    async def connect(self) -> None:
        self._ws = await self._connect(self.url, ping_interval=None, max_size=2**23)
        self._tasks = [asyncio.create_task(self._reader()), asyncio.create_task(self._pinger())]

    async def request(self, payload: dict[str, Any]) -> dict[str, Any]:
        if self._ws is None or self.closed.is_set():
            raise ConnectionError("Sem conexão com a Deriv")
        self._seq += 1
        req_id = self._seq
        fut = asyncio.get_running_loop().create_future()
        self._pending[req_id] = fut
        try:
            await self._ws.send(json.dumps({**payload, "req_id": req_id}))
            return await asyncio.wait_for(fut, self.timeout)
        finally:
            self._pending.pop(req_id, None)

    async def _reader(self) -> None:
        try:
            async for raw in self._ws:
                try:
                    msg = json.loads(raw)
                except ValueError:
                    continue
                fut = self._pending.get(msg.get("req_id"))
                if fut and not fut.done():
                    if msg.get("error"):
                        err = msg["error"]
                        fut.set_exception(DerivError(err.get("code", "Erro"), err.get("message", "Erro Deriv")))
                    else:
                        fut.set_result(msg)
                if not msg.get("error") and self.on_message:
                    result = self.on_message(msg)
                    if asyncio.iscoroutine(result):
                        await result
        except Exception:  # conexão caiu; o motor decide se reconecta
            pass
        finally:
            self._fail_pending()

    async def _pinger(self) -> None:
        while not self.closed.is_set():
            await asyncio.sleep(25)
            try:
                await self.request({"ping": 1})
            except Exception:
                await self.close()
                return

    def _fail_pending(self) -> None:
        self.closed.set()
        for fut in self._pending.values():
            if not fut.done():
                fut.set_exception(ConnectionError("Conexão encerrada"))
        self._pending.clear()

    async def close(self) -> None:
        self.closed.set()
        current = asyncio.current_task()
        for task in self._tasks:
            if task is not current:
                task.cancel()
        if self._ws is not None:
            try:
                await self._ws.close()
            except Exception:
                pass
        self._fail_pending()
