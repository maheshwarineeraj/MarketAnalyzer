"""R1xx — per-stock hard exclusions, evaluated daily.

Ten checks, each of which drops the stock for the session. They run in rule-id
order and every one is evaluated even after the first rejection, because the
data-integrity report of Section 8 step 14 has to name every missing field, not
just the first one encountered.

Four of them — R102, R104, R105, R106 — read fields that no free feed supplies.
Those are the checks whose behaviour `checks.policy_for` governs; the rest read
the price history or the NSE archive, and a missing input there is a broken
fetch rather than a research gap.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any

import pandas as pd

from ..core.nsedata import TRADE_TO_TRADE_SERIES
from .checks import (Check, PASS, REJECT, REJECT_DATA, SKIPPED, Verdict,
                     missing)
from .facts import SymbolFacts
from .lifecycle import State, TRACKING
from .unlocks import active_blackouts


@dataclass
class GateInputs:
    """Everything R1xx reads about one stock, resolved before the checks run.

    Gathered into one object so each check is a pure function of its inputs and
    can be tested without a scan, a network call or a database.
    """

    symbol: str
    state: State
    facts: SymbolFacts
    #: Daily bars, split-adjusted, listing day first.
    bars: pd.DataFrame
    #: Series letter from today's bhavcopy — the authority on segment, since
    #: the register's copy is the one set at listing and does not follow a
    #: later move into or out of trade-to-trade.
    series: str | None
    #: 20-session median traded value in ₹ crore, from the bhavcopy.
    median_turnover_cr: float | None
    unlocks: list = None
    #: Sessions until the next results date, or None when unknown.
    results_in_sessions: int | None = None
    today: date | None = None

    def __post_init__(self) -> None:
        self.unlocks = self.unlocks or []
        self.today = self.today or date.today()


def _frozen(cfg: dict, key: str, default: float) -> float:
    return float(((cfg.get("ipo", {}) or {}).get("frozen", {}) or {})
                 .get(key, default))


def r101_segment(g: GateInputs, cfg: dict) -> Check:
    """Trade-to-trade names cannot be swing traded — no intraday netting."""
    series = (g.series or "").upper()
    if not series:
        return Check(id="R101", name="Segment", state=REJECT_DATA,
                     value="unknown",
                     detail="The symbol did not appear in the latest bhavcopy, "
                            "so its settlement series is unknown.",
                     missing_field="series")
    if series in TRADE_TO_TRADE_SERIES:
        return Check(id="R101", name="Segment", state=REJECT, value=series,
                     detail=f"Series {series} is the trade-to-trade segment: "
                            f"delivery is compulsory and positions cannot be "
                            f"squared off intraday.")
    return Check(id="R101", name="Segment", state=PASS, value=series,
                 detail=f"Series {series} is ordinary rolling settlement.")


def r102_price_band(g: GateInputs, cfg: dict) -> Check:
    """A band of 10% or tighter can trap a position at the limit."""
    band = g.facts.value("price_band_pct")
    if band is None:
        return missing("R102", "Price band", "price_band_pct", cfg,
                       "Enter it from the exchange circular on the stock's card.")
    ceiling = _frozen(cfg, "price_band_reject_at_or_below", 10.0)
    if band <= ceiling:
        return Check(id="R102", name="Price band", state=REJECT, value=f"{band:.0f}%",
                     detail=f"A {band:.0f}% band is at or below the {ceiling:.0f}% "
                            f"line — the stock can lock at the limit with no exit.")
    return Check(id="R102", name="Price band", state=PASS, value=f"{band:.0f}%",
                 detail=f"A {band:.0f}% band leaves room to exit.")


def r103_liquidity(g: GateInputs, cfg: dict) -> Check:
    """20-session median traded value floor."""
    floor = _frozen(cfg, "min_traded_value_cr", 15.0)
    if g.median_turnover_cr is None:
        return Check(id="R103", name="Liquidity", state=REJECT_DATA,
                     value="unavailable",
                     detail="No traded-value history — the bhavcopy files for "
                            "this window have not been fetched.",
                     missing_field="traded_value")
    ok = g.median_turnover_cr >= floor
    return Check(id="R103", name="Liquidity", state=PASS if ok else REJECT,
                 value=f"₹{g.median_turnover_cr:,.1f} Cr",
                 detail=(f"Median traded value ₹{g.median_turnover_cr:,.1f} Cr "
                         f"{'clears' if ok else 'is below'} the ₹{floor:,.0f} Cr "
                         f"floor."))


def r104_free_float(g: GateInputs, cfg: dict) -> Check:
    """Free float below the floor means a price that a few holders can move."""
    pct = g.facts.free_float_pct()
    if pct is None:
        which = ("free_float_shares" if g.facts.value("free_float_shares") is None
                 else "total_equity_shares")
        return missing("R104", "Free float", which, cfg,
                       "Both come from the latest shareholding pattern.")
    floor = _frozen(cfg, "min_free_float_pct", 12.0)
    ok = pct >= floor
    return Check(id="R104", name="Free float", state=PASS if ok else REJECT,
                 value=f"{pct:.1f}%",
                 detail=(f"Free float {pct:.1f}% "
                         f"{'clears' if ok else 'is below'} the {floor:.0f}% "
                         f"floor."))


def r105_listing_discount(g: GateInputs, cfg: dict) -> Check:
    """A listing that closed below its issue price never had demand."""
    issue = g.facts.value("issue_price")
    if issue is None:
        return missing("R105", "Listing discount", "issue_price", cfg,
                       "It is on the listing circular and every IPO site.")
    if g.bars is None or g.bars.empty:
        return Check(id="R105", name="Listing discount", state=REJECT_DATA,
                     value="no bars", detail="No price history.",
                     missing_field="listing_day_close")
    listing_close = float(g.bars["close"].iloc[0])
    max_discount = _frozen(cfg, "max_listing_discount_pct", 10.0)
    floor = issue * (1.0 - max_discount / 100.0)
    ok = listing_close >= floor
    gap = (listing_close / issue - 1.0) * 100.0
    return Check(id="R105", name="Listing discount",
                 state=PASS if ok else REJECT,
                 value=f"{gap:+.1f}% vs issue",
                 detail=(f"Listing-day close ₹{listing_close:,.2f} against an "
                         f"issue price of ₹{issue:,.2f} "
                         f"{'is within' if ok else 'is more than'} the "
                         f"{max_discount:.0f}% discount limit."))


def r106_pledge(g: GateInputs, cfg: dict) -> Check:
    """Pledged promoter stock is a forced seller waiting for a drawdown."""
    pledge = g.facts.value("promoter_pledge_pct")
    if pledge is None:
        return missing("R106", "Promoter pledge", "promoter_pledge_pct", cfg,
                       "From the latest shareholding pattern.")
    ceiling = _frozen(cfg, "max_promoter_pledge_pct", 15.0)
    ok = pledge <= ceiling
    return Check(id="R106", name="Promoter pledge", state=PASS if ok else REJECT,
                 value=f"{pledge:.1f}%",
                 detail=(f"Promoter pledge {pledge:.1f}% "
                         f"{'is within' if ok else 'exceeds'} the "
                         f"{ceiling:.0f}% ceiling."))


def r107_results_buffer(g: GateInputs, cfg: dict) -> Check:
    """No entry into a results print."""
    buffer = int(_frozen(cfg, "results_buffer_sessions", 5))
    if g.results_in_sessions is None:
        # Unlike the shareholding fields, an unknown results date is the
        # ordinary case rather than a research gap: a company two months old
        # has never reported and the feed has nothing to offer. Treating that
        # as a rejection would exclude the youngest half of the cohort for a
        # reason that does not apply to it.
        return Check(id="R107", name="Results buffer", state=SKIPPED,
                     value="no date",
                     detail="No results date is known for this listing — most "
                            "have not reported since listing.",
                     missing_field="results_date")
    ok = g.results_in_sessions > buffer
    return Check(id="R107", name="Results buffer", state=PASS if ok else REJECT,
                 value=f"{g.results_in_sessions} sessions",
                 detail=(f"Results are {g.results_in_sessions} sessions away, "
                         f"{'outside' if ok else 'inside'} the {buffer}-session "
                         f"buffer."))


def r108_state(g: GateInputs, cfg: dict) -> Check:
    """Only EARLY, MATURE and LATE may produce an entry."""
    s = g.state
    if s.allows_entry:
        tail = f"Tier {s.tier} entries are permitted."
    elif s.state == TRACKING:
        tail = (f"Watchlist only for another {s.sessions_to_next} sessions, "
                f"which is when the reference structure exists.")
    else:
        tail = "Past session 200 — the swing framework owns this name now."
    return Check(id="R108", name="Lifecycle state",
                 state=PASS if s.allows_entry else REJECT,
                 value=f"{s.label} (session {s.session_age})",
                 detail=f"Session {s.session_age} puts this in {s.label}. {tail}")


def r109_unlock_blackout(g: GateInputs, cfg: dict) -> Check:
    """R201's window, applied as a hard exclusion."""
    if not g.unlocks:
        return Check(id="R109", name="Unlock blackout", state=REJECT_DATA,
                     value="no calendar",
                     detail="No unlock calendar exists for this listing, so a "
                            "blackout cannot be ruled out.",
                     missing_field="unlock_events")
    total = g.facts.value("total_equity_shares")
    live = active_blackouts(g.unlocks, cfg, g.today, total)
    if live:
        b = live[0]
        when = ("in " + str(b.days_away) + " days" if b.days_away > 0
                else "today" if b.days_away == 0
                else str(-b.days_away) + " days ago")
        return Check(id="R109", name="Unlock blackout", state=REJECT,
                     value=f"{b.event.event_type} {when}",
                     detail=(f"{b.to_dict()['label']} unlocks on "
                             f"{b.event.unlock_date} — inside the blackout "
                             f"window {b.starts} to {b.ends}. {b.basis}."))
    return Check(id="R109", name="Unlock blackout", state=PASS, value="clear",
                 detail=f"No material unlock window is open "
                        f"({len(g.unlocks)} events on the calendar).")


