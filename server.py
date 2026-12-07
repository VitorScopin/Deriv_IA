"""Servidor local: OTP para a interface e controle do motor do robô.
Tokens permanentes nunca chegam ao navegador."""
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from bot.auth import AuthError, get_ws_url
from bot.config import Settings
from bot.engine import Engine
from bot.storage import Storage

ORIGINS = {"http://localhost:5173", "http://127.0.0.1:5173"}
settings = Settings()
storage = Storage(settings.db_path)
engine = Engine(settings, storage)


@asynccontextmanager
async def lifespan(_: FastAPI):
    if settings.autostart:
        try:
            engine.start()
        except (AuthError, RuntimeError):
            pass
    yield
    await engine.stop()
    storage.close()


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)


def local_only(request: Request) -> None:
    if not request.client or request.client.host not in {"127.0.0.1", "::1"} or request.headers.get("origin") not in ORIGINS or request.headers.get("x-deriv-office") != "1":
        raise HTTPException(403, "Somente aplicação local")


@app.post("/api/session/{mode}")
async def session(mode: Literal["demo", "real"], request: Request):
    local_only(request)
    try:
        url, account = await get_ws_url(mode, settings)
    except AuthError as e:
        raise HTTPException(e.status, str(e)) from None
    ceiling = settings.real_max_order if mode == "real" else 0.0
    return JSONResponse({"url": url, "account": account, "max_order": ceiling}, headers={"Cache-Control": "no-store"})


class StartBody(BaseModel):
    mode: Literal["public", "demo", "real"] = "public"
    symbols: list[str] = Field(default_factory=list, max_length=20)


@app.get("/api/bot/status")
async def bot_status(request: Request):
    local_only(request)
    return engine.status()


@app.post("/api/bot/start")
async def bot_start(body: StartBody, request: Request):
    local_only(request)
    try:
        engine.start(body.mode, [s.strip() for s in body.symbols if s.strip()] or None)
    except AuthError as e:
        raise HTTPException(e.status, str(e)) from None
    except RuntimeError as e:
        raise HTTPException(409, str(e)) from None
    return engine.status()


@app.post("/api/bot/stop")
async def bot_stop(request: Request):
    local_only(request)
    await engine.stop()
    return engine.status()


@app.get("/api/data/candles")
async def data_candles(symbol: str, request: Request, granularity: int = 60, limit: int = 300):
    local_only(request)
    return storage.recent_candles(symbol, granularity, max(1, min(limit, 5000)))


@app.get("/api/data/ticks")
async def data_ticks(symbol: str, request: Request, limit: int = 300):
    local_only(request)
    return storage.recent_ticks(symbol, max(1, min(limit, 5000)))


@app.get("/api/data/trades")
async def data_trades(request: Request, limit: int = 100):
    local_only(request)
    return storage.recent_trades(max(1, min(limit, 1000)))


@app.get("/api/data/stats")
async def data_stats(request: Request):
    local_only(request)
    return storage.stats()
