"""Per-symbol IPO facts that no price feed can supply.

The spec's data manifest lists fourteen inputs. Nine come from the price feed
or the NSE archive; the remaining five — issue price, price band, free float,
promoter pledge, and the share counts attached to each unlock — exist only in
the RHP and in quarterly shareholding filings. This module is where they live
once someone has supplied them, whether by hand or from a scraper.

Two things make this more than a key-value table:

**Provenance travels with the value.** A free-float percentage typed in from a
shareholding pattern and one inferred from market cap are not the same claim,
and the difference has to survive all the way to the screen. Every fact records
where it came from, so `R110` can distinguish "verified", "assumed" and
"absent" instead of collapsing them into "present".

**Staleness is per-field, not per-row.** Daily fields go stale in one session;
quarterly fields have seventy. Storing one `updated_at` for the whole symbol
would make a fresh price band look as old as the shareholding pattern filed
with it.

Facts are keyed on symbol and stored per profile, because the manual entry is
the user's own research and one profile's corrections should not silently
rewrite another's.
"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterator

SCHEMA_VERSION = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS facts (
    symbol      TEXT NOT NULL,
    field       TEXT NOT NULL,
    value       REAL,
    text_value  TEXT,
    provenance  TEXT NOT NULL,
    as_of       TEXT NOT NULL,
    note        TEXT,
    updated_at  TEXT NOT NULL,
    PRIMARY KEY (symbol, field)
);

CREATE TABLE IF NOT EXISTS unlock_events (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol          TEXT NOT NULL,
    event_type      TEXT NOT NULL,
    unlock_date     TEXT NOT NULL,
    released_shares REAL,
    pct_of_equity   REAL,
    holder_count    INTEGER,
    source          TEXT NOT NULL,
    computed        INTEGER NOT NULL DEFAULT 0,
    updated_at      TEXT NOT NULL,
    UNIQUE (symbol, event_type, unlock_date)
);

CREATE INDEX IF NOT EXISTS idx_unlock_symbol ON unlock_events(symbol);

CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
"""

# -- provenance ------------------------------------------------------------
#
# Ordered weakest to strongest. `R110` uses the ordering to decide whether a
# value is good enough for the policy the check is running under.
COMPUTED = "computed"      # derived from a rule of thumb (standard unlock timings)
INFERRED = "inferred"      # derived from another feed (shares = mcap / price)
SCRAPED = "scraped"        # read off a public IPO site
MANUAL = "manual"          # typed in from the RHP or a filing

PROVENANCE_RANK = {COMPUTED: 0, INFERRED: 1, SCRAPED: 2, MANUAL: 3}

#: Fields the module knows how to use, with the staleness budget the spec's
#: data manifest assigns them. `None` means the value never goes stale — an
#: issue price is a historical fact, not an observation.
FIELD_STALENESS_SESSIONS: dict[str, int | None] = {
    "issue_price": None,
    "price_band_pct": 1,
    "free_float_shares": 70,
    "total_equity_shares": 70,
    "promoter_pledge_pct": 70,
    # Display-only. Section 11 excludes grey-market premium from every gate
    # and from the score; it is carried so the stock card can show it and
    # nothing else may read it.
    "gmp": 1,
}

#: What the user is asked for when a symbol first appears. Ordered by how much
#: each one unblocks: issue price alone satisfies R105.
NUDGE_FIELDS = ("issue_price", "total_equity_shares", "free_float_shares",
                "promoter_pledge_pct", "price_band_pct")

FIELD_LABELS = {
    "issue_price": "IPO issue price (₹ per share)",
    "price_band_pct": "Daily price band (%)",
    "free_float_shares": "Free-float shares",
    "total_equity_shares": "Total equity shares",
    "promoter_pledge_pct": "Promoter pledge (%)",
    "gmp": "Grey-market premium (₹) — display only",
}