def r110_data_integrity(verdict: Verdict, cfg: dict) -> Check:
    """The summary check — did anything above fail for want of data?

    Reported last but describing the whole group, so the screen can show one
    line for "this verdict rests on data that is not there" without the reader
    having to scan ten rows.
    """
    hard = [c for c in verdict.checks if c.state == REJECT_DATA]
    soft = verdict.unverified
    if hard:
        fields = ", ".join(dict.fromkeys(c.missing_field or c.id for c in hard))
        return Check(id="R110", name="Data integrity", state=REJECT_DATA,
                     value=f"{len(hard)} missing",
                     detail=f"Required inputs are missing: {fields}.",
                     missing_field=hard[0].missing_field)
    if soft:
        ids = ", ".join(c.id for c in soft)
        return Check(id="R110", name="Data integrity", state=SKIPPED,
                     value=f"{len(soft)} unverified",
                     detail=(f"{ids} did not reject only because their data "
                             f"policy is 'flag'. This verdict is not a clean "
                             f"pass."),
                     missing_field=soft[0].missing_field)
    return Check(id="R110", name="Data integrity", state=PASS, value="complete",
                 detail="Every required input was available.")


#: Evaluated in rule-id order. Every check runs even after one rejects, so the
#: integrity report can name all the missing fields at once.
GATES = (r101_segment, r102_price_band, r103_liquidity, r104_free_float,
         r105_listing_discount, r106_pledge, r107_results_buffer, r108_state,
         r109_unlock_blackout)


def evaluate(g: GateInputs, cfg: dict) -> Verdict:
    """Run R101-R110 over one stock."""
    v = Verdict()
    for gate in GATES:
        v.add(gate(g, cfg))
    v.add(r110_data_integrity(v, cfg))
    return v


def summarise(v: Verdict) -> dict[str, Any]:
    """A compact reason string for the funnel and the watchlist row."""
    blocking = v.rejected_by
    return {
        "passed": not v.rejected,
        "blocked_by": None if blocking is None else blocking.id,
        "reason": "" if blocking is None else blocking.detail,
        "unverified": [c.id for c in v.unverified],
        "missing_fields": v.missing_fields,
    }
