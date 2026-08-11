"""SQLite archive of completed scans.

Three tables, in descending order of how long they live:

    scans    one row per completed scan, plus the whole result as a
             compressed blob so a scan can be reopened exactly as it looked
    setups   one row per A or B setup emitted — the unit of shadow tracking
    marks    forward returns for a setup at a horizon, written by `track`

The blob is the only large thing here and the only thing pruning drops. A
scan's summary and its setups are small and are what the analysis reads, so
they are kept indefinitely; re-reading a six-month-old scan in full is a rare
want and not worth carrying a megabyte per scan for.

Scans are keyed on the *bar date* they evaluated, not the wall clock. Running
the scanner three times on a Sunday evaluates Friday's close three times, and
for every question this module answers those are one observation, not three.
"""

from __future__ import annotations

import json
import sqlite3
import zlib
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

SCHEMA_VERSION = 2

#: What a row in `setups` describes. Near misses live in the same table
#: because they share every column that matters and both want marking
#: forward, but no query mixes them without being asked to.
SETUP = "setup"
NEAR_MISS = "near_miss"

SCHEMA = """
CREATE TABLE IF NOT EXISTS scans (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    scan_id          TEXT    NOT NULL UNIQUE,
    screen           TEXT    NOT NULL,
    screen_label     TEXT,
    -- The bar date the scan evaluated. Two runs over the same close are one
    -- observation; see the module docstring.
    scan_date        TEXT    NOT NULL,
    started_at       TEXT,
    finished_at      TEXT,
    duration_s       REAL,
    ranking_mode     TEXT,

    scanned          INTEGER,
    a_count          INTEGER,
    b_count          INTEGER,
    eliminated_count INTEGER,
    skipped_count    INTEGER,

    regime_state     TEXT,
    regime           TEXT,                       -- JSON, the full Layer 0 result
    funnel           TEXT,                       -- JSON
    warnings         TEXT,                       -- JSON
    result           BLOB,                       -- zlib(JSON); NULL once pruned

    created_at       TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_scans_screen ON scans(screen, scan_date);

CREATE TABLE IF NOT EXISTS setups (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    scan_rowid      INTEGER NOT NULL REFERENCES scans(id) ON DELETE CASCADE,
    scan_date       TEXT    NOT NULL,
    screen          TEXT    NOT NULL,

    -- 'setup' for an A or B the scanner emitted, 'near_miss' for a name one
    -- check away from a B. They share a table because they share every
    -- column that matters and both want marking forward; every read filters
    -- on this so a near miss can never be counted as a setup.
    kind            TEXT    NOT NULL DEFAULT 'setup',

    symbol          TEXT    NOT NULL,
    name            TEXT,
    sector          TEXT,
    setup           TEXT    NOT NULL,            -- A or B; 'NM' for a near miss
    provisional_a   INTEGER,
    tradeable       INTEGER,

    -- Near misses only: which check blocked, and what would clear it.
    blocking_check  TEXT,
    blocking_name   TEXT,
    needs           TEXT,
    distance        REAL,

    quality_score   REAL,
    rs              REAL,
    soft_conditions INTEGER,
    cap_tier        TEXT,
    market_cap_cr   REAL,

    rank_mode       TEXT,
    rank            INTEGER,
    -- Every mode's position, as JSON, so a ranking mode can be judged years
    -- later without having been the active one at the time.
    ranks           TEXT,

    regime_state    TEXT,
    -- The close on the scan bar: the price a shadow trade is measured from.
    reference_price REAL    NOT NULL,
    stop            REAL,
    atr             REAL,

    -- Last bar date the marks cover, so `track` can resume.
    marked_to       TEXT,

    UNIQUE(scan_rowid, symbol)
);

CREATE INDEX IF NOT EXISTS idx_setups_symbol ON setups(symbol);
CREATE INDEX IF NOT EXISTS idx_setups_date   ON setups(kind, screen, scan_date);

CREATE TABLE IF NOT EXISTS marks (
    setup_rowid  INTEGER NOT NULL REFERENCES setups(id) ON DELETE CASCADE,
    horizon      INTEGER NOT NULL,               -- sessions after the scan bar
    mark_date    TEXT    NOT NULL,
    close        REAL    NOT NULL,
    ret_pct      REAL    NOT NULL,
    mfe_pct      REAL,
    mae_pct      REAL,
    r_multiple   REAL,
    stopped      INTEGER,                        -- initial stop touched by then
    PRIMARY KEY (setup_rowid, horizon)
);

CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
"""


