"""Roda o motor sem a interface: python -m bot"""
import asyncio
import logging

from .config import Settings
from .engine import Engine
from .storage import Storage


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    settings = Settings()
    engine = Engine(settings, Storage(settings.db_path))
    engine.start()
    while engine.running:
        await asyncio.sleep(30)
        s = engine.status()
        logging.info("estado=%s ticks=%s operações=%s erro=%s", s["state"], s["ticks_saved"], s["trades_synced"], s["last_error"] or "-")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
