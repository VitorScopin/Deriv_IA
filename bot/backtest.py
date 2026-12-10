"""Backtest: repassa o histórico salvo no banco pela mesma IA e pelas mesmas regras do perfil,
simulando as operações com um payout fixo. Ideia comum a freqtrade, pybroker e Qlib: nunca
confiar numa estratégia sem antes ver como ela teria se saído nos dados que já temos.

O resultado é uma estimativa: o payout real muda a cada cotação e o passado não garante o futuro."""
from __future__ import annotations

import random
import re
import time
from types import SimpleNamespace

from .predict.predictor import Predictor
from .predict.trees import TreeModel
from .recovery import compare as recovery_compare
from .risk import metrics
from .trader import PROFILES, Trader, TraderConfig


def run_backtest(rows: list[tuple], *, symbol: str, profile: str, horizon: int, bars_mode: bool,
                 stake: float = 1.0, payout: float = 0.95, window: int = 20, warm: int = 300,
                 max_trades: int = 2000, seed: int = 7, recovery_levels: int = 2, payout_put: float | None = None) -> dict:
    """`rows` = [(epoch, preço[, (abertura, máxima, mínima)])]. `payout` = lucro líquido por 1 apostado ao ganhar.

    Regras iguais às do contrato Rise/Fall padrão da Deriv:
    - a entrada é o tick seguinte ao sinal (ou a abertura da vela seguinte), não o preço que gerou o sinal;
    - a saída é o N-ésimo tick depois da entrada (ou o fechamento da última vela do prazo);
    - empate perde (o Rise/Fall padrão exige movimento estrito).
    O treino das árvores roda no mesmo fio, então o resultado é sempre o mesmo para os mesmos dados."""
    if profile not in PROFILES:
        raise ValueError("perfil desconhecido")
    started = time.time()
    rng = random.Random(seed)
    pred = Predictor(symbol, horizon=horizon, window=window, bars_mode=bars_mode)
    pred.tree = TreeModel(background=False)  # determinístico: nada de treino em paralelo
    trader = Trader(SimpleNamespace())
    trader.enforce_proof = False  # o próprio backtest é a prova
    payout_put = payout if payout_put is None else payout_put
    pay = {"CALL": payout, "PUT": payout_put}  # payout por direção (ativos com tendência pagam diferente)
    trader._payout_ratio = payout  # a decisão por valor esperado usa o mesmo payout do backtest
    trader._payout_dir = dict(pay)
    trader.config = TraderConfig(symbol=symbol, profile=profile, stake=stake)
    prof = PROFILES[profile]
    breakeven = 1 / (1 + payout)
    trades: list[dict] = []
    open_trade: dict | None = None
    waiting: dict | None = None  # sinal aprovado esperando o próximo tick/vela para entrar
    profit = peak = max_dd = 0.0
    rnd_profit = 0.0
    rnd_wins = 0
    signals = 0
    skipped: dict[str, int] = {}
    calib: list[tuple[float, bool]] = []  # (chance de GANHAR na direção escolhida, ganhou?) pelas regras do contrato
    pending_cal: list[dict] = []  # sinais esperando entrada/saída, como no livro de sinais
    exit_after = horizon if not bars_mode else horizon - 1

    def settle(t: dict, price: float, epoch: int) -> None:
        nonlocal profit, peak, max_dd, rnd_profit, rnd_wins
        win = price > t["entry"] if t["direction"] == "CALL" else price < t["entry"]
        t.update(exit=price, exit_epoch=epoch, result="ganho" if win else ("empate" if price == t["entry"] else "perda"),
                 profit=stake * pay[t["direction"]] if win else -stake)
        profit += t["profit"]
        peak = max(peak, profit)
        max_dd = max(max_dd, peak - profit)
        trades.append(t)
        # referência: mesma entrada e saída, direção sorteada
        rwin = price > t["entry"] if t["random_dir"] == "CALL" else price < t["entry"]
        rnd_profit += stake * pay[t["random_dir"]] if rwin else -stake
        rnd_wins += int(rwin)

    for i, row in enumerate(rows):
        epoch, price = int(row[0]), float(row[1])
        ohlc = row[2] if len(row) > 2 else None
        p = pred.on_tick(epoch, price, ohlc=ohlc)
        if waiting is not None:  # entra agora: tick seguinte ao sinal, ou abertura desta vela
            open_trade = {**waiting, "index": pred.count, "entry_epoch": epoch,
                          "entry": float(ohlc[0]) if (bars_mode and ohlc) else price}
            waiting = None
        if open_trade and pred.count - open_trade["index"] >= exit_after:
            settle(open_trade, price, epoch)
            open_trade = None
        for c in pending_cal:  # mesma regra do contrato: entra no tick/vela seguinte, empate perde
            if c["entry"] is None and pred.count > c["index"]:
                c["entry"], c["at"] = (float(ohlc[0]) if (bars_mode and ohlc) else price), pred.count
        while pending_cal and pending_cal[0]["entry"] is not None and pred.count - pending_cal[0]["at"] >= exit_after:
            c = pending_cal.pop(0)
            won = price > c["entry"] if c["dir"] == "CALL" else price < c["entry"]
            calib.append((c["p"], won))
        if p is None or i < warm:
            continue
        if not p.get("abstain") and p.get("p_win_call") is not None:
            pc, pp = float(p["p_win_call"]), float(p["p_win_put"])
            pending_cal.append({"index": pred.count, "dir": "CALL" if pc >= pp else "PUT", "p": max(pc, pp),
                                "entry": None, "at": None})
        choice = trader.decide(p, pred.scores)
        if not p.get("abstain"):
            trader._strengths.append(abs(float(p.get("p_cal") or p["p_up"]) - 0.5))
        if choice is None:
            reason = re.sub(r"\(.*?\)|[\d.,]+%?", "", (trader.signal.get("reason") or "").split(":")[0])
            reason = " ".join(reason.split())[:60]
            skipped[reason] = skipped.get(reason, 0) + 1
            continue
        signals += 1
        if open_trade or waiting or len(trades) >= max_trades or i == len(rows) - 1:
            continue
        direction, prob, _ = choice
        if prof.require_edge:
            ens = pred.scores["conjunto"]
            p_cal = p.get("p_cal")
            if p_cal is not None:
                prob = min(prob, p_cal if direction == "CALL" else 1 - p_cal)
            be_dir = 1 / (1 + pay[direction])
            if ens.hits / max(ens.total, 1) < be_dir or prob < be_dir + prof.edge:
                skipped["Abaixo do empate do payout"] = skipped.get("Abaixo do empate do payout", 0) + 1
                continue
        waiting = {"signal_epoch": epoch, "signal_price": price, "direction": direction, "p": round(prob, 4),
                   "random_dir": rng.choice(("CALL", "PUT"))}
    wins = sum(1 for t in trades if t["result"] == "ganho")
    losses = len(trades) - wins
    ties = sum(1 for t in trades if t["result"] == "empate")
    ens = pred.scores["conjunto"].view()
    return {
        "symbol": symbol, "profile": profile, "horizon": horizon, "timeframe": "velas" if bars_mode else "ticks",
        "points": len(rows), "payout": payout, "payout_put": payout_put, "breakeven": breakeven, "stake": stake,
        "trades": len(trades), "wins": wins, "losses": losses, "ties": ties,
        "win_rate": (wins / len(trades)) if trades else None,
        "profit": round(profit, 2), "max_drawdown": round(max_dd, 2), "signals": signals,
        "random": {"profit": round(rnd_profit, 2), "win_rate": (rnd_wins / len(trades)) if trades else None},
        "calibration": _calibration(calib),
        "recovery": recovery_compare([t["result"] == "ganho" for t in trades], stake, payout, recovery_levels),
        "rules": "Entrada no tick/vela seguinte ao sinal, empate perde, payout fixo informado; "
                 "não simula stop, meta, intervalo nem variação do payout entre cotações.",
        "ensemble_accuracy": ens["accuracy"], "predictions": ens["total"],
        "price_stats": pred.price_stats(),
        "risk": metrics([t["profit"] for t in trades], [stake] * len(trades), breakeven=breakeven),
        "skipped": dict(sorted(skipped.items(), key=lambda kv: -kv[1])[:6]),
        "equity": _equity(trades),
        "last_trades": [{k: v for k, v in t.items() if k != "index"} for t in trades[-30:]],
        "seconds": round(time.time() - started, 1),
    }


