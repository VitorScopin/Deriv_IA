"""Banco SQLite com ticks, velas e operações. É a memória de onde o robô vai aprender."""
from __future__ import annotations

import json
import time
import os
import sqlite3
import threading
from typing import Any, Iterable

SCHEMA = """
CREATE TABLE IF NOT EXISTS ticks (
    symbol TEXT NOT NULL,
    epoch INTEGER NOT NULL,
    quote REAL NOT NULL,
    PRIMARY KEY (symbol, epoch)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS candles (
    symbol TEXT NOT NULL,
    granularity INTEGER NOT NULL,
    epoch INTEGER NOT NULL,
    open REAL NOT NULL,
    high REAL NOT NULL,
    low REAL NOT NULL,
    close REAL NOT NULL,
    PRIMARY KEY (symbol, granularity, epoch)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS trades (
    contract_id INTEGER PRIMARY KEY,
    mode TEXT NOT NULL,
    account TEXT NOT NULL,
    symbol TEXT,
    contract_type TEXT,
    buy_price REAL,
    sell_price REAL,
    payout REAL,
    profit REAL,
    purchase_time INTEGER,
    sell_time INTEGER,
    longcode TEXT,
    source TEXT NOT NULL DEFAULT 'sync',
    strategy TEXT,
    raw TEXT
);
CREATE TABLE IF NOT EXISTS predictions (
    symbol TEXT NOT NULL,
    epoch INTEGER NOT NULL,
    horizon INTEGER NOT NULL,
    price REAL NOT NULL,
    outcome_price REAL NOT NULL,
    up INTEGER NOT NULL,
    p_up REAL NOT NULL,
    probs TEXT NOT NULL,
    PRIMARY KEY (symbol, epoch, horizon)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at INTEGER NOT NULL,
    ended_at INTEGER NOT NULL,
    mode TEXT NOT NULL,
    profit REAL NOT NULL,
    report TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS model_state (
    symbol TEXT PRIMARY KEY,
    state TEXT NOT NULL,
    updated INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS open_contracts (
    contract_id INTEGER PRIMARY KEY,
    mode TEXT NOT NULL,
    account TEXT,
    symbol TEXT,
    session_started REAL,
    data TEXT NOT NULL,
    created INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS quotes (
    t INTEGER NOT NULL,
    symbol TEXT NOT NULL,
    contract_type TEXT NOT NULL,
    duration TEXT NOT NULL,
    ask REAL NOT NULL,
    payout REAL NOT NULL,
    latency_ms INTEGER,
    spot REAL
);
CREATE TABLE IF NOT EXISTS signals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol TEXT NOT NULL,
    spec TEXT NOT NULL,
    epoch INTEGER NOT NULL,
    direction TEXT NOT NULL,
    p_win REAL NOT NULL,
    breakeven REAL NOT NULL,
    payout REAL NOT NULL,
    payout_source TEXT,
    source TEXT,
    entry REAL,
    entry_epoch INTEGER,
    exit REAL,
    exit_epoch INTEGER,
    result TEXT,
    created INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS signals_key ON signals (symbol, spec, epoch);

CREATE TABLE IF NOT EXISTS model_blobs (
    key TEXT PRIMARY KEY,
    blob BLOB NOT NULL,
    updated INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS quotes_symbol ON quotes (symbol, duration, t);
CREATE INDEX IF NOT EXISTS trades_sell_time ON trades (mode, account, sell_time);
"""