FIELD_HELP = {
    "issue_price": ("From the RHP or the listing circular. R105 rejects a "
                    "listing that closed more than 10% below it."),
    "price_band_pct": ("2, 5, 10 or 20. R102 rejects anything banded at 10% "
                       "or tighter — a band that narrow can trap a position."),
    "free_float_shares": ("From the latest shareholding pattern. R104 needs "
                          "free float ÷ total equity to be at least 12%."),
    "total_equity_shares": ("Total shares outstanding. The denominator for "
                            "both free float and every unlock's materiality."),
    "promoter_pledge_pct": ("From the shareholding pattern. R106 rejects "
                            "above 15%."),
    "gmp": ("Recorded for reference only. Section 11 excludes it from every "
            "gate and from the confidence score."),
}

EVENT_TYPES = ("anchor_t1", "anchor_t2", "pre_ipo_nonpromoter",
               "promoter_excess", "promoter_min")

EVENT_LABELS = {
    "anchor_t1": "Anchor tranche 1 (30 days)",
    "anchor_t2": "Anchor tranche 2 (90 days)",
    "pre_ipo_nonpromoter": "Pre-IPO non-promoter (6 months)",
    "promoter_excess": "Promoter excess (6 months)",
    "promoter_min": "Promoter minimum (18 months)",
}


class FactsError(Exception):
    pass


@dataclass
class Fact:
    """One field, with where it came from and when it was true."""

    field: str
    value: float | None
    provenance: str
    as_of: str
    text_value: str | None = None
    note: str | None = None

    def is_stale(self, today: date | None = None) -> bool:
        """Whether this value has outlived its staleness budget.

        Sessions are approximated as weekdays. The spec's budgets are 1 and 70,
        both far enough from a holiday's worth of error that a more exact
        session count would not change an answer.
        """
        budget = FIELD_STALENESS_SESSIONS.get(self.field)
        if budget is None:
            return False
        try:
            asof = date.fromisoformat(self.as_of)
        except ValueError:
            return True
        gap = (today or date.today()) - asof
        return (gap.days * 5 / 7) > budget

    def to_dict(self) -> dict:
        return {
            "field": self.field,
            "label": FIELD_LABELS.get(self.field, self.field),
            "value": self.value,
            "text_value": self.text_value,
            "provenance": self.provenance,
            "as_of": self.as_of,
            "note": self.note,
            "stale": self.is_stale(),
        }


@dataclass
class UnlockEvent:
    """One lock-in expiry, disclosed or computed."""

    symbol: str
    event_type: str
    unlock_date: date
    released_shares: float | None = None
    pct_of_equity: float | None = None
    holder_count: int | None = None
    source: str = "RHP"
    computed: bool = False
    id: int | None = None

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "symbol": self.symbol,
            "event_type": self.event_type,
            "label": EVENT_LABELS.get(self.event_type, self.event_type),
            "unlock_date": self.unlock_date.isoformat(),
            "released_shares": self.released_shares,
            "pct_of_equity": self.pct_of_equity,
            "holder_count": self.holder_count,
            "source": self.source,
            "computed": self.computed,
        }


@dataclass
class SymbolFacts:
    """Everything known about one listing, and everything still missing."""

    symbol: str
    facts: dict[str, Fact] = field(default_factory=dict)
    unlocks: list[UnlockEvent] = field(default_factory=list)

    def get(self, name: str) -> Fact | None:
        return self.facts.get(name)

    def value(self, name: str) -> float | None:
        f = self.facts.get(name)
        return None if f is None or f.is_stale() else f.value

    def missing(self) -> list[str]:
        """Nudge fields with no usable value — absent, or stale past budget."""
        return [n for n in NUDGE_FIELDS
                if n not in self.facts or self.facts[n].is_stale()]

    def free_float_pct(self) -> float | None:
        free = self.value("free_float_shares")
        total = self.value("total_equity_shares")
        if free is None or not total:
            return None
        return free / total * 100.0

    def to_dict(self) -> dict:
        return {
            "symbol": self.symbol,
            "facts": {k: v.to_dict() for k, v in self.facts.items()},
            "unlocks": [u.to_dict() for u in self.unlocks],
            "missing": self.missing(),
            "free_float_pct": self.free_float_pct(),
        }


