"""Robô que opera sozinho: Sobe/Desce (CALL/PUT) em ticks, seguindo a previsão da IA.

Para quando atinge a meta de lucro, o stop de perda ou o limite de perdas seguidas.
Uma operação por vez, valor fixo (sem martingale). Modo real só com a trava do .env liberada
e valor dentro do teto por ordem.
"""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import asdict, dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .engine import Engine

log = logging.getLogger("deriv_ia.trader")


@dataclass(frozen=True)
class Profile:
    id: str
    label: str
    description: str
    threshold: float  # probabilidade mínima na direção escolhida
    edge: float  # folga exigida acima do ponto de empate do payout
    min_samples: int  # previsões conferidas exigidas antes de operar
    min_accuracy: float  # acerto mínimo do conjunto nessas previsões (0 = não exige)
    stop_mult: float  # stop de perda sugerido = valor base x isto
    max_losses: int  # perdas seguidas que pausam o robô
    cooldown: float  # segundos de espera entre operações
    max_stake_mult: float  # valor pode crescer até isto x base quando a confiança é alta


PROFILES = {
    p.id: p
    for p in (
        Profile("conservador", "Conservador", "Só opera com sinal forte e quando a IA já provou acerto acima do empate. Opera pouco.",
                0.60, 0.03, 300, 0.0, 5, 3, 20, 1.0),
        Profile("moderado", "Moderado", "Sinal médio, exige um histórico mínimo de previsões conferidas.",
                0.56, 0.015, 150, 0.0, 10, 5, 8, 1.0),
        Profile("agressivo", "Agressivo", "Opera com sinais fracos e aumenta o valor (até 2x) quando a confiança sobe. Mais risco.",
                0.53, 0.0, 50, 0.0, 20, 8, 3, 2.0),
    )
}


@dataclass
class TraderConfig:
    mode: str = "demo"
    symbol: str = "R_100"
    profile: str = "moderado"
    stake: float = 1.0
    target: float = 10.0
    stop_loss: float = 0.0  # 0 = usa o sugerido pelo perfil
    duration: int = 0  # 0 = por ticks (horizonte da IA); >0 = minutos


DURATIONS = (0, 1, 2, 3, 5, 10, 15)


@dataclass
class Session:
    state: str = "parado"  # parado, preparando, operando, aguardando, meta, stop, erro
    reason: str = ""
    started_at: float | None = None
    profit: float = 0.0
    trades: int = 0
    wins: int = 0
    losses: int = 0
    streak: int = 0
    open_contract: dict | None = None
    log: list[dict] = field(default_factory=list)
    history: list[dict] = field(default_factory=list)  # cada operação: entrada, saída, resultado
    peak: float = 0.0
    max_drawdown: float = 0.0


