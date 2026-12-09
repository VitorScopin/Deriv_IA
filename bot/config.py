"""Configuração lida do .env. Nenhum segredo sai deste processo."""
from __future__ import annotations

import math
import os
from dataclasses import dataclass, field

from dotenv import load_dotenv

load_dotenv()

PUBLIC_WS_URL = "wss://api.derivws.com/trading/v1/options/ws/public"
ACCOUNTS_URL = "https://api.derivws.com/trading/v1/options/accounts"
OTP_URL = "https://api.derivws.com/trading/v1/options/accounts/{account}/otp"
CANDLE_GRANULARITIES = (60, 300)  # 1 e 5 minutos


def _list(name: str, default: str) -> list[str]:
    return [s.strip() for s in os.getenv(name, default).split(",") if s.strip()]


def _float(name: str, default: float) -> float:
    try:
        value = float(os.getenv(name, str(default)))
    except ValueError:
        return default
    return value if math.isfinite(value) else default


@dataclass
class Settings:
    app_id: str = field(default_factory=lambda: os.getenv("DERIV_APP_ID", "").strip())
    enable_real: bool = field(default_factory=lambda: os.getenv("DERIV_ENABLE_REAL", "false").lower() == "true")
    real_max_order: float = field(default_factory=lambda: _float("DERIV_REAL_MAX_ORDER", 0.0))
    # perda máxima por dia somando robô e operações manuais sincronizadas (0 = sem limite)
    daily_max_loss: float = field(default_factory=lambda: _float("BOT_DAILY_MAX_LOSS", 0.0))
    # permite o robô no real sem vantagem demonstrada (exige limite diário e confirmação a cada início)
    real_skip_proof: bool = field(default_factory=lambda: os.getenv("DERIV_REAL_SKIP_PROOF", "false").lower() == "true")
    db_path: str = field(default_factory=lambda: os.getenv("BOT_DB_PATH", "data/deriv_ia.db"))
    mode: str = field(default_factory=lambda: os.getenv("BOT_MODE", "public").lower())
    symbols: list[str] = field(default_factory=lambda: _list("BOT_SYMBOLS", "R_100,R_50,1HZ100V"))
    history_count: int = field(default_factory=lambda: int(_float("BOT_HISTORY_COUNT", 1000)))
    sync_interval: float = field(default_factory=lambda: _float("BOT_SYNC_INTERVAL", 60.0))
    horizon: int = field(default_factory=lambda: max(1, int(_float("BOT_HORIZON", 5))))
    autostart: bool = field(default_factory=lambda: os.getenv("BOT_AUTOSTART", "false").lower() == "true")

    def credentials(self, mode: str) -> tuple[str, str]:
        """(conta, token). O token é um só (DERIV_TOKEN); DERIV_DEMO_TOKEN/DERIV_REAL_TOKEN, se existirem, têm prioridade."""
        prefix = "DERIV_" + mode.upper()
        token = os.getenv(prefix + "_TOKEN", "").strip() or os.getenv("DERIV_TOKEN", "").strip()
        return os.getenv(prefix + "_ACCOUNT_ID", "").strip(), token