class FactsStore:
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

    # -- facts -------------------------------------------------------------

    def put(self, symbol: str, name: str, value: float | None,
            provenance: str = MANUAL, as_of: str | None = None,
            text_value: str | None = None, note: str | None = None,
            only_if_better: bool = False) -> None:
        """Record one fact.

        `only_if_better` is what scrapers and derivations use: it refuses to
        overwrite a value whose provenance outranks the incoming one, so a
        nightly scrape can never quietly replace a figure typed off the RHP.
        """
        if name not in FIELD_STALENESS_SESSIONS:
            raise FactsError(
                f"unknown fact '{name}'. Known: "
                f"{', '.join(sorted(FIELD_STALENESS_SESSIONS))}")
        if provenance not in PROVENANCE_RANK:
            raise FactsError(
                f"unknown provenance '{provenance}'. Known: "
                f"{', '.join(sorted(PROVENANCE_RANK))}")

        symbol = symbol.upper()
        if only_if_better:
            existing = self.get_fact(symbol, name)
            if existing is not None and not existing.is_stale() and (
                    PROVENANCE_RANK[existing.provenance] > PROVENANCE_RANK[provenance]):
                return

        now = datetime.now().isoformat(timespec="seconds")
        with self._conn() as c:
            c.execute(
                "INSERT INTO facts (symbol, field, value, text_value, provenance, "
                "as_of, note, updated_at) VALUES (?,?,?,?,?,?,?,?) "
                "ON CONFLICT(symbol, field) DO UPDATE SET "
                "value=excluded.value, text_value=excluded.text_value, "
                "provenance=excluded.provenance, as_of=excluded.as_of, "
                "note=excluded.note, updated_at=excluded.updated_at",
                (symbol, name, value, text_value, provenance,
                 as_of or date.today().isoformat(), note, now))

    def get_fact(self, symbol: str, name: str) -> Fact | None:
        with self._conn() as c:
            row = c.execute(
                "SELECT * FROM facts WHERE symbol=? AND field=?",
                (symbol.upper(), name)).fetchone()
        return None if row is None else _row_to_fact(row)

    def delete_fact(self, symbol: str, name: str) -> None:
        with self._conn() as c:
            c.execute("DELETE FROM facts WHERE symbol=? AND field=?",
                      (symbol.upper(), name))

    # -- unlock events -----------------------------------------------------

    def put_unlock(self, event: UnlockEvent) -> None:
        """Insert or update one unlock event.

        Keyed on (symbol, type, date) so re-running the computed calendar is
        idempotent. A disclosed event replaces a computed one at the same
        date; the reverse is refused, which is the spec's "always prefer
        disclosed dates over computed ones".
        """
        if event.event_type not in EVENT_TYPES:
            raise FactsError(
                f"unknown unlock type '{event.event_type}'. Known: "
                f"{', '.join(EVENT_TYPES)}")
        now = datetime.now().isoformat(timespec="seconds")
        with self._conn() as c:
            existing = c.execute(
                "SELECT computed FROM unlock_events WHERE symbol=? AND "
                "event_type=? AND unlock_date=?",
                (event.symbol.upper(), event.event_type,
                 event.unlock_date.isoformat())).fetchone()
            if existing is not None and event.computed and not existing["computed"]:
                return
            c.execute(
                "INSERT INTO unlock_events (symbol, event_type, unlock_date, "
                "released_shares, pct_of_equity, holder_count, source, computed, "
                "updated_at) VALUES (?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(symbol, event_type, unlock_date) DO UPDATE SET "
                "released_shares=excluded.released_shares, "
                "pct_of_equity=excluded.pct_of_equity, "
                "holder_count=excluded.holder_count, source=excluded.source, "
                "computed=excluded.computed, updated_at=excluded.updated_at",
                (event.symbol.upper(), event.event_type,
                 event.unlock_date.isoformat(), event.released_shares,
                 event.pct_of_equity, event.holder_count, event.source,
                 int(event.computed), now))

    def delete_unlock(self, event_id: int) -> None:
        with self._conn() as c:
            c.execute("DELETE FROM unlock_events WHERE id=?", (event_id,))

    def unlocks_for(self, symbol: str) -> list[UnlockEvent]:
        with self._conn() as c:
            rows = c.execute(
                "SELECT * FROM unlock_events WHERE symbol=? ORDER BY unlock_date",
                (symbol.upper(),)).fetchall()
        return [_row_to_unlock(r) for r in rows]

    def has_unlock_calendar(self, symbol: str) -> bool:
        with self._conn() as c:
            row = c.execute("SELECT 1 FROM unlock_events WHERE symbol=? LIMIT 1",
                            (symbol.upper(),)).fetchone()
        return row is not None

    # -- bulk read ---------------------------------------------------------

    def load(self, symbols: list[str]) -> dict[str, SymbolFacts]:
        """Every fact and unlock for a cohort, in two queries.

        A scan asks about two hundred symbols at once; per-symbol queries would
        make the store the slowest part of a run that is otherwise network
        bound.
        """
        wanted = [s.upper() for s in symbols]
        out = {s: SymbolFacts(symbol=s) for s in wanted}
        if not wanted:
            return out
        marks = ",".join("?" * len(wanted))
        with self._conn() as c:
            for row in c.execute(
                    f"SELECT * FROM facts WHERE symbol IN ({marks})", wanted):
                out[row["symbol"]].facts[row["field"]] = _row_to_fact(row)
            for row in c.execute(
                    f"SELECT * FROM unlock_events WHERE symbol IN ({marks}) "
                    f"ORDER BY unlock_date", wanted):
                out[row["symbol"]].unlocks.append(_row_to_unlock(row))
        return out

    def symbols_with_facts(self) -> list[str]:
        with self._conn() as c:
            rows = c.execute(
                "SELECT DISTINCT symbol FROM facts UNION "
                "SELECT DISTINCT symbol FROM unlock_events").fetchall()
        return sorted(r[0] for r in rows)