class Trader:
    def __init__(self, engine: "Engine"):
        self.engine = engine
        self.config = TraderConfig()
        self.session = Session()
        self._busy = False
        self._last_trade = 0.0
        self._currency = ""
        self._task: asyncio.Task | None = None
        self._pred_key: tuple | None = None  # None = previsor de ticks
        self.last_report: dict | None = None

    # ---- controle ----
    @property
    def active(self) -> bool:
        return self.session.state in ("preparando", "operando", "aguardando")

    def validate(self, cfg: TraderConfig) -> TraderConfig:
        s = self.engine.settings
        if cfg.profile not in PROFILES:
            raise ValueError("Perfil inválido")
        if cfg.mode not in ("demo", "real"):
            raise ValueError("O robô opera só em conta demo ou real")
        if not (0.35 <= cfg.stake <= 10000):
            raise ValueError("Valor base deve ficar entre 0,35 e 10.000")
        if cfg.duration not in DURATIONS:
            raise ValueError("Duração inválida")
        if cfg.target <= 0:
            raise ValueError("Defina uma meta de lucro maior que zero")
        prof = PROFILES[cfg.profile]
        if cfg.stop_loss <= 0:
            cfg.stop_loss = round(cfg.stake * prof.stop_mult, 2)
        if cfg.mode == "real":
            if not s.enable_real or s.real_max_order <= 0:
                raise ValueError("Modo real bloqueado. Habilite em Configurações com um teto por ordem")
            if cfg.stake * prof.max_stake_mult > s.real_max_order:
                raise ValueError(f"No perfil {prof.label} o valor pode chegar a {cfg.stake * prof.max_stake_mult:g}, acima do teto por ordem ({s.real_max_order:g})")
        return cfg

    async def start(self, cfg: TraderConfig) -> None:
        if self.active:
            raise RuntimeError("O robô já está operando")
        cfg = self.validate(cfg)
        self.config = cfg
        self.session = Session(state="preparando", started_at=time.time())
        self.last_report = None
        self._pred_key = None
        self._note(f"Iniciando no perfil {PROFILES[cfg.profile].label}: base {cfg.stake:g}, meta +{cfg.target:g}, "
                   f"stop -{cfg.stop_loss:g}, operações de {self.duration_label()}")
        eng = self.engine
        try:
            if not eng.running or eng.mode != cfg.mode:
                await eng.stop()
                eng.start(cfg.mode, list(dict.fromkeys([*eng.symbols, cfg.symbol])))
            else:
                await eng.watch(cfg.symbol)
        except Exception as e:
            self.session.state, self.session.reason = "erro", str(e)
            raise
        self._task = asyncio.create_task(self._wait_ready())

    def duration_label(self, cfg: TraderConfig | None = None) -> str:
        cfg = cfg or self.config
        return f"{cfg.duration} min" if cfg.duration else "ticks"

    async def stop(self, reason: str = "Parado por você", state: str = "parado") -> None:
        if self.session.state in ("parado", "meta", "stop", "erro") and state == "parado":
            return
        was_running = self.session.started_at is not None and self.session.state != "parado"
        self.session.state, self.session.reason = state, reason
        self._note(reason)
        if was_running:
            self._save_report()
        if self._task and self._task is not asyncio.current_task():
            self._task.cancel()

    def status(self) -> dict[str, Any]:
        s = self.session
        return {
            **{k: v for k, v in asdict(s).items() if k != "log"},
            "active": self.active,
            "log": s.log[-30:],
            "config": asdict(self.config),
            "profiles": [asdict(p) for p in PROFILES.values()],
            "currency": self._currency,
            "history": s.history[-200:],
            "durations": list(DURATIONS),
            "report_id": (self.last_report or {}).get("id"),
        }

    # ---- relatório ----
    def report(self) -> dict:
        s, cfg = self.session, self.config
        h = [x for x in s.history if x.get("profit") is not None]
        profits = [x["profit"] for x in h]
        wins = [x for x in h if x["profit"] > 0]
        by_dir = {}
        for d in ("CALL", "PUT"):
            rows = [x for x in h if x["direction"] == d]
            by_dir["SOBE" if d == "CALL" else "DESCE"] = {
                "trades": len(rows), "wins": sum(1 for x in rows if x["profit"] > 0),
                "profit": round(sum(x["profit"] for x in rows), 2)}
        ended = time.time()
        return {
            "started_at": s.started_at or ended,
            "ended_at": ended,
            "duration_s": int(ended - (s.started_at or ended)),
            "end_state": s.state,
            "end_reason": s.reason,
            "account": self.engine.account,
            "currency": self._currency,
            "config": {**asdict(cfg), "duration_label": self.duration_label(), "profile_label": PROFILES[cfg.profile].label},
            "summary": {
                "trades": len(h),
                "wins": len(wins),
                "losses": len(h) - len(wins),
                "win_rate": (len(wins) / len(h)) if h else None,
                "profit": round(sum(profits), 2),
                "staked": round(sum(x["stake"] for x in h), 2),
                "roi": (sum(profits) / sum(x["stake"] for x in h)) if h else None,
                "best": max(profits) if profits else None,
                "worst": min(profits) if profits else None,
                "max_drawdown": round(s.max_drawdown, 2),
                "avg_confidence": (sum(x["p"] for x in h) / len(h)) if h else None,
                "by_direction": by_dir,
                "target_reached": s.profit >= cfg.target,
            },
            "trades": h,
            "log": s.log,
        }

    def _save_report(self) -> None:
        try:
            rep = self.report()
            rep["id"] = self.engine.storage.save_session(rep)
            self.last_report = rep
        except Exception:  # noqa: BLE001
            log.exception("Falha ao salvar relatório")

    # ---- ciclo ----
    async def _wait_ready(self) -> None:
        for _ in range(240):
            await asyncio.sleep(0.5)
            if not self.active:
                return
            eng = self.engine
            if eng.state == "erro":
                return await self.stop(eng.last_error or "Falha ao conectar", "erro")
            if eng.state == "coletando" and eng.mode == self.config.mode and eng.predictor(self.config.symbol):
                if self.config.duration:
                    g = 60 if self.config.duration <= 10 else 300
                    h = max(1, self.config.duration * 60 // g)
                    await eng.ensure_time_predictor(self.config.symbol, g, h)
                    self._pred_key = (self.config.symbol, g, h)
                try:
                    bal = await eng.request({"balance": 1})
                    self._currency = (bal.get("balance") or {}).get("currency", "") or "USD"
                except Exception as e:  # noqa: BLE001
                    return await self.stop(f"Não consegui ler o saldo: {e}", "erro")
                self.session.state = "operando"
                self._note(f"Conectado na conta {eng.account} ({self._currency}). Aguardando sinal.")
                return
        await self.stop("A conexão demorou demais para ficar pronta", "erro")

    def _predictor(self):
        if self._pred_key:
            return self.engine.time_predictors.get(self._pred_key)
        return self.engine.predictor(self.config.symbol)

    def on_prediction(self, symbol: str, pred: dict, key: tuple | None = None) -> None:
        """Chamado pelo motor a cada nova previsão (de ticks, ou de velas quando key é dado)."""
        if self.session.state != "operando" or symbol != self.config.symbol or self._busy or key != self._pred_key:
            return
        if time.time() - self._last_trade < PROFILES[self.config.profile].cooldown:
            return
        self._busy = True
        asyncio.get_running_loop().create_task(self._consider(pred))

    def decide(self, pred: dict, scores: dict) -> tuple[str, float] | None:
        """Escolhe CALL/PUT e a probabilidade na direção, ou None se o sinal não basta."""
        prof = PROFILES[self.config.profile]
        p_up = pred["p_up"]
        direction, p = ("CALL", p_up) if p_up >= 0.5 else ("PUT", 1 - p_up)
        if p < prof.threshold:
            return None
        ens = scores.get("conjunto")
        if ens is None or ens.total < prof.min_samples:
            return None
        if prof.min_accuracy and ens.hits / max(ens.total, 1) < prof.min_accuracy:
            return None
        return direction, p

    async def _consider(self, pred: dict) -> None:
        try:
            eng, cfg, prof = self.engine, self.config, PROFILES[self.config.profile]
            predictor = self._predictor()
            if predictor is None:
                return
            choice = self.decide(pred, predictor.scores)
            if choice is None:
                return
            direction, p = choice
            # conservador: só opera se a IA já acerta acima do empate deste payout
            stake = cfg.stake
            if prof.max_stake_mult > 1:
                conf = (p - prof.threshold) / max(1e-9, 1 - prof.threshold)
                stake = round(cfg.stake * min(prof.max_stake_mult, 1 + conf * (prof.max_stake_mult - 1) * 2), 2)
            remaining_loss = cfg.stop_loss + self.session.profit
            stake = min(stake, max(0.35, round(remaining_loss, 2)))
            proposal = await eng.request({
                "proposal": 1, "amount": stake, "basis": "stake", "contract_type": direction,
                "currency": self._currency, "duration": cfg.duration or predictor.horizon, "duration_unit": "m" if cfg.duration else "t",
                "underlying_symbol": cfg.symbol,
            })
            pr = proposal.get("proposal") or {}
            ask, payout = float(pr.get("ask_price", 0)), float(pr.get("payout", 0))
            if ask <= 0 or payout <= 0:
                return
            breakeven = ask / payout
            if prof.id == "conservador":
                ens = predictor.scores["conjunto"]
                if ens.hits / max(ens.total, 1) < breakeven:
                    self._note_once("A IA ainda não acerta acima do empate deste payout; conservador aguardando.")
                    return
            if p < breakeven + prof.edge:
                self._note_once(f"Sinal {p:.0%} abaixo do necessário ({breakeven + prof.edge:.0%}) para este payout.")
                return
            if self.session.state != "operando":
                return
            if cfg.mode == "real" and ask > eng.settings.real_max_order:
                return await self.stop("Valor acima do teto por ordem", "erro")
            self.session.state = "aguardando"
            try:
                bought = await eng.request({"buy": pr["id"], "price": ask})
            except Exception as e:  # noqa: BLE001
                return await self.stop(f"Compra não confirmada ({e}). Confira a carteira antes de reiniciar.", "erro")
            b = bought.get("buy") or {}
            cid = b.get("contract_id")
            self._last_trade = time.time()
            self.session.trades += 1
            tick = eng.last_tick.get(cfg.symbol) or {}
            entry = {"contract_id": cid, "direction": direction, "stake": ask, "payout": payout, "p": round(p, 4),
                     "buy_time": int(b.get("purchase_time") or b.get("start_time") or time.time()),
                     "entry_epoch": tick.get("epoch"), "entry_spot": tick.get("quote"),
                     "duration": self.duration_label(), "exit_epoch": None, "exit_spot": None, "profit": None}
            self.session.history.append(entry)
            self.session.open_contract = {"contract_id": cid, "type": direction, "stake": ask, "payout": payout, "p": p,
                                          "entry_epoch": entry["entry_epoch"], "entry_spot": entry["entry_spot"]}
            self._note(f"Comprou {'SOBE' if direction == 'CALL' else 'DESCE'} {ask:g} {self._currency} (IA {p:.0%}, paga {payout:g}). Contrato #{cid}")
            await self._settle(cid, direction, p, entry)
        except Exception as e:  # noqa: BLE001
            log.exception("Falha no robô")
            if self.active:
                await self.stop(f"Erro: {e}", "erro")
        finally:
            self._busy = False

    async def _settle(self, cid: Any, direction: str, p: float, entry: dict) -> None:
        eng, cfg = self.engine, self.config
        poc: dict = {}
        limit = cfg.duration * 60 + 180 if cfg.duration else 180
        for _ in range(limit):
            await asyncio.sleep(1)
            try:
                poc = (await eng.request({"proposal_open_contract": 1, "contract_id": cid})).get("proposal_open_contract") or {}
            except Exception:  # noqa: BLE001
                continue
            if poc.get("is_sold") or poc.get("status") in ("won", "lost", "sold"):
                break
        else:
            return await self.stop(f"Contrato #{cid} sem resultado. Confira a carteira.", "erro")
        profit = float(poc.get("profit", 0) or 0)
        s = self.session
        s.profit = round(s.profit + profit, 2)
        s.peak = max(s.peak, s.profit)
        s.max_drawdown = max(s.max_drawdown, s.peak - s.profit)
        s.open_contract = None

        def num(*keys):
            for k in keys:
                try:
                    return float(poc[k])
                except (KeyError, TypeError, ValueError):
                    continue
            return None
        entry["entry_spot"] = num("entry_spot", "entry_tick") or entry["entry_spot"]
        entry["entry_epoch"] = int(num("entry_tick_time", "entry_spot_time") or entry["entry_epoch"] or entry["buy_time"])
        entry["exit_spot"] = num("exit_spot", "exit_tick", "sell_spot", "current_spot")
        entry["exit_epoch"] = int(num("exit_tick_time", "sell_spot_time", "sell_time", "date_expiry") or time.time())
        entry["profit"] = round(profit, 2)
        if profit > 0:
            s.wins += 1
            s.streak = 0
        else:
            s.losses += 1
            s.streak += 1
        eng.storage.upsert_trade(cfg.mode, eng.account, {**poc, "contract_id": cid}, source="robo",
                                 strategy=f"{cfg.profile}:{direction}:{p:.3f}")
        self._note(f"{'Ganhou' if profit > 0 else 'Perdeu'} {profit:+.2f}. Sessão: {s.profit:+.2f} {self._currency}")
        prof = PROFILES[cfg.profile]
        if s.profit >= cfg.target:
            await self.stop(f"Meta atingida: {s.profit:+.2f} {self._currency}", "meta")
        elif -s.profit >= cfg.stop_loss:
            await self.stop(f"Stop de perda atingido: {s.profit:+.2f} {self._currency}", "stop")
        elif s.streak >= prof.max_losses:
            await self.stop(f"{s.streak} perdas seguidas. Robô pausado por segurança.", "stop")
        elif self.session.state == "aguardando":
            self.session.state = "operando"

    # ---- registro ----
    def _note(self, text: str) -> None:
        self.session.log.append({"t": int(time.time()), "msg": text})
        self.session.log = self.session.log[-200:]
        self._last_note = text

    def _note_once(self, text: str) -> None:
        if getattr(self, "_last_note", "") != text:
            self._note(text)
