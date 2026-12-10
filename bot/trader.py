"""Robô que opera sozinho: Sobe/Desce (CALL/PUT) em ticks, seguindo a previsão da IA.

Para quando atinge a meta de lucro, o stop de perda ou o limite de perdas seguidas.
Uma operação por vez, valor fixo (sem martingale). Modo real só com a trava do .env liberada
e valor dentro do teto por ordem.
"""
from __future__ import annotations

import asyncio
from collections import deque
import logging
import re
import time

from dataclasses import asdict, dataclass, field
from typing import TYPE_CHECKING, Any

from .recovery import MAX_LEVELS, MODES as RECOVERY_MODES, RecoveryState, max_multiplier, next_stake, update as recovery_update
from .deriv_ws import DerivError, market_message
from .risk import metrics

if TYPE_CHECKING:
    from .engine import Engine

log = logging.getLogger("deriv_ia.trader")


@dataclass(frozen=True)
class Profile:
    id: str
    label: str
    description: str
    percentile: float  # o sinal precisa ser mais forte que esta fração dos sinais recentes
    require_edge: bool  # exige probabilidade acima do ponto de empate do payout
    edge: float  # folga acima do empate, quando exigido
    min_samples: int  # previsões conferidas exigidas antes de operar
    min_accuracy: float  # acerto mínimo do conjunto nessas previsões (0 = não exige)
    stop_mult: float  # stop de perda sugerido = valor base x isto
    max_losses: int  # perdas seguidas que pausam o robô
    cooldown: float  # segundos de espera entre operações
    max_stake_mult: float  # valor pode crescer até isto x base quando a confiança é alta
    min_meta: float = 0.0  # chance mínima, pela meta-rotulagem, de o conjunto acertar (0 = não exige)
    skip_ood: bool = False  # não opera quando o mercado está fora do padrão do treino (índice de dissimilaridade)
    require_proof: bool = False  # só opera se o backtest com o histórico salvo comprovar vantagem
    require_prospective: bool = False  # só opera com vantagem demonstrada no livro de sinais prospectivo
    drift_wait: int = 0  # previsões conferidas de espera depois que o detector acusa mudança de comportamento


PROFILES = {
    p.id: p
    for p in (
        Profile("conservador", "Conservador",
                "Só opera quando o livro de sinais prospectivo demonstra vantagem estatística neste ativo e prazo "
                "(200+ sinais, p < 1%), e a chance de ganhar supera o empate do payout em 2 pontos. "
                "Na maior parte do tempo vai dizer que não há oportunidade confiável.",
                0.95, True, 0.02, 300, 0.0, 5, 3, 20, 1.0, 0.55, True, True, True, 100),
        Profile("moderado", "Moderado", "Entra nos 15% de sinais mais fortes quando a chance de ganhar supera o empate do payout em 1 ponto "
                "e o backtest com o histórico mostra vantagem.",
                0.85, False, 0.01, 150, 0.0, 10, 5, 8, 1.0, 0.5, True, True, False, 40),
        Profile("agressivo", "Agressivo", "Entra nos 35% de sinais mais fortes quando o modelo vê valor esperado positivo, sem exigir prova. Só para demo.",
                0.65, False, 0.0, 50, 0.0, 20, 8, 3, 2.0),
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
    recovery: str = "nenhuma"  # técnica de recuperação controlada (ver bot/recovery.py)
    recovery_levels: int = 2  # tentativas (martingale) ou ganhos reinvestidos (Soros), de 1 a 3
    accept_unproven: bool = False  # real sem vantagem demonstrada: só com a opção nas Configurações + confirmação
    practice: bool = False  # modo treino: SÓ na demo, opera sem exigir vantagem para testar o robô de ponta a ponta


def _version() -> str:
    """Commit do código em execução: mostra na tela se o servidor foi reiniciado com a versão nova."""
    import os
    import subprocess
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, timeout=5,
                              cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))).stdout.strip() or "?"
    except Exception:  # noqa: BLE001
        return "?"


VERSION = _version()

DURATIONS = (0, 1, 2, 3, 5, 10, 15, 30, 60)


def _dur_text(d: int) -> str:
    return "ticks" if d == 0 else f"{d} min"


def allowed_durations(lim: dict | None, horizon: int = 5) -> list[int] | None:
    """Prazos do robô que a Deriv aceita para Sobe/Desce neste ativo (None = não deu para consultar)."""
    if lim is None:
        return None
    out = []
    t = lim.get("ticks")
    if t and t[0] <= horizon <= t[1]:
        out.append(0)
    lo, hi = lim.get("min_s"), lim.get("max_s")
    if lo is not None and hi is not None:
        out += [d for d in DURATIONS if d and lo <= d * 60 <= hi]
    return out


def duration_problem(lim: dict | None, duration: int, horizon: int = 5) -> str | None:
    """Explica por que o prazo escolhido não serve neste ativo, ou None se serve (ou não deu para saber)."""
    ok = allowed_durations(lim, horizon)
    if ok is None or duration in ok:
        return None
    if lim.get("error") and not lim.get("rows"):
        return lim["error"]
    alt = ", ".join(_dur_text(d) for d in ok) if ok else "nenhum dos prazos do robô"
    lo = lim.get("min_s")
    extra = f" (mínimo da Deriv aqui: {lo // 60 if lo >= 60 else lo} {'min' if lo >= 60 else 's'})" if lo else ""
    what = "prazo em ticks" if duration == 0 else f"{_dur_text(duration)}"
    return f"A Deriv não aceita Sobe/Desce de {what} neste ativo{extra}. Prazos que servem: {alt}"
MIN_STAKE = 0.35  # menor valor aceito pela Deriv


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
    recovery: RecoveryState = field(default_factory=RecoveryState)


