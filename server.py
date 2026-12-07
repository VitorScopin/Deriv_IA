"""Servidor local: OTP para a interface e controle do motor do robô.
Tokens permanentes nunca chegam ao navegador."""
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

import math
import os
import re

from bot.auth import AuthError, get_ws_url
from bot.envfile import update_env_file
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
    # Sem Origin só em pedidos da mesma origem: o cabeçalho próprio obriga outros sites a passar por CORS, que não está liberado.
    origin = request.headers.get("origin")
    if not request.client or request.client.host not in {"127.0.0.1", "::1"} or (origin is not None and origin not in ORIGINS) or request.headers.get("x-deriv-office") != "1":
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


ENV_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
ID_RE = re.compile(r"^[A-Za-z0-9_-]{0,64}$")
TOKEN_RE = re.compile(r"^[A-Za-z0-9_.:-]{0,512}$")


def _masked(token: str) -> str:
    return ("••••" + token[-4:]) if len(token) > 8 else ("••••" if token else "")


def _config_view() -> dict:
    demo_account, demo_token = settings.credentials("demo")
    real_account, real_token = settings.credentials("real")
    return {
        "app_id": settings.app_id,
        "demo_account": demo_account,
        "demo_token": _masked(demo_token),
        "real_account": real_account,
        "real_token": _masked(real_token),
        "enable_real": settings.enable_real,
        "real_max_order": settings.real_max_order,
    }


class ConfigBody(BaseModel):
    app_id: str = ""
    demo_account: str = ""
    demo_token: str = ""  # vazio = manter o atual
    real_account: str = ""
    real_token: str = ""  # vazio = manter o atual
    enable_real: bool = False
    real_max_order: float = 0.0
    clear_demo_token: bool = False
    clear_real_token: bool = False


@app.get("/api/config")
async def get_config(request: Request):
    local_only(request)
    return JSONResponse(_config_view(), headers={"Cache-Control": "no-store"})


@app.post("/api/config")
async def save_config(body: ConfigBody, request: Request):
    """Grava no .env local. Os tokens nunca voltam inteiros para o navegador."""
    local_only(request)
    for value in (body.app_id, body.demo_account, body.real_account):
        if not ID_RE.fullmatch(value.strip()):
            raise HTTPException(400, "App ID e contas aceitam só letras, números, _ e -")
    for value in (body.demo_token, body.real_token):
        if not TOKEN_RE.fullmatch(value.strip()):
            raise HTTPException(400, "Token com caracteres inválidos")
    if not math.isfinite(body.real_max_order) or body.real_max_order < 0:
        raise HTTPException(400, "Teto por ordem inválido")
    if body.enable_real and body.real_max_order <= 0:
        raise HTTPException(400, "Para habilitar o modo real, defina um teto por ordem maior que zero")
    values = {
        "DERIV_APP_ID": body.app_id.strip(),
        "DERIV_DEMO_ACCOUNT_ID": body.demo_account.strip(),
        "DERIV_REAL_ACCOUNT_ID": body.real_account.strip(),
        "DERIV_ENABLE_REAL": "true" if body.enable_real else "false",
        "DERIV_REAL_MAX_ORDER": f"{body.real_max_order:g}",
    }
    if body.demo_token.strip() or body.clear_demo_token:
        values["DERIV_DEMO_TOKEN"] = "" if body.clear_demo_token else body.demo_token.strip()
    if body.real_token.strip() or body.clear_real_token:
        values["DERIV_REAL_TOKEN"] = "" if body.clear_real_token else body.real_token.strip()
    update_env_file(ENV_PATH, values, template=ENV_PATH + ".example")
    settings.app_id = values["DERIV_APP_ID"]
    settings.enable_real = body.enable_real
    settings.real_max_order = body.real_max_order
    return JSONResponse(_config_view(), headers={"Cache-Control": "no-store"})