def _calibration(pairs: list[tuple[float, bool]]) -> dict:
    """As chances calibradas batem com a realidade? Agrupa por faixa e compara previsto x ocorrido."""
    if not pairs:
        return {"n": 0}
    edges = (0.0, 0.48, 0.5, 0.52, 0.55, 0.6, 1.01)
    bins = []
    for lo, hi in zip(edges, edges[1:]):
        sel = [(p, h) for p, h in pairs if lo <= p < hi]
        if sel:
            bins.append({"range": f"{lo:.0%}–{min(hi, 1):.0%}", "n": len(sel),
                         "predicted": sum(p for p, _ in sel) / len(sel), "actual": sum(h for _, h in sel) / len(sel)})
    brier = sum((p - h) ** 2 for p, h in pairs) / len(pairs)
    return {"n": len(pairs), "bins": bins, "brier": brier, "brier_coin": 0.25,
            "hit_rate": sum(h for _, h in pairs) / len(pairs)}


def _equity(trades: list[dict], max_points: int = 300) -> list[dict]:
    out, acc = [], 0.0
    for t in trades:
        acc += t["profit"]
        out.append({"epoch": t["exit_epoch"], "value": round(acc, 2)})
    if len(out) > max_points:
        step = len(out) / max_points
        out = [out[int(i * step)] for i in range(max_points)] + [out[-1]]
    return out


