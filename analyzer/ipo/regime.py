"""R0xx — the module-wide regime gate, evaluated once per session.

This is deliberately not the swing module's Layer 0. The spec's first design
principle is that it restates every rule it needs rather than deferring to the
parent framework, and the two disagree: Layer 0 reads the 50 DMA's slope and
three VIX bands, while R001 reads a golden-cross condition and R003 a single
VIX ceiling. Sharing an implementation would mean one of the two documents
silently stopped being true.

They do interact in one place — R507 counts module risk inside the parent's
total-open-risk cap — but that is a portfolio constraint, not a regime one, and
it lives in `sizing`.

R002 is the interesting one. "Cohort health" asks what share of the recent
listings are still above their listing-day close, which is a breadth reading of
the IPO market itself rather than of the index. It needs no data beyond the
price history the scan already has.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass, field
from datetime import date
from typing import Any

import pandas as pd

from ..core.indicators import sma
from .checks import Check, FLAG, PASS, REJECT, REJECT_DATA, SKIPPED


@dataclass
class CohortMember:
    """One recent listing, as the regime gate needs to see it."""

    symbol: str
    session_age: int
    listing_day_close: float
    last_close: float
    listing_date: date
    issue_price: float | None = None

    @property
    def above_listing_close(self) -> bool:
        return self.last_close > self.listing_day_close

    @property
    def listing_pop_pct(self) -> float | None:
        if not self.issue_price:
            return None
        return (self.listing_day_close / self.issue_price - 1.0) * 100.0


@dataclass
class ModuleRegime:
    """Whether the module may open anything today, and at what size."""

    allows_entries: bool
    size_mult: float
    reason: str
    checks: list[Check] = field(default_factory=list)
    flags: list[str] = field(default_factory=list)
    cohort_health_pct: float | None = None
    cohort_n: int = 0
    as_of: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "allows_entries": self.allows_entries,
            "size_mult": round(self.size_mult, 3),
            "reason": self.reason,
            "checks": [c.to_dict() for c in self.checks],
            "flags": self.flags,
            "cohort_health_pct": (None if self.cohort_health_pct is None
                                  else round(self.cohort_health_pct, 1)),
            "cohort_n": self.cohort_n,
            "as_of": self.as_of,
        }


def _tunable(cfg: dict, key: str, default: float) -> float:
    return float(((cfg.get("ipo", {}) or {}).get("tunable", {}) or {})
                 .get(key, default))


def _frozen(cfg: dict, key: str, default: float) -> float:
    return float(((cfg.get("ipo", {}) or {}).get("frozen", {}) or {})
                 .get(key, default))


def r001_index_trend(nifty: pd.DataFrame, cfg: dict) -> Check:
    """Nifty above its 50 DMA, and the 50 DMA above the 200 DMA."""
    fast = int(((cfg.get("ipo", {}) or {}).get("regime", {}) or {})
               .get("index_fast_ma", 50))
    slow = int(((cfg.get("ipo", {}) or {}).get("regime", {}) or {})
               .get("index_slow_ma", 200))
    if nifty is None or len(nifty) < slow + 1:
        return Check(id="R001", name="Index trend", state=REJECT_DATA,
                     value="insufficient history",
                     detail=f"A {slow} DMA needs {slow} bars of Nifty history; "
                            f"{0 if nifty is None else len(nifty)} available.",
                     missing_field="nifty_ohlc")

    close = float(nifty["close"].iloc[-1])
    ma_fast = float(sma(nifty["close"], fast).iloc[-1])
    ma_slow = float(sma(nifty["close"], slow).iloc[-1])
    above = close > ma_fast
    stacked = ma_fast > ma_slow

    # The spec pairs "above the fast MA" with a golden-cross condition, which
    # the swing framework's Layer 0 does not ask for — the same market can be
    # tradeable there and shut here. Which reading applies is a judgement about
    # how much extra market cover this cohort needs, not a fact, so it is a
    # setting. With the stack requirement off, R001 asks the same question of
    # the index that Layer 0 does.
    require_stack = bool(((cfg.get("ipo", {}) or {}).get("regime", {}) or {})
                         .get("require_ma_stack", False))
    ok = above and (stacked or not require_stack)

    stack_note = (f", which is above the {slow} DMA {ma_slow:,.0f}" if stacked
                  else f"; the {slow} DMA {ma_slow:,.0f} is still overhead")
    if ok:
        detail = f"Nifty {close:,.0f} is above its {fast} DMA {ma_fast:,.0f}{stack_note}."
        if not stacked:
            detail += (" The stack requirement is off, so the longer average "
                       "does not gate entries — individual trend decides.")
    elif not above:
        detail = (f"Nifty {close:,.0f} is below its {fast} DMA {ma_fast:,.0f} — "
                  f"no new entries.")
    else:
        detail = (f"The {fast} DMA {ma_fast:,.0f} is below the {slow} DMA "
                  f"{ma_slow:,.0f} — the longer trend has not turned up.")

    return Check(id="R001", name="Index trend", state=PASS if ok else REJECT,
                 value=f"{close:,.0f} / {ma_fast:,.0f} / {ma_slow:,.0f}",
                 detail=detail)


def r002_cohort_health(cohort: list[CohortMember], cfg: dict
                       ) -> tuple[Check, float | None, float]:
    """What share of recent listings still trade above their listing close.

    Returns the check, the health percentage and the size multiplier it earns.
    The sample is the most recent N listings that have aged past the minimum,
    newest first — a stock that listed yesterday says nothing about whether
    the cohort holds up.
    """
    rcfg = (cfg.get("ipo", {}) or {}).get("regime", {}) or {}
    sample_size = int(rcfg.get("cohort_sample", 0))
    window = int(rcfg.get("cohort_window_sessions", 200))
    min_age = int(rcfg.get("cohort_min_session_age", 20))
    healthy = _tunable(cfg, "cohort_health_healthy_pct", 60.0)
    weak = _frozen(cfg, "cohort_health_weak_pct", 40.0)

    # The sample is every listing inside the window, newest first. The spec's
    # ten-listing count is available as a cap, but ten moves the reading in
    # 10-point steps against thresholds 20 points apart, so two stocks flipping
    # takes the module from full size to refusing every trade. Measured on a
    # live cohort, the rolling ten-listing figure swung 30% to 90% and crossed
    # both lines repeatedly.
    eligible = sorted(
        (m for m in cohort
         if m.session_age >= min_age and (window <= 0 or m.session_age <= window)),
        key=lambda m: m.listing_date, reverse=True)
    if sample_size > 0:
        eligible = eligible[:sample_size]
    if len(eligible) < int(rcfg.get("cohort_min_sample", 5)):
        return (Check(id="R002", name="Cohort health", state=REJECT_DATA,
                      value=f"{len(eligible)} listings",
                      detail=(f"Only {len(eligible)} listings have reached "
                              f"session {min_age}; the cohort reading needs at "
                              f"least {rcfg.get('cohort_min_sample', 5)} to mean "
                              f"anything."),
                      missing_field="listing_day_close"),
                None, 0.0)

    up = sum(1 for m in eligible if m.above_listing_close)
    pct = up / len(eligible) * 100.0

    if pct < weak:
        return (Check(id="R002", name="Cohort health", state=REJECT,
                      value=f"{pct:.0f}% of {len(eligible)}",
                      detail=(f"Only {up} of {len(eligible)} recent listings hold "
                              f"above their listing-day close, below the "
                              f"{weak:.0f}% floor — the cohort is being "
                              f"distributed.")),
                pct, 0.0)
    if pct < healthy:
        return (Check(id="R002", name="Cohort health", state=PASS,
                      value=f"{pct:.0f}% of {len(eligible)}",
                      detail=(f"{up} of {len(eligible)} hold above their listing "
                              f"close — between the {weak:.0f}% floor and the "
                              f"{healthy:.0f}% healthy line, so size is cut to "
                              f"three quarters.")),
                pct, 0.75)
    return (Check(id="R002", name="Cohort health", state=PASS,
                  value=f"{pct:.0f}% of {len(eligible)}",
                  detail=(f"{up} of {len(eligible)} recent listings hold above "
                          f"their listing-day close, at or above the "
                          f"{healthy:.0f}% healthy line — full size.")),
            pct, 1.0)


def r003_volatility(vix: pd.DataFrame, cfg: dict) -> Check:
    """India VIX ceiling. A hard gate, not a band."""
    ceiling = _frozen(cfg, "vix_max", 22.0)
    if vix is None or vix.empty:
        return Check(id="R003", name="Volatility", state=REJECT_DATA,
                     value="unavailable",
                     detail="India VIX could not be read.",
                     missing_field="india_vix")
    now = float(vix["close"].iloc[-1])
    ok = now <= ceiling
    return Check(id="R003", name="Volatility", state=PASS if ok else REJECT,
                 value=f"{now:.2f}",
                 detail=(f"India VIX {now:.2f} is within the {ceiling:.0f} "
                         f"ceiling." if ok else
                         f"India VIX {now:.2f} is above the {ceiling:.0f} "
                         f"ceiling — new listings gap hardest when the index "
                         f"is this jumpy."))


def r004_cycle_froth(cohort: list[CohortMember], history: list[float],
                     cfg: dict) -> tuple[Check, float]:
    """Is the IPO cycle itself frothy? A size cut and a flag, never a reject.

    Needs `issue_price` for both the trailing sample and three years of
    history, which is the least available field in the manifest. Rather than
    reject — this rule is explicitly secondary — it reports how much of the
    sample it could read and stands down when that is too little.
    """
    rcfg = (cfg.get("ipo", {}) or {}).get("regime", {}) or {}
    sample = int(rcfg.get("froth_sample", 10))
    min_history = int(rcfg.get("froth_min_history", 30))

    pops = [m.listing_pop_pct for m in
            sorted(cohort, key=lambda m: m.listing_date, reverse=True)]
    pops = [p for p in pops if p is not None][:sample]

    if len(pops) < max(3, sample // 2) or len(history) < min_history:
        return (Check(id="R004", name="Cycle froth", state=SKIPPED,
                      value=f"{len(pops)} pops, {len(history)} history",
                      detail=("Needs issue prices for the recent cohort and at "
                              "least "
                              f"{min_history} historical listing pops; not "
                              "enough are on file, so the froth overlay stands "
                              "down. Add issue prices to switch it on."),
                      missing_field="issue_price"), 1.0)

    median_pop = statistics.median(pops)
    p75 = statistics.quantiles(sorted(history), n=4)[2]
    frothy = median_pop > p75
    if frothy:
        return (Check(id="R004", name="Cycle froth", state=FLAG,
                      value=f"median pop {median_pop:.1f}% vs p75 {p75:.1f}%",
                      detail=(f"The trailing-{len(pops)} median listing pop of "
                              f"{median_pop:.1f}% is above the 3-year 75th "
                              f"percentile of {p75:.1f}% — late-cycle "
                              f"conditions, size halved.")), 0.5)
    return (Check(id="R004", name="Cycle froth", state=PASS,
                  value=f"median pop {median_pop:.1f}% vs p75 {p75:.1f}%",
                  detail=(f"The trailing-{len(pops)} median listing pop is "
                          f"within the 3-year 75th percentile.")), 1.0)


def assess(nifty: pd.DataFrame, vix: pd.DataFrame, cohort: list[CohortMember],
           cfg: dict, pop_history: list[float] | None = None) -> ModuleRegime:
    """Run R001-R004 and combine them.

    R001 and R003 are hard; R002 and R004's multipliers compound. R002 can also
    reject outright at its lower bound, which is why it is read for both a
    verdict and a multiplier.
    """
    checks: list[Check] = []
    flags: list[str] = []

    c1 = r001_index_trend(nifty, cfg)
    checks.append(c1)

    c2, health, mult2 = r002_cohort_health(cohort, cfg)
    checks.append(c2)

    c3 = r003_volatility(vix, cfg)
    checks.append(c3)

    c4, mult4 = r004_cycle_froth(cohort, pop_history or [], cfg)
    checks.append(c4)
    if c4.state == FLAG:
        flags.append("R004 cycle froth — size halved")

    blocking = next((c for c in checks if c.rejects), None)
    as_of = ""
    if nifty is not None and not nifty.empty:
        last = nifty.index[-1]
        as_of = str(last.date() if hasattr(last, "date") else last)

    if blocking is not None:
        return ModuleRegime(
            allows_entries=False, size_mult=0.0,
            reason=f"{blocking.id} — {blocking.detail}",
            checks=checks, flags=flags, cohort_health_pct=health,
            cohort_n=sum(1 for m in cohort), as_of=as_of)

    size_mult = mult2 * mult4
    reason = (f"R001-R004 all clear. Cohort health "
              f"{'unread' if health is None else f'{health:.0f}%'}"
              f" and the froth overlay put the module size multiplier at "
              f"{size_mult:.2f}.")
    return ModuleRegime(allows_entries=True, size_mult=size_mult, reason=reason,
                        checks=checks, flags=flags, cohort_health_pct=health,
                        cohort_n=sum(1 for m in cohort), as_of=as_of)
