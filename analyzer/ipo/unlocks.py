"""R2xx — the unlock calendar and its blackout windows.

Lock-in expiry is the one supply event in a new listing's life that is known
in advance, and the spec treats it as first-class risk rather than as news.
Two things follow from that, and both are easy to get wrong:

**A computed date is not a disclosed date.** The standard timings — anchor at
+30 and +90 days, pre-IPO non-promoter at six months — are conventions, not
guarantees, and the RHP may say otherwise. Computed events are stored flagged
so the screen can say which windows are assumptions, and a disclosed event
always replaces the computed one at the same slot.

**A computed date arrives without its share count.** Materiality (R201) is a
percentage of equity, and nothing in the standard timings says how large the
tranche is. Treating an unmeasurable event as immaterial would silently
disable the blackout on exactly the names whose RHP nobody has read, so the
default is the opposite: unknown size counts as material and is flagged. That
is a deliberately conservative reading of "fail loud, never silent" — it costs
skipped entries, never surprise supply.

Windows are in calendar days, as the spec specifies, not sessions: the supply
arrives on a date, and a weekend inside the window does not shorten it.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from .facts import COMPUTED, EVENT_LABELS, UnlockEvent

#: Standard lock-in timings measured from the allotment date, per the spec.
STANDARD_TIMINGS: tuple[tuple[str, int], ...] = (
    ("anchor_t1", 30),
    ("anchor_t2", 90),
    ("pre_ipo_nonpromoter", 182),
    ("promoter_excess", 182),
    ("promoter_min", 548),
)

#: Tranches whose expiry the spec calls out as the early tier's structural
#: risk (R203). Kept as a set so a disclosed calendar that splits the anchor
#: book differently still matches.
ANCHOR_EVENTS = frozenset({"anchor_t1", "anchor_t2"})


@dataclass(frozen=True)
class Blackout:
    """An unlock window that is currently in force."""

    event: UnlockEvent
    starts: date
    ends: date
    material: bool
    #: Why this event counted as material — the threshold it cleared, or the
    #: fact that its size is unknown.
    basis: str
    days_away: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "event": self.event.to_dict(),
            "label": EVENT_LABELS.get(self.event.event_type, self.event.event_type),
            "starts": self.starts.isoformat(),
            "ends": self.ends.isoformat(),
            "material": self.material,
            "basis": self.basis,
            "days_away": self.days_away,
        }


def _cfg(cfg: dict) -> dict:
    return (cfg.get("ipo", {}) or {})


def allotment_date(listing_date: date, cfg: dict) -> date:
    """Back out the allotment date the standard timings are measured from.

    Listing follows allotment by a couple of working days under the T+3
    timetable. The offset is configurable because the timetable has changed
    twice in recent years and an old listing was allotted on a different one.
    """
    offset = int((_cfg(cfg).get("unlocks", {}) or {}).get("allotment_offset_days", 2))
    return listing_date - timedelta(days=offset)


def computed_calendar(symbol: str, listing_date: date, cfg: dict) -> list[UnlockEvent]:
    """The standard-timing calendar, to be used only where nothing is disclosed.

    Every event is marked `computed` so the screen can distinguish an assumed
    window from a read one, and so a later disclosure can overwrite it.
    """
    unlocks = _cfg(cfg).get("unlocks", {}) or {}
    if not unlocks.get("compute_when_undisclosed", True):
        return []
    allot = allotment_date(listing_date, cfg)
    enabled = set(unlocks.get("computed_events")
                  or [name for name, _ in STANDARD_TIMINGS])
    return [
        UnlockEvent(symbol=symbol.upper(), event_type=name,
                    unlock_date=allot + timedelta(days=days),
                    source="computed", computed=True)
        for name, days in STANDARD_TIMINGS if name in enabled
    ]


def materiality_threshold(event: UnlockEvent, cfg: dict) -> float:
    """The percent-of-equity bar this event has to clear to blackout.

    R204 tightens the bar for a concentrated unlock, and Section 12's first
    open item resolves the undisclosed case the same way: when `holder_count`
    is unknown, apply the stricter threshold rather than the looser one.
    """
    frozen = _cfg(cfg).get("frozen", {}) or {}
    normal = float(frozen.get("unlock_material_pct", 3.0))
    concentrated = float(frozen.get("unlock_concentrated_pct", 1.5))
    holders = int(frozen.get("unlock_concentrated_holders", 10))
    if event.holder_count is None or event.holder_count < holders:
        return concentrated
    return normal


def is_material(event: UnlockEvent, cfg: dict,
                total_equity_shares: float | None = None) -> tuple[bool, str]:
    """Whether an unlock is large enough to trigger R201, and on what basis.

    The percentage is taken from the event when disclosed, and derived from
    `released_shares` over total equity when only the share count is known.
    When neither is available the answer depends on policy, and the default is
    to treat it as material — see this module's docstring.
    """
    threshold = materiality_threshold(event, cfg)

    pct = event.pct_of_equity
    if pct is None and event.released_shares and total_equity_shares:
        pct = event.released_shares / total_equity_shares * 100.0

    if pct is None:
        policy = ((_cfg(cfg).get("unlocks", {}) or {})
                  .get("unknown_materiality", "material"))
        if policy == "ignore":
            return False, ("size undisclosed — policy 'ignore' treats it as "
                           "immaterial")
        return True, (f"size undisclosed — treated as material against the "
                      f"{threshold:.1f}% bar")

    if pct > threshold:
        why = ("concentrated holding" if event.holder_count is not None
               and event.holder_count < int((_cfg(cfg).get("frozen", {}) or {})
                                            .get("unlock_concentrated_holders", 10))
               else "holder count undisclosed" if event.holder_count is None
               else "standard")
        return True, f"{pct:.2f}% of equity exceeds {threshold:.1f}% ({why})"
    return False, f"{pct:.2f}% of equity is within the {threshold:.1f}% bar"


def window_for(event: UnlockEvent, cfg: dict) -> tuple[date, date]:
    """The blackout window around one unlock, in calendar days."""
    frozen = _cfg(cfg).get("frozen", {}) or {}
    pre = int(frozen.get("unlock_blackout_pre_sessions", 7))
    post = int(frozen.get("unlock_blackout_post_sessions", 3))
    return (event.unlock_date - timedelta(days=pre),
            event.unlock_date + timedelta(days=post))


def active_blackouts(events: list[UnlockEvent], cfg: dict, today: date,
                     total_equity_shares: float | None = None) -> list[Blackout]:
    """Every material unlock whose window contains `today` (R201).

    Immaterial events are dropped rather than returned as inactive: the caller
    uses a non-empty result as the reject condition, and an inactive entry in
    that list would read as a blackout to every one of them.
    """
    out: list[Blackout] = []
    for ev in events:
        starts, ends = window_for(ev, cfg)
        if not (starts <= today <= ends):
            continue
        material, basis = is_material(ev, cfg, total_equity_shares)
        if not material:
            continue
        out.append(Blackout(event=ev, starts=starts, ends=ends, material=True,
                            basis=basis,
                            days_away=(ev.unlock_date - today).days))
    return sorted(out, key=lambda b: b.event.unlock_date)


def upcoming(events: list[UnlockEvent], cfg: dict, today: date,
             within_days: int = 120,
             total_equity_shares: float | None = None) -> list[dict[str, Any]]:
    """The forward calendar for display — material or not, blackout or not."""
    rows: list[dict[str, Any]] = []
    for ev in sorted(events, key=lambda e: e.unlock_date):
        days = (ev.unlock_date - today).days
        if days < -30 or days > within_days:
            continue
        starts, ends = window_for(ev, cfg)
        material, basis = is_material(ev, cfg, total_equity_shares)
        rows.append({
            **ev.to_dict(),
            "days_away": days,
            "window_starts": starts.isoformat(),
            "window_ends": ends.isoformat(),
            "material": material,
            "basis": basis,
            "in_blackout": material and starts <= today <= ends,
        })
    return rows


def nearest(events: list[UnlockEvent], today: date) -> tuple[UnlockEvent | None, int | None]:
    """The next unlock and how many days away — journal fields, per Section 7."""
    future = [e for e in events if e.unlock_date >= today]
    if not future:
        return None, None
    ev = min(future, key=lambda e: e.unlock_date)
    return ev, (ev.unlock_date - today).days


def anchor_deadline(events: list[UnlockEvent], today: date) -> UnlockEvent | None:
    """The next anchor unlock a Tier B position must de-risk ahead of (R203).

    The spec pins this to "the 30-day anchor unlock", which lands around
    session 26-27 — after EARLY ends, so every Tier B position is opened with
    this deadline already in view.
    """
    future = [e for e in events
              if e.event_type in ANCHOR_EVENTS and e.unlock_date >= today]
    return min(future, key=lambda e: e.unlock_date) if future else None


def ensure_calendar(store, symbol: str, listing_date: date, cfg: dict
                    ) -> list[UnlockEvent]:
    """Fetch a symbol's calendar, computing the standard one if it has none.

    Step 4 of the daily sequence — "build/refresh unlock calendar for any stock
    entering TRACKING". Computing only when nothing is stored means a scan
    never overwrites disclosed dates with conventions, and re-running is free.
    """
    existing = store.unlocks_for(symbol)
    disclosed = {e.event_type for e in existing if not e.computed}
    for ev in computed_calendar(symbol, listing_date, cfg):
        if ev.event_type not in disclosed:
            store.put_unlock(ev)
    return store.unlocks_for(symbol)


def calendar_provenance(events: list[UnlockEvent]) -> str:
    """One word for how much of a calendar was read rather than assumed."""
    if not events:
        return "absent"
    if all(e.computed for e in events):
        return COMPUTED
    if any(e.computed for e in events):
        return "mixed"
    return "disclosed"
