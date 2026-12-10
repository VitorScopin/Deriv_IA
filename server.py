"""Servidor local: OTP para a interface e controle do motor do robô.
Tokens permanentes nunca chegam ao navegador."""
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

import asyncio
import math
import time
import os
import re

from bot.auth import AuthError, get_ws_url, list_accounts, pick_account
from bot.envfile import update_env_file
from bot.config import Settings
from bot.engine import Engine
from bot.trader import TraderConfig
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
    await engine.trader.stop("Motor desligado")
    await engine.stop()
    return engine.status()


class WatchBody(BaseModel):
    symbol: str = Field(min_length=2, max_length=30, pattern=r"^\w+$")


@app.post("/api/bot/watch")
async def bot_watch(body: WatchBody, request: Request):
    """Pede ao motor para acompanhar e prever este ativo (liga o motor em modo público se preciso)."""
    local_only(request)
    try:
        await engine.watch(body.symbol)
    except AuthError as e:
        raise HTTPException(e.status, str(e)) from None
    return engine.status()


@app.get("/api/limits")
async def limits(symbol: str, request: Request):
    """Prazos de Sobe/Desce que a Deriv aceita neste ativo (para a tela desabilitar os que não servem)."""
    local_only(request)
    from bot.trader import allowed_durations
    lim = await engine.contract_limits(symbol)
    return {"symbol": symbol, "allowed": allowed_durations(lim, engine.settings.horizon), "limits": lim,
            "market": engine.symbol_issues.get(symbol)}


@app.get("/api/predict")
async def predict(symbol: str, request: Request, recent: int = 300, duration: int = 0):
    """Previsão ao vivo. duration=0: por ticks; 1..15: por tempo (minutos), feita sobre velas."""
    local_only(request)
    if duration:
        from bot.trader import DURATIONS
        if duration not in DURATIONS:
            raise HTTPException(400, "Duração inválida")
        if engine.predictor(symbol) is None:  # motor ainda carregando o ativo
            return {"symbol": symbol, "ready": False, "engine": engine.status()["state"], "trader": engine.trader.status()}
        key = engine.time_key(symbol, duration)
        engine.mark_watched(key)
        pred = await engine.ensure_time_predictor(*key)
    else:
        pred = engine.predictor(symbol)
    if pred is None:
        return {"symbol": symbol, "ready": False, "engine": engine.status()["state"], "trader": engine.trader.status()}
    with pred.lock:
        data = pred.snapshot(max(10, min(recent, 2000)))
    data["engine"] = engine.status()["state"]
    data["trader"] = engine.trader.status()
    return data


class TraderBody(BaseModel):
    mode: Literal["demo", "real"] = "demo"
    symbol: str = Field(min_length=2, max_length=30, pattern=r"^\w+$")
    profile: Literal["conservador", "moderado", "agressivo"] = "moderado"
    stake: float = Field(gt=0)
    target: float = Field(gt=0)
    stop_loss: float = Field(default=0, ge=0)
    duration: int = Field(default=0, ge=0, le=60)
    recovery: Literal["nenhuma", "soros", "martingale_curto", "parcial"] = "nenhuma"
    recovery_levels: int = Field(default=2, ge=1, le=3)
    accept_unproven: bool = False
    practice: bool = False


@app.get("/api/trader/status")
async def trader_status(request: Request):
    local_only(request)
    return engine.trader.status()


@app.post("/api/trader/start")
async def trader_start(body: TraderBody, request: Request):
    """Liga o robô: ele opera sozinho até a meta, o stop de perda ou você parar."""
    local_only(request)
    try:
        await engine.trader.start(TraderConfig(**body.model_dump()))
    except (ValueError, RuntimeError, AuthError) as e:
        raise HTTPException(400, str(e)) from None
    return engine.trader.status()


@app.get("/api/trader/sessions")
async def trader_sessions(request: Request):
    local_only(request)
    return storage.list_sessions()


@app.get("/api/trader/report")
async def trader_report(request: Request, session_id: int | None = None):
    """Relatório de uma sessão salva, ou da sessão atual (ao vivo) se não indicar id."""
    local_only(request)
    if session_id is None:
        return engine.trader.last_report if not engine.trader.active and engine.trader.last_report else engine.trader.report()
    rep = storage.get_session(session_id)
    if rep is None:
        raise HTTPException(404, "Sessão não encontrada")
    return rep


class BacktestIn(BaseModel):
    symbol: str = "R_100"
    profile: str = "moderado"
    duration: int = 0  # 0 = ticks; >0 = minutos (usa velas)
    stake: float = 1.0
    payout: float | None = None  # None = mediana das cotações reais salvas (ou 95% se não houver)
    recovery_levels: int = Field(default=2, ge=1, le=3)


def _payout_for(symbol: str, duration: int, given: float | None, direction: str | None = None) -> tuple[float, str]:
    if given is not None:
        return given, "informado"
    label = f"{duration} min" if duration else "ticks"
    q = storage.payout_ratio(symbol, label, contract_type=direction) or storage.payout_ratio(symbol, label)
    return (q["median"], f"mediana de {q['n']} cotações reais") if q else (0.95, "presumido (sem cotações salvas)")


