"""Troca o token permanente por uma URL WebSocket temporária (OTP)."""
from __future__ import annotations

import re
from urllib.parse import parse_qs, urlsplit

import httpx

from .config import ACCOUNTS_URL, OTP_URL, PUBLIC_WS_URL, Settings


class AuthError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def check_mode_allowed(mode: str, settings: Settings) -> None:
    if mode not in {"public", "demo", "real"}:
        raise AuthError(400, "Modo inválido")
    if mode == "real" and (not settings.enable_real or settings.real_max_order <= 0):
        raise AuthError(403, "Modo real bloqueado na configuração local")


async def list_accounts(settings: Settings, token: str | None = None) -> list[dict]:
    """Lista as contas de opções do usuário do token, cada uma marcada como demo ou real."""
    token = token or settings.credentials("demo")[1] or settings.credentials("real")[1]
    if not token or not settings.app_id:
        raise AuthError(503, "Preencha o App ID e o token em Configurações")
    try:
        async with httpx.AsyncClient(timeout=15, follow_redirects=False) as client:
            response = await client.get(ACCOUNTS_URL, headers={"Authorization": f"Bearer {token}", "Deriv-App-ID": settings.app_id})
        if response.status_code in (401, 403):
            raise AuthError(401, "A Deriv recusou o App ID ou o token. Confira os dois e as permissões do token")
        response.raise_for_status()
        rows = response.json().get("data") or []
    except AuthError:
        raise
    except (httpx.HTTPError, ValueError, AttributeError):
        raise AuthError(502, "Não consegui consultar suas contas na Deriv") from None
    accounts = []
    for r in rows:
        if not isinstance(r, dict) or r.get("account_type") not in ("demo", "real"):
            continue
        account_id = str(r.get("account_id", ""))
        if not re.fullmatch(r"[A-Za-z0-9_-]{3,64}", account_id):
            continue
        accounts.append({
            "account_id": account_id,
            "account_type": r["account_type"],
            "currency": r.get("currency", ""),
            "balance": r.get("balance"),
            "status": r.get("status", ""),
            "group": r.get("group", ""),
        })
    return accounts


def pick_account(accounts: list[dict], mode: str) -> str:
    """Primeira conta ativa do tipo pedido (ou a primeira do tipo, se nenhuma estiver ativa)."""
    same = [a for a in accounts if a["account_type"] == mode]
    active = [a for a in same if a.get("status") == "active"]
    return (active or same or [{}])[0].get("account_id", "")


async def get_ws_url(mode: str, settings: Settings) -> tuple[str, str]:
    """Retorna (url_websocket, conta). Modo público não precisa de credenciais."""
    check_mode_allowed(mode, settings)
    if mode == "public":
        return PUBLIC_WS_URL, ""
    account, token = settings.credentials(mode)
    if not token or not settings.app_id:
        raise AuthError(503, "Preencha o App ID e o token em Configurações")
    if not account:  # descobre sozinho qual conta é demo e qual é real
        account = pick_account(await list_accounts(settings, token), mode)
        if not account:
            raise AuthError(404, f"Nenhuma conta {mode} encontrada para este token")
    if not re.fullmatch(r"[A-Za-z0-9_-]{3,64}", account):
        raise AuthError(503, "ID de conta inválido")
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
