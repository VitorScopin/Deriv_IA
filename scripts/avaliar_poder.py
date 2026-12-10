"""Teste de poder e de falso positivo do sistema inteiro (IA + livro de sinais prospectivo).

Gera dois mercados sintéticos com sementes fixas (resultado reproduzível):
- "aleatorio": passeio aleatório com preços arredondados (há empates, como nos índices reais).
  O sistema NÃO pode declarar vantagem aqui.
- "vantagem": retornos com memória (AR(1), phi > 0): existe vantagem real e conhecida.
  O sistema PRECISA encontrá-la.

Os sinais passam pelo mesmo Livro de sinais usado ao vivo (entrada no tick seguinte, saída no
N-ésimo tick, empate perde, um sinal aberto por vez) com payout de 95%.

Uso: python -m scripts.avaliar_poder [ticks] [phi]
"""
from __future__ import annotations

import json
import sys
import time

import numpy as np

from bot.ledger import Ledger, evaluate
from bot.predict.predictor import Predictor
from bot.storage import Storage


def market(kind: str, n: int, seed: int, phi: float = 0.3) -> list[tuple[int, float]]:
    rng = np.random.default_rng(seed)
    e = rng.standard_normal(n) * 0.0004
    r = np.empty(n)
    r[0] = e[0]
    for i in range(1, n):
        r[i] = (phi * r[i - 1] if kind == "vantagem" else 0.0) + e[i]
    prices = np.round(1000 * np.exp(np.cumsum(r)), 2)
    return [(1_700_000_000 + 2 * i, float(p)) for i, p in enumerate(prices)]


def run(kind: str, n: int, seed: int, phi: float, horizon: int = 5, warm: int = 800, payout: float = 0.95) -> dict:
    rows = market(kind, n, seed, phi)
    pred = Predictor("SIM", horizon=horizon)
    pred.tree.background = False  # reproduzível
    st = Storage(":memory:")
    led = Ledger(st)
    t0 = time.time()
    for i, (ep, q) in enumerate(rows):
        led.on_tick("SIM", ep, q)
        p = pred.on_tick(ep, q)
        if p is not None and i >= warm and not p.get("abstain"):  # igual ao vivo: abstenção não é sinal
            led.record("SIM", f"t{horizon}", ep, p["p_win_call"], p["p_win_put"], payout, "fixo 95%")
    rep = evaluate(st.signals("SIM"))
    q = rep.get("qualified") or {}
    return {"mercado": kind, "ticks": n, "phi": phi if kind == "vantagem" else 0.0, "segundos": round(time.time() - t0, 1),
            "sinais": rep["n"], "acerto_todos": round(rep.get("win_rate") or 0, 4), "empates": rep.get("ties"),
            "brier": round(rep.get("brier") or 0, 4), "brier_base": round(rep.get("brier_base") or 0, 4),
            "sinais_acima_empate": q.get("n"), "acerto_acima_empate": None if q.get("win_rate") is None else round(q["win_rate"], 4),
            "empate_payout": None if q.get("breakeven") is None else round(q["breakeven"], 4),
            "ev_por_unidade": None if q.get("ev_per_unit") is None else round(q["ev_per_unit"], 4),
            "p_valor": q.get("p_value"), "veredito": rep.get("verdict"),
            "metodo_conjunto_status": pred.method_status("conjunto"),
            "redundancia": pred.redundancy(),
            "calibracao": rep.get("calibration")}


if __name__ == "__main__":
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 12000
    cases = [("aleatorio", 11, 0.0), ("aleatorio", 12, 0.0), ("aleatorio", 13, 0.0),
             ("vantagem", 11, 0.3), ("vantagem", 11, 0.5)]
    for kind, seed, phi in cases:
        r = run(kind, n, seed, phi)
        r["semente"] = seed
        print(json.dumps(r, ensure_ascii=False, default=str), flush=True)