@app.post("/api/backtest")
async def backtest(body: BacktestIn, request: Request):
    """Repassa o histórico salvo pela IA e pelas regras do perfil, com payout fixo."""
    local_only(request)
    from bot.backtest import run_backtest
    from bot.trader import DURATIONS, PROFILES

    if body.profile not in PROFILES or body.duration not in DURATIONS:
        raise HTTPException(400, "Perfil ou prazo inválido")
    if (body.payout is not None and not 0.1 <= body.payout <= 2.0) or body.stake <= 0:
        raise HTTPException(400, "Payout ou valor inválido")
    payout, source = _payout_for(body.symbol, body.duration, body.payout, "CALL")
    payout_put, _ = _payout_for(body.symbol, body.duration, body.payout, "PUT")
    from bot.backtest import load_rows

    rows, kw = load_rows(storage, body.symbol, body.duration, engine.time_key, settings.horizon)
    if len(rows) < 600:
        raise HTTPException(400, f"Histórico curto ({len(rows)} pontos). Deixe o robô coletando mais um pouco.")
    res = await asyncio.to_thread(run_backtest, rows, symbol=body.symbol, profile=body.profile,
                                  stake=body.stake, payout=payout, payout_put=payout_put, recovery_levels=body.recovery_levels, **kw)
    return {**res, "payout_source": source}


class ScanIn(BaseModel):
    profile: str = "moderado"
    payout: float | None = None


SCAN: dict = {"running": False, "results": [], "done": 0, "total": 0}


@app.post("/api/scan")
async def scan_start(body: ScanIn, request: Request):
    """Procura onde há vantagem comprovada: backtest em cada ativo com histórico e em vários prazos."""
    local_only(request)
    from bot.trader import PROFILES

    if body.profile not in PROFILES or (body.payout is not None and not 0.1 <= body.payout <= 2.0):
        raise HTTPException(400, "Perfil ou payout inválido")
    if SCAN["running"]:
        raise HTTPException(409, "A busca já está rodando")
    symbols = list(dict.fromkeys([*engine.symbols, *storage.symbols()]))
    combos = [(s, d) for s in symbols for d in (0, 1, 5)]
    SCAN.update(running=True, results=[], done=0, total=len(combos), profile=body.profile, payout=body.payout,
                started_at=int(time.time()))
    asyncio.create_task(_scan(combos, body.profile, body.payout))
    return SCAN


async def _scan(combos, profile, payout):
    from bot.backtest import load_rows, proof, run_backtest

    try:
        tested = []
        for symbol, duration in combos:
            rows, kw = load_rows(storage, symbol, duration, engine.time_key, settings.horizon)
            if len(rows) >= 600:
                pay, _ = _payout_for(symbol, duration, payout, "CALL")
                pay_put, _ = _payout_for(symbol, duration, payout, "PUT")
                res = await asyncio.to_thread(run_backtest, rows, symbol=symbol, profile=profile, payout=pay,
                                              payout_put=pay_put, **kw)
                tested.append((symbol, duration, res))
            else:
                SCAN["results"].append({"symbol": symbol, "duration": duration, "skipped": f"histórico curto ({len(rows)} pontos)"})
            SCAN["done"] += 1
        n = max(1, len(tested))  # correção por testar várias combinações (Bonferroni)
        for symbol, duration, res in tested:
            SCAN["results"].append({"symbol": symbol, "duration": duration, "trades": res["trades"],
                                    "profit": res["profit"], "win_rate": res["win_rate"], "payout": res["payout"],
                                    "random_profit": res["random"]["profit"], "proof": proof(res, n)})
        SCAN["results"].sort(key=lambda r: (not (r.get("proof") or {}).get("ok"), "proof" not in r, -(r.get("profit") or 0)))
    finally:
        SCAN["running"] = False


@app.get("/api/scan")
async def scan_status(request: Request):
    local_only(request)
    return SCAN


@app.get("/api/ledger")
async def ledger_report(request: Request, symbol: str | None = None, duration: int | None = None):
    """Livro de sinais prospectivo: calibração e vantagem medidas só em sinais registrados antes do resultado."""
    local_only(request)
    keys = storage.signal_keys()
    tests = max(1, len(keys))
    if symbol is not None and duration is not None:
        spec = f"m{duration}" if duration else f"t{settings.horizon}"
        return {"symbol": symbol, "spec": spec, "tests": tests,
                **await asyncio.to_thread(engine.ledger.report, symbol, spec, 0, tests)}
    out = []
    for sym, spec in keys:
        rep = await asyncio.to_thread(engine.ledger.report, sym, spec, 0, tests)
        out.append({"symbol": sym, "spec": spec, "n": rep["n"], "verdict": rep.get("verdict"),
                    "verdict_text": rep.get("verdict_text"), "qualified": rep.get("qualified")})
    return {"tests": tests, "keys": out}