def _row_to_fact(row: sqlite3.Row) -> Fact:
    return Fact(field=row["field"], value=row["value"],
                provenance=row["provenance"], as_of=row["as_of"],
                text_value=row["text_value"], note=row["note"])


def _row_to_unlock(row: sqlite3.Row) -> UnlockEvent:
    return UnlockEvent(
        id=row["id"], symbol=row["symbol"], event_type=row["event_type"],
        unlock_date=date.fromisoformat(row["unlock_date"]),
        released_shares=row["released_shares"], pct_of_equity=row["pct_of_equity"],
        holder_count=row["holder_count"], source=row["source"],
        computed=bool(row["computed"]))


def entry_form() -> list[dict[str, Any]]:
    """Describe the manual-entry fields so the UI can render the nudge.

    Built from the same tables the engine reads, so a field added to the
    manifest appears in the form without a second edit.
    """
    return [
        {
            "field": name,
            "label": FIELD_LABELS.get(name, name),
            "help": FIELD_HELP.get(name, ""),
            "stale_after_sessions": FIELD_STALENESS_SESSIONS.get(name),
            "required_for": _rules_needing(name),
        }
        for name in NUDGE_FIELDS
    ]


def _rules_needing(name: str) -> list[str]:
    return {
        "issue_price": ["R105"],
        "price_band_pct": ["R102"],
        "free_float_shares": ["R104"],
        "total_equity_shares": ["R104", "R201"],
        "promoter_pledge_pct": ["R106"],
        "gmp": [],
    }.get(name, [])
