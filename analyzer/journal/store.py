"""Trade journal and analytics.

The framework's own answer to almost every open question is "keep a journal and
make evidence-based changes instead of opinion-based ones". This implements
that: every field the document lists, plus the things a later analysis needs
but the document could not anticipate — the rank each ranking mode gave the
setup at entry, the framework score, sector, and market cap.

Storage is SQLite in a single file. One row per trade, open or closed.

The performance analysis built on this lives in `analytics.py`.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterator

SCHEMA_VERSION = 2

SCHEMA = """
CREATE TABLE IF NOT EXISTS trades (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol            TEXT    NOT NULL,
    name              TEXT,
    sector            TEXT,
    setup             TEXT    NOT NULL,           -- A or B

    entry_date        TEXT    NOT NULL,
    entry_price       REAL    NOT NULL,
    stop_price        REAL    NOT NULL,
    quantity          INTEGER NOT NULL,
    atr_at_entry      REAL,
    capital_at_risk   REAL,

    -- Layer 1-3 readings at entry (the document's journal fields)
    rs_at_entry       REAL,
    ema_band_at_entry REAL,
    rsi_at_entry      REAL,
    adx_at_entry      REAL,
    plus_di_at_entry  REAL,
    minus_di_at_entry REAL,
    macd_line_at_entry REAL,
    macd_hist_at_entry REAL,
    volume_ratio      REAL,
    ema_stack         TEXT,                        -- clean | recovering

    -- Layer 0 at entry
    vix_at_entry      REAL,
    regime_at_entry   TEXT,

    -- Selection context, so ranking modes can be evaluated later
    quality_score     REAL,
    rank_mode         TEXT,
    rank_at_entry     INTEGER,
    -- Every ranking mode's position, as JSON. A single column so adding a
    -- ranking mode never needs a schema migration.
    ranks             TEXT,
    market_cap_cr     REAL,
    soft_conditions   INTEGER,

    upgrade_trigger   TEXT,                        -- B-setups only
    notes             TEXT,

    -- Exit
    exit_date         TEXT,
    exit_price        REAL,
    exit_reason       TEXT,

    created_at        TEXT NOT NULL,
    updated_at        TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_trades_symbol ON trades(symbol);
CREATE INDEX IF NOT EXISTS idx_trades_open   ON trades(exit_date);

CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
"""

EXIT_REASONS = [
    "stop hit",
    "3x ATR target",
    "RSI above 75 — trimmed",
    "results due",
    "EMA stack broke",
    "regime turned",
    "time stop",
    "manual",
]


@dataclass
class Trade:
    symbol: str
    setup: str
    entry_date: str
    entry_price: float
    stop_price: float
    quantity: int

    id: int | None = None
    name: str | None = None
    sector: str | None = None
    atr_at_entry: float | None = None
    capital_at_risk: float | None = None

    rs_at_entry: float | None = None
    ema_band_at_entry: float | None = None
    rsi_at_entry: float | None = None
    adx_at_entry: float | None = None
    plus_di_at_entry: float | None = None
    minus_di_at_entry: float | None = None
    macd_line_at_entry: float | None = None
    macd_hist_at_entry: float | None = None
    volume_ratio: float | None = None
    ema_stack: str | None = None

    vix_at_entry: float | None = None
    regime_at_entry: str | None = None

    quality_score: float | None = None
    rank_mode: str | None = None
    rank_at_entry: int | None = None
    # {mode: position} for every ranking mode that was active at entry.
    ranks: dict[str, int] = field(default_factory=dict)
    market_cap_cr: float | None = None
    soft_conditions: int | None = None

    upgrade_trigger: str | None = None
    notes: str | None = None

    exit_date: str | None = None
    exit_price: float | None = None
    exit_reason: str | None = None

    created_at: str = ""
    updated_at: str = ""

    # -- derived -----------------------------------------------------------

    @property
    def is_open(self) -> bool:
        return not self.exit_date

    @property
    def risk_per_share(self) -> float:
        return max(self.entry_price - self.stop_price, 0.0)

    @property
    def initial_risk(self) -> float:
        """The 1R denominator — rupees at risk when the trade was opened."""
        return self.risk_per_share * self.quantity

    @property
    def pnl(self) -> float | None:
        if self.exit_price is None:
            return None
        return (self.exit_price - self.entry_price) * self.quantity

    @property
    def pnl_pct(self) -> float | None:
        if self.exit_price is None or not self.entry_price:
            return None
        return (self.exit_price / self.entry_price - 1.0) * 100.0

    @property
    def r_multiple(self) -> float | None:
        """Profit in units of the initial risk. The only comparable measure.

        Rupee P&L cannot be compared across trades of different size; R can.
        """
        p = self.pnl
        if p is None or self.initial_risk <= 0:
            return None
        return p / self.initial_risk

    @property
    def days_held(self) -> int | None:
        if not self.exit_date:
            return None
        try:
            a = datetime.fromisoformat(self.entry_date).date()
            b = datetime.fromisoformat(self.exit_date).date()
            return (b - a).days
        except ValueError:
            return None

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d.update({
            "is_open": self.is_open,
            "initial_risk": round(self.initial_risk, 2),
            "pnl": None if self.pnl is None else round(self.pnl, 2),
            "pnl_pct": None if self.pnl_pct is None else round(self.pnl_pct, 2),
            "r_multiple": None if self.r_multiple is None else round(self.r_multiple, 3),
            "days_held": self.days_held,
        })
        return d


class JournalError(Exception):
    pass


class Journal:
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

    def add(self, trade: Trade) -> int:
        if trade.stop_price >= trade.entry_price:
            raise JournalError(
                f"stop ₹{trade.stop_price:,.2f} must be below entry "
                f"₹{trade.entry_price:,.2f} — otherwise the trade has no defined risk "
                f"and its R multiple is meaningless"
            )
        if trade.quantity <= 0:
            raise JournalError("quantity must be positive")
        if trade.setup.upper() not in ("A", "B"):
            raise JournalError("setup must be A or B")

        now = datetime.now().isoformat(timespec="seconds")
        trade.created_at = trade.created_at or now
        trade.updated_at = now
        trade.symbol = trade.symbol.upper()
        trade.setup = trade.setup.upper()

        d = asdict(trade)
        d.pop("id", None)
        d["ranks"] = json.dumps(d.get("ranks") or {})
        cols = ", ".join(d)
        marks = ", ".join("?" * len(d))
        with self._conn() as c:
            cur = c.execute(f"INSERT INTO trades ({cols}) VALUES ({marks})",
                            tuple(d.values()))
            return int(cur.lastrowid)

    def close(self, trade_id: int, exit_price: float, exit_date: str | None = None,
              exit_reason: str = "manual", notes: str | None = None) -> Trade:
        t = self.get(trade_id)
        if t is None:
            raise JournalError(f"no trade with id {trade_id}")
        if not t.is_open:
            raise JournalError(
                f"trade {trade_id} ({t.symbol}) was already closed on {t.exit_date}")

        with self._conn() as c:
            c.execute(
                "UPDATE trades SET exit_price=?, exit_date=?, exit_reason=?, "
                "notes=COALESCE(?, notes), updated_at=? WHERE id=?",
                (exit_price, exit_date or date.today().isoformat(), exit_reason,
                 notes, datetime.now().isoformat(timespec="seconds"), trade_id))
        return self.get(trade_id)

    def delete(self, trade_id: int) -> bool:
        with self._conn() as c:
            return c.execute("DELETE FROM trades WHERE id=?", (trade_id,)).rowcount > 0

    # -- reads -------------------------------------------------------------

    def get(self, trade_id: int) -> Trade | None:
        with self._conn() as c:
            row = c.execute("SELECT * FROM trades WHERE id=?", (trade_id,)).fetchone()
        return _row_to_trade(row) if row else None

    def list(self, status: str = "all", symbol: str | None = None,
             limit: int | None = None) -> list[Trade]:
        q = "SELECT * FROM trades"
        where, args = [], []
        if status == "open":
            where.append("exit_date IS NULL")
        elif status == "closed":
            where.append("exit_date IS NOT NULL")
        if symbol:
            where.append("symbol = ?")
            args.append(symbol.upper())
        if where:
            q += " WHERE " + " AND ".join(where)
        q += " ORDER BY entry_date DESC, id DESC"
        if limit:
            q += f" LIMIT {int(limit)}"
        with self._conn() as c:
            return [_row_to_trade(r) for r in c.execute(q, args).fetchall()]

    def open_positions_as_portfolio(self) -> list[dict[str, Any]]:
        """Open trades in the shape Layer 5 expects, so the journal can drive it."""
        return [{
            "id": t.id,
            "symbol": t.symbol, "setup": t.setup, "entry_date": t.entry_date,
            "entry_price": t.entry_price, "stop_price": t.stop_price,
            "quantity": t.quantity, "sector": t.sector,
            "upgrade_trigger": t.upgrade_trigger,
            "atr_at_entry": t.atr_at_entry,
        } for t in self.list(status="open")]


def _row_to_trade(row: sqlite3.Row) -> Trade:
    d = {k: row[k] for k in row.keys()}
    raw = d.get("ranks")
    try:
        d["ranks"] = json.loads(raw) if raw else {}
    except (TypeError, ValueError):
        d["ranks"] = {}
    return Trade(**d)


# ---------------------------------------------------------------------------
# Building a trade from a scan result
# ---------------------------------------------------------------------------

def from_scan(ev_dict: dict, regime: dict, entry_price: float | None = None,
              quantity: int | None = None, entry_date: str | None = None) -> Trade:
    """Capture all 23 document fields from a scan row, without retyping them.

    Defaults to the sizing the scan proposed. Override entry_price and quantity
    with the actual fill — the journal should record what happened, not what
    was planned.
    """
    sizing = (ev_dict.get("risk") or {}).get("sizing") or {}
    checks = {c["id"]: c for c in ev_dict.get("checks", [])}
    stack = checks.get("2C", {})

    entry = entry_price if entry_price is not None else sizing.get("entry", ev_dict["close"])
    atr = sizing.get("atr", ev_dict.get("atr"))
    stop = sizing.get("stop")
    if stop is None and atr:
        stop = entry - 2 * atr
    qty = quantity if quantity is not None else int(sizing.get("quantity", 0))
    rps = max(entry - (stop or 0), 0)

    return Trade(
        symbol=ev_dict["symbol"],
        name=ev_dict.get("name"),
        sector=ev_dict.get("sector"),
        setup=ev_dict["setup"],
        entry_date=entry_date or date.today().isoformat(),
        entry_price=round(float(entry), 2),
        stop_price=round(float(stop), 2),
        quantity=int(qty),
        atr_at_entry=atr,
        capital_at_risk=round(rps * qty, 2),
        rs_at_entry=ev_dict.get("rs"),
        ema_band_at_entry=ev_dict.get("ema_band_pct"),
        rsi_at_entry=ev_dict.get("rsi"),
        adx_at_entry=ev_dict.get("adx"),
        plus_di_at_entry=ev_dict.get("plus_di"),
        minus_di_at_entry=ev_dict.get("minus_di"),
        macd_line_at_entry=ev_dict.get("macd_line"),
        macd_hist_at_entry=ev_dict.get("macd_hist"),
        volume_ratio=(round(ev_dict["volume"] / ev_dict["avg_volume"], 3)
                      if ev_dict.get("avg_volume") else None),
        ema_stack="clean" if stack.get("state") == "PASS" else "recovering",
        vix_at_entry=regime.get("vix"),
        regime_at_entry=regime.get("label"),
        quality_score=ev_dict.get("quality_score"),
        rank_mode=ev_dict.get("rank_mode"),
        rank_at_entry=ev_dict.get("rank"),
        ranks=ev_dict.get("rank_positions") or {},
        market_cap_cr=ev_dict.get("market_cap_cr"),
        soft_conditions=ev_dict.get("soft_conditions"),
        upgrade_trigger="; ".join(ev_dict.get("upgrade_triggers") or []) or None,
    )