class HistoryError(Exception):
    pass


#: Columns added after the first release, with the DDL to add them. `CREATE
#: TABLE IF NOT EXISTS` does nothing to a table that already exists, so an
#: archive written by an earlier version keeps its old shape until this runs.
_ADDED_COLUMNS = {
    "setups": {
        "kind": "TEXT NOT NULL DEFAULT 'setup'",
        "blocking_check": "TEXT",
        "blocking_name": "TEXT",
        "needs": "TEXT",
        "distance": "REAL",
    },
}


def _migrate(c: sqlite3.Connection) -> None:
    for table, columns in _ADDED_COLUMNS.items():
        have = {r["name"] for r in c.execute(f"PRAGMA table_info({table})")}
        for name, ddl in columns.items():
            if name not in have:
                c.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")


@dataclass
class ScanRecord:
    """A scan's summary — everything but the setups and the blob."""

    id: int
    scan_id: str
    screen: str
    screen_label: str
    scan_date: str
    started_at: str | None
    finished_at: str | None
    duration_s: float | None
    ranking_mode: str | None
    scanned: int
    a_count: int
    b_count: int
    eliminated_count: int
    skipped_count: int
    regime_state: str | None
    regime: dict[str, Any] = field(default_factory=dict)
    funnel: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    has_result: bool = False

    def to_dict(self) -> dict[str, Any]:
        d = self.__dict__.copy()
        d["setups"] = self.a_count + self.b_count
        return d


@dataclass
class SetupRecord:
    """One emitted setup, with whatever forward marks exist for it so far."""

    id: int
    scan_rowid: int
    scan_date: str
    screen: str
    symbol: str
    name: str | None
    sector: str | None
    setup: str
    provisional_a: bool
    tradeable: bool
    quality_score: float | None
    rs: float | None
    soft_conditions: int | None
    cap_tier: str | None
    market_cap_cr: float | None
    rank_mode: str | None
    rank: int | None
    ranks: dict[str, int]
    regime_state: str | None
    reference_price: float
    stop: float | None
    atr: float | None
    marked_to: str | None
    marks: dict[int, dict[str, Any]] = field(default_factory=dict)

    kind: str = SETUP
    # Near misses only.
    blocking_check: str | None = None
    blocking_name: str | None = None
    needs: str | None = None
    distance: float | None = None

    def to_dict(self) -> dict[str, Any]:
        d = self.__dict__.copy()
        d["marks"] = {str(h): m for h, m in sorted(self.marks.items())}
        return d


def _loads(raw: Any, fallback: Any) -> Any:
    if not raw:
        return fallback
    try:
        return json.loads(raw)
    except (ValueError, TypeError):
        return fallback


def _scan_date(result: dict) -> str:
    """The bar date a scan evaluated.

    Taken from the setups' own snapshot dates rather than the clock, because
    that is what makes two runs over one close comparable. Symbols can halt
    and carry a stale last bar, so this is the modal date, not the maximum.
    A scan with no setups falls back to the regime's as-of date and finally to
    today — an empty scan still belongs on the regime timeline.
    """
    dates = [e.get("date") for e in
             (result.get("a_setups", []) + result.get("b_setups", []))
             if e.get("date")]
    if dates:
        return Counter(dates).most_common(1)[0][0]
    as_of = (result.get("regime") or {}).get("as_of") or ""
    return as_of[:10] or datetime.now().date().isoformat()


