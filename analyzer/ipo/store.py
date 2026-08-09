"""Section 7 — the module's trade log, and the shadow record beside it.

One table holds both. A shadow row is a signal the module would have taken and
did not: it carries `mode='shadow'`, is filled and exited by the tracker rather
than by a human, and never appears in the open book. A live row is an ordinary
trade. Keeping them in one table with one schema is deliberate — the moment
they diverge, the shadow record stops being a fair preview of the live one, and
the whole point of running in shadow first is that it is.

Every column Section 7 lists is here, including the two it marks mandatory.
`candlestick_tag` drives the Section 10 review that decides whether R407 is
ever promoted out of FLAG; `nifty_return_same_period` is the only input R705
has.
"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterator

SCHEMA_VERSION = 1

SHADOW, LIVE = "shadow", "live"

SCHEMA = """
CREATE TABLE IF NOT EXISTS module_trades (
    id                       INTEGER PRIMARY KEY AUTOINCREMENT,
    mode                     TEXT NOT NULL,
    symbol                   TEXT NOT NULL,
    name                     TEXT,
    sector                   TEXT,
    tier                     TEXT NOT NULL,

    state_at_entry           TEXT NOT NULL,
    session_age_at_entry     INTEGER NOT NULL,
    listing_date             TEXT NOT NULL,

    signal_date              TEXT NOT NULL,
    entry_date               TEXT,
    entry_price              REAL,
    stop_price               REAL,
    qty                      INTEGER,

    exit_date                TEXT,
    exit_price               REAL,
    exit_rule_id             TEXT,

    risk_pct                 REAL,
    regime_mult              REAL,
    score                    INTEGER,
    score_mult               REAL,
    stop_source              TEXT,

    base_len                 INTEGER,
    base_high                REAL,
    base_low                 REAL,
    base_depth_pct           REAL,
    atr_contraction          REAL,
    volume_dryup             REAL,

    delivery_slope           REAL,
    updown_vol_ratio         REAL,
    distribution_days        INTEGER,
    float_turnover           REAL,
    breakout_volume_mult     REAL,
    candlestick_tag          TEXT,

    r_multiple               REAL,
    return_pct               REAL,
    holding_sessions         INTEGER,
    nifty_return_same_period REAL,

    nearest_unlock_event     TEXT,
    days_to_nearest_unlock   INTEGER,

    unverified_rules         TEXT,
    notes                    TEXT,

    created_at               TEXT NOT NULL,
    updated_at               TEXT NOT NULL,
    UNIQUE (mode, symbol, signal_date)
);

CREATE INDEX IF NOT EXISTS idx_module_open ON module_trades(mode, exit_date);
CREATE INDEX IF NOT EXISTS idx_module_symbol ON module_trades(symbol);

CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
"""


@dataclass
class ModuleTrade:
    symbol: str
    tier: str
    mode: str
    state_at_entry: str
    session_age_at_entry: int
    listing_date: str
    signal_date: str

    id: int | None = None
    name: str | None = None
    sector: str | None = None

    entry_date: str | None = None
    entry_price: float | None = None
    stop_price: float | None = None
    qty: int | None = None

    exit_date: str | None = None
    exit_price: float | None = None
    exit_rule_id: str | None = None

    risk_pct: float | None = None
    regime_mult: float | None = None
    score: int | None = None
    score_mult: float | None = None
    stop_source: str | None = None

    base_len: int | None = None
    base_high: float | None = None
    base_low: float | None = None
    base_depth_pct: float | None = None
    atr_contraction: float | None = None
    volume_dryup: float | None = None

    delivery_slope: float | None = None
    updown_vol_ratio: float | None = None
    distribution_days: int | None = None
    float_turnover: float | None = None
    breakout_volume_mult: float | None = None
    candlestick_tag: str = "none"

    r_multiple: float | None = None
    return_pct: float | None = None
    holding_sessions: int | None = None
    nifty_return_same_period: float | None = None

    nearest_unlock_event: str | None = None
    days_to_nearest_unlock: int | None = None

    unverified_rules: str | None = None
    notes: str | None = None

    created_at: str = ""
    updated_at: str = ""

    @property
    def is_open(self) -> bool:
        return self.entry_date is not None and self.exit_date is None

    @property
    def filled(self) -> bool:
        return self.entry_date is not None

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["is_open"] = self.is_open
        d["filled"] = self.filled
        return d


class ModuleStore:
    """The module's trades, per profile."""

    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as c:
            c.executescript(SCHEMA)
            c.execute("INSERT OR REPLACE INTO meta VALUES ('schema_version', ?)",
                      (str(SCHEMA_VERSION),))

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    # -- writes ------------------------------------------------------------

    def record_signal(self, trade: ModuleTrade) -> int:
        """Insert a signal, or return the existing id if it is already known.

        Keyed on (mode, symbol, signal_date) so re-running a scan for the same
        session is idempotent. A scan run three times on a Sunday evaluates
        Friday's close three times, and counting that as three signals would
        weight every later statistic by how often someone pressed the button —
        the same reasoning the scan archive uses for its own date key.
        """
        now = datetime.now().isoformat(timespec="seconds")
        trade.created_at = trade.created_at or now
        trade.updated_at = now
        trade.symbol = trade.symbol.upper()

        d = asdict(trade)
        d.pop("id", None)
        cols = ", ".join(d)
        marks = ", ".join("?" * len(d))
        with self._conn() as c:
            existing = c.execute(
                "SELECT id FROM module_trades WHERE mode=? AND symbol=? AND "
                "signal_date=?", (trade.mode, trade.symbol, trade.signal_date)
            ).fetchone()
            if existing is not None:
                return int(existing["id"])
            cur = c.execute(
                f"INSERT INTO module_trades ({cols}) VALUES ({marks})",
                tuple(d.values()))
            return int(cur.lastrowid)

    def mark_filled(self, trade_id: int, entry_date: str, entry_price: float,
                    qty: int | None = None) -> None:
        with self._conn() as c:
            c.execute(
                "UPDATE module_trades SET entry_date=?, entry_price=?, "
                "qty=COALESCE(?, qty), updated_at=? WHERE id=?",
                (entry_date, entry_price, qty,
                 datetime.now().isoformat(timespec="seconds"), trade_id))

    def mark_unfilled(self, trade_id: int, rule: str, note: str) -> None:
        """A signal whose order never filled — R404 cancelled or R405 skipped.

        Closed with no entry so it cannot be mistaken for an open position, but
        retained: how often the module signals a trade it cannot get into is
        part of what shadow mode is measuring.
        """
        with self._conn() as c:
            c.execute(
                "UPDATE module_trades SET exit_date=?, exit_rule_id=?, notes=?, "
                "updated_at=? WHERE id=?",
                (date.today().isoformat(), rule, note,
                 datetime.now().isoformat(timespec="seconds"), trade_id))

    def close(self, trade_id: int, exit_date: str, exit_price: float,
              exit_rule_id: str, nifty_return: float | None = None) -> None:
        """Close a trade and compute its R multiple from the row itself."""
        with self._conn() as c:
            row = c.execute("SELECT * FROM module_trades WHERE id=?",
                            (trade_id,)).fetchone()
            if row is None:
                return
            entry, stop = row["entry_price"], row["stop_price"]
            r_mult = ret_pct = None
            if entry and stop is not None and entry > stop:
                r_mult = (exit_price - entry) / (entry - stop)
            if entry:
                ret_pct = (exit_price / entry - 1.0) * 100.0
            held = None
            if row["entry_date"]:
                held = (date.fromisoformat(exit_date[:10])
                        - date.fromisoformat(row["entry_date"][:10])).days
            c.execute(
                "UPDATE module_trades SET exit_date=?, exit_price=?, "
                "exit_rule_id=?, r_multiple=?, return_pct=?, holding_sessions=?, "
                "nifty_return_same_period=COALESCE(?, nifty_return_same_period), "
                "updated_at=? WHERE id=?",
                (exit_date, exit_price, exit_rule_id, r_mult, ret_pct, held,
                 nifty_return, datetime.now().isoformat(timespec="seconds"),
                 trade_id))

    # -- reads -------------------------------------------------------------

    def _query(self, sql: str, args: tuple = ()) -> list[ModuleTrade]:
        with self._conn() as c:
            rows = c.execute(sql, args).fetchall()
        return [_row_to_trade(r) for r in rows]

    def open_trades(self, mode: str | None = None) -> list[ModuleTrade]:
        if mode:
            return self._query(
                "SELECT * FROM module_trades WHERE exit_date IS NULL AND "
                "entry_date IS NOT NULL AND mode=? ORDER BY entry_date", (mode,))
        return self._query(
            "SELECT * FROM module_trades WHERE exit_date IS NULL AND "
            "entry_date IS NOT NULL ORDER BY entry_date")

    def pending_signals(self, mode: str | None = None) -> list[ModuleTrade]:
        """Signalled but not yet filled — the orders a session has to resolve."""
        if mode:
            return self._query(
                "SELECT * FROM module_trades WHERE entry_date IS NULL AND "
                "exit_date IS NULL AND mode=? ORDER BY signal_date", (mode,))
        return self._query(
            "SELECT * FROM module_trades WHERE entry_date IS NULL AND "
            "exit_date IS NULL ORDER BY signal_date")

    def closed_trades(self, mode: str | None = None) -> list[ModuleTrade]:
        if mode:
            return self._query(
                "SELECT * FROM module_trades WHERE exit_date IS NOT NULL AND "
                "entry_date IS NOT NULL AND mode=? ORDER BY exit_date DESC", (mode,))
        return self._query(
            "SELECT * FROM module_trades WHERE exit_date IS NOT NULL AND "
            "entry_date IS NOT NULL ORDER BY exit_date DESC")

    def all_trades(self, limit: int = 500) -> list[ModuleTrade]:
        return self._query(
            "SELECT * FROM module_trades ORDER BY signal_date DESC LIMIT ?",
            (limit,))

    def get(self, trade_id: int) -> ModuleTrade | None:
        rows = self._query("SELECT * FROM module_trades WHERE id=?", (trade_id,))
        return rows[0] if rows else None

    def summary(self, mode: str = SHADOW) -> dict[str, Any]:
        """Headline counts for the module's own record.

        Deliberately not framed as a return. Shadow rows are marked forward on
        the module's own exit rules with no discretion, so the honest reading is
        "which signals beat which", not "what the strategy returns".
        """
        closed = self.closed_trades(mode)
        filled = [t for t in closed if t.r_multiple is not None]
        opens = self.open_trades(mode)
        pending = self.pending_signals(mode)
        wins = [t for t in filled if (t.r_multiple or 0) > 0]
        return {
            "mode": mode,
            "signals": len(self.all_trades()),
            "open": len(opens),
            "pending": len(pending),
            "closed": len(filled),
            "wins": len(wins),
            "win_rate_pct": (round(len(wins) / len(filled) * 100, 1)
                             if filled else None),
            "cumulative_r": (round(sum(t.r_multiple or 0 for t in filled), 2)
                             if filled else None),
            "mean_r": (round(sum(t.r_multiple or 0 for t in filled) / len(filled), 2)
                       if filled else None),
            "by_tier": {
                tier: sum(1 for t in filled if t.tier == tier)
                for tier in ("A", "B")
            },
        }


def _row_to_trade(row: sqlite3.Row) -> ModuleTrade:
    fields = {k: row[k] for k in row.keys()}
    return ModuleTrade(**fields)
