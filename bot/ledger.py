"""Livro de sinais prospectivo: a prova de vantagem que não depende do passado.

Cada previsão é registrada ANTES do resultado, com a chance de ganhar o contrato e o ponto de
empate do payout naquele momento, e conferida depois pelas regras do Rise/Fall:
- por ticks: entrada = 1º tick depois do sinal; saída = N-ésimo tick depois da entrada;
- por minutos: entrada = 1º tick depois do sinal; saída = tick no vencimento (último tick até entrada + prazo);
- empate perde.

Só existe um sinal aberto por ativo e prazo: amostras sobrepostas não são independentes e inflariam
a significância. O registro não depende de o sinal ser forte (amostragem sem viés): todos os sinais
servem para medir a calibração, e o subconjunto "acima do empate do payout" mede a vantagem.
"""
from __future__ import annotations

import math
import threading
import time
from dataclasses import dataclass

from scipy import stats

VERDICTS = {
    "sem_dados": "Poucos sinais conferidos para concluir qualquer coisa",
    "sem_vantagem": "Sem vantagem: o acerto não supera o empate do payout",
    "inconclusivo": "Promissor, mas ainda pode ser sorte",
    "demonstrada": "Vantagem estatística demonstrada nos sinais prospectivos",
}
MIN_QUALIFIED = 200  # sinais acima do empate exigidos para declarar vantagem
ALPHA = 0.01


@dataclass
class Open:
    id: int
    symbol: str
    spec: str  # "t5" = 5 ticks, "m5" = 5 minutos
    epoch: int
    direction: str
    p_win: float
    breakeven: float
    payout: float
    entry: float | None = None
    entry_epoch: int | None = None
    ticks: int = 0


def spec_of(duration_min: int, horizon_ticks: int) -> str:
    return f"m{duration_min}" if duration_min else f"t{horizon_ticks}"


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return 0.0, 1.0
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, c - h), min(1.0, c + h)


class Ledger:
    def __init__(self, storage):
        self.storage = storage
        self.open: dict[tuple[str, str], Open] = {}
        self._prev: dict[str, tuple[int, float]] = {}
        self._lock = threading.Lock()

    def record(self, symbol: str, spec: str, epoch: int, p_win_call: float, p_win_put: float,
               payout: float, payout_source: str, source: str = "ia", payout_put: float | None = None) -> Open | None:
        """Registra a previsão atual se não houver outro sinal aberto neste ativo e prazo.
        `payout` é o da compra (CALL); `payout_put` o da venda (PUT), quando diferente. A direção é a de
        maior valor esperado, a mesma regra do robô."""
        key = (symbol, spec)
        with self._lock:
            if key in self.open:
                return None
            pp = payout if payout_put is None else payout_put
            ev_c, ev_p = p_win_call * (1 + payout) - 1, p_win_put * (1 + pp) - 1
            direction, p_win = ("CALL", p_win_call) if ev_c >= ev_p else ("PUT", p_win_put)
            if direction == "PUT":
                payout = pp
            be = 1.0 / (1.0 + payout)
            sid = self.storage.add_signal(symbol, spec, int(epoch), direction, float(p_win), be, float(payout),
                                          payout_source, source)
            o = Open(sid, symbol, spec, int(epoch), direction, float(p_win), be, float(payout))
            self.open[key] = o
            return o

    def on_tick(self, symbol: str, epoch: int, quote: float) -> None:
        epoch, quote = int(epoch), float(quote)
        with self._lock:
            prev = self._prev.get(symbol)
            if prev is not None and epoch <= prev[0]:
                return  # repetido ou fora de ordem: contaria um tick a mais na saída por ticks
            for key, o in list(self.open.items()):
                if o.symbol != symbol:
                    continue
                if o.entry is None:
                    if epoch > o.epoch:
                        o.entry, o.entry_epoch = quote, epoch
                    continue
                o.ticks += 1
                exit_q = None
                if o.spec.startswith("t") and o.ticks >= int(o.spec[1:]):
                    exit_q = quote
                elif o.spec.startswith("m") and epoch >= o.entry_epoch + 60 * int(o.spec[1:]):
                    exit_q = quote if (epoch == o.entry_epoch + 60 * int(o.spec[1:]) or prev is None) else prev[1]
                if exit_q is None:
                    continue
                if exit_q == o.entry:
                    result = "empate"
                else:
                    result = "ganho" if (exit_q > o.entry) == (o.direction == "CALL") else "perda"
                self.storage.settle_signal(o.id, o.entry, o.entry_epoch, exit_q, epoch, result)
                del self.open[key]
            self._prev[symbol] = (epoch, quote)

    def discard(self, symbol: str) -> None:
        with self._lock:
            for key, o in list(self.open.items()):
                if o.symbol == symbol:
                    self.storage.settle_signal(o.id, o.entry, o.entry_epoch, None, None, None)
                    del self.open[key]
        self.storage.drop_unsettled_signals()

    # ---- estatística ----
    def report(self, symbol: str | None = None, spec: str | None = None, since: int = 0, tests: int = 1) -> dict:
        rows = self.storage.signals(symbol, spec, since)
        return evaluate(rows, tests)


