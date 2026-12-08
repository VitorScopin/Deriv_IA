"""Backtest: repassa o histórico salvo no banco pela mesma IA e pelas mesmas regras do perfil,
simulando as operações com um payout fixo. Ideia comum a freqtrade, pybroker e Qlib: nunca
confiar numa estratégia sem antes ver como ela teria se saído nos dados que já temos.

O resultado é uma estimativa: o payout real muda a cada cotação e o passado não garante o futuro."""
from __future__ import annotations

import re
import time
from types import SimpleNamespace

from .predict.predictor import Predictor
from .risk import metrics
from .trader import PROFILES, Trader, TraderConfig


def run_backtest(rows: list[tuple], *, symbol: str, profile: str, horizon: int, bars_mode: bool,
                 stake: float = 1.0, payout: float = 0.95, window: int = 20, warm: int = 300,
                 max_trades: int = 2000) -> dict:
    """`rows` = [(epoch, preço[, (abertura, máxima, mínima)])]. `payout` = lucro líquido por 1 apostado ao ganhar."""
    if profile not in PROFILES:
        raise ValueError("perfil desconhecido")
    started = time.time()
    pred = Predictor(symbol, horizon=horizon, window=window, bars_mode=bars_mode)
    trader = Trader(SimpleNamespace())
    trader.enforce_proof = False  # o próprio backtest é a prova
    trader.config = TraderConfig(symbol=symbol, profile=profile, stake=stake)
    prof = PROFILES[profile]
    breakeven = 1 / (1 + payout)
    trades: list[dict] = []
    open_trade: dict | None = None
    profit = peak = max_dd = 0.0
    signals = 0
    skipped: dict[str, int] = {}
    for i, row in enumerate(rows):
        epoch, price = int(row[0]), float(row[1])
        p = pred.on_tick(epoch, price, ohlc=row[2] if len(row) > 2 else None)
        if open_trade and pred.count - open_trade["index"] >= horizon:
            t = open_trade
            win = price > t["entry"] if t["direction"] == "CALL" else price < t["entry"]
            tie = price == t["entry"]
            t.update(exit=price, exit_epoch=epoch, result="empate" if tie else ("ganho" if win else "perda"),
                     profit=0.0 if tie else (stake * payout if win else -stake))
            profit += t["profit"]
            peak = max(peak, profit)
            max_dd = max(max_dd, peak - profit)
            trades.append(t)
            open_trade = None
        if p is None or i < warm:
            continue
        choice = trader.decide(p, pred.scores)
        trader._strengths.append(abs(p["p_up"] - 0.5))
        if choice is None:
            reason = re.sub(r"\(.*?\)|[\d.,]+%?", "", (trader.signal.get("reason") or "").split(":")[0])
            reason = " ".join(reason.split())[:60]
            skipped[reason] = skipped.get(reason, 0) + 1
            continue
        signals += 1
        if open_trade or len(trades) >= max_trades:
            continue
        direction, prob, _ = choice
        if prof.require_edge:
            ens = pred.scores["conjunto"]
            p_cal = p.get("p_cal")
            if p_cal is not None:
                prob = min(prob, p_cal if direction == "CALL" else 1 - p_cal)
            if ens.hits / max(ens.total, 1) < breakeven or prob < breakeven + prof.edge:
                skipped["Abaixo do empate do payout"] = skipped.get("Abaixo do empate do payout", 0) + 1
                continue
        open_trade = {"index": pred.count, "entry_epoch": epoch, "entry": price, "direction": direction,
                      "p": round(prob, 4)}
    wins = sum(1 for t in trades if t["result"] == "ganho")
    losses = sum(1 for t in trades if t["result"] == "perda")
    ens = pred.scores["conjunto"].view()
    return {
        "symbol": symbol, "profile": profile, "horizon": horizon, "timeframe": "velas" if bars_mode else "ticks",
        "points": len(rows), "payout": payout, "breakeven": breakeven, "stake": stake,
        "trades": len(trades), "wins": wins, "losses": losses,
        "win_rate": (wins / (wins + losses)) if wins + losses else None,
        "profit": round(profit, 2), "max_drawdown": round(max_dd, 2), "signals": signals,
        "ensemble_accuracy": ens["accuracy"], "predictions": ens["total"],
        "price_stats": pred.price_stats(),
        "risk": metrics([t["profit"] for t in trades], [stake] * len(trades), breakeven=breakeven),
        "skipped": dict(sorted(skipped.items(), key=lambda kv: -kv[1])[:6]),
        "equity": _equity(trades),
        "last_trades": [{k: v for k, v in t.items() if k != "index"} for t in trades[-30:]],
        "seconds": round(time.time() - started, 1),
    }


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
    }
    return {"ok": all(checks.values()), "checks": checks, "p_value": pv, "p_adjusted": adj,
            "trades": result.get("trades", 0), "profit": result.get("profit"), "win_rate": result.get("win_rate"),
            "folds_positive": r.get("folds_positive"), "checked_at": int(time.time())}
