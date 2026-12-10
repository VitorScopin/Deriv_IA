"""Métricas de risco e de confiabilidade dos resultados, nas linhas do empyrical/pyfolio
(Apache-2.0) e dos testes de sobreajuste de Bailey & López de Prado: fator de lucro, expectativa,
sequência de perdas, critério de Kelly, chance de o acerto ser sorte e validação em blocos."""
from __future__ import annotations

import math

from scipy import stats


def kelly(p: float, b: float) -> float:
    """Fração da banca do critério de Kelly para chance `p` e lucro líquido `b` por 1 apostado."""
    if b <= 0:
        return 0.0
    return max(0.0, p - (1 - p) / b)


def metrics(profits: list[float], stakes: list[float], breakeven: float | None = None, folds: int = 4) -> dict:
    n = len(profits)
    if not n:
        return {"n": 0}
    wins = [p for p in profits if p > 0]
    losses = [-p for p in profits if p < 0]
    decided = len(wins) + len(losses)
    gross_w, gross_l = sum(wins), sum(losses)
    rets = [p / s for p, s in zip(profits, stakes) if s]
    mean = sum(rets) / len(rets) if rets else 0.0
    sd = math.sqrt(sum((r - mean) ** 2 for r in rets) / (len(rets) - 1)) if len(rets) > 1 else 0.0
    streak = worst = 0
    for p in profits:
        streak = streak + 1 if p < 0 else 0
        worst = max(worst, streak)
    avg_b = (sum(p / s for p, s in zip(profits, stakes) if p > 0 and s) / len(wins)) if wins else None
    if breakeven is None and avg_b:
        breakeven = 1 / (1 + avg_b)
    win_rate = len(wins) / decided if decided else None
    out = {
        "n": n,
        "profit_factor": (gross_w / gross_l) if gross_l else None,
        "expectancy": sum(profits) / n,
        "sharpe_trade": (mean / sd) if sd else None,
        "max_loss_streak": worst,
        "breakeven": breakeven,
        "kelly": kelly(win_rate, avg_b) if (win_rate is not None and avg_b) else None,
    }
    if decided and breakeven:
        # chance de acertar tanto ou mais só por sorte, se a real vantagem fosse zero
        out["p_value"] = float(stats.binomtest(len(wins), decided, breakeven, alternative="greater").pvalue)
    if n >= folds * 5:  # validação em blocos seguidos (walk-forward): o resultado se repete ao longo do tempo?
        size = n / folds
        parts = []
        for i in range(folds):
            seg = profits[int(i * size):int((i + 1) * size)]
            w = sum(1 for p in seg if p > 0)
            d = sum(1 for p in seg if p != 0)
            parts.append({"trades": len(seg), "profit": round(sum(seg), 2), "win_rate": (w / d) if d else None})
        out["folds"] = parts
        out["folds_positive"] = sum(1 for p in parts if p["profit"] > 0)
    return out


def digit_test(counts: list[int]) -> dict:
    """Qui-quadrado: os dígitos finais parecem uniformes (aleatórios)?"""
    total = sum(counts)
    if total < 50:
        return {}
    chi2, p = stats.chisquare(counts)
    return {"chi2": round(float(chi2), 2), "p_value": float(p)}
