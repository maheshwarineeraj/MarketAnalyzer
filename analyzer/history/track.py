"""Forward-mark archived setups: what happened after the scanner named them.

Every A and B setup is measured at a few horizons whether or not it was
traded. That is the whole point — the journal answers "did my trades work"
from a sample that grows a few rows a month, while the scanner emits a handful
of setups every session, and each one already carries its position under every
ranking mode. Marking them forward is the only way to settle which ranking
mode predicts inside a year instead of inside a decade.

A mark reports two different things and they are not interchangeable:

    ret_pct     the raw price return of the *name*. Answers "did the scanner
                point at stocks that went up".
    r_multiple  what the *trade* would have made, in units of the risk taken.
                A stop touched inside the horizon settles at -1R no matter
                where the price ended up, because that trade was over.

Two rules are inherited from the rest of the codebase and matter more than
they look:

**The scan bar contributes no excursion.** Its high and low printed alongside
the close the setup was measured on, so counting them would let a setup record
a favourable excursion it could never have been positioned for, and would
stop trades out on the very bar that named them. `exits.stop_state` exempts
the entry bar for exactly this reason; the same exemption applies here.

**Returns are computed inside one price series.** The feed adjusts for splits,
so a 1:5 split after the scan makes the archived `reference_price` five times
today's series. Every number below is derived from the bars alone — the scan
bar's close in *today's* series is the base — and the archived stop is scaled
by the same factor. Comparing a stored price against a freshly adjusted series
would manufacture an 80% loss out of a split.
"""

from __future__ import annotations

import logging
from datetime import date
from typing import Any, Callable, Iterable

import pandas as pd

from ..core.datafeed import DataFeed
from ..core.indicators import _as_date
from .store import ScanHistory, SetupRecord

log = logging.getLogger(__name__)

DEFAULT_HORIZONS = (5, 10, 20)


def _bar_index(df: pd.DataFrame, scan_date: str) -> int | None:
    """Position of the scan bar in the series, or None if it is not there.

    The match is exact. A symbol can be missing the session the scan ran on —
    a halt, a feed gap — and falling back to the neighbouring bar would shift
    every horizon by one without saying so. Skipping the setup loses one
    observation; guessing corrupts the sample.
    """
    try:
        want = date.fromisoformat(str(scan_date)[:10])
    except ValueError:
        return None
    for i, ts in enumerate(df.index):
        if _as_date(ts) == want:
            return i
    return None


def marks_for(setup: SetupRecord, df: pd.DataFrame,
              horizons: Iterable[int]) -> tuple[dict[int, dict[str, Any]], str | None]:
    """Compute every horizon that the available bars can support.

    Returns the marks and, when *all* requested horizons were filled, the bar
    date the marks run to. That date is what tells `track` this setup is
    finished and never needs fetching again; leaving it None keeps the setup
    in the pending queue until its longest horizon has printed.
    """
    horizons = sorted(set(int(h) for h in horizons))
    if not horizons or df is None or df.empty:
        return {}, None

    start = _bar_index(df, setup.scan_date)
    if start is None:
        return {}, None

    base = float(df["close"].iloc[start])
    if base <= 0:
        return {}, None

    # See the module docstring: the archived stop belongs to the pre-split
    # price scale, the bars belong to the current one.
    stop = None
    if setup.stop and setup.reference_price:
        stop = float(setup.stop) * (base / float(setup.reference_price))
    risk = (base - stop) if (stop is not None and stop < base) else None

    out: dict[int, dict[str, Any]] = {}
    complete = True
    for h in horizons:
        end = start + h
        if end >= len(df):
            complete = False
            continue

        # The scan bar is excluded from the window on both sides.
        window = df.iloc[start + 1: end + 1]
        close = float(df["close"].iloc[end])
        high = float(window["high"].max())
        low = float(window["low"].min())
        stopped = bool(stop is not None and low <= stop)

        if risk:
            r = -1.0 if stopped else (close - base) / risk
        else:
            r = None

        out[h] = {
            "mark_date": str(_as_date(df.index[end])),
            "close": round(close, 2),
            "ret_pct": round((close - base) / base * 100, 2),
            "mfe_pct": round((high - base) / base * 100, 2),
            "mae_pct": round((low - base) / base * 100, 2),
            "r_multiple": None if r is None else round(r, 3),
            "stopped": stopped if stop is not None else None,
        }

    last = str(_as_date(df.index[start + horizons[-1]])) if complete else None
    return out, last


def mark_pending(history: ScanHistory, feed: DataFeed,
                 horizons: Iterable[int] = DEFAULT_HORIZONS,
                 use_cache: bool = True, limit: int = 2000,
                 progress: Callable[[int, int, str], None] | None = None
                 ) -> dict[str, Any]:
    """Fill in forward returns for every setup still missing them.

    Idempotent and resumable: a setup whose longest horizon has not printed
    yet keeps whatever shorter horizons it can support and stays in the queue,
    so running this daily costs one history fetch per symbol that is still
    open and nothing at all for the rest.
    """
    horizons = sorted(set(int(h) for h in horizons))
    pending = history.unmarked(max_horizon=horizons[-1] if horizons else 0,
                               limit=limit)
    if not pending:
        return {"pending": 0, "marked": 0, "completed": 0, "symbols": 0}

    by_symbol: dict[str, list[SetupRecord]] = {}
    for s in pending:
        by_symbol.setdefault(s.symbol, []).append(s)

    marked = completed = 0
    for i, (symbol, setups) in enumerate(sorted(by_symbol.items()), 1):
        if progress:
            progress(i, len(by_symbol), symbol)
        try:
            df = feed.history(symbol, use_cache=use_cache)
        except Exception as exc:
            log.debug("history failed for %s: %s", symbol, exc)
            continue
        if df is None or df.empty:
            continue
        for setup in setups:
            found, last = marks_for(setup, df, horizons)
            if not found:
                continue
            history.save_marks(setup.id, found, last)
            marked += 1
            completed += bool(last)

    return {"pending": len(pending), "marked": marked,
            "completed": completed, "symbols": len(by_symbol)}