def evaluate(rows: list[dict], tests: int = 1) -> dict:
    """Calibração de todos os sinais + vantagem no subconjunto acima do empate do payout."""
    rows = [r for r in rows if r.get("result")]
    n = len(rows)
    out: dict = {"n": n, "open_note": "Conta só sinais já conferidos; cada sinal foi registrado antes do resultado."}
    if n == 0:
        out.update(verdict="sem_dados", verdict_text=VERDICTS["sem_dados"])
        return out
    wins = [r["result"] == "ganho" for r in rows]
    p = [min(0.999, max(0.001, float(r["p_win"]))) for r in rows]
    base = sum(wins) / n
    brier = sum((pi - w) ** 2 for pi, w in zip(p, wins)) / n
    brier_base = sum((base - w) ** 2 for w in wins) / n
    ll = -sum(math.log(pi if w else 1 - pi) for pi, w in zip(p, wins)) / n
    ll_coin = math.log(2)
    bins = []
    for lo, hi in ((0.0, 0.48), (0.48, 0.5), (0.5, 0.52), (0.52, 0.55), (0.55, 0.6), (0.6, 1.01)):
        sel = [(pi, w) for pi, w in zip(p, wins) if lo <= pi < hi]
        if sel:
            k = sum(w for _, w in sel)
            lo_ci, hi_ci = wilson(k, len(sel))
            bins.append({"range": f"{lo:.0%}–{min(hi, 1):.0%}", "n": len(sel), "predicted": sum(x for x, _ in sel) / len(sel),
                         "actual": k / len(sel), "ci": [lo_ci, hi_ci]})
    ties = sum(1 for r in rows if r["result"] == "empate")
    out.update(win_rate=base, ties=ties, brier=brier, brier_base=brier_base, logloss=ll, logloss_coin=ll_coin,
               calibration=bins)
    q = [r for r in rows if float(r["p_win"]) > float(r["breakeven"])]
    nq = len(q)
    kq = sum(1 for r in q if r["result"] == "ganho")
    be = (sum(float(r["breakeven"]) for r in q) / nq) if nq else None
    profits = [float(r["payout"]) if r["result"] == "ganho" else -1.0 for r in q]
    ev = (sum(profits) / nq) if nq else None
    sd = math.sqrt(sum((x - ev) ** 2 for x in profits) / (nq - 1)) if nq > 1 else None
    pv = float(stats.binomtest(kq, nq, be, alternative="greater").pvalue) if nq else None
    p_adj = None if pv is None else min(1.0, pv * max(1, tests))
    out["qualified"] = {"n": nq, "wins": kq, "win_rate": (kq / nq) if nq else None,
                        "win_ci": list(wilson(kq, nq)) if nq else None, "breakeven": be,
                        "ev_per_unit": ev, "ev_ci": [ev - 1.96 * sd / math.sqrt(nq), ev + 1.96 * sd / math.sqrt(nq)] if sd else None,
                        "p_value": pv, "p_adjusted": p_adj}
    if nq < 50:
        v = "sem_dados"
    elif p_adj is not None and p_adj < ALPHA and nq >= MIN_QUALIFIED and ev is not None and ev > 0 \
            and out["qualified"]["ev_ci"] and out["qualified"]["ev_ci"][0] > 0:
        v = "demonstrada"
    elif ev is not None and ev > 0 and p_adj is not None and p_adj < 0.2:
        v = "inconclusivo"
    else:
        v = "sem_vantagem"
    out.update(verdict=v, verdict_text=VERDICTS[v], generated_at=int(time.time()))
    return out
