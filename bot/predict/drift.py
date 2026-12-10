"""Detector de mudança de comportamento (ADWIN, Bifet & Gavaldà 2007), na linha do que a
biblioteca river (BSD-3) usa para aprendizado em fluxo. Reescrito de forma enxuta: guarda uma
janela de acertos/erros e, se a média do trecho antigo e a do recente diferem mais do que o
limite estatístico de Hoeffding, descarta o trecho antigo e avisa que o mercado mudou."""
from __future__ import annotations

import math
from collections import deque


class Adwin:
    def __init__(self, delta: float = 0.002, max_len: int = 2000, check_every: int = 16, min_side: int = 40):
        self.delta = delta
        self.window: deque = deque(maxlen=max_len)
        self.check_every = check_every
        self.min_side = min_side
        self.changes = 0
        self._n = 0

    def add(self, x: float) -> bool:
        self.window.append(float(x))
        self._n += 1
        if self._n % self.check_every or len(self.window) < 2 * self.min_side:
            return False
        w = list(self.window)
        n = len(w)
        total = sum(w)
        head = 0.0
        ln = math.log(4 * n / self.delta)
        for cut in range(self.min_side, n - self.min_side + 1, self.check_every):
            head = sum(w[:cut]) if cut == self.min_side else head + sum(w[cut - self.check_every:cut])
            n0, n1 = cut, n - cut
            m0, m1 = head / n0, (total - head) / n1
            m = 1 / (1 / n0 + 1 / n1)
            var = max(1e-6, (total / n) * (1 - total / n))
            eps = math.sqrt(2 * var * ln / m) + 2 * ln / (3 * m)
            if abs(m0 - m1) > eps:
                for _ in range(cut):
                    self.window.popleft()
                self.changes += 1
                return True
        return False

    @property
    def mean(self) -> float | None:
        return (sum(self.window) / len(self.window)) if self.window else None