def _num(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


class Storage:
    def __init__(self, path: str):
        if path != ":memory:":
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.execute("PRAGMA synchronous=NORMAL")  # com WAL continua íntegro e evita um fsync por tick
            self._db.executescript(SCHEMA)

    def close(self) -> None:
        with self._lock:
            self._db.close()

    # ---- ticks e velas ----
    def add_ticks(self, symbol: str, rows: Iterable[tuple[int, float]]) -> int:
        with self._lock, self._db:
            cur = self._db.executemany(
                "INSERT OR IGNORE INTO ticks (symbol, epoch, quote) VALUES (?, ?, ?)",
                ((symbol, int(e), float(q)) for e, q in rows),
            )
            return cur.rowcount

    def upsert_candles(self, symbol: str, granularity: int, rows: Iterable[tuple[int, float, float, float, float]]) -> None:
        with self._lock, self._db:
            self._db.executemany(
                "INSERT INTO candles (symbol, granularity, epoch, open, high, low, close) VALUES (?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT (symbol, granularity, epoch) DO UPDATE SET "
                "high = max(high, excluded.high), low = min(low, excluded.low), close = excluded.close",
                ((symbol, granularity, int(e), float(o), float(h), float(l), float(c)) for e, o, h, l, c in rows),
            )

    def recent_ticks(self, symbol: str, limit: int = 500) -> list[dict]:
        with self._lock:
            rows = self._db.execute(
                "SELECT epoch, quote FROM ticks WHERE symbol = ? ORDER BY epoch DESC LIMIT ?", (symbol, limit)
            ).fetchall()
        return [dict(r) for r in reversed(rows)]

    # ---- contratos abertos (reconciliação depois de reinício) ----
    def add_open_contract(self, cid: int, mode: str, account: str | None, symbol: str, session_started: float | None,
                          data: dict) -> None:
        with self._lock, self._db:
            self._db.execute("INSERT OR REPLACE INTO open_contracts VALUES (?, ?, ?, ?, ?, ?, ?)",
                             (int(cid), mode, account, symbol, session_started, json.dumps(data), int(time.time())))

    def remove_open_contract(self, cid: int) -> None:
        with self._lock, self._db:
            self._db.execute("DELETE FROM open_contracts WHERE contract_id = ?", (int(cid),))

    def open_contracts(self, mode: str | None = None) -> list[dict]:
        with self._lock:
            rows = self._db.execute("SELECT * FROM open_contracts" + (" WHERE mode = ?" if mode else ""),
                                    (mode,) if mode else ()).fetchall()
        return [{**dict(r), "data": json.loads(r["data"])} for r in rows]

    # ---- cotações (payout real e latência) ----
    def add_quote(self, symbol: str, contract_type: str, duration: str, ask: float, payout: float,
                  latency_ms: int | None, spot: float | None) -> None:
        with self._lock, self._db:
            self._db.execute("INSERT INTO quotes VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                             (int(time.time()), symbol, contract_type, duration, float(ask), float(payout), latency_ms, spot))

    def payout_ratio(self, symbol: str, duration: str, limit: int = 20, contract_type: str | None = None) -> dict | None:
        """Lucro líquido mediano por 1 apostado nas últimas cotações reais deste ativo e prazo
        (só as 20 mais recentes: o payout da Deriv muda com o mercado)."""
        # por direção: em índices com tendência (ex.: Boom/Crash, DEX) a Deriv paga bem menos no lado provável
        sql = "SELECT ask, payout, latency_ms FROM quotes WHERE symbol = ? AND duration = ?"
        args: list = [symbol, duration]
        if contract_type:
            sql += " AND contract_type = ?"
            args.append(contract_type)
        with self._lock:
            rows = self._db.execute(sql + " ORDER BY t DESC LIMIT ?", (*args, limit)).fetchall()
        if not rows:
            return None
        # fora de (1%, 1000%) é cotação anômala e não entra na mediana
        ratios = sorted(x for x in (r["payout"] / r["ask"] - 1 for r in rows if r["ask"] > 0) if 0.01 < x < 10.0)
        if not ratios:
            return None
        lat = sorted(r["latency_ms"] for r in rows if r["latency_ms"] is not None)
        return {"n": len(ratios), "median": ratios[len(ratios) // 2],
                "latency_ms": lat[len(lat) // 2] if lat else None}

    def day_profit(self, mode: str, since: int) -> float:
        """Resultado de todas as operações (robô e manuais sincronizadas) vendidas desde `since`."""
        with self._lock:
            r = self._db.execute("SELECT COALESCE(SUM(profit), 0) FROM trades WHERE mode = ? AND sell_time >= ?",
                                 (mode, int(since))).fetchone()
        return float(r[0] or 0)

    # ---- livro de sinais prospectivo ----
    def add_signal(self, symbol, spec, epoch, direction, p_win, breakeven, payout, payout_source, source) -> int:
        with self._lock, self._db:
            cur = self._db.execute(
                "INSERT INTO signals (symbol, spec, epoch, direction, p_win, breakeven, payout, payout_source, source, created) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (symbol, spec, epoch, direction, p_win, breakeven, payout, payout_source, source, int(time.time())))
            return int(cur.lastrowid)

    def settle_signal(self, sid, entry, entry_epoch, exit_q, exit_epoch, result) -> None:
        with self._lock, self._db:
            self._db.execute("UPDATE signals SET entry = ?, entry_epoch = ?, exit = ?, exit_epoch = ?, result = ? WHERE id = ?",
                             (entry, entry_epoch, exit_q, exit_epoch, result, sid))

    def signals(self, symbol=None, spec=None, since: int = 0, limit: int = 20000) -> list[dict]:
        q, args = "SELECT * FROM signals WHERE epoch >= ?", [int(since)]
        if symbol:
            q += " AND symbol = ?"; args.append(symbol)
        if spec:
            q += " AND spec = ?"; args.append(spec)
        q += " ORDER BY id DESC LIMIT ?"; args.append(limit)
        with self._lock:
            rows = self._db.execute(q, args).fetchall()
        return [dict(r) for r in reversed(rows)]

    def signal_keys(self) -> list[tuple[str, str]]:
        with self._lock:
            return [(r[0], r[1]) for r in self._db.execute("SELECT DISTINCT symbol, spec FROM signals").fetchall()]

    def drop_unsettled_signals(self) -> None:
        """Sinais que ficaram abertos quando o app fechou não podem ser conferidos com certeza: são descartados."""
        with self._lock, self._db:
            self._db.execute("DELETE FROM signals WHERE result IS NULL")

    # ---- modelos binários (árvores, HMM, detector de mudança) ----
    def save_blob(self, key: str, blob: bytes) -> None:
        with self._lock, self._db:
            self._db.execute("INSERT OR REPLACE INTO model_blobs VALUES (?, ?, ?)", (key, blob, int(time.time())))

    def load_blob(self, key: str) -> bytes | None:
        with self._lock:
            r = self._db.execute("SELECT blob FROM model_blobs WHERE key = ?", (key,)).fetchone()
        return bytes(r[0]) if r else None

    def symbols(self) -> list[str]:
        with self._lock:
            rows = self._db.execute("SELECT DISTINCT symbol FROM ticks").fetchall()
        return [r[0] for r in rows]

    def recent_candles(self, symbol: str, granularity: int = 60, limit: int = 500) -> list[dict]:
        with self._lock:
            rows = self._db.execute(
                "SELECT epoch, open, high, low, close FROM candles WHERE symbol = ? AND granularity = ? "
                "ORDER BY epoch DESC LIMIT ?",
                (symbol, granularity, limit),
            ).fetchall()
        return [dict(r) for r in reversed(rows)]

    # ---- operações ----
    def upsert_trade(self, mode: str, account: str, tx: dict[str, Any], source: str = "sync", strategy: str | None = None) -> bool:
        contract_id = _int(tx.get("contract_id"))
        if contract_id is None:
            return False
        buy, sell = _num(tx.get("buy_price")), _num(tx.get("sell_price"))
        profit = _num(tx.get("profit"))
        if profit is None and buy is not None and sell is not None:
            profit = round(sell - buy, 8)
        with self._lock, self._db:
            self._db.execute(
                "INSERT INTO trades (contract_id, mode, account, symbol, contract_type, buy_price, sell_price, payout, "
                "profit, purchase_time, sell_time, longcode, source, strategy, raw) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT (contract_id) DO UPDATE SET sell_price = excluded.sell_price, profit = excluded.profit, "
                "sell_time = excluded.sell_time, payout = coalesce(excluded.payout, payout), raw = excluded.raw, "
                "strategy = coalesce(strategy, excluded.strategy)",
                (
                    contract_id, mode, account,
                    tx.get("underlying_symbol") or tx.get("symbol"),
                    tx.get("contract_type"),
                    buy, sell, _num(tx.get("payout")), profit,
                    _int(tx.get("purchase_time")), _int(tx.get("sell_time")),
                    tx.get("longcode"), source, strategy, json.dumps(tx, ensure_ascii=False),
                ),
            )
        return True

    def last_sell_time(self, mode: str, account: str) -> int | None:
        with self._lock:
            row = self._db.execute(
                "SELECT max(sell_time) AS t FROM trades WHERE mode = ? AND account = ?", (mode, account)
            ).fetchone()
        return row["t"]

    def recent_trades(self, limit: int = 100) -> list[dict]:
        with self._lock:
            rows = self._db.execute(
                "SELECT contract_id, mode, account, symbol, contract_type, buy_price, sell_price, payout, profit, "
                "purchase_time, sell_time, longcode, source, strategy FROM trades "
                "ORDER BY coalesce(sell_time, purchase_time) DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def stats(self) -> dict[str, Any]:
        with self._lock:
            ticks = self._db.execute("SELECT symbol, count(*) AS n, max(epoch) AS last FROM ticks GROUP BY symbol").fetchall()
            trades = self._db.execute(
                "SELECT mode, contract_type, count(*) AS n, sum(profit > 0) AS wins, round(sum(profit), 2) AS profit "
                "FROM trades WHERE sell_time IS NOT NULL GROUP BY mode, contract_type"
            ).fetchall()
        return {"ticks": [dict(r) for r in ticks], "trades": [dict(r) for r in trades]}

    # ---- previsões e modelo ----
    def add_predictions(self, symbol: str, horizon: int, rows: list[dict]) -> None:
        if not rows:
            return
        with self._lock, self._db:
            self._db.executemany(
                "INSERT OR REPLACE INTO predictions (symbol, epoch, horizon, price, outcome_price, up, p_up, probs) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                ((symbol, r["epoch"], horizon, r["price"], r["outcome_price"], int(r["up"]), r["p_up"],
                  json.dumps(r["probs"])) for r in rows),
            )

    def save_model(self, symbol: str, state: dict, now: int) -> None:
        with self._lock, self._db:
            self._db.execute(
                "INSERT INTO model_state (symbol, state, updated) VALUES (?, ?, ?) "
                "ON CONFLICT (symbol) DO UPDATE SET state = excluded.state, updated = excluded.updated",
                (symbol, json.dumps(state), now),
            )

    def load_model(self, symbol: str) -> dict | None:
        with self._lock:
            row = self._db.execute("SELECT state FROM model_state WHERE symbol = ?", (symbol,)).fetchone()
        return json.loads(row["state"]) if row else None

    # ---- relatórios de sessão do robô ----
    def save_session(self, report: dict) -> int:
        with self._lock, self._db:
            cur = self._db.execute(
                "INSERT INTO sessions (started_at, ended_at, mode, profit, report) VALUES (?, ?, ?, ?, ?)",
                (int(report["started_at"]), int(report["ended_at"]), report["config"]["mode"], report["summary"]["profit"],
                 json.dumps(report, ensure_ascii=False)),
            )
            return int(cur.lastrowid)

    def list_sessions(self, limit: int = 50) -> list[dict]:
        with self._lock:
            rows = self._db.execute(
                "SELECT id, started_at, ended_at, mode, profit FROM sessions ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(r) for r in rows]

    def get_session(self, session_id: int) -> dict | None:
        with self._lock:
            row = self._db.execute("SELECT id, report FROM sessions WHERE id = ?", (session_id,)).fetchone()
        return {**json.loads(row["report"]), "id": row["id"]} if row else None