@app.post("/api/trader/stop")
async def trader_stop(request: Request):
    local_only(request)
    await engine.trader.stop()
    return engine.trader.status()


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
detected_accounts: list[dict] = []


def _masked(token: str) -> str:
    return ("••••" + token[-4:]) if len(token) > 8 else ("••••" if token else "")


def _config_view(detect_error: str = "") -> dict:
    return {
        "app_id": settings.app_id,
        "token": _masked(settings.credentials("demo")[1] or settings.credentials("real")[1]),
        "demo_account": settings.credentials("demo")[0],
        "real_account": settings.credentials("real")[0],
        "accounts": detected_accounts,
        "detect_error": detect_error,
        "enable_real": settings.enable_real,
        "real_max_order": settings.real_max_order,
        "real_skip_proof": settings.real_skip_proof,
        "daily_max_loss": settings.daily_max_loss,
    }


async def _detect_and_save() -> str:
    """Consulta as contas do token e grava a conta demo e a real no .env. Retorna erro em texto, se houver."""
    global detected_accounts
    try:
        accounts = await list_accounts(settings)
    except AuthError as e:
        return str(e)
    detected_accounts = accounts
    values = {}
    for mode in ("demo", "real"):
        current = settings.credentials(mode)[0]
        ids = {a["account_id"] for a in accounts if a["account_type"] == mode}
        if current not in ids:
            values[f"DERIV_{mode.upper()}_ACCOUNT_ID"] = pick_account(accounts, mode)
    if values:
        update_env_file(ENV_PATH, values, template=ENV_PATH + ".example")
    if not accounts:
        return "O token não tem nenhuma conta de opções"
    return ""


class ConfigBody(BaseModel):
    app_id: str = ""
    token: str = ""  # vazio = manter o atual
    demo_account: str | None = None  # escolha manual entre as contas detectadas
    real_account: str | None = None
    enable_real: bool = False
    real_max_order: float = 0.0
    real_skip_proof: bool = False
    daily_max_loss: float = 0.0


@app.get("/api/config")
async def get_config(request: Request):
    local_only(request)
    return JSONResponse(_config_view(), headers={"Cache-Control": "no-store"})


@app.post("/api/config")
async def save_config(body: ConfigBody, request: Request):
    """Grava App ID e token no .env local e descobre sozinho as contas demo e real.
    O token nunca volta inteiro para o navegador."""
    local_only(request)
    if not ID_RE.fullmatch(body.app_id.strip()) or not TOKEN_RE.fullmatch(body.token.strip()):
        raise HTTPException(400, "App ID ou token com caracteres inválidos")
    for value in (body.demo_account, body.real_account):
        if value is not None and not ID_RE.fullmatch(value.strip()):
            raise HTTPException(400, "ID de conta inválido")
    if not math.isfinite(body.real_max_order) or body.real_max_order < 0:
        raise HTTPException(400, "Teto por ordem inválido")
    if body.enable_real and body.real_max_order <= 0:
        raise HTTPException(400, "Para habilitar o modo real, defina um teto por ordem maior que zero")
    if not math.isfinite(body.daily_max_loss) or body.daily_max_loss < 0:
        raise HTTPException(400, "Perda máxima por dia inválida")
    if body.real_skip_proof and (not body.enable_real or body.daily_max_loss <= 0):
        raise HTTPException(400, "Para operar no real sem vantagem comprovada, habilite o modo real e defina a perda máxima por dia")
    values = {
        "DERIV_REAL_SKIP_PROOF": "true" if body.real_skip_proof else "false",
        "BOT_DAILY_MAX_LOSS": f"{body.daily_max_loss:g}",
        "DERIV_APP_ID": body.app_id.strip(),
        "DERIV_ENABLE_REAL": "true" if body.enable_real else "false",
        "DERIV_REAL_MAX_ORDER": f"{body.real_max_order:g}",
    }
    if body.token.strip():
        values.update({"DERIV_TOKEN": body.token.strip(), "DERIV_DEMO_TOKEN": "", "DERIV_REAL_TOKEN": ""})
    if body.demo_account is not None:
        values["DERIV_DEMO_ACCOUNT_ID"] = body.demo_account.strip()
    if body.real_account is not None:
        values["DERIV_REAL_ACCOUNT_ID"] = body.real_account.strip()
    update_env_file(ENV_PATH, values, template=ENV_PATH + ".example")
    settings.app_id = values["DERIV_APP_ID"]
    settings.enable_real = body.enable_real
    settings.real_max_order = body.real_max_order
    settings.real_skip_proof = body.real_skip_proof
    settings.daily_max_loss = body.daily_max_loss
    error = await _detect_and_save() if settings.app_id and _config_view()["token"] else ""
    return JSONResponse(_config_view(error), headers={"Cache-Control": "no-store"})


@app.post("/api/config/detect")
async def detect_accounts(request: Request):
    local_only(request)
    error = await _detect_and_save()
    return JSONResponse(_config_view(error), headers={"Cache-Control": "no-store"})
