"""Section 6 — the confidence score.

The score sets `score_mult` and nothing else. It cannot admit a stock that the
gates rejected, and every component here is computed after R1xx and R3xx have
already passed.

One component is missing more often than it is present: free-float turnover
needs a share count that only a shareholding pattern supplies. A component
whose input is absent contributes zero and says so, rather than contributing
its negative case — an unknown is not a bad reading, and scoring it as one
would let missing data quietly shrink position size.

The spec states the range as -4 to +7. The components as listed reach -3 at
worst: only the delivery slope (-1) and the distribution-day count (-2) can be
negative. `RANGE` below is computed from the components rather than quoted, so
the boundary in R504 ("score < 0 -> skip") is applied against what the score
can actually do.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import pandas as pd

from .base import Base
from .facts import SymbolFacts


@dataclass
class Component:
    """One scoring line, whether or not it could be read."""

    key: str
    label: str
    points: int
    value: str
    detail: str
    available: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {"key": self.key, "label": self.label, "points": self.points,
                "value": self.value, "detail": self.detail,
                "available": self.available}


@dataclass
class Score:
    total: int = 0
    components: list[Component] = field(default_factory=list)
    #: Score components that could not be read. Surfaced next to the size
    #: multiplier so a small position is never mistaken for a weak setup when
    #: it is really an unmeasured one.
    unread: list[str] = field(default_factory=list)
    delivery_slope: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "total": self.total,
            "components": [c.to_dict() for c in self.components],
            "unread": self.unread,
            "delivery_slope": (None if self.delivery_slope is None
                               else round(self.delivery_slope, 4)),
            "range": list(RANGE),
        }


#: Worst and best attainable totals, derived from the components below.
RANGE = (-3, 7)


def _linear_slope(series: pd.Series) -> float | None:
    """Least-squares slope against position, which is what R305 asks for.

    Uses the observation index rather than the date so a gap in the delivery
    files — a holiday, or a session NSE published late — does not read as a
    change in trend.
    """
    s = series.dropna()
    if len(s) < 3:
        return None
    x = pd.Series(range(len(s)), dtype="float64")
    y = s.reset_index(drop=True).astype("float64")
    xm, ym = x.mean(), y.mean()
    denom = float(((x - xm) ** 2).sum())
    if denom == 0:
        return None
    return float(((x - xm) * (y - ym)).sum() / denom)


def r305_delivery(delivery: pd.Series | None, base: Base, bars: pd.DataFrame
                  ) -> tuple[Component, float | None]:
    """Delivery-percentage trend across the base.

    Rising delivery through a quiet consolidation is the one thing in the
    manifest that distinguishes accumulation from drift, which is why it is
    the largest single component.
    """
    if delivery is None or delivery.empty:
        return (Component("delivery_slope", "Delivery trend (R305)", 0,
                          "unavailable",
                          "No delivery history for the base window — the NSE "
                          "daily files for these dates have not been fetched.",
                          available=False), None)

    base_start = bars.index[base.high_index]
    start = base_start.date() if hasattr(base_start, "date") else base_start
    window = delivery[delivery.index >= start]
    slope = _linear_slope(window)

    if slope is None:
        return (Component("delivery_slope", "Delivery trend (R305)", 0,
                          f"{len(window)} readings",
                          "Too few delivery readings inside the base to fit a "
                          "trend.", available=False), None)
    if slope > 0:
        return (Component("delivery_slope", "Delivery trend (R305)", 2,
                          f"{slope:+.3f} pp/session",
                          f"Delivery percentage is rising across the base "
                          f"({len(window)} sessions) — buyers are taking "
                          f"delivery rather than trading it."), slope)
    return (Component("delivery_slope", "Delivery trend (R305)", -1,
                      f"{slope:+.3f} pp/session",
                      f"Delivery percentage is falling across the base "
                      f"({len(window)} sessions)."), slope)


def _updown_volume(bars: pd.DataFrame, base: Base, threshold: float) -> Component:
    seg = bars.iloc[base.high_index:]
    change = seg["close"].diff()
    up = float(seg["volume"][change > 0].sum())
    down = float(seg["volume"][change < 0].sum())
    if down <= 0:
        return Component("updown_volume", "Up/down volume", 1, "no down volume",
                         "Every session in the base closed up or flat.")
    ratio = up / down
    ok = ratio > threshold
    return Component("updown_volume", "Up/down volume", 1 if ok else 0,
                     f"{ratio:.2f}",
                     f"Up-session volume is {ratio:.2f}x down-session volume "
                     f"across the base, {'above' if ok else 'below'} the "
                     f"{threshold:.1f}x line.")


def _float_turnover(bars: pd.DataFrame, facts: SymbolFacts,
                    threshold: float) -> Component:
    free = facts.value("free_float_shares")
    if not free:
        return Component("float_turnover", "Free-float turnover", 0,
                         "unavailable",
                         "Needs the free-float share count from the "
                         "shareholding pattern.", available=False)
    traded = float(bars["volume"].sum())
    turns = traded / free
    ok = turns > threshold
    return Component("float_turnover", "Free-float turnover", 1 if ok else 0,
                     f"{turns:.2f}x",
                     f"{traded:,.0f} shares have traded against a free float of "
                     f"{free:,.0f} — {turns:.2f} turns since listing, "
                     f"{'above' if ok else 'below'} {threshold:.1f}x. A full "
                     f"turn means the float has changed hands at least once.")


def _distribution_days(bars: pd.DataFrame, cfg: dict) -> Component:
    scfg = (cfg.get("ipo", {}) or {}).get("score", {}) or {}
    window = int(scfg.get("distribution_window", 25))
    drop = float(scfg.get("distribution_drop_pct", 1.0))
    low_max = int(scfg.get("distribution_clean_max", 1))
    high_min = int(scfg.get("distribution_heavy_min", 4))

    seg = bars.iloc[-window:]
    if len(seg) < 5:
        return Component("distribution_days", "Distribution days", 0,
                         f"{len(seg)} sessions",
                         "Not enough history to count distribution days.",
                         available=False)
    change = seg["close"].pct_change() * 100.0
    avg_vol = seg["volume"].mean()
    hits = int(((change < -drop) & (seg["volume"] > avg_vol)).sum())

    if hits >= high_min:
        pts, note = -2, "institutions are selling into strength"
    elif hits <= low_max:
        pts, note = 1, "almost no heavy selling"
    else:
        pts, note = 0, "an ordinary amount of selling"
    return Component("distribution_days", "Distribution days", pts, str(hits),
                     f"{hits} sessions in the last {len(seg)} fell more than "
                     f"{drop:.0f}% on above-average volume — {note}.")


def _closing_range(bars: pd.DataFrame, base: Base, threshold: float) -> Component:
    seg = bars.iloc[base.high_index:]
    rng = seg["high"] - seg["low"]
    valid = rng > 0
    if not bool(valid.any()):
        return Component("closing_range", "Closing range", 0, "no range",
                         "Every session in the base had zero range.",
                         available=False)
    upper = ((seg["close"] - seg["low"]) / rng.where(valid) > 0.5)
    pct = float(upper[valid].mean()) * 100.0
    ok = pct > threshold
    return Component("closing_range", "Closing range", 1 if ok else 0,
                     f"{pct:.0f}%",
                     f"{pct:.0f}% of base sessions closed in the upper half of "
                     f"their range, {'above' if ok else 'below'} the "
                     f"{threshold:.0f}% line. Closing strong through a "
                     f"consolidation is buyers absorbing supply.")


def _maturity(session_age: int, threshold: int) -> Component:
    ok = session_age >= threshold
    return Component("maturity", "Session age", 1 if ok else 0,
                     str(session_age),
                     f"Session {session_age} is "
                     f"{'past' if ok else 'short of'} the {threshold}-session "
                     f"mark, where the listing-period distribution is usually "
                     f"finished.")


def compute(bars: pd.DataFrame, base: Base, facts: SymbolFacts,
            session_age: int, delivery: pd.Series | None, cfg: dict) -> Score:
    """Every Section 6 component, totalled."""
    scfg = (cfg.get("ipo", {}) or {}).get("score", {}) or {}

    delivery_component, slope = r305_delivery(delivery, base, bars)
    components = [
        delivery_component,
        _updown_volume(bars, base, float(scfg.get("updown_volume_ratio", 1.3))),
        _float_turnover(bars, facts, float(scfg.get("float_turnover_min", 1.0))),
        _distribution_days(bars, cfg),
        _closing_range(bars, base, float(scfg.get("closing_range_pct", 60.0))),
        _maturity(session_age, int(scfg.get("mature_session_age", 40))),
    ]
    return Score(total=sum(c.points for c in components),
                 components=components,
                 unread=[c.key for c in components if not c.available],
                 delivery_slope=slope)


def score_multiplier(total: int, cfg: dict) -> tuple[float, str]:
    """R504 — map the score onto a size multiplier.

    The bottom band returns zero, which the caller treats as "do not take the
    trade". That is a gate in everything but name, and it is the one place the
    spec's own second design principle bends: a score that can deny entry has
    the same degree of freedom as one that grants it. It is implemented as
    written, and flagged here so the inconsistency is visible rather than
    inherited silently.
    """
    bands = ((cfg.get("ipo", {}) or {}).get("score", {}) or {}).get("bands") or {}
    strong = int(bands.get("full_at", 4))
    good = int(bands.get("three_quarter_at", 2))
    weak = int(bands.get("half_at", 0))

    if total >= strong:
        return 1.0, f"score {total} is at or above {strong} — full size"
    if total >= good:
        return 0.75, f"score {total} is in the {good}-{strong - 1} band — three quarters"
    if total >= weak:
        return 0.5, f"score {total} is in the {weak}-{good - 1} band — half size"
    return 0.0, f"score {total} is below {weak} — R504 skips the trade"
