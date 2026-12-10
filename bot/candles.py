"""Agrega ticks em velas OHLC de granularidade fixa (segundos)."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Candle:
    epoch: int
    open: float
    high: float
    low: float
    close: float
    ticks: int = 1


class CandleBuilder:
    def __init__(self, granularity: int):
        self.granularity = granularity
        self.current: Candle | None = None

    def add(self, epoch: int, quote: float) -> tuple[Candle | None, Candle]:
        """Retorna (vela fechada ou None, vela atual)."""
        start = epoch - epoch % self.granularity
        closed = None
        c = self.current
        if c is None or start > c.epoch:
            closed = c
            self.current = Candle(start, quote, quote, quote, quote)
        elif start == c.epoch:
            c.high = max(c.high, quote)
            c.low = min(c.low, quote)
            c.close = quote
            c.ticks += 1
        # tick atrasado de uma vela anterior: ignorado
        return closed, self.current
