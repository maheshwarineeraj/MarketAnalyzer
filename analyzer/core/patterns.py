"""Chart patterns — candle shape and range structure, described but never scored.

Everything else in this package answers a question the framework asks. This
module answers none. It reports what the last few bars look like on the daily
and the weekly chart and stops there: nothing here reaches a check, the quality
score, the ranking or Layer 5. The thresholds below are the conventional
definitions, not readings measured against outcomes the way the framework's
are, and a pattern that quietly nudged a grade would be exactly the kind of
uncalibrated input the funnel exists to keep out.

Bullish shapes only. A bearish pattern on a name that already passed six layers
of trend and momentum checks would be a contradiction the interface has no
honest way to resolve, and inviting one into a long-only screen invites it into
the decision.

A pattern is reported with the bar it printed on, so "3 sessions ago" is
visible rather than implied, and with `confirmed` false whenever the bar it
sits on is still trading — an engulfing bar is only engulfing at the close.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

import numpy as np
import pandas as pd
from numpy.lib.stride_tricks import sliding_window_view

REVERSAL = "reversal"
CONTINUATION = "continuation"
BREAKOUT = "breakout"
COIL = "coil"

DEFAULTS: dict[str, Any] = {
    "enabled": True,
    "timeframes": ["daily", "weekly"],
    # How far back a pattern is still describing the present. Beyond this the
    # bars that formed it have been overtaken by the ones since.
    "lookback": {"daily": 5, "weekly": 3},
    "max_reported": 8,
    "disabled": [],
    # A body worth the name, as a share of the bar's range. Without this every
    # doji next to a green bar reads as an engulfing.
    "min_body_pct": 0.25,
    "engulf_min_body_ratio": 1.0,
    "hammer_wick_ratio": 2.0,
    "hammer_lower_min_pct": 0.5,
    "hammer_upper_max_pct": 0.15,
    "hammer_close_top_pct": 0.35,
    "hammer_context_bars": 5,
    "star_small_body_ratio": 0.5,
    "soldier_close_top_pct": 0.4,
    "breakout_lookback": {"daily": 20, "weekly": 12},
    "new_high_lookback": {"daily": 252, "weekly": 52},
    "narrow_range_bars": 7,
    "volume_avg_period": 20,
    "volume_confirm_mult": 1.2,
    "volume_weak_mult": 0.8,
    # Base structures — the turning points they are built from, and how much
    # room they are allowed to occupy.
    "base_pivot_bars": {"daily": 5, "weekly": 2},
    "base_min_bars": {"daily": 20, "weekly": 6},
    "base_max_bars": {"daily": 160, "weekly": 40},
    "base_low_tolerance_pct": 4.0,
    "base_min_rise_pct": 8.0,
    "head_min_pct": 3.0,
    "shoulder_tolerance_pct": 8.0,
    "cup_min_bars": {"daily": 30, "weekly": 8},
    "cup_min_depth_pct": 12.0,
    "cup_max_depth_pct": 50.0,
    "cup_rim_tolerance_pct": 5.0,
    "cup_symmetry": 0.35,
    "handle_max_bars": {"daily": 25, "weekly": 6},
    "handle_max_depth_ratio": 0.4,
}

UNIT = {"daily": ("session", "sessions"), "weekly": ("week", "weeks")}


@dataclass
class Pattern:
    id: str
    name: str
    timeframe: str
    kind: str
    what: str            # what the shape means, in general — the tooltip text
    date: str            # the bar it printed on
    bars_ago: int        # 0 is the most recent bar of that timeframe
    detail: str          # this stock's numbers, not the definition
    confirmed: bool      # false while the bar it sits on is still trading

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id, "name": self.name, "timeframe": self.timeframe,
            "kind": self.kind, "what": self.what, "date": self.date,
            "bars_ago": int(self.bars_ago), "detail": self.detail,
            "confirmed": bool(self.confirmed),
        }


def _pivots(values: np.ndarray, k: int, kind: str) -> list[int]:
    """Indices whose value is the extreme of the `k` bars on either side.

    The turning points every base pattern is built from. A pivot cannot be
    known until the bars to its right exist, so the last `k` entries can never
    qualify — the same lag that makes a trailing stop follow a move rather
    than track it.
    """
    n = len(values)
    if n < 2 * k + 1 or k < 1:
        return []
    window = sliding_window_view(values, 2 * k + 1)
    extreme = window.min(axis=1) if kind == "low" else window.max(axis=1)
    hits = np.flatnonzero(values[k:n - k] == extreme) + k

    # A flat stretch makes every bar in it an extreme of its own window. One
    # turning point is one pivot, so runs collapse to their sharpest bar.
    out: list[int] = []
    for raw in hits:
        i = int(raw)
        if out and i - out[-1] <= k:
            better = (values[i] < values[out[-1]] if kind == "low"
                      else values[i] > values[out[-1]])
            if better:
                out[-1] = i
            continue
        out.append(i)
    return out


class _Bars:
    """Positional OHLCV access — the detectors index bars, not timestamps."""

    def __init__(self, df: pd.DataFrame):
        self.o = df["open"].to_numpy(dtype=float)
        self.h = df["high"].to_numpy(dtype=float)
        self.l = df["low"].to_numpy(dtype=float)
        self.c = df["close"].to_numpy(dtype=float)
        self.v = df["volume"].to_numpy(dtype=float)
        self.dates = [_label(t) for t in df.index]
        # Pivots are the same for every base detector and cost a pass over the
        # series, so they are found once per frame rather than once per bar.
        self._piv: dict[tuple[str, int], list[int]] = {}

    def pivot_lows(self, k: int) -> list[int]:
        return self._piv.setdefault(("low", k), _pivots(self.l, k, "low"))

    def pivot_highs(self, k: int) -> list[int]:
        return self._piv.setdefault(("high", k), _pivots(self.h, k, "high"))

    def __len__(self) -> int:
        return len(self.c)

    def body(self, i: int) -> float:
        return abs(self.c[i] - self.o[i])

    def rng(self, i: int) -> float:
        # A frozen bar (high == low) would otherwise divide by zero; every
        # ratio built on it is meaningless anyway, so a floor is enough.
        return max(self.h[i] - self.l[i], 1e-9)

    def up(self, i: int) -> bool:
        return bool(self.c[i] > self.o[i])

    def down(self, i: int) -> bool:
        return bool(self.c[i] < self.o[i])

    def upper_wick(self, i: int) -> float:
        return self.h[i] - max(self.o[i], self.c[i])

    def lower_wick(self, i: int) -> float:
        return min(self.o[i], self.c[i]) - self.l[i]

    def real_body(self, i: int, p: dict) -> bool:
        return self.body(i) >= p["min_body_pct"] * self.rng(i)


def _label(idx_value: Any) -> str:
    date = getattr(idx_value, "date", None)
    return str(date()) if callable(date) else str(idx_value)


def _rupee(x: float) -> str:
    return f"₹{x:,.2f}"


def _volume_note(b: _Bars, i: int, p: dict) -> str:
    """Whether the bar carried conviction — reported, never required.

    Volume confirmation is a separate framework check with its own threshold;
    repeating that judgement here would be a second opinion on a settled
    question. This only says what the bar's own volume did.
    """
    look = int(p["volume_avg_period"])
    start = max(0, i - look)
    if i - start < 5:
        return ""
    avg = float(np.mean(b.v[start:i]))
    if avg <= 0:
        return ""
    ratio = b.v[i] / avg
    if ratio >= p["volume_confirm_mult"]:
        return f", on {ratio:.1f}× average volume"
    if ratio <= p["volume_weak_mult"]:
        return f", though on {ratio:.1f}× average volume"
    return ""


# ---------------------------------------------------------------------------
# Detectors
#
# Each returns the line describing THIS stock's numbers, or None. What the
# shape means in general belongs in the spec's `what`, which is the same for
# every stock and so does not need recomputing per bar.
# ---------------------------------------------------------------------------

def _bullish_engulfing(b: _Bars, i: int, p: dict) -> str | None:
    if i < 1 or not (b.down(i - 1) and b.up(i)):
        return None
    if not b.real_body(i - 1, p):
        return None
    if b.o[i] > b.c[i - 1] or b.c[i] < b.o[i - 1]:
        return None
    if b.body(i) < p["engulf_min_body_ratio"] * b.body(i - 1):
        return None
    return (f"Opened at {_rupee(b.o[i])}, no higher than the previous close, and "
            f"closed at {_rupee(b.c[i])}, above its open — the whole of the prior "
            f"down {p['unit']} taken back in one{_volume_note(b, i, p)}.")


def _hammer(b: _Bars, i: int, p: dict) -> str | None:
    if i < 1:
        return None      # the first bar of a series has no low to have rejected
    lower, upper, rng = b.lower_wick(i), b.upper_wick(i), b.rng(i)
    if lower < p["hammer_lower_min_pct"] * rng:
        return None
    if lower < p["hammer_wick_ratio"] * b.body(i):
        return None
    if upper > p["hammer_upper_max_pct"] * rng:
        return None
    if (b.c[i] - b.l[i]) < (1.0 - p["hammer_close_top_pct"]) * rng:
        return None
    # Without a low to reject, a long lower shadow is just a wide bar. The
    # pattern is the probe below recent lows that did not hold.
    ctx = int(p["hammer_context_bars"])
    start = max(0, i - ctx)
    if i > start and b.l[i] > float(np.min(b.l[start:i])):
        return None
    return (f"Traded down to {_rupee(b.l[i])} — the lowest in {i - start + 1} "
            f"{p['unit_plural']} — and closed back at {_rupee(b.c[i])}, "
            f"{lower / rng * 100:.0f}% of the {p['unit']}'s range recovered from "
            f"the low{_volume_note(b, i, p)}.")


def _piercing_line(b: _Bars, i: int, p: dict) -> str | None:
    if i < 1 or not (b.down(i - 1) and b.up(i)):
        return None
    if not b.real_body(i - 1, p):
        return None
    if b.o[i] >= b.c[i - 1]:
        return None
    mid = (b.o[i - 1] + b.c[i - 1]) / 2.0
    if not (mid < b.c[i] < b.o[i - 1]):
        return None
    return (f"Opened at {_rupee(b.o[i])}, below the previous close, then closed "
            f"at {_rupee(b.c[i])} — past the {_rupee(mid)} midpoint of the prior "
            f"down {p['unit']}, without engulfing it{_volume_note(b, i, p)}.")


def _bullish_harami(b: _Bars, i: int, p: dict) -> str | None:
    if i < 1 or not (b.down(i - 1) and b.up(i)):
        return None
    if not b.real_body(i - 1, p):
        return None
    if b.o[i] < b.c[i - 1] or b.c[i] > b.o[i - 1]:
        return None
    if b.body(i) >= b.body(i - 1):
        return None
    return (f"The whole {_rupee(b.o[i])}–{_rupee(b.c[i])} body sits inside the "
            f"prior down {p['unit']}'s — selling stopped rather than reversed"
            f"{_volume_note(b, i, p)}.")


def _morning_star(b: _Bars, i: int, p: dict) -> str | None:
    if i < 2 or not b.down(i - 2) or not b.up(i):
        return None
    if not b.real_body(i - 2, p) or not b.real_body(i, p):
        return None
    if b.body(i - 1) > p["star_small_body_ratio"] * b.body(i - 2):
        return None
    # The star has to sit at the bottom of the decline, not partway back up
    # it. Without this, any three bars containing a pause qualify — which on a
    # live universe is one name in six.
    if max(b.o[i - 1], b.c[i - 1]) > b.c[i - 2]:
        return None
    mid = (b.o[i - 2] + b.c[i - 2]) / 2.0
    if b.c[i] <= mid:
        return None
    return (f"A wide down {p['unit']}, then a stalled one, then a close at "
            f"{_rupee(b.c[i])} — back above the {_rupee(mid)} midpoint of the "
            f"decline{_volume_note(b, i, p)}.")


def _three_white_soldiers(b: _Bars, i: int, p: dict) -> str | None:
    if i < 2:
        return None
    for k in (i - 2, i - 1, i):
        if not b.up(k) or not b.real_body(k, p):
            return None
        if (b.c[k] - b.l[k]) < (1.0 - p["soldier_close_top_pct"]) * b.rng(k):
            return None
    if not (b.c[i - 2] < b.c[i - 1] < b.c[i]):
        return None
    gain = (b.c[i] / b.o[i - 2] - 1.0) * 100.0
    return (f"Three closing {p['unit_plural']} in a row, each near its high, "
            f"{_rupee(b.o[i - 2])} to {_rupee(b.c[i])} — up {gain:.1f}% with no "
            f"session given back{_volume_note(b, i, p)}.")


def _inside_bar(b: _Bars, i: int, p: dict) -> str | None:
    if i < 1:
        return None
    if b.h[i] > b.h[i - 1] or b.l[i] < b.l[i - 1]:
        return None
    # Two identical bars satisfy the containment test without anything having
    # contracted, and contraction is the whole of what an inside bar says.
    if b.rng(i) >= b.rng(i - 1):
        return None
    return (f"Range {_rupee(b.l[i])}–{_rupee(b.h[i])} sits inside the previous "
            f"{p['unit']}'s {_rupee(b.l[i - 1])}–{_rupee(b.h[i - 1])}. A close "
            f"above {_rupee(b.h[i - 1])} breaks it out; below {_rupee(b.l[i - 1])} "
            f"breaks it down.")


def _inside_bar_breakout(b: _Bars, i: int, p: dict) -> str | None:
    if i < 2:
        return None
    if b.h[i - 1] > b.h[i - 2] or b.l[i - 1] < b.l[i - 2]:
        return None
    if b.rng(i - 1) >= b.rng(i - 2):
        return None      # contained without contracting is not a coil
    if b.c[i] <= b.h[i - 2]:
        return None
    return (f"The coiled {p['unit']} resolved upward — closed at {_rupee(b.c[i])}, "
            f"above the {_rupee(b.h[i - 2])} high that contained it"
            f"{_volume_note(b, i, p)}.")


def _narrow_range(b: _Bars, i: int, p: dict) -> str | None:
    n = int(p["narrow_range_bars"])
    if i < n - 1:
        return None
    window = [b.h[k] - b.l[k] for k in range(i - n + 1, i + 1)]
    if (b.h[i] - b.l[i]) > min(window):
        return None
    if (b.h[i] - b.l[i]) == max(window):
        return None      # every bar identical; nothing has contracted
    # As a share of price, because a ₹244 range is wide on one stock and
    # nothing on another.
    span = (b.h[i] - b.l[i]) / max(b.c[i], 1e-9) * 100.0
    return (f"{span:.1f}% range — the narrowest of the last {n} "
            f"{p['unit_plural']}. Volatility contracting, direction not yet stated.")


def _range_breakout(b: _Bars, i: int, p: dict) -> str | None:
    look = int(p["breakout_lookback"])
    start = i - look
    if start < 0:
        return None
    prior = float(np.max(b.h[start:i]))
    if b.c[i] <= prior:
        return None
    return (f"Closed at {_rupee(b.c[i])}, above the {_rupee(prior)} high of the "
            f"prior {look} {p['unit_plural']}{_volume_note(b, i, p)}.")


def _new_high(b: _Bars, i: int, p: dict) -> str | None:
    look = int(p["new_high_lookback"])
    start = i - look
    if start < 0:
        return None
    prior = float(np.max(b.h[start:i]))
    if b.c[i] <= prior:
        return None
    return (f"Closed at {_rupee(b.c[i])} — above every high of the past year "
            f"(previous {_rupee(prior)}). No overhead supply left from any "
            f"buyer of the last 12 months{_volume_note(b, i, p)}.")


# ---------------------------------------------------------------------------
# Base patterns
#
# These are structures rather than shapes: they span weeks or months, they are
# built from turning points instead of from one bar's four prices, and none of
# them exists until a specific level is cleared. That confirmation is the whole
# of what makes them reportable — a double bottom that has not broken its
# middle peak is two lows, which every chart has.
#
# Each is therefore detected on the bar that CROSSES the level, not on every
# bar that sits above it afterwards. A structure is one event.
# ---------------------------------------------------------------------------

def _crossed_up(b: _Bars, i: int, level: float) -> bool:
    """This bar closed above the level and the one before it did not."""
    return bool(i >= 1 and b.c[i] > level >= b.c[i - 1])


def _fell_into(b: _Bars, start: int, base: float, p: dict) -> bool:
    """There was a decline into this structure — it is a bottom, not a floor.

    Without it, the first months of any series read as a base: a stock that
    has simply never traded lower has "equal lows" in the same arithmetic
    sense, and nothing was reversed.
    """
    look = max(0, start - int(p["base_max_bars"]) // 2)
    if start - look < 3:
        return False
    return bool(float(np.max(b.h[look:start])) >= base * (1 + p["base_min_rise_pct"] / 100))


def _equal_lows(b: _Bars, i: int, p: dict, count: int) -> tuple[float, list[int]] | None:
    """The shared skeleton of the double and triple bottom.

    Returns the neckline and the pivot indices, or None. The two patterns
    differ only in how many lows have to line up, and writing that twice would
    be two places to fix the day the tolerance moves.
    """
    k = int(p["base_pivot_bars"])
    pivots = [x for x in b.pivot_lows(k) if x < i]
    if len(pivots) < count:
        return None
    pts = pivots[-count:]

    span = i - pts[0]
    if not (p["base_min_bars"] <= span <= p["base_max_bars"]):
        return None

    lows = [float(b.l[x]) for x in pts]
    base = min(lows)
    if base <= 0 or (max(lows) - base) / base * 100 > p["base_low_tolerance_pct"]:
        return None
    # Nothing may have undercut the lows in between: a lower low is a failed
    # base, not a base.
    if float(np.min(b.l[pts[0]:i + 1])) < base * 0.999:
        return None

    peaks = [float(np.max(b.h[a:c + 1])) for a, c in zip(pts, pts[1:])]
    neck = max(peaks)
    if (neck - base) / base * 100 < p["base_min_rise_pct"]:
        return None      # a peak this shallow is noise between two lows
    if not _fell_into(b, pts[0], base, p):
        return None
    if not _crossed_up(b, i, neck):
        return None
    return neck, pts


def _double_bottom(b: _Bars, i: int, p: dict) -> str | None:
    found = _equal_lows(b, i, p, 2)
    if not found:
        return None
    neck, pts = found
    gap = abs(b.l[pts[1]] - b.l[pts[0]]) / min(b.l[pts[0]], b.l[pts[1]]) * 100
    return (f"Lows at {_rupee(b.l[pts[0]])} and {_rupee(b.l[pts[1]])} — "
            f"{gap:.1f}% apart, {pts[1] - pts[0]} {p['unit_plural']} apart — and "
            f"today's close of {_rupee(b.c[i])} cleared the {_rupee(neck)} peak "
            f"between them{_volume_note(b, i, p)}.")


def _triple_bottom(b: _Bars, i: int, p: dict) -> str | None:
    found = _equal_lows(b, i, p, 3)
    if not found:
        return None
    neck, pts = found
    lows = " / ".join(_rupee(b.l[x]) for x in pts)
    return (f"Three lows at {lows} over {i - pts[0]} {p['unit_plural']}, and a "
            f"close at {_rupee(b.c[i])} above the {_rupee(neck)} that capped "
            f"every recovery between them{_volume_note(b, i, p)}.")


def _inverse_head_shoulders(b: _Bars, i: int, p: dict) -> str | None:
    k = int(p["base_pivot_bars"])
    pivots = [x for x in b.pivot_lows(k) if x < i]
    if len(pivots) < 3:
        return None
    ls, head, rs = pivots[-3:]

    span = i - ls
    if not (p["base_min_bars"] <= span <= p["base_max_bars"]):
        return None

    lo_h, lo_l, lo_r = float(b.l[head]), float(b.l[ls]), float(b.l[rs])
    if lo_h <= 0:
        return None
    # The head has to be a head: clearly below both shoulders, which in turn
    # have to be near each other or this is a descending series of lows.
    for shoulder in (lo_l, lo_r):
        if (shoulder - lo_h) / lo_h * 100 < p["head_min_pct"]:
            return None
    if abs(lo_l - lo_r) / min(lo_l, lo_r) * 100 > p["shoulder_tolerance_pct"]:
        return None

    neck = max(float(np.max(b.h[ls:head + 1])), float(np.max(b.h[head:rs + 1])))
    if (neck - lo_h) / lo_h * 100 < p["base_min_rise_pct"]:
        return None
    if not _fell_into(b, ls, lo_h, p):
        return None
    if not _crossed_up(b, i, neck):
        return None
    return (f"Two lows around {_rupee((lo_l + lo_r) / 2)} either side of a "
            f"{_rupee(lo_h)} low between them, and a close at {_rupee(b.c[i])} "
            f"through the {_rupee(neck)} neckline{_volume_note(b, i, p)}.")


def _cup_and_handle(b: _Bars, i: int, p: dict) -> str | None:
    k = int(p["base_pivot_bars"])
    rims = [x for x in b.pivot_highs(k) if x < i]
    # Newest first: the tightest cup that fits is the one being traded, and an
    # older rim would describe a structure that has already been resolved.
    for left in reversed(rims[-8:]):
        span = i - left
        if not (p["cup_min_bars"] <= span <= p["base_max_bars"]):
            continue
        rim = float(b.h[left])
        trough = left + 1 + int(np.argmin(b.l[left + 1:i + 1]))
        low = float(b.l[trough])
        if rim <= 0 or low <= 0:
            continue

        depth = (rim - low) / rim * 100
        if not (p["cup_min_depth_pct"] <= depth <= p["cup_max_depth_pct"]):
            continue
        # Roundness, crudely but honestly: the low sits near the middle. A
        # trough at one end is a V or a descent, and a V has none of the long
        # accumulation the pattern is supposed to describe.
        if abs(trough - (left + span / 2)) / span > p["cup_symmetry"]:
            continue

        # Where the handle starts: the last confirmed turning point on the
        # right side. Taking the highest high instead would pick the breakout
        # bar itself — which is the highest by definition once price clears
        # the rim, leaving no handle to measure.
        turns = [x for x in b.pivot_highs(k) if trough < x < i]
        if not turns:
            continue
        right = turns[-1]
        if float(b.h[right]) < rim * (1 - p["cup_rim_tolerance_pct"] / 100):
            continue      # the right side never came back to the rim

        handle_low = float(np.min(b.l[right:i + 1]))
        handle_depth = (float(b.h[right]) - handle_low) / float(b.h[right]) * 100
        if i - right > p["handle_max_bars"]:
            continue
        if handle_depth > depth * p["handle_max_depth_ratio"]:
            continue
        if handle_low < (rim + low) / 2:
            continue      # a handle that gives back half the cup is a failure
        if not _crossed_up(b, i, rim):
            continue

        return (f"A {depth:.0f}% base over {span} {p['unit_plural']} — "
                f"{_rupee(rim)} down to {_rupee(low)} and back — then a "
                f"{handle_depth:.0f}% drift over {i - right} "
                f"{p['unit_plural']}, and a close at {_rupee(b.c[i])} above the "
                f"{_rupee(rim)} rim{_volume_note(b, i, p)}.")
    return None


@dataclass(frozen=True)
class Spec:
    id: str
    name: str
    kind: str
    what: str
    fn: Callable[[_Bars, int, dict], str | None]
    # The test the detector actually applies, with this profile's own numbers
    # substituted — see `_rule_context`. Stated because a pattern name is a
    # tradition rather than a definition: every platform draws the boundary
    # somewhere slightly different, and a reader who cannot see where this one
    # drew it has to take the label on trust.
    rule: str = ""
    # What the shape does not establish. Every one of these has printed
    # thousands of times before moves that went nowhere, and a gallery that
    # only says what each one suggests is a gallery that argues for trading.
    caveat: str = ""
    # Ids this one makes redundant when both appear in the same window. A
    # 52-week high is also a 20-session high, and an inside bar is the same
    # pause a harami describes but with the levels that resolve it.
    supersedes: tuple[str, ...] = ()


SPECS: tuple[Spec, ...] = (
    Spec("new_high", "New 52-week high", BREAKOUT,
         "Price closed above every high of the past year. Nobody who bought in "
         "the last 12 months is holding a loss, so there is no overhead supply "
         "waiting to sell into strength.",
         _new_high, supersedes=("range_breakout",),
         rule="The close is above the highest high of the prior {high_d} "
              "sessions — a year of them — or the prior {high_w} weeks on the "
              "weekly chart. Reported with the volume that session carried "
              "against its {vol_avg}-bar average, which is stated but not "
              "required.",
         caveat="A stock at a 52-week high is also a stock that has already "
                "run, and the framework's entry-location check exists exactly "
                "because that is where stops end up furthest away. This says "
                "nothing about how much of the move is left."),
    Spec("range_breakout", "Range breakout", BREAKOUT,
         "Price closed above the highest high of the recent range. The level "
         "that repeatedly capped the stock stopped capping it.",
         _range_breakout,
         rule="The close is above the highest high of the prior {breakout_d} "
              "sessions, or the prior {breakout_w} weeks. Only the close "
              "counts: an intraday poke above the level that gave back before "
              "the bell is not a breakout.",
         caveat="Nothing here distinguishes a breakout that holds from one "
                "that fails back inside the range the next session, and the "
                "second is common. The level it cleared is the more useful "
                "part of this — below it, the reason to be in has gone."),
    Spec("cup_and_handle", "Cup and handle", BREAKOUT,
         "A long rounded base — a decline and a symmetrical recovery back to "
         "where it started — followed by a shallow drift near the rim, and "
         "then a close above it. The cup is months of supply being absorbed; "
         "the handle is the last holders giving up before it clears.",
         _cup_and_handle, supersedes=("range_breakout",),
         rule="A pivot high starts it; the lowest low after it is the cup's "
              "base, {cup_min_depth}–{cup_max_depth}% below the rim, sitting "
              "near the middle of the structure. Price returns to within "
              "{cup_rim_tol}% of the rim, drifts back by no more than "
              "{handle_ratio}× the cup's own depth while holding above its "
              "midpoint, and then a close crosses the rim.",
         caveat="The most interpreted shape here — a cup is a judgement about "
                "roundness, and the roundness test is a crude one: the low "
                "sits near the middle and the structure is long enough not to "
                "be a V. Two chartists would disagree about half of these."),
    Spec("inverse_head_shoulders", "Inverse head and shoulders", REVERSAL,
         "Three lows, the middle one deepest, with the two either side at "
         "roughly the same level — and a close through the line joining the "
         "recoveries between them. The deepest low failed to attract further "
         "selling, which is what separates it from a decline.",
         _inverse_head_shoulders, supersedes=("range_breakout", "double_bottom"),
         rule="Three consecutive pivot lows where the middle sits at least "
              "{head_min}% below both of the others, and those two are within "
              "{shoulder_tol}% of each other. The neckline is the higher of "
              "the two recovery peaks, and the pattern exists only on the bar "
              "whose close crosses it.",
         caveat="Named after a shape people are very good at seeing whether "
                "or not it is there. The test here is arithmetic — three "
                "pivots and two tolerances — so it will report some that look "
                "wrong and miss some that look right."),
    Spec("triple_bottom", "Triple bottom", REVERSAL,
         "Three attempts to break the same floor, all rejected, and then a "
         "close above the ceiling that capped every recovery between them.",
         _triple_bottom, supersedes=("range_breakout", "double_bottom"),
         rule="Three pivot lows within {low_tol}% of each other, with nothing "
              "in between undercutting them, spanning {base_min_d}–"
              "{base_max_d} sessions ({base_min_w}–{base_max_w} weeks). The "
              "peaks between them must stand at least {min_rise}% above the "
              "floor, and the confirming close crosses the highest of them.",
         caveat="A level tested three times is better established than one "
                "tested twice — and a floor that has needed defending three "
                "times is also a stock nobody wanted for months. The pattern "
                "says the sellers are done, not that buyers have arrived."),
    Spec("double_bottom", "Double bottom", REVERSAL,
         "Two lows at roughly the same level with a recovery between them, "
         "and then a close above that recovery's peak. The second low is the "
         "test: the same price that stopped the fall once stopped it again.",
         _double_bottom, supersedes=("range_breakout",),
         rule="Two pivot lows within {low_tol}% of each other and "
              "{base_min_d}–{base_max_d} sessions apart ({base_min_w}–"
              "{base_max_w} weeks), with no lower low in between, a peak "
              "between them at least {min_rise}% above the floor, and a "
              "decline into the first low. Reported on the bar whose close "
              "crosses that peak — not while price merely sits above it.",
         caveat="Two lows near each other are extremely common; the peak "
                "between them and the confirming close are what make this "
                "rare. Even so, a break of the neckline fails often, and the "
                "level it cleared is where being wrong becomes obvious."),
    Spec("inside_bar_breakout", "Inside bar breakout", CONTINUATION,
         "A bar that traded entirely inside its predecessor — a pause with "
         "range contracting — resolved upward, closing above the high that "
         "contained it.",
         _inside_bar_breakout,
         rule="The middle bar's high and low both sit inside the bar before "
              "it, and its range is strictly narrower — containment without "
              "contraction is two ordinary bars, not a coil. The next bar then "
              "closes above the containing bar's high.",
         caveat="A coil resolves in whichever direction it resolves; you are "
                "seeing the ones that happened to break upward. The same "
                "setup breaking down is not reported here, so this list is "
                "not evidence that coils break up."),
    Spec("bullish_engulfing", "Bullish engulfing", REVERSAL,
         "An up bar whose body completely covers the previous down bar's: the "
         "session opened at or below the prior close and closed above the "
         "prior open. Everything the sellers took, one session took back.",
         _bullish_engulfing,
         rule="The previous bar closed down with a body worth at least "
              "{body_pct}% of its range — a doji is not something to engulf. "
              "This bar opens at or below that close, closes at or above that "
              "open, and its body is at least {engulf_ratio}× the one it "
              "covers.",
         caveat="Bodies only: the wicks are ignored, so a bar that engulfs "
                "the body but not the previous session's low still counts. "
                "After a long decline this is a pause far more often than a "
                "bottom."),
    Spec("morning_star", "Morning star", REVERSAL,
         "Three bars: a wide decline, a stalled bar that goes nowhere, then a "
         "strong close back above the midpoint of the decline. The middle bar "
         "is the handover — selling exhausted before buying arrived.",
         _morning_star,
         rule="A down bar with a real body, then a bar whose body is at most "
              "{star_ratio}× of it and sits entirely at or below that close, "
              "then an up bar with a real body closing above the midpoint of "
              "the first. The star has to be at the bottom of the fall: "
              "without that test this fired on one name in six.",
         caveat="The textbook version wants the star to gap away from both "
                "neighbours. Indian equities gap far less often than the "
                "American charts the pattern was catalogued on, so requiring "
                "it would report almost nothing — this is the looser reading, "
                "and looser means more false ones."),
    Spec("piercing_line", "Piercing line", REVERSAL,
         "Opened below the previous close and closed back above the midpoint "
         "of that down bar without fully engulfing it. A weaker cousin of the "
         "engulfing: the recovery started intraday rather than at the open.",
         _piercing_line,
         rule="The previous bar closed down with a body of at least "
              "{body_pct}% of its range. This bar opens below that close and "
              "closes between the midpoint of that body and its open — above "
              "the open would make it an engulfing, which is reported instead.",
         caveat="The weaker of the two: buyers recovered ground but did not "
                "finish above where the sellers started. Read it as the "
                "decline slowing rather than as it ending."),
    Spec("hammer", "Hammer", REVERSAL,
         "A long lower shadow with the close back near the high: price probed "
         "below the recent lows and was rejected within the same bar. Only "
         "meaningful at a low, which is why the recent-low test is part of it.",
         _hammer,
         rule="The lower shadow is at least half the bar's range and at least "
              "{wick_ratio}× the body; the upper shadow is at most "
              "{upper_pct}% of the range; the close sits in the top "
              "{close_top}%. And the bar's low is the lowest of the last "
              "{hammer_ctx} — the same candle mid-range is just a wide bar.",
         caveat="One session's rejection of one low. It says the low was "
                "defended that day, not that it will be defended again, and "
                "hammers appear all the way down a decline."),
    Spec("three_white_soldiers", "Three white soldiers", CONTINUATION,
         "Three consecutive up bars, each closing near its high and above the "
         "last. Persistent demand rather than one spike — and, taken alone, "
         "also the point where an entry is furthest from its stop.",
         _three_white_soldiers,
         rule="Three bars in a row that each close up, each with a body of at "
              "least {body_pct}% of its range, each closing in the top "
              "{soldier_top}% of its own range, and each closing above the "
              "one before.",
         caveat="This is the pattern most likely to arrive precisely when an "
                "entry is worst. Three strong sessions put price far above "
                "the 20 EMA, which is the distance Layer 2B caps — the "
                "framework can eliminate a stock for chasing on the same bars "
                "that print this."),
    Spec("bullish_harami", "Bullish harami", REVERSAL,
         "A small up bar contained inside the previous down bar's body. "
         "Selling pressure stopped; nothing yet says buyers have taken over.",
         _bullish_harami,
         rule="The previous bar closed down with a body of at least "
              "{body_pct}% of its range, and this bar closes up with its "
              "whole body — open and close — inside that body, and smaller.",
         caveat="The weakest of the reversal shapes: it establishes that "
                "selling stopped, and nothing more. When the same bar also "
                "sits inside the previous range, the inside bar is reported "
                "instead, because that one comes with the levels that "
                "resolve it."),
    Spec("inside_bar", "Inside bar", COIL,
         "The whole bar sits inside the previous one's range — a pause with "
         "volatility contracting. Direction is undecided until one side of the "
         "containing bar gives way, which is what makes it a level to watch "
         "rather than a signal.",
         _inside_bar, supersedes=("narrow_range", "bullish_harami"),
         rule="This bar's high is at or below the previous high, its low at "
              "or above the previous low, and its range strictly narrower — "
              "two identical bars contain each other without anything having "
              "contracted.",
         caveat="Not directional, and the most common shape here by a wide "
                "margin: roughly two names in three print one somewhere in "
                "the last five sessions. It is worth reading for the two "
                "levels it names, not as a reason to do anything."),
    Spec("narrow_range", "Narrow range", COIL,
         "The narrowest range of the recent stretch. Contracting volatility "
         "often precedes an expansion, but says nothing about which way.",
         _narrow_range,
         rule="This bar's high-to-low range is the smallest of the last "
              "{nr} bars, reported as a percentage of price so it means the "
              "same thing on a ₹200 stock and a ₹14,000 one.",
         caveat="Quiet bars cluster in quiet stocks and in quiet weeks. An "
                "expansion has to come eventually, and this offers no view on "
                "when or which way — if an inside bar is also present it is "
                "reported instead, because it at least names the levels."),
)


def _rule_context(cfg: dict | None) -> dict[str, Any]:
    """This profile's thresholds, named as the rule sentences refer to them.

    Resolved from config rather than written into the sentences, so a lowered
    threshold changes what the Learn module says it is looking for. The two
    timeframes are both here because several rules differ between them and a
    reader comparing a daily row against a weekly one needs both numbers.
    """
    d, w = _params(cfg or {}, "daily"), _params(cfg or {}, "weekly")
    return {
        "body_pct": round(d["min_body_pct"] * 100),
        "engulf_ratio": d["engulf_min_body_ratio"],
        "wick_ratio": d["hammer_wick_ratio"],
        "upper_pct": round(d["hammer_upper_max_pct"] * 100),
        "close_top": round(d["hammer_close_top_pct"] * 100),
        "hammer_ctx": int(d["hammer_context_bars"]) + 1,
        "star_ratio": d["star_small_body_ratio"],
        "soldier_top": round(d["soldier_close_top_pct"] * 100),
        "breakout_d": int(d["breakout_lookback"]),
        "breakout_w": int(w["breakout_lookback"]),
        "high_d": int(d["new_high_lookback"]),
        "high_w": int(w["new_high_lookback"]),
        "nr": int(d["narrow_range_bars"]),
        "vol_avg": int(d["volume_avg_period"]),
        "low_tol": d["base_low_tolerance_pct"],
        "min_rise": d["base_min_rise_pct"],
        "head_min": d["head_min_pct"],
        "shoulder_tol": d["shoulder_tolerance_pct"],
        "base_min_d": int(d["base_min_bars"]), "base_max_d": int(d["base_max_bars"]),
        "base_min_w": int(w["base_min_bars"]), "base_max_w": int(w["base_max_bars"]),
        "cup_min_depth": round(d["cup_min_depth_pct"]),
        "cup_max_depth": round(d["cup_max_depth_pct"]),
        "cup_rim_tol": d["cup_rim_tolerance_pct"],
        "handle_ratio": d["handle_max_depth_ratio"],
    }


def catalogue(cfg: dict | None = None) -> list[dict[str, str]]:
    """Every shape this module can report, as the definitions it reports them by.

    The Learn module renders from this rather than from a second copy of the
    same descriptions, for the reason the playground calls the real evaluator:
    a lesson maintained separately from the engine teaches what the engine used
    to do. `rule` carries the profile's own thresholds for the same reason.
    """
    p = (cfg.get("patterns") or {}) if isinstance(cfg, dict) else {}
    disabled = set(p.get("disabled") or ())
    ctx = _rule_context(cfg)
    return [{"id": s.id, "name": s.name, "kind": s.kind, "what": s.what,
             "rule": s.rule.format(**ctx), "caveat": s.caveat}
            for s in SPECS if s.id not in disabled]


def weekly_bars(df: pd.DataFrame) -> pd.DataFrame:
    """Daily bars resampled to weeks ending Friday.

    Resampled rather than fetched: a second request per symbol would double
    the scan's network cost for bars that are already fully determined by the
    daily series. Weeks with no session — an exchange holiday week — resample
    to NaN and are dropped rather than carried as a flat bar.
    """
    out = df.resample("W-FRI").agg({
        "open": "first", "high": "max", "low": "min",
        "close": "last", "volume": "sum",
    })
    return out.dropna(subset=["open", "high", "low", "close"])


def _params(cfg: dict, timeframe: str) -> dict:
    """Settings for one timeframe, with the per-timeframe values resolved.

    The detectors take scalars: threading a {"daily": .., "weekly": ..} dict
    into them would put the timeframe lookup in eleven places instead of one.
    """
    user = (cfg.get("patterns") or {}) if isinstance(cfg, dict) else {}
    p = dict(DEFAULTS)
    for key, value in user.items():
        if isinstance(value, dict) and isinstance(p.get(key), dict):
            p[key] = {**p[key], **value}
        else:
            p[key] = value
    # Any setting whose default is keyed by timeframe collapses to this
    # timeframe's value. Discovered from DEFAULTS rather than listed, so a new
    # per-timeframe setting cannot be added in one place and forgotten here.
    for key, default in DEFAULTS.items():
        if isinstance(default, dict) and set(default) >= set(UNIT):
            p[key] = (p[key].get(timeframe, default[timeframe])
                      if isinstance(p.get(key), dict) else p.get(key, default[timeframe]))
    unit, plural = UNIT.get(timeframe, ("bar", "bars"))
    p["unit"], p["unit_plural"] = unit, plural
    return p


def _scan(df: pd.DataFrame, timeframe: str, cfg: dict,
          provisional: bool) -> list[Pattern]:
    p = _params(cfg, timeframe)
    disabled = set(p.get("disabled") or ())
    specs = [s for s in SPECS if s.id not in disabled]
    if len(df) < 3 or not specs:
        return []

    b = _Bars(df)
    last = len(b) - 1
    first = max(0, last - int(p["lookback"]) + 1)

    hits: list[tuple[Spec, int, str]] = []
    for i in range(last, first - 1, -1):
        for spec in specs:
            detail = spec.fn(b, i, p)
            if detail:
                hits.append((spec, i, detail))

    covered = {sid for spec, _, _ in hits for sid in spec.supersedes}
    found: list[Pattern] = []
    seen: set[str] = set()
    for spec, i, detail in hits:
        # One pattern, one row. A breakout that holds prints on Wednesday and
        # again on Thursday, and an inside bar inside an inside bar prints
        # three times — all one story, told by its most recent bar.
        if spec.id in covered or spec.id in seen:
            continue
        seen.add(spec.id)
        found.append(Pattern(
            id=spec.id, name=spec.name, timeframe=timeframe, kind=spec.kind,
            what=spec.what, date=b.dates[i], bars_ago=last - i, detail=detail,
            confirmed=not (provisional and i == last),
        ))
    return found


def detect(df: pd.DataFrame, cfg: dict, is_live_bar: bool = False) -> list[dict]:
    """Bullish patterns on the recent daily and weekly bars, most recent first.

    `is_live_bar` marks the latest daily bar as still trading, which also makes
    the week it belongs to incomplete. Those patterns are reported unconfirmed
    rather than withheld: a shape that is there at 11am is worth seeing and is
    not yet worth trusting, and the difference is the caller's to weigh.
    """
    p = (cfg.get("patterns") or {}) if isinstance(cfg, dict) else {}
    if not p.get("enabled", DEFAULTS["enabled"]):
        return []
    if df is None or len(df) < 3:
        return []

    frames: list[tuple[str, pd.DataFrame, bool]] = []
    for tf in p.get("timeframes", DEFAULTS["timeframes"]):
        if tf == "daily":
            frames.append(("daily", df, is_live_bar))
        elif tf == "weekly" and isinstance(df.index, pd.DatetimeIndex):
            wk = weekly_bars(df)
            # The final week is only complete once Friday has closed. Without a
            # holiday calendar a Thursday close cannot be told from a week that
            # ended early, so anything short of Friday counts as still open.
            open_week = is_live_bar or df.index[-1].weekday() != 4
            frames.append(("weekly", wk, open_week))

    found: list[Pattern] = []
    for tf, frame, provisional in frames:
        found.extend(_scan(frame, tf, cfg, provisional))

    # Most recent first; at equal recency the daily bar is the one the reader
    # is already looking at, so it leads.
    found.sort(key=lambda pat: (pat.bars_ago, pat.timeframe != "daily"))
    limit = int(_params(cfg, "daily")["max_reported"])
    return [pat.to_dict() for pat in found[:limit]]
