"""Section 2 — the lifecycle state machine.

`session_age` counts completed trading sessions since and including listing
day, so listing day is session 1. The count comes from the bar history rather
than from a calendar difference: NSE holidays, special sessions and a halted
symbol all make "sessions since" and "weekdays since" disagree, and every
boundary in the spec is expressed in sessions.

A still-forming bar is excluded. Counting today's half-finished session would
advance the state a day early, and around session 25 that is the difference
between a stock being ineligible and being sized for a Tier A entry.

Transitions are one-way and time-driven. Nothing here reads price, and no
state is ever re-entered — a stock that reached MATURE cannot go back to EARLY
because a later bar was revised.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any

import pandas as pd

from ..core.datafeed import bar_is_live

TRACKING = "TRACKING"
EARLY = "EARLY"
MATURE = "MATURE"
LATE = "LATE"
GRADUATED = "GRADUATED"

STATE_ORDER = (TRACKING, EARLY, MATURE, LATE, GRADUATED)

STATE_LABEL = {
    TRACKING: "Tracking",
    EARLY: "Early",
    MATURE: "Mature",
    LATE: "Late",
    GRADUATED: "Graduated",
}

STATE_MEANING = {
    TRACKING: "Watchlist only. No entry; this is when the unlock calendar is built.",
    EARLY: "Tier B entries permitted, quarter size.",
    MATURE: "Tier A entries permitted, half to full size.",
    LATE: "Tier A rules, size capped at half.",
    GRADUATED: "Out of the module — handed to the swing framework.",
}


@dataclass(frozen=True)
class State:
    """Where one listing sits in its lifecycle, and why."""

    state: str
    session_age: int
    listing_date: date
    #: Sessions until the next state begins; None once GRADUATED.
    sessions_to_next: int | None
    next_state: str | None
    live_bar_excluded: bool = False

    @property
    def label(self) -> str:
        return STATE_LABEL.get(self.state, self.state)

    @property
    def allows_entry(self) -> bool:
        """R108 — only EARLY, MATURE and LATE may ever produce an entry."""
        return self.state in (EARLY, MATURE, LATE)

    @property
    def tier(self) -> str | None:
        """Which tier's rules this state admits.

        EARLY admits Tier B only and MATURE/LATE admit Tier A only — the spec
        gives no state in which both are permitted, so this is a single value
        rather than a set.
        """
        if self.state == EARLY:
            return "B"
        if self.state in (MATURE, LATE):
            return "A"
        return None

    def to_dict(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "label": self.label,
            "meaning": STATE_MEANING.get(self.state, ""),
            "session_age": self.session_age,
            "listing_date": self.listing_date.isoformat(),
            "sessions_to_next": self.sessions_to_next,
            "next_state": self.next_state,
            "allows_entry": self.allows_entry,
            "tier": self.tier,
            "live_bar_excluded": self.live_bar_excluded,
        }


def _boundaries(cfg: dict) -> tuple[int, int, int, int]:
    frozen = ((cfg.get("ipo", {}) or {}).get("frozen", {}) or {})
    return (int(frozen.get("early_state_start", 12)),
            int(frozen.get("mature_state_start", 25)),
            int(frozen.get("late_state_start", 126)),
            int(frozen.get("graduated_state_start", 201)))


def state_name(session_age: int, cfg: dict) -> str:
    early, mature, late, graduated = _boundaries(cfg)
    if session_age >= graduated:
        return GRADUATED
    if session_age >= late:
        return LATE
    if session_age >= mature:
        return MATURE
    if session_age >= early:
        return EARLY
    return TRACKING


def session_age(df: pd.DataFrame, listing_date: date,
                now: Any = None) -> tuple[int, bool]:
    """Completed sessions since listing, and whether a live bar was dropped.

    Bars before the listing date are sliced off rather than assumed absent.
    Yahoo's series for a recent listing does start at listing day, but the
    same code has to be correct for a name approaching GRADUATED whose history
    window may reach further back than the module's own window.
    """
    if df is None or df.empty:
        return 0, False
    idx = df.index
    dates = idx.date if hasattr(idx, "date") else pd.to_datetime(idx).date
    mask = pd.Series(dates, index=range(len(df))) >= listing_date
    count = int(mask.sum())
    live = bar_is_live(df, now)
    if live and count > 0:
        count -= 1
    return count, live


def state_for(df: pd.DataFrame, listing_date: date, cfg: dict,
              now: Any = None) -> State:
    """Resolve one listing's lifecycle state from its bars."""
    age, live = session_age(df, listing_date, now)
    name = state_name(age, cfg)
    early, mature, late, graduated = _boundaries(cfg)

    nxt: str | None
    start: int | None
    if name == TRACKING:
        nxt, start = EARLY, early
    elif name == EARLY:
        nxt, start = MATURE, mature
    elif name == MATURE:
        nxt, start = LATE, late
    elif name == LATE:
        nxt, start = GRADUATED, graduated
    else:
        nxt, start = None, None

    return State(
        state=name, session_age=age, listing_date=listing_date,
        sessions_to_next=None if start is None else max(0, start - age),
        next_state=nxt, live_bar_excluded=live,
    )


def state_at_entry_rules(trade_state: str, current_state: str) -> dict[str, str]:
    """Which state owns which rules for an open position.

    Section 2: "A position opened in one state keeps the exit rules of the
    state it was opened in, but adopts the blackout rules of the current
    state." The two therefore have to be tracked separately for the life of
    the trade — a Tier B position that has aged into MATURE still exits on
    Tier B's terms while taking MATURE's blackouts.
    """
    return {"exits": trade_state, "blackouts": current_state}
