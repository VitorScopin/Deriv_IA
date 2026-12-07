"""Local-only OTP bootstrap; permanent tokens never reach the browser."""
import os
import re
import math
from typing import Literal
from urllib.parse import urlsplit, parse_qs
import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import JSONResponse
load_dotenv()
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
ORIGINS = {"http://localhost:5173", "http://127.0.0.1:5173"}

@app.post("/api/session/{mode}")
async def session(mode: Literal["demo", "real"], request: Request):
    if not request.client or request.client.host not in {"127.0.0.1", "::1"} or request.headers.get("origin") not in ORIGINS or request.headers.get("x-deriv-office") != "1":
        raise HTTPException(403, "Somente aplicação local")
    ceiling = 0.0
    if mode == "real":
        try:
            ceiling = float(os.getenv("DERIV_REAL_MAX_ORDER", "0"))
        except ValueError:
            ceiling = 0
        if os.getenv("DERIV_ENABLE_REAL", "false").lower() != "true" or not math.isfinite(ceiling) or ceiling <= 0:
            raise HTTPException(403, "Modo real bloqueado na configuração local")
    prefix = "DERIV_" + mode.upper()
    account = os.getenv(prefix + "_ACCOUNT_ID", "").strip()
    token = os.getenv(prefix + "_TOKEN", "").strip()
    app_id = os.getenv("DERIV_APP_ID", "").strip()
    if not token or not app_id or not re.fullmatch(r"[A-Za-z0-9_-]{3,64}", account):
        raise HTTPException(503, "Configure App ID, conta e token em .env")
    try:
        async with httpx.AsyncClient(timeout=15, follow_redirects=False) as client:
            response = await client.post(f"https://api.derivws.com/trading/v1/options/accounts/{account}/otp", headers={"Authorization": f"Bearer {token}", "Deriv-App-ID": app_id})
        response.raise_for_status()
        url = response.json()["data"]["url"]
        p = urlsplit(url)
        if p.scheme != "wss" or p.netloc != "api.derivws.com" or p.path != f"/trading/v1/options/ws/{mode}" or not parse_qs(p.query).get("otp"):
            raise HTTPException(502, "Conta não corresponde ao ambiente solicitado")
    except HTTPException:
        raise
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        raise HTTPException(502, "Falha na autenticação Deriv: confira ID, permissões e token") from None
    return JSONResponse({"url": url, "account": account, "max_order": ceiling}, headers={"Cache-Control": "no-store"})