def load_rows(storage, symbol: str, duration: int, time_key, tick_horizon: int) -> tuple[list[tuple], dict]:
    """Histórico salvo para o backtest e os parâmetros da IA, do mesmo jeito que o robô opera."""
    if duration:
        _, g, horizon = time_key(symbol, duration)
        rows = [(c["epoch"], c["close"], (c["open"], c["high"], c["low"]))
                for c in storage.recent_candles(symbol, g, 2000)[:-1]]
        return rows, {"horizon": horizon, "bars_mode": True, "window": 12, "warm": 150}
    rows = [(r["epoch"], r["quote"]) for r in storage.recent_ticks(symbol, 3000)]
    return rows, {"horizon": tick_horizon, "bars_mode": False, "warm": 300}


MIN_PROOF_TRADES = 30


def proof(result: dict, tests: int = 1) -> dict:
    """Vantagem comprovada? Exige operações suficientes, lucro, chance de sorte abaixo de 5%
    (corrigida pelo número de combinações testadas, Bonferroni) e lucro em 3 de 4 blocos de tempo."""
    r = result.get("risk") or {}
    pv = r.get("p_value")
    adj = None if pv is None else min(1.0, pv * max(1, tests))
    checks = {
        "operacoes": result.get("trades", 0) >= MIN_PROOF_TRADES,
        "lucro": result.get("profit", 0) > 0,
        "sorte": adj is not None and adj < 0.05,
        "blocos": (r.get("folds_positive") or 0) >= 3,
        "aleatorio": result.get("profit", 0) > ((result.get("random") or {}).get("profit", 0)),
    }
    return {"ok": all(checks.values()), "checks": checks, "p_value": pv, "p_adjusted": adj,
            "trades": result.get("trades", 0), "profit": result.get("profit"), "win_rate": result.get("win_rate"),
            "folds_positive": r.get("folds_positive"), "checked_at": int(time.time())}