def _p_dir(pred: dict) -> float:
    """Chance de subir usada pelo robô: a calibrada (Platt) quando existe, senão a bruta."""
    v = pred.get("p_cal")
    return float(v) if v is not None else float(pred["p_up"])


def _avg(vals: list) -> float | None:
    v = [float(x) for x in vals if x is not None]
    return sum(v) / len(v) if v else None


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
        self._strengths: deque = deque(maxlen=400)  # força dos sinais recentes (|p - 50%|)
        self.signal: dict = {}
        self.enforce_proof = True
        self.proof: dict | None = None  # resultado da última prova de vantagem
        self._prospective: tuple[float, tuple, dict] | None = None  # (quando, chave, relatório) do livro de sinais
        self._proof_task: asyncio.Task | None = None
        self._payout_ratio = 0.95  # lucro líquido por 1 apostado, da última cotação
        self._payout_dir: dict[str, float] = {}  # payout por direção (backtest)
        self.last_report: dict | None = None
        self.stale_signals = 0
        self.blocks: dict[str, int] = {}
        self._quote_at: dict[tuple, float] = {}  # última cotação pedida por (ativo, prazo)  # motivo -> quantas vezes impediu uma entrada  # previsões descartadas por atraso do processamento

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
        if cfg.recovery not in RECOVERY_MODES:
            raise ValueError("Técnica de recuperação inválida")
        if not 1 <= int(cfg.recovery_levels) <= MAX_LEVELS:
            raise ValueError(f"Níveis de recuperação devem ficar entre 1 e {MAX_LEVELS}")
        if cfg.target <= 0:
            raise ValueError("Defina uma meta de lucro maior que zero")
        if cfg.practice and cfg.mode != "demo":
            raise ValueError("O modo treino só funciona na conta demo")
        prof = PROFILES[cfg.profile]
        if cfg.stop_loss <= 0:
            cfg.stop_loss = round(cfg.stake * prof.stop_mult, 2)
        if cfg.mode == "real":
            if not s.enable_real or s.real_max_order <= 0:
                raise ValueError("Modo real bloqueado. Habilite em Configurações com um teto por ordem")
            if cfg.accept_unproven:
                if not s.real_skip_proof:
                    raise ValueError("Operar no real sem vantagem comprovada está desligado nas Configurações")
                if s.daily_max_loss <= 0:
                    raise ValueError("Para operar no real sem vantagem comprovada, defina a perda máxima por dia nas Configurações")
                if cfg.recovery in ("martingale_curto", "parcial"):
                    raise ValueError("Sem vantagem comprovada, a conta real não aceita recuperação que aumenta o valor depois de perdas")
            top = cfg.stake * max(prof.max_stake_mult, max_multiplier(cfg.recovery))
            if top > s.real_max_order:
                raise ValueError(f"Com este perfil e recuperação o valor pode chegar a {top:g}, acima do teto por ordem ({s.real_max_order:g})")
        return cfg

    async def start(self, cfg: TraderConfig) -> None:
        if self.active:
            raise RuntimeError("O robô já está operando")
        if self._busy or self.session.open_contract:
            raise RuntimeError("Ainda há um contrato da sessão anterior aberto. Espere a liquidação antes de reiniciar")
        cfg = self.validate(cfg)
        self.config = cfg
        self.session = Session(state="preparando", started_at=time.time())
        self.last_report = None
        self._pred_key = None
        self._strengths.clear()
        self.blocks = {}
        self.signal = {}
        self.proof = None
        if cfg.practice:
            self._note("MODO TREINO (demo): o robô vai operar mesmo sem vantagem, só para testar. Na média isso perde dinheiro de demo.")
        if cfg.mode == "demo" and cfg.accept_unproven:
            self._note("Prova de vantagem DESLIGADA por você (demo): o filtro de valor esperado continua valendo.")
        if cfg.mode == "real" and cfg.accept_unproven:
            self._note("ATENÇÃO: conta real SEM vantagem comprovada, liberado por você. Limite diário e teto por ordem valem.")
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
        return _dur_text(cfg.duration)

    async def stop(self, reason: str = "Parado por você", state: str = "parado") -> None:
        if self.session.state in ("parado", "meta", "stop", "erro") and state == "parado":
            return
        was_running = self.session.started_at is not None and self.session.state != "parado"
        self.session.state, self.session.reason = state, reason
        self._note(reason)
        if was_running and self.session.open_contract:
            # o contrato aberto continua sendo acompanhado; o relatório sai quando ele for liquidado
            self._note(f"Aguardando a liquidação do contrato #{self.session.open_contract.get('contract_id')} para fechar o relatório.")
        elif was_running:
            self._save_report()
        if self._task and self._task is not asyncio.current_task():
            self._task.cancel()
        if self._proof_task and self._proof_task is not asyncio.current_task():
            self._proof_task.cancel()

    def status(self) -> dict[str, Any]:
        s = self.session
        return {
            **{k: v for k, v in asdict(s).items() if k != "log"},
            "active": self.active,
            "log": s.log[-30:],
            "config": asdict(self.config),
            "profiles": [asdict(p) for p in PROFILES.values()],
            "currency": self._currency,
            "proof": self.proof,
            "connection": {"state": getattr(self.engine, "state", None),
                           "reconnects": getattr(self.engine, "reconnects", 0),
                           "offline_since": getattr(self.engine, "offline_since", None),
                           "next_retry_at": getattr(self.engine, "next_retry_at", None),
                           "error": getattr(self.engine, "last_error", "")},
            "history": s.history[-200:],
            "durations": list(DURATIONS),
            "report_id": (self.last_report or {}).get("id"),
            "signal": self.signal,
            "version": VERSION,
            "blocks": dict(sorted(self.blocks.items(), key=lambda kv: -kv[1])[:6]),
            "predictions_seen": sum(self.blocks.values()) + self.session.trades,
            "market": (getattr(self.engine, "symbol_issues", None) or {}).get(self.config.symbol),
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
                # efeito da recuperação separado da qualidade das previsões: mesmo resultado com valor fixo
                "flat_profit": round(sum((x["profit"] / x["stake"]) * x.get("base_stake", cfg.stake) for x in h if x["stake"]), 2),
                "recovery_effect": round(sum(profits) - sum((x["profit"] / x["stake"]) * x.get("base_stake", cfg.stake) for x in h if x["stake"]), 2),
                "avg_p_win": _avg([x.get("p_win") for x in h]),
                "avg_breakeven": _avg([x.get("breakeven") for x in h]),
                "risk": metrics(profits, [x["stake"] for x in h],
                                breakeven=(sum(x["stake"] / x["payout"] for x in h if x.get("payout")) / len(h)) if h and all(x.get("payout") for x in h) else None),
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
                limits = getattr(eng, "contract_limits", None)
                if limits is not None:
                    why = duration_problem(await limits(self.config.symbol), self.config.duration,
                                           getattr(eng.settings, "horizon", 5))
                    if why:
                        return await self.stop(why, "erro")
                if self.config.duration:
                    key = eng.time_key(self.config.symbol, self.config.duration)
                    await eng.ensure_time_predictor(*key)
                    self._pred_key = key
                try:
                    bal = await eng.request({"balance": 1})
                    self._currency = (bal.get("balance") or {}).get("currency", "") or "USD"
                except Exception as e:  # noqa: BLE001
                    return await self.stop(f"Não consegui ler o saldo: {e}", "erro")
                self._note(f"Conectado na conta {eng.account} ({self._currency}).")
                if not await self._reconcile():  # antes de liberar entradas: nada novo com pendência aberta
                    return
                if not self.active:
                    return
                self.session.state = "operando"
                self._note("Aguardando sinal.")
                if PROFILES[self.config.profile].require_proof or self.config.mode == "real":
                    self._proof_task = asyncio.create_task(self._proof_loop())
                return
        await self.stop("A conexão demorou demais para ficar pronta", "erro")

    PROOF_EVERY = 1800  # segundos entre provas de vantagem

    async def _proof_loop(self) -> None:
        """Roda o backtest com o histórico salvo ao iniciar e a cada 30 min. Sem vantagem comprovada
        fora da amostra, os perfis Conservador e Moderado não operam."""
        from .backtest import load_rows, proof, run_backtest
        eng, cfg = self.engine, self.config
        last_n = last_epoch = None
        while self.active:
            try:
                rows, kw = load_rows(eng.storage, cfg.symbol, cfg.duration, eng.time_key, eng.settings.horizon)
                new = 0 if last_epoch is None else sum(1 for r in rows if r[0] > last_epoch)
                if last_n is not None and len(rows) >= 600 and new < 200:
                    await asyncio.sleep(300)  # pouca coisa nova: não vale refazer o backtest ainda
                    continue
                await self._fetch_payout()
                if len(rows) < 600:
                    self.proof = {"ok": False, "pending": True, "points": len(rows),
                                  "reason": f"Histórico curto para provar vantagem ({len(rows)}/600 pontos)"}
                else:
                    pc = self._payout_dir.get("CALL", self._payout_ratio)
                    res = await asyncio.to_thread(run_backtest, rows, symbol=cfg.symbol, profile=cfg.profile,
                                                  payout=pc, payout_put=self._payout_dir.get("PUT", pc), **kw)
                    self.proof = proof(res)
                    self.proof["payout"] = round(pc, 4)
                    self.proof["payout_put"] = round(self._payout_dir.get("PUT", pc), 4)
                    last_n, last_epoch = len(rows), rows[-1][0]
                    pv = self.proof["p_value"]
                    self._note(("Vantagem comprovada no backtest" if self.proof["ok"] else "Backtest sem vantagem comprovada")
                               + f": {res['trades']} operações, lucro {res['profit']:+.2f}, chance de sorte "
                               + ("—" if pv is None else f"{pv:.0%}") + f", {self.proof['folds_positive'] or 0}/4 blocos positivos")
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                self.proof = {"ok": False, "reason": f"Falha no backtest: {e}"}
            await asyncio.sleep(120 if (self.proof or {}).get("pending") else self.PROOF_EVERY)

    async def _fetch_payout(self) -> None:
        """Pede cotações de SOBE e DESCE só para saber o payout real de cada lado (sem comprar), para a
        prova não usar um valor presumido. Em ativos com tendência os dois lados pagam bem diferente."""
        cfg, eng = self.config, self.engine
        for direction in ("CALL", "PUT"):
            try:
                t0 = time.monotonic()
                pr = (await eng.request({"proposal": 1, "amount": cfg.stake, "basis": "stake", "contract_type": direction,
                                         "currency": self._currency or "USD", "duration": cfg.duration or eng.settings.horizon,
                                         "duration_unit": "m" if cfg.duration else "t",
                                         "underlying_symbol": cfg.symbol})).get("proposal") or {}
                ask, payout = float(pr.get("ask_price", 0)), float(pr.get("payout", 0))
                if ask > 0 and payout > 0 and 0.01 < payout / ask - 1 < 10.0:
                    self._payout_dir[direction] = payout / ask - 1
                    eng.storage.add_quote(cfg.symbol, direction, self.duration_label(), ask, payout,
                                          int((time.monotonic() - t0) * 1000), None)
                    self._quote_at[self._quote_key(direction)] = time.monotonic()
                    continue
            except Exception:  # noqa: BLE001
                pass
            stored = eng.storage.payout_ratio(cfg.symbol, self.duration_label(), contract_type=direction)
            if stored:
                self._payout_dir[direction] = stored["median"]
        if "CALL" in self._payout_dir:
            self._payout_ratio = self._payout_dir["CALL"]

    async def _reconcile(self) -> bool:
        """Antes de operar, resolve contratos que ficaram abertos (por exemplo, se o app foi fechado)."""
        eng = self.engine
        for oc in eng.storage.open_contracts(self.config.mode):
            cid = oc["contract_id"]
            if oc.get("account") and eng.account and oc["account"] != eng.account:
                # contrato de outra conta: só dá para conferir conectado nela. Não trava esta conta.
                self._note_once(f"Contrato pendente #{cid} é da conta {oc['account']}: será conferido quando você usar aquela conta.")
                continue
            try:
                poc = (await eng.request({"proposal_open_contract": 1, "contract_id": cid})).get("proposal_open_contract") or {}
            except Exception as e:  # noqa: BLE001
                await self.stop(f"Não consegui conferir o contrato #{cid} pendente: {e}", "erro")
                return False
            if not (poc.get("is_sold") or poc.get("status") in ("won", "lost", "sold")):
                # ainda aberto: espera terminar (o prazo máximo do robô é 60 min) em vez de travar a sessão
                self._note(f"O contrato #{cid} de uma sessão anterior ainda está aberto. Aguardando o resultado antes de operar.")
                poc = await self._wait_contract(cid, 3900) or {}
            if poc.get("is_sold") or poc.get("status") in ("won", "lost", "sold"):
                eng.storage.upsert_trade(oc["mode"], oc["account"] or eng.account, {**poc, "contract_id": cid},
                                         source="robo", strategy=(oc["data"] or {}).get("strategy"))
                eng.storage.remove_open_contract(cid)
                self._note(f"Contrato pendente #{cid} conferido: {float(poc.get('profit', 0) or 0):+.2f}")
            else:
                await self.stop(f"O contrato #{cid} de uma sessão anterior ainda está aberto. Espere ele terminar.", "erro")
                return False
        return True

    async def _wait_contract(self, cid: Any, max_seconds: int) -> dict | None:
        """Consulta o contrato a cada 5 s até ele terminar (fora do ar não conta tempo)."""
        waited = 0
        while waited < max_seconds and self.active:
            await asyncio.sleep(5)
            if self.engine.state != "coletando":
                if self.engine.state == "erro":
                    return None
                continue
            waited += 5
            try:
                poc = (await self.engine.request({"proposal_open_contract": 1, "contract_id": cid})).get("proposal_open_contract") or {}
            except Exception:  # noqa: BLE001
                continue
            if poc.get("is_sold") or poc.get("status") in ("won", "lost", "sold"):
                return poc
        return None

    def _risk_check(self, stake: float) -> tuple[float | None, str]:
        """Gerente de risco central: limita o valor ao que falta para o stop da sessão e ao limite diário."""
        cfg, s, eng = self.config, self.session, self.engine
        remaining = round(cfg.stop_loss + s.profit, 2)
        limit = eng.settings.daily_max_loss
        if limit > 0:
            day_start = int(time.time()) - int(time.time()) % 86400
            day = eng.storage.day_profit(cfg.mode, day_start)
            remaining = min(remaining, round(limit + day, 2))
            if limit + day < MIN_STAKE:
                return None, f"Limite de perda diária atingido ({day:+.2f} hoje, somando robô e manual)"
        if remaining < MIN_STAKE:
            return None, f"Stop de perda atingido: só restam {max(0.0, remaining):.2f} até o limite"
        return min(stake, remaining), ""

    QUOTE_REFRESH = 120  # segundos: cotação salva mais velha que isso é conferida de novo
    BEST_PAYOUT = 0.95  # o melhor payout comum de Sobe/Desce; acima do empate dele vale conferir a cotação

    def _quote_key(self, direction: str | None = None) -> tuple:
        return (self.config.symbol, self.duration_label(), direction)

    def payout_ratio(self, direction: str | None = None) -> float:
        """Payout usado na decisão: a mediana das cotações reais deste ativo e prazo (a mesma do livro
        de sinais); sem cotações salvas, a última cotação recebida."""
        fn = getattr(self.engine, "payout_for", None)
        if fn is not None:
            try:
                q, src = fn(self.config.symbol, self.duration_label(), direction)
                if not src.startswith("presumido"):
                    return float(q)
            except Exception:  # noqa: BLE001
                pass
        return self._payout_dir.get(direction, self._payout_ratio)

    def _unproven_ok(self) -> bool:
        """Você desligou a exigência de prova (botão no robô). Na demo basta o botão; no real também
        precisa da opção nas Configurações, do limite diário e de digitar SEM PROVA ao iniciar."""
        if self.config.mode != "real":
            return bool(self.config.accept_unproven)
        s = getattr(self.engine, "settings", None)
        return bool(self.config.mode == "real" and self.config.accept_unproven and getattr(s, "real_skip_proof", False)
                    and getattr(s, "daily_max_loss", 0) > 0)

    def spec(self) -> str:
        cfg = self.config
        return f"m{cfg.duration}" if cfg.duration else f"t{getattr(self.engine.settings, 'horizon', 5)}"

    def prospective(self) -> dict:
        """Relatório do livro de sinais para o ativo e prazo atuais (guardado por 60 s)."""
        key = (self.config.symbol, self.spec())
        now = time.time()
        if self._prospective and self._prospective[1] == key and now - self._prospective[0] < 60:
            return self._prospective[2]
        ledger = getattr(self.engine, "ledger", None)
        if ledger is None:
            return {"verdict": "sem_dados", "verdict_text": "sem livro de sinais"}
        tests = max(1, len(self.engine.storage.signal_keys()))  # correção por olhar vários ativos/prazos
        rep = ledger.report(key[0], key[1], tests=tests)
        self._prospective = (now, key, rep)
        return rep

    def on_connection(self, state: str, detail: str = "") -> None:
        """Avisado pelo motor quando a conexão cai ou volta. O robô não para: espera e retoma sozinho."""
        if not self.active and not self.session.open_contract:
            return
        if state == "reconectando":
            self._note_once(f"Conexão com a Deriv caiu ({detail}). Reconectando sozinho; nenhuma entrada nova até voltar.")
            self.signal = {**self.signal, "reason": "Sem conexão com a Deriv: reconectando sozinho"}
        elif state == "coletando":
            self._note(f"Conexão restabelecida ({detail}). Retomando.")
        elif state == "erro":
            self._note(f"Não dá para reconectar: {detail}. Confira o token nas Configurações.")
            if self.active and not self.session.open_contract:
                try:
                    asyncio.get_running_loop().create_task(self.stop(f"Sem conexão possível com a Deriv: {detail}", "erro"))
                except RuntimeError:
                    pass

    def _predictor(self):
        if self._pred_key:
            return self.engine.time_predictors.get(self._pred_key)
        return self.engine.predictor(self.config.symbol)

    MAX_SIGNAL_AGE_SECONDS = 5  # por tempo: até 5 s depois do fechamento da vela

    def signal_age(self, epoch: int | None, key: tuple | None) -> str | None:
        """Motivo para descartar uma previsão velha (a IA atrasou em relação ao mercado), ou None."""
        if epoch is None:
            return None
        last = (getattr(self.engine, "last_tick", {}) or {}).get(self.config.symbol) or {}
        le = last.get("epoch")
        if le is None:
            return None
        if key is None:  # já chegou tick mais novo do que o usado na previsão: ela ficou velha
            return f"Previsão atrasada ({le - epoch} s): o mercado já andou, descartada" if le > epoch else None
        return (f"Previsão atrasada {le - epoch} s: descartada" if le - epoch > self.MAX_SIGNAL_AGE_SECONDS else None)

    def on_prediction(self, symbol: str, pred: dict, key: tuple | None = None, epoch: int | None = None) -> None:
        """Chamado pelo motor a cada nova previsão (de ticks, ou de velas quando key é dado).
        `epoch` = tick em que a previsão foi decidida; se o mercado já andou, ela é descartada."""
        if not self.active or symbol != self.config.symbol or key != self._pred_key:
            return
        stale = self.signal_age(epoch, key)
        if stale:
            self.stale_signals += 1
            self.signal = {**self.signal, "reason": stale}
            return
        predictor = self._predictor()
        if predictor is not None and not self._strengths:  # começa com a força das previsões já conferidas
            # só o que a IA realmente mostrou: o conjunto "sombra" de quando ela se absteve não conta
            self._strengths.extend(abs(r["exposed"] - 0.5) for r in predictor.results if r.get("exposed") is not None)
        choice = self.decide(pred, predictor.scores if predictor else {})
        if not pred.get("abstain"):
            self._strengths.append(abs(_p_dir(pred) - 0.5))
        if choice is None:
            self._count_block(self.signal.get("reason"))
        if self.session.state != "operando" or self._busy or choice is None:
            return
        if time.time() - self._last_trade < PROFILES[self.config.profile].cooldown:
            self.signal["reason"] = "Aguardando o intervalo entre operações"
            return
        self._busy = True
        asyncio.get_running_loop().create_task(self._consider(pred, choice))

    def decide(self, pred: dict, scores: dict) -> tuple[str, float, float] | None:
        """Escolhe CALL/PUT, a probabilidade na direção e o ranking do sinal (0..1), ou None.
        O mínimo é relativo: o sinal precisa estar entre os mais fortes que a IA deu recentemente."""
        prof = PROFILES[self.config.profile]
        p_up = float(pred["p_up"])
        pwc, pwp = pred.get("p_win_call"), pred.get("p_win_put")
        # a direção é a de maior chance de GANHAR (calibrada, com empate): a mesma usada pelo livro de
        # sinais e pelo backtest. Se a chance bruta apontar para o outro lado, a força fica negativa.
        if pwc is not None and pwp is not None:
            # maior VALOR ESPERADO: com payouts iguais é a maior chance de ganhar; em ativos com tendência
            # a Deriv paga menos no lado provável, e isso entra na conta
            rc, rp = self.payout_ratio("CALL"), self.payout_ratio("PUT")
            direction = "CALL" if float(pwc) * (1 + rc) >= float(pwp) * (1 + rp) else "PUT"
        else:
            direction = "CALL" if p_up >= 0.5 else "PUT"
        # força pela chance CALIBRADA: um método que dá 95% e acerta 50% não infla o mínimo exigido
        pc = _p_dir(pred)
        p = pc if direction == "CALL" else 1 - pc
        strength = p - 0.5
        hist = sorted(self._strengths)
        need = hist[min(len(hist) - 1, int(prof.percentile * len(hist)))] if len(hist) >= 30 else None
        rank = (sum(1 for s in hist if s < strength) / len(hist)) if hist else 0.0
        sig = {"source": ("velas de " + self.duration_label()) if self.config.duration else "ticks",
               "t": int(time.time()), "direction": "SOBE" if direction == "CALL" else "DESCE", "p": round(p, 4),
               "need": None if need is None else round(0.5 + need, 4), "rank": round(rank, 3),
               "meta": None if pred.get("meta") is None else round(float(pred["meta"]), 3),
               "meta_ready": bool(pred.get("meta_ready")), "ood": bool(pred.get("ood"))}
        self.signal = sig
        if pred.get("abstain"):
            sig["reason"] = "A IA se absteve: os métodos estão errando mais que jogar moeda"
            return None
        ens = scores.get("conjunto")
        if ens is None or ens.total < prof.min_samples:
            sig["reason"] = f"A IA ainda está aquecendo ({0 if ens is None else ens.total}/{prof.min_samples} previsões conferidas)"
            return None
        if need is None:
            sig["reason"] = "Juntando sinais para saber o que é forte"
            return None
        if strength <= 0 or strength < need:
            sig["reason"] = f"Sinal {p:.1%} ainda fraco: precisa de {0.5 + need:.1%} ou mais"
            return None
        # o próprio modelo precisa ver valor esperado positivo: chance de GANHAR (já descontado o empate)
        # acima do empate do payout + folga do perfil. Sem isso não há aposta, em nenhum perfil.
        pw = pred.get("p_win_call" if direction == "CALL" else "p_win_put")
        if pw is not None:
            be = 1.0 / (1.0 + self.payout_ratio(direction))
            sig["p_win"], sig["breakeven"] = round(float(pw), 4), round(be, 4)
            stale_quote = time.monotonic() - self._quote_at.get(self._quote_key(direction), -1e9) > self.QUOTE_REFRESH
            if (float(pw) < be + prof.edge and not self.config.practice and stale_quote
                    and float(pw) >= 1.0 / (1.0 + self.BEST_PAYOUT) + prof.edge):
                # o payout salvo pode estar velho: sem nova cotação a decisão nunca mudaria. Pede uma
                # cotação para conferir; a compra só acontece se a cotação de AGORA der valor esperado positivo.
                sig["probe"] = True
            elif float(pw) < be + prof.edge and not self.config.practice:
                sig["reason"] = (f"Sem oportunidade: chance de ganhar {float(pw):.1%} (com empate {float(pred.get('p_tie') or 0):.1%}) "
                                 f"abaixo do empate do payout {be + prof.edge:.1%}")
                return None
        if self.config.practice:  # demo de treino: só os filtros de força do sinal valem
            sig["reason"] = "Modo treino (demo): entrando sem exigir vantagem"
            sig["practice"] = True
            return direction, p, rank
        unproven_ok = self._unproven_ok()
        if (prof.require_prospective or self.config.mode == "real") and self.enforce_proof and not unproven_ok:
            rep = self.prospective()
            if rep.get("verdict") != "demonstrada":
                q = rep.get("qualified") or {}
                sig["reason"] = (f"Livro de sinais: {rep.get('verdict_text', 'sem dados')} "
                                 f"({q.get('n', 0)} sinais acima do empate"
                                 + (f", acerto {q['win_rate']:.1%} vs empate {q['breakeven']:.1%}" if q.get("win_rate") is not None and q.get("breakeven") else "")
                                 + ")"
                                 + (". Para operar no real mesmo assim: marque 'Não exigir prova' no robô + 'Operar sem vantagem comprovada' "
                                    "e perda máxima por dia nas Configurações + digitar SEM PROVA ao iniciar"
                                    if self.config.mode == "real" and not unproven_ok else ""))
                return None
        needs_proof = (prof.require_proof or self.config.mode == "real") and not unproven_ok  # prova, salvo se você desligou
        if needs_proof and self.enforce_proof and not (self.proof or {}).get("ok"):
            pf = self.proof
            if pf is None:
                sig["reason"] = "Rodando o backtest para provar vantagem antes de operar"
            elif pf.get("reason"):
                sig["reason"] = pf["reason"]
            else:
                pv = pf.get("p_value")
                sig["reason"] = ("Sem vantagem comprovada no backtest (chance de sorte "
                                 + ("—" if pv is None else f"{pv:.0%}") + f", {pf.get('folds_positive') or 0}/4 blocos). "
                                 "Procure outro ativo ou prazo na busca de vantagem")
            return None
        sd = pred.get("since_drift")
        if prof.drift_wait and sd is not None and sd < prof.drift_wait:
            sig["reason"] = f"O comportamento do mercado mudou há pouco: reaprendendo ({sd}/{prof.drift_wait})"
            return None
        if prof.skip_ood and pred.get("ood"):
            sig["reason"] = "Mercado fora do padrão do que a IA já viu (índice de dissimilaridade alto)"
            return None
        meta = pred.get("meta")
        if prof.min_meta and pred.get("meta_ready") and meta is not None and meta < prof.min_meta:
            sig["reason"] = f"Meta-rotulagem: só {meta:.0%} de chance de este sinal acertar (mínimo {prof.min_meta:.0%})"
            return None
        if prof.min_accuracy and ens.hits / max(ens.total, 1) < prof.min_accuracy:
            sig["reason"] = "Acerto da IA abaixo do mínimo do perfil"
            return None
        sig["reason"] = ("Conferindo a cotação atual: a salva pode estar velha" if sig.get("probe") else "Sinal forte: pedindo cotação")
        return direction, p, rank

    def _count_block(self, reason: str | None) -> None:
        """Quantas vezes cada motivo impediu uma entrada nesta sessão (sem os números, para agrupar)."""
        if not reason:
            return
        key = re.sub(r"\(.*?\)|[-+]?[\d.,]+%?", "", reason.split(":")[0]).strip()
        key = " ".join(key.split())[:70] or reason[:70]
        self.blocks[key] = self.blocks.get(key, 0) + 1

    async def _consider(self, pred: dict, choice: tuple) -> None:
        trades_before = self.session.trades
        try:
            eng, cfg, prof = self.engine, self.config, PROFILES[self.config.profile]
            predictor = self._predictor()
            if predictor is None:
                return
            direction, p, rank = choice
            session = self.session
            stake = cfg.stake
            rec = session.recovery
            if cfg.recovery != "nenhuma":  # recuperação controlada; o gerente de risco ainda limita pelo stop
                stake = next_stake(cfg.recovery, cfg.stake, rec, self._payout_ratio, cfg.recovery_levels)
            elif prof.max_stake_mult > 1 and (self.proof or {}).get("ok"):  # agressivo: mais valor só com vantagem comprovada
                conf = (rank - prof.percentile) / max(1e-9, 1 - prof.percentile)
                stake = round(cfg.stake * min(prof.max_stake_mult, 1 + max(0.0, conf) * (prof.max_stake_mult - 1)), 2)
            stake, why = self._risk_check(stake)
            if stake is None:
                return await self.stop(why, "stop")
            if eng.state != "coletando":
                self.signal["reason"] = "Sem conexão com a Deriv: reconectando sozinho"
                return
            t0 = time.monotonic()
            self._quote_at[self._quote_key(direction)] = t0
            try:
                proposal = await self._request_proposal({
                "proposal": 1, "amount": stake, "basis": "stake", "contract_type": direction,
                "currency": self._currency, "duration": cfg.duration or predictor.horizon, "duration_unit": "m" if cfg.duration else "t",
                "underlying_symbol": cfg.symbol,
            })
            except ConnectionError:
                self.signal["reason"] = "A conexão caiu ao pedir cotação: reconectando sozinho"
                return
            except DerivError as e:  # mercado fechado, prazo recusado etc.: não compra, espera e tenta de novo
                why = market_message(e)
                self.signal["reason"] = f"Deriv recusou a cotação: {why}"
                self._note_once(f"Deriv recusou a cotação de {cfg.symbol} ({self.duration_label()}): {why}. Sigo aguardando.")
                self._last_trade = time.time()  # espera o intervalo antes de pedir outra
                return
            pr = proposal.get("proposal") or {}
            ask, payout = float(pr.get("ask_price", 0)), float(pr.get("payout", 0))
            if ask <= 0 or payout <= 0:
                return
            breakeven = ask / payout
            if not 0.01 < payout / ask - 1 < 10.0:  # fora disso é cotação errada
                self.signal["reason"] = f"Cotação anômala (paga {payout:g} por {ask:g}): ignorada, sem compra"
                self._note_once(f"Cotação anômala da Deriv ignorada: paga {payout:g} por {ask:g} ({cfg.symbol}, {self.duration_label()}).")
                return
            self._payout_ratio = max(0.1, payout / ask - 1)
            try:
                spot = (pr.get("spot") or (eng.last_tick.get(cfg.symbol) or {}).get("quote"))
                eng.storage.add_quote(cfg.symbol, direction, self.duration_label(), ask, payout,
                                      int((time.monotonic() - t0) * 1000), float(spot) if spot is not None else None)
            except Exception:  # noqa: BLE001
                pass
            if prof.require_edge and not cfg.practice:
                ens = predictor.scores["conjunto"]
                if ens.hits / max(ens.total, 1) < breakeven:
                    self.signal["reason"] = f"Acerto da IA ({ens.hits / max(ens.total, 1):.1%}) abaixo do empate do payout ({breakeven:.1%})"
                    self._note_once("Conservador aguardando: a IA ainda não acerta acima do empate deste payout.")
                    return
                p_cal = pred.get("p_cal")
                if p_cal is not None:  # usa a chance calibrada (Platt), mais honesta que a bruta
                    p = min(p, float(p_cal) if direction == "CALL" else 1 - float(p_cal))
                if p < breakeven + prof.edge:
                    self.signal["reason"] = f"Chance {p:.1%} abaixo do empate do payout ({breakeven + prof.edge:.1%})"
                    return
            pw = self.signal.get("p_win")
            if pw is not None and not cfg.practice and float(pw) < breakeven + prof.edge:
                # a decisão usou a mediana das cotações; a cotação de agora é pior: sem valor esperado positivo
                self.signal["reason"] = (f"Cotação de agora pior que a usual: ganhar {float(pw):.1%} "
                                         f"abaixo do empate desta cotação ({breakeven + prof.edge:.1%})")
                return
            if self.session is not session or session.state != "operando":
                return
            if ask > stake + 1e-9:  # a cotação não pode passar do que o gerente de risco liberou
                return
            if cfg.mode == "real" and ask > eng.settings.real_max_order:
                return await self.stop("Valor acima do teto por ordem", "erro")
            self.session.state = "aguardando"
            buy_t = time.time()
            try:
                bought = await eng.request({"buy": pr["id"], "price": ask})
            except ConnectionError as e:
                # a conexão caiu no meio da compra: não sabemos se comprou. Espera reconectar e confere.
                session.state = "aguardando"
                found = await self._find_after_reconnect(cfg.symbol, buy_t, direction, ask)
                if found is None:
                    return await self.stop(f"Compra não confirmada ({e}) e não consegui conferir depois. Confira a carteira.", "erro")
                if not found:
                    self._note("A conexão caiu durante a compra; conferido depois de reconectar: nada foi comprado.")
                    session.state = "operando" if session is self.session and self.active else session.state
                    return
                bought = {"buy": found}
            except DerivError as e:  # a Deriv recusou a compra: com certeza nada foi comprado
                session.state = "operando" if session is self.session and self.active else session.state
                self.signal["reason"] = f"Deriv recusou a compra: {market_message(e)}"
                self._note_once(f"Deriv recusou a compra: {market_message(e)}. Nada foi comprado; sigo aguardando.")
                self._last_trade = time.time()
                return
            except Exception as e:  # noqa: BLE001
                return await self.stop(f"Compra não confirmada ({e}). Confira a carteira antes de reiniciar.", "erro")
            b = bought.get("buy") or {}
            cid = b.get("contract_id")
            self._last_trade = time.time()
            self.session.trades += 1
            tick = eng.last_tick.get(cfg.symbol) or {}
            entry = {"contract_id": cid, "direction": direction, "stake": ask, "payout": payout, "p": round(p, 4),
                     "p_win": self.signal.get("p_win"), "breakeven": round(breakeven, 4),
                     "base_stake": cfg.stake, "recovery_level": session.recovery.level if cfg.recovery != "nenhuma" else 0,
                     "reason": self.signal.get("reason"),
                     "buy_time": int(b.get("purchase_time") or b.get("start_time") or time.time()),
                     "entry_epoch": tick.get("epoch"), "entry_spot": tick.get("quote"),
                     "duration": self.duration_label(), "exit_epoch": None, "exit_spot": None, "profit": None}
            session.history.append(entry)
            if cid is not None:
                eng.storage.add_open_contract(cid, cfg.mode, eng.account, cfg.symbol, session.started_at,
                                              {"strategy": f"{cfg.profile}:{direction}:{p:.3f}", "entry": entry})
            session.open_contract = {"contract_id": cid, "type": direction, "stake": ask, "payout": payout, "p": p,
                                          "entry_epoch": entry["entry_epoch"], "entry_spot": entry["entry_spot"]}
            self._note(f"Comprou {'SOBE' if direction == 'CALL' else 'DESCE'} {ask:g} {self._currency} (IA {p:.0%}, paga {payout:g}). Contrato #{cid}")
            await self._settle(cid, direction, p, entry, session)
        except Exception as e:  # noqa: BLE001
            log.exception("Falha no robô")
            if self.active:
                await self.stop(f"Erro: {e}", "erro")
        finally:
            if self.session.trades == trades_before:
                self._count_block(self.signal.get("reason"))
            self._busy = False

    async def _request_proposal(self, payload: dict) -> dict:
        return await self.engine.request(payload)

    async def _wait_online(self, max_seconds: float = 1800) -> bool:
        t = 0.0
        while self.engine.state != "coletando":
            if self.engine.state == "erro" or t >= max_seconds:
                return False
            await asyncio.sleep(1)
            t += 1
        return True

    async def _find_after_reconnect(self, symbol: str, since: float, direction: str | None = None,
                                    price: float | None = None) -> dict | None | bool:
        """Depois de reconectar, procura na carteira um contrato comprado a partir de `since`.
        Devolve os dados de compra, False se não houver, ou None se não deu para conferir."""
        if not await self._wait_online():
            return None
        try:
            pf = (await self.engine.request({"portfolio": 1})).get("portfolio") or {}
        except Exception:  # noqa: BLE001
            return None
        for c in pf.get("contracts") or []:
            sym = c.get("underlying_symbol") or c.get("symbol") or c.get("underlying")
            ctype = str(c.get("contract_type") or "").upper()
            bp = c.get("buy_price")
            if (sym == symbol and float(c.get("purchase_time") or 0) >= since - 5
                    and (direction is None or not ctype or ctype == direction)
                    and (price is None or bp is None or abs(float(bp) - price) < 0.01)
                    and not any(h.get("contract_id") == c.get("contract_id") for h in self.session.history)):
                return {"contract_id": c.get("contract_id"), "purchase_time": c.get("purchase_time"),
                        "buy_price": c.get("buy_price")}
        return False

    async def _settle(self, cid: Any, direction: str, p: float, entry: dict, session: Session | None = None) -> None:
        eng, cfg = self.engine, self.config
        session = session or self.session
        poc: dict = {}
        limit = cfg.duration * 60 + 180 if cfg.duration else 180
        offline = 0
        for _ in range(limit + 1800):  # até 30 min a mais se a conexão cair: o contrato termina na Deriv mesmo assim
            if limit <= 0:
                break
            await asyncio.sleep(1)
            if eng.state != "coletando":
                offline += 1
                if eng.state == "erro" or offline > 1800:
                    break
                continue  # fora do ar não gasta o prazo de espera
            limit -= 1
            try:
                poc = (await eng.request({"proposal_open_contract": 1, "contract_id": cid})).get("proposal_open_contract") or {}
            except Exception:  # noqa: BLE001
                continue
            if poc.get("is_sold") or poc.get("status") in ("won", "lost", "sold"):
                break
        if not (poc.get("is_sold") or poc.get("status") in ("won", "lost", "sold")):
            # o contrato continua salvo como pendente e é conferido na próxima vez que o robô iniciar
            session.open_contract = None
            return await self.stop(f"Contrato #{cid} sem resultado (conexão instável). Ele será conferido ao reiniciar.", "erro")
        profit = float(poc.get("profit", 0) or 0)
        s = session  # sempre a sessão que comprou, mesmo que outra já tenha começado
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
        if cfg.recovery != "nenhuma":
            lost_before = s.recovery.cycles_lost
            recovery_update(cfg.recovery, s.recovery, profit, cfg.recovery_levels)
            if s.recovery.cycles_lost > lost_before:
                self._note(f"Recuperação chegou ao limite de {cfg.recovery_levels} tentativa(s): perda aceita, voltando ao valor base.")
        if profit > 0:
            s.wins += 1
            s.streak = 0
        else:
            s.losses += 1
            s.streak += 1
        eng.storage.upsert_trade(cfg.mode, eng.account, {**poc, "contract_id": cid}, source="robo",
                                 strategy=f"{cfg.profile}:{direction}:{p:.3f}")
        if cid is not None:
            eng.storage.remove_open_contract(cid)
        if s is not self.session or s.state not in ("operando", "aguardando"):
            self._note(f"Contrato #{cid} liquidado depois da parada: {profit:+.2f}")
            if s is self.session:
                self._save_report()
            return
        self._note(f"{'Ganhou' if profit > 0 else 'Perdeu'} {profit:+.2f}. Sessão: {s.profit:+.2f} {self._currency}")
        prof = PROFILES[cfg.profile]
        if s.profit >= cfg.target:
            await self.stop(f"Meta atingida: {s.profit:+.2f} {self._currency}", "meta")
        elif -s.profit >= cfg.stop_loss - MIN_STAKE + 1e-9:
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
