"""Troca o token permanente por uma URL WebSocket temporária (OTP)."""
from __future__ import annotations

import re
from urllib.parse import parse_qs, urlsplit

import httpx

from .config import OTP_URL, PUBLIC_WS_URL, Settings


class AuthError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def check_mode_allowed(mode: str, settings: Settings) -> None:
    if mode not in {"public", "demo", "real"}:
        raise AuthError(400, "Modo inválido")
    if mode == "real" and (not settings.enable_real or settings.real_max_order <= 0):
        raise AuthError(403, "Modo real bloqueado na configuração local")


async def get_ws_url(mode: str, settings: Settings) -> tuple[str, str]:
    """Retorna (url_websocket, conta). Modo público não precisa de credenciais."""
    check_mode_allowed(mode, settings)
    if mode == "public":
        return PUBLIC_WS_URL, ""
    account, token = settings.credentials(mode)
    if not token or not settings.app_id or not re.fullmatch(r"[A-Za-z0-9_-]{3,64}", account):
        raise AuthError(503, "Configure App ID, conta e token em .env")
    try:
        async with httpx.AsyncClient(timeout=15, follow_redirects=False) as client:
            response = await client.post(
                OTP_URL.format(account=account),
                headers={"Authorization": f"Bearer {token}", "Deriv-App-ID": settings.app_id},
            )
        response.raise_for_status()
        url = response.json()["data"]["url"]
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        raise AuthError(502, "Falha na autenticação Deriv: confira ID, permissões e token") from None
    p = urlsplit(url)
    if p.scheme != "wss" or p.netloc != "api.derivws.com" or p.path != f"/trading/v1/options/ws/{mode}" or not parse_qs(p.query).get("otp"):
        raise AuthError(502, "Conta não corresponde ao ambiente solicitado")
    return url, account
