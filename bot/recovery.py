"""Técnicas de recuperação controladas.

Importante: nenhuma técnica de gestão de valor muda a expectativa de cada operação. Se a IA não
tem vantagem, recuperar só troca muitas perdas pequenas por poucas perdas grandes. Por isso todas
têm limites rígidos e passam sempre pelo gerente de risco (stop da sessão e limite diário):

- soros: depois de um ganho, reinveste o lucro na próxima (até N vezes); qualquer perda volta à base.
  Arrisca só o dinheiro ganho, não o seu.
- martingale_curto: depois de uma perda, aumenta o valor para recuperar a perda + o lucro de uma base,
  por no máximo N tentativas e no máximo 4x a base. Depois disso aceita a perda e volta à base.
- parcial: espalha a perda acumulada pelas próximas 3 operações (estilo D'Alembert), no máximo 2x a base.
"""
from __future__ import annotations

from dataclasses import dataclass

MODES = {
    "nenhuma": "Sem recuperação (valor fixo)",
    "soros": "Soros: reinveste o lucro dos ganhos",
    "martingale_curto": "Martingale curto: recupera a perda em poucas tentativas",
    "parcial": "Recuperação parcial: divide a perda pelas próximas operações",
}
MAX_LEVELS = 3
CAPS = {"soros": 4.0, "martingale_curto": 4.0, "parcial": 2.0}  # teto do valor em múltiplos da base


@dataclass
class RecoveryState:
    debt: float = 0.0  # perda ainda não recuperada no ciclo atual
    level: int = 0  # tentativas de recuperação (martingale) ou ganhos seguidos reinvestidos (soros)
    last_profit: float = 0.0
    cycles_lost: int = 0  # ciclos abandonados ao chegar no limite


def next_stake(mode: str, base: float, st: RecoveryState, payout_ratio: float, levels: int) -> float:
    levels = max(1, min(MAX_LEVELS, int(levels)))
    payout_ratio = max(0.1, payout_ratio)
    if mode == "soros" and 0 < st.level <= levels:
        stake = base + st.last_profit
    elif mode == "martingale_curto" and st.debt > 0 and 0 < st.level <= levels:
        stake = (st.debt + base * payout_ratio) / payout_ratio
    elif mode == "parcial" and st.debt > 0:
        stake = base + st.debt / (3 * payout_ratio)
    else:
        stake = base
    return round(min(stake, base * CAPS.get(mode, 1.0)), 2)


def update(mode: str, st: RecoveryState, profit: float, levels: int) -> None:
    """Atualiza o estado depois de cada resultado."""
    levels = max(1, min(MAX_LEVELS, int(levels)))
    if mode == "soros":
        if profit > 0:
            st.level += 1
            st.last_profit = profit if st.level <= levels else 0.0
            if st.level > levels:
                st.level = 0  # completou o ciclo: guarda o lucro e volta à base
        else:
            st.level, st.last_profit = 0, 0.0
        return
    if mode in ("martingale_curto", "parcial"):
        st.debt = max(0.0, st.debt - profit)
        if st.debt <= 1e-9:
            st.debt, st.level = 0.0, 0
        elif profit <= 0:
            st.level += 1
            if mode == "martingale_curto" and st.level > levels:
                st.debt, st.level = 0.0, 0  # limite atingido: aceita a perda e recomeça
                st.cycles_lost += 1
            elif mode == "parcial" and st.level > 3 * levels:
                st.debt, st.level = 0.0, 0
                st.cycles_lost += 1


def max_multiplier(mode: str) -> float:
    return CAPS.get(mode, 1.0)


def replay(wins: list[bool], base: float, payout_ratio: float, mode: str, levels: int,
           stop_loss: float | None = None) -> dict:
    """Repassa uma sequência de ganhos/perdas com a técnica escolhida (as entradas não dependem do valor,
    então dá para comparar todas as técnicas sobre as mesmas operações do backtest)."""
    st = RecoveryState()
    profit = peak = max_dd = 0.0
    max_stake = 0.0
    worst = 0.0
    n = 0
    stopped = False
    for w in wins:
        stake = next_stake(mode, base, st, payout_ratio, levels)
        if stop_loss is not None:
            room = round(stop_loss + profit, 2)
            if room < 0.35:
                stopped = True
                break
            stake = min(stake, room)
        p = stake * payout_ratio if w else -stake
        update(mode, st, p, levels)
        profit += p
        n += 1
        peak = max(peak, profit)
        max_dd = max(max_dd, peak - profit)
        max_stake = max(max_stake, stake)
        worst = min(worst, p)
    return {"mode": mode, "label": MODES[mode], "profit": round(profit, 2), "max_drawdown": round(max_dd, 2),
            "max_stake": round(max_stake, 2), "worst_trade": round(worst, 2), "trades": n,
            "stopped": stopped, "cycles_lost": st.cycles_lost}


def compare(wins: list[bool], base: float, payout_ratio: float, levels: int = 2, stop_loss: float | None = None) -> list[dict]:
    return [replay(wins, base, payout_ratio, m, levels, stop_loss) for m in MODES]