class ScanHistory:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as c:
            c.executescript(SCHEMA)
            _migrate(c)
            c.execute("INSERT OR REPLACE INTO meta VALUES ('schema_version', ?)",
                      (str(SCHEMA_VERSION),))

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        # Dropping a scan has to take its setups and their marks with it.
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    # -- writes ------------------------------------------------------------

    def record(self, result: dict, scan_id: str | None = None,
               funnel: dict | None = None) -> int:
        """Archive one completed scan. Returns its rowid.

        `result` is a `ScanResult.to_dict()`. `funnel` is the per-layer tally
        the web layer tracks for its progress animation; it is not part of the
        result, so callers that have it pass it in and callers that do not get
        the coarser counts instead.

        Re-recording the same bar date for the same screen replaces the earlier
        row rather than accumulating duplicates: the later run saw the same
        close with, at worst, fresher intraday data, and two rows would
        double-count that day in every average this module computes.
        """
        scan_date = _scan_date(result)
        screen = result.get("screen") or "unknown"
        regime = result.get("regime") or {}
        counts = result.get("counts") or {}
        a = result.get("a_setups") or []
        b = result.get("b_setups") or []

        blob = zlib.compress(json.dumps(result, default=str).encode())
        now = datetime.now().isoformat(timespec="seconds")
        scan_id = scan_id or f"{screen}-{scan_date}"

        with self._conn() as c:
            c.execute("DELETE FROM scans WHERE screen = ? AND scan_date = ?",
                      (screen, scan_date))
            cur = c.execute(
                """INSERT INTO scans (
                       scan_id, screen, screen_label, scan_date, started_at,
                       finished_at, duration_s, ranking_mode, scanned, a_count,
                       b_count, eliminated_count, skipped_count, regime_state,
                       regime, funnel, warnings, result, created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (scan_id, screen, result.get("screen_label"), scan_date,
                 result.get("started_at"), result.get("finished_at"),
                 result.get("duration_s"), result.get("ranking_mode"),
                 result.get("scanned") or 0, len(a), len(b),
                 counts.get("eliminated") or len(result.get("eliminated") or []),
                 counts.get("skipped") or len(result.get("skipped") or []),
                 regime.get("regime"), json.dumps(regime, default=str),
                 json.dumps(funnel or counts, default=str),
                 json.dumps(result.get("warnings") or []), blob, now))
            rowid = int(cur.lastrowid)

            for ev in a + b:
                self._insert_setup(c, rowid, scan_date, screen, ev,
                                   regime.get("regime"))
            for nm in result.get("near_misses") or []:
                self._insert_setup(c, rowid, scan_date, screen, nm,
                                   regime.get("regime"), kind=NEAR_MISS)
        return rowid

    @staticmethod
    def _insert_setup(c: sqlite3.Connection, scan_rowid: int, scan_date: str,
                      screen: str, ev: dict, regime_state: str | None,
                      kind: str = SETUP) -> None:
        risk = ev.get("risk") or {}
        close = ev.get("close")
        if close is None:
            return
        c.execute(
            """INSERT OR REPLACE INTO setups (
                   scan_rowid, scan_date, screen, kind, symbol, name, sector,
                   setup, provisional_a, tradeable, blocking_check,
                   blocking_name, needs, distance, quality_score, rs,
                   soft_conditions, cap_tier, market_cap_cr, rank_mode, rank,
                   ranks, regime_state, reference_price, stop, atr, marked_to)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,NULL)""",
            (scan_rowid, scan_date, screen, kind, ev["symbol"], ev.get("name"),
             ev.get("sector"), ev.get("setup") or "NM",
             int(bool(ev.get("provisional_a"))), int(bool(risk.get("tradeable"))),
             ev.get("check"), ev.get("check_name"),
             ev.get("needs"), ev.get("distance"),
             ev.get("quality_score"), ev.get("rs"), ev.get("soft_conditions"),
             ev.get("cap_tier"), ev.get("market_cap_cr"), ev.get("rank_mode"),
             ev.get("rank"),
             json.dumps(ev.get("rank_positions") or ev.get("ranks") or {}),
             regime_state, float(close), risk.get("stop"), ev.get("atr")))

    def save_marks(self, setup_rowid: int, marks: dict[int, dict[str, Any]],
                   marked_to: str) -> None:
        with self._conn() as c:
            for horizon, m in marks.items():
                c.execute(
                    """INSERT OR REPLACE INTO marks (
                           setup_rowid, horizon, mark_date, close, ret_pct,
                           mfe_pct, mae_pct, r_multiple, stopped)
                       VALUES (?,?,?,?,?,?,?,?,?)""",
                    (setup_rowid, horizon, m["mark_date"], m["close"],
                     m["ret_pct"], m.get("mfe_pct"), m.get("mae_pct"),
                     m.get("r_multiple"),
                     None if m.get("stopped") is None else int(m["stopped"])))
            c.execute("UPDATE setups SET marked_to = ? WHERE id = ?",
                      (marked_to, setup_rowid))

    def prune(self, keep_full: int) -> int:
        """Drop the stored blob from all but the newest `keep_full` scans.

        Summaries, setups and marks survive — only the ability to reopen an
        old scan verbatim is lost, and that is the only part that is large.
        """
        if keep_full <= 0:
            return 0
        with self._conn() as c:
            cur = c.execute(
                """UPDATE scans SET result = NULL
                    WHERE result IS NOT NULL AND id NOT IN (
                        SELECT id FROM scans ORDER BY scan_date DESC LIMIT ?)""",
                (keep_full,))
            return cur.rowcount or 0

    def delete(self, scan_rowid: int) -> bool:
        with self._conn() as c:
            return bool(c.execute("DELETE FROM scans WHERE id = ?",
                                  (scan_rowid,)).rowcount)

    # -- reads -------------------------------------------------------------

    @staticmethod
    def _scan_record(row: sqlite3.Row) -> ScanRecord:
        return ScanRecord(
            id=row["id"], scan_id=row["scan_id"], screen=row["screen"],
            screen_label=row["screen_label"] or row["screen"],
            scan_date=row["scan_date"], started_at=row["started_at"],
            finished_at=row["finished_at"], duration_s=row["duration_s"],
            ranking_mode=row["ranking_mode"], scanned=row["scanned"] or 0,
            a_count=row["a_count"] or 0, b_count=row["b_count"] or 0,
            eliminated_count=row["eliminated_count"] or 0,
            skipped_count=row["skipped_count"] or 0,
            regime_state=row["regime_state"],
            regime=_loads(row["regime"], {}), funnel=_loads(row["funnel"], {}),
            warnings=_loads(row["warnings"], []),
            has_result=row["result"] is not None)

    def scans(self, screen: str | None = None, limit: int = 60,
              since: str | None = None) -> list[ScanRecord]:
        sql = ["SELECT * FROM scans WHERE 1=1"]
        args: list[Any] = []
        if screen:
            sql.append("AND screen = ?")
            args.append(screen)
        if since:
            sql.append("AND scan_date >= ?")
            args.append(since)
        sql.append("ORDER BY scan_date DESC, id DESC LIMIT ?")
        args.append(limit)
        with self._conn() as c:
            return [self._scan_record(r)
                    for r in c.execute(" ".join(sql), tuple(args))]

    def scan(self, scan_rowid: int) -> ScanRecord | None:
        with self._conn() as c:
            row = c.execute("SELECT * FROM scans WHERE id = ?",
                            (scan_rowid,)).fetchone()
        return self._scan_record(row) if row else None

    def latest(self, screen: str | None = None) -> ScanRecord | None:
        found = self.scans(screen=screen, limit=1)
        return found[0] if found else None

    def screens(self) -> list[dict[str, Any]]:
        """Every screen the archive holds, most recently scanned first.

        Two screens are two universes, not two samples of one: Nifty 50's
        constituents are all inside Nifty 500, so a scan of each on the same
        day names the same stock twice. Anything that counts, averages or
        follows a name over time has to pick one, and this is the list it
        picks from.
        """
        with self._conn() as c:
            rows = c.execute(
                "SELECT screen, MAX(screen_label) AS label, COUNT(*) AS scans, "
                "MIN(scan_date) AS first_scan, MAX(scan_date) AS latest_scan "
                "FROM scans GROUP BY screen ORDER BY latest_scan DESC, scans DESC")
            return [{"screen": r["screen"], "label": r["label"] or r["screen"],
                     "scans": r["scans"], "first_scan": r["first_scan"],
                     "latest_scan": r["latest_scan"]} for r in rows]

    def default_screen(self) -> str | None:
        """The screen of the newest archived scan, or None if empty.

        What every screen-scoped analysis falls back to when the caller did
        not name one — the alternative is pooling, which is wrong rather than
        merely broad.
        """
        newest = self.latest()
        return newest.screen if newest else None

    def result(self, scan_rowid: int) -> dict | None:
        """The full archived result, or None if it was pruned."""
        with self._conn() as c:
            row = c.execute("SELECT result FROM scans WHERE id = ?",
                            (scan_rowid,)).fetchone()
        if row is None or row["result"] is None:
            return None
        return json.loads(zlib.decompress(row["result"]).decode())

    def _setup_record(self, row: sqlite3.Row,
                      marks: dict[int, dict[str, Any]] | None = None) -> SetupRecord:
        return SetupRecord(
            id=row["id"], scan_rowid=row["scan_rowid"],
            scan_date=row["scan_date"], screen=row["screen"],
            symbol=row["symbol"], name=row["name"], sector=row["sector"],
            setup=row["setup"], provisional_a=bool(row["provisional_a"]),
            tradeable=bool(row["tradeable"]),
            quality_score=row["quality_score"], rs=row["rs"],
            soft_conditions=row["soft_conditions"], cap_tier=row["cap_tier"],
            market_cap_cr=row["market_cap_cr"], rank_mode=row["rank_mode"],
            rank=row["rank"], ranks=_loads(row["ranks"], {}),
            regime_state=row["regime_state"],
            reference_price=row["reference_price"], stop=row["stop"],
            atr=row["atr"], marked_to=row["marked_to"], marks=marks or {},
            kind=row["kind"] or SETUP, blocking_check=row["blocking_check"],
            blocking_name=row["blocking_name"], needs=row["needs"],
            distance=row["distance"])

    def setups(self, scan_rowid: int | None = None, screen: str | None = None,
               symbol: str | None = None, since: str | None = None,
               with_marks: bool = False, limit: int = 5000,
               kind: str | None = SETUP) -> list[SetupRecord]:
        """Archived rows, real setups only unless `kind` says otherwise.

        `kind=None` returns setups and near misses together, which only the
        symbol timeline wants — everything else would be counting a name that
        was explicitly not a setup as though it were one.
        """
        sql = ["SELECT * FROM setups WHERE 1=1"]
        args: list[Any] = []
        for clause, value in (("AND scan_rowid = ?", scan_rowid),
                              ("AND screen = ?", screen),
                              ("AND symbol = ?", symbol),
                              ("AND scan_date >= ?", since),
                              ("AND kind = ?", kind)):
            if value is not None:
                sql.append(clause)
                args.append(value)
        sql.append("ORDER BY scan_date DESC, setup, rank LIMIT ?")
        args.append(limit)

        with self._conn() as c:
            rows = list(c.execute(" ".join(sql), tuple(args)))
            marks: dict[int, dict[int, dict[str, Any]]] = {}
            if with_marks and rows:
                ids = tuple(r["id"] for r in rows)
                holes = ",".join("?" * len(ids))
                for m in c.execute(
                        f"SELECT * FROM marks WHERE setup_rowid IN ({holes})", ids):
                    marks.setdefault(m["setup_rowid"], {})[m["horizon"]] = {
                        "mark_date": m["mark_date"], "close": m["close"],
                        "ret_pct": m["ret_pct"], "mfe_pct": m["mfe_pct"],
                        "mae_pct": m["mae_pct"], "r_multiple": m["r_multiple"],
                        "stopped": None if m["stopped"] is None else bool(m["stopped"]),
                    }
        return [self._setup_record(r, marks.get(r["id"], {})) for r in rows]

    def unmarked(self, max_horizon: int, limit: int = 2000) -> list[SetupRecord]:
        """Setups whose marks may still be incomplete, oldest first.

        `marked_to` is only set once every horizon has been filled, so a NULL
        here means either never marked or marked while the bars ran out.
        """
        with self._conn() as c:
            rows = list(c.execute(
                "SELECT * FROM setups WHERE marked_to IS NULL "
                "ORDER BY scan_date ASC LIMIT ?", (limit,)))
        return [self._setup_record(r) for r in rows]

    def counts(self, screen: str | None = None) -> dict[str, int]:
        """Row counts, for one screen or for the whole archive."""
        on_screen = " AND screen = ?" if screen else ""
        args: tuple[Any, ...] = (screen,) if screen else ()
        with self._conn() as c:
            def count(sql: str, *extra: Any) -> int:
                return c.execute(sql, (*extra, *args)).fetchone()[0]
            return {
                "scans": count(f"SELECT COUNT(*) FROM scans WHERE 1=1{on_screen}"),
                "setups": count(
                    f"SELECT COUNT(*) FROM setups WHERE kind = ?{on_screen}", SETUP),
                "near_misses": count(
                    f"SELECT COUNT(*) FROM setups WHERE kind = ?{on_screen}",
                    NEAR_MISS),
                "marks": count(
                    "SELECT COUNT(*) FROM marks JOIN setups"
                    " ON setups.id = marks.setup_rowid WHERE 1=1"
                    + (" AND setups.screen = ?" if screen else "")),
                "pending": count("SELECT COUNT(*) FROM setups"
                                 f" WHERE marked_to IS NULL{on_screen}"),
            }
