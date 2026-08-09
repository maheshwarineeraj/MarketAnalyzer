"""Tests for chart pattern detection — the descriptive layer.

Two things are pinned here. First that each shape is recognised only when it
is actually that shape: a doji beside a green bar is not an engulfing, a long
lower shadow away from a low is not a hammer, and a bar equal to its
predecessor is not an inside bar. Loosen any of those and the detail screen
fills with patterns that are always present, which is the same as reporting
none.

Second, and more important, that none of it reaches a decision. Patterns are
attached after `evaluate` has produced its verdict; if that ever changes, a
shape with no measured edge starts moving grades and position sizes.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from analyzer.core import patterns
from analyzer.core.config import load_config


@pytest.fixture(scope="module")
def cfg():
    return load_config()


def frame(bars: list[tuple[float, float, float, float]],
          volume: float | list[float] = 1000.0,
          start: str = "2025-01-01") -> pd.DataFrame:
    """OHLC rows as daily bars on consecutive weekdays."""
    idx = pd.bdate_range(start=start, periods=len(bars), tz="Asia/Kolkata")
    vols = volume if isinstance(volume, list) else [volume] * len(bars)
    return pd.DataFrame(
        {"open": [b[0] for b in bars], "high": [b[1] for b in bars],
         "low": [b[2] for b in bars], "close": [b[3] for b in bars],
         "volume": vols},
        index=idx)


def flat(n: int, price: float = 100.0) -> list[tuple[float, float, float, float]]:
    """Bars that form no pattern, to pad a frame to a usable length."""
    return [(price, price + 0.5, price - 0.5, price)] * n


def ids(found: list[dict], timeframe: str = "daily") -> list[str]:
    return [p["id"] for p in found if p["timeframe"] == timeframe]


def daily(df: pd.DataFrame, cfg: dict, live: bool = False) -> list[str]:
    return ids(patterns.detect(df, cfg, live))


# ---------------------------------------------------------------------------
# Candle shapes
# ---------------------------------------------------------------------------

def test_bullish_engulfing_needs_the_whole_prior_body(cfg):
    df = frame(flat(20) + [(100.0, 100.2, 95.0, 95.5), (95.0, 101.0, 94.8, 100.5)])
    assert "bullish_engulfing" in daily(df, cfg)


def test_a_body_that_stops_short_of_the_prior_open_is_not_engulfing(cfg):
    """The definition is the whole body, not most of it — otherwise any strong
    up day after a down day qualifies and the pattern means nothing."""
    df = frame(flat(20) + [(100.0, 100.2, 95.0, 95.5), (95.2, 99.5, 95.0, 99.0)])
    assert "bullish_engulfing" not in daily(df, cfg)


def test_a_doji_is_not_something_to_engulf(cfg):
    """With no body floor, every bar after an indecision bar is an engulfing.
    That is the failure that fills the screen with noise."""
    df = frame(flat(20) + [(100.0, 101.0, 99.0, 99.98), (99.0, 102.0, 98.9, 101.5)])
    assert "bullish_engulfing" not in daily(df, cfg)


def test_hammer_needs_a_low_to_reject(cfg):
    """A long lower shadow is only a hammer at a low. The same candle in the
    middle of a range is an ordinary wide bar."""
    at_low = frame(flat(20) + [(100.0, 100.3, 94.0, 99.8)])
    assert "hammer" in daily(at_low, cfg)

    # Identical candle, but the preceding bars traded lower still.
    mid_range = frame(flat(15) + [(90.0, 91.0, 89.0, 90.5)] * 5
                      + [(100.0, 100.3, 94.5, 99.8)])
    assert "hammer" not in daily(mid_range, cfg)


def test_hammer_rejects_a_long_upper_shadow(cfg):
    """Wicks on both ends is indecision, not rejection of a low."""
    df = frame(flat(20) + [(100.0, 104.0, 94.0, 99.8)])
    assert "hammer" not in daily(df, cfg)


def test_piercing_line_stops_short_of_engulfing(cfg):
    """The two are mutually exclusive by construction: a close above the prior
    open is an engulfing, and reporting both would double-count one bar."""
    df = frame(flat(20) + [(100.0, 100.2, 95.0, 95.5), (94.5, 98.5, 94.4, 98.2)])
    found = daily(df, cfg)
    assert "piercing_line" in found
    assert "bullish_engulfing" not in found


def test_morning_star_needs_the_stalled_middle_bar(cfg):
    df = frame(flat(20) + [(100.0, 100.2, 94.0, 94.5),
                           (94.2, 94.8, 93.8, 94.4),
                           (94.8, 98.5, 94.7, 98.0)])
    assert "morning_star" in daily(df, cfg)

    # The same recovery without the pause is not a star.
    no_pause = frame(flat(20) + [(100.0, 100.2, 94.0, 94.5),
                                 (94.4, 98.0, 94.0, 97.8),
                                 (97.9, 98.6, 97.8, 98.4)])
    assert "morning_star" not in daily(no_pause, cfg)


def test_the_star_has_to_sit_at_the_bottom_of_the_decline(cfg):
    """A pause partway back up the drop is not a handover from sellers to
    buyers, and allowing it made this one name in six on a live universe —
    which is the frequency of noise, not of a reversal."""
    part_way = frame(flat(20) + [(100.0, 100.2, 94.0, 94.5),
                                 (96.0, 96.5, 95.6, 96.2),
                                 (96.3, 98.5, 96.2, 98.0)])
    assert "morning_star" not in daily(part_way, cfg)


def test_three_white_soldiers_needs_closes_near_the_highs(cfg):
    strong = frame(flat(20) + [(100.0, 102.0, 99.9, 101.9),
                               (102.0, 104.0, 101.9, 103.9),
                               (104.0, 106.0, 103.9, 105.9)])
    assert "three_white_soldiers" in daily(strong, cfg)

    # Three up bars that each gave most of the gain back are not soldiers.
    faded = frame(flat(20) + [(100.0, 104.0, 99.9, 100.5),
                              (100.6, 105.0, 100.5, 101.2),
                              (101.3, 106.0, 101.2, 102.0)])
    assert "three_white_soldiers" not in daily(faded, cfg)


# ---------------------------------------------------------------------------
# Range structure
# ---------------------------------------------------------------------------

def test_inside_bar_reports_the_level_that_resolves_it(cfg):
    df = frame(flat(20) + [(100.0, 105.0, 95.0, 104.0), (101.0, 103.0, 99.0, 102.0)])
    found = patterns.detect(df, cfg)
    inside = next(p for p in found if p["id"] == "inside_bar")
    assert "105.00" in inside["detail"] and "95.00" in inside["detail"]


def test_a_repeated_bar_is_not_an_inside_bar(cfg):
    """Containment alone is satisfied by two identical bars, and contraction
    is the whole of what the pattern says."""
    df = frame(flat(20) + [(100.0, 105.0, 95.0, 104.0), (100.0, 105.0, 95.0, 104.0)])
    assert "inside_bar" not in daily(df, cfg)


def test_inside_bar_breakout_needs_a_close_past_the_containing_high(cfg):
    df = frame(flat(20) + [(100.0, 105.0, 95.0, 104.0),
                           (101.0, 103.0, 99.0, 102.0),
                           (102.5, 107.0, 102.0, 106.0)])
    assert "inside_bar_breakout" in daily(df, cfg)

    # A move that stays under the containing bar's high has not resolved it.
    unresolved = frame(flat(20) + [(100.0, 105.0, 95.0, 104.0),
                                   (101.0, 103.0, 99.0, 102.0),
                                   (102.5, 104.5, 102.0, 104.4)])
    assert "inside_bar_breakout" not in daily(unresolved, cfg)


def test_a_52_week_high_does_not_also_report_the_20_session_one(cfg):
    """Both are true; saying both says one thing twice."""
    rising = [(100.0 + i, 100.5 + i, 99.5 + i, 100.4 + i) for i in range(300)]
    found = daily(frame(rising), cfg)
    assert "new_high" in found
    assert "range_breakout" not in found


def test_one_pattern_one_row(cfg):
    """A breakout that holds prints again the next session, and an inside bar
    inside an inside bar prints three times. All one story."""
    df = frame(flat(30) + [(100.0, 101.0, 99.5, 100.9),
                           (101.0, 102.0, 100.5, 101.9),
                           (102.0, 103.0, 101.5, 102.9)])
    found = daily(df, cfg)
    assert found.count("range_breakout") <= 1


# ---------------------------------------------------------------------------
# Base structures
#
# Unlike the candle shapes, these are not a rule about four prices — they are
# turning points, a tolerance, and a level that has to be crossed. What is
# pinned here is mostly the confirmation: without it every chart has two lows
# near each other somewhere, and the pattern means nothing.
# ---------------------------------------------------------------------------

def leg(start: float, end: float, n: int) -> list[float]:
    """A straight run of closes from `start` to `end`, `n` bars long."""
    return [start + (end - start) * (i + 1) / n for i in range(n)]


def path(closes: list[float], start: str = "2025-01-01") -> pd.DataFrame:
    """Bars that close along a price path, each with a small honest range."""
    bars, prev = [], closes[0]
    for c in closes:
        o = prev
        bars.append((o, max(o, c) + 0.4, min(o, c) - 0.4, c))
        prev = c
    return frame(bars, start=start)


def double_bottom_path(second_low: float = 61.0, peak: float = 80.0,
                       final: float = 84.0) -> list[float]:
    return ([100.0] + leg(100, 60, 14) + leg(60, peak, 12)
            + leg(peak, second_low, 12) + leg(second_low, final, 12))


def test_a_double_bottom_needs_the_neckline_taken(cfg):
    """Two lows and a recovery between them describe most charts. The close
    through the peak between them is the entire pattern."""
    assert "double_bottom" in daily(path(double_bottom_path()), cfg)

    # Same two lows, but the rally stalls under the peak between them.
    unconfirmed = double_bottom_path(final=78.0)
    assert "double_bottom" not in daily(path(unconfirmed), cfg)


def test_a_double_bottom_is_reported_on_the_crossing_bar_only(cfg):
    """A structure is one event. Reporting it on every bar that stays above
    the neckline would keep a months-old base in front of the reader as
    though it had just happened."""
    crossed = path(double_bottom_path() + leg(84, 92, 6))
    assert "double_bottom" not in daily(crossed, cfg)


def test_lows_too_far_apart_in_price_are_not_a_double_bottom(cfg):
    """The second low has to test the first one. A low 15% higher is a higher
    low — a different, weaker thing that this must not be allowed to claim."""
    assert "double_bottom" not in daily(path(double_bottom_path(second_low=70.0)), cfg)


def test_a_shallow_peak_between_the_lows_is_not_a_neckline(cfg):
    """Without a minimum rise, any wobble between two lows becomes a level and
    the pattern fires on flat, directionless price."""
    assert "double_bottom" not in daily(path(double_bottom_path(peak=63.0,
                                                               final=64.0)), cfg)


def test_a_triple_bottom_supersedes_the_double_inside_it(cfg):
    """Every triple bottom contains a double. Reporting both says one thing
    twice, and the third test is the more informative of the two."""
    closes = ([100.0] + leg(100, 60, 14) + leg(60, 80, 10) + leg(80, 61, 10)
              + leg(61, 79, 10) + leg(79, 60.5, 10) + leg(60.5, 86, 12))
    found = daily(path(closes), cfg)
    assert "triple_bottom" in found
    assert "double_bottom" not in found


def test_an_inverse_head_and_shoulders_needs_a_head_below_both_shoulders(cfg):
    head = ([100.0] + leg(100, 72, 14) + leg(72, 84, 10) + leg(84, 60, 10)
            + leg(60, 85, 10) + leg(85, 71, 10) + leg(71, 90, 12))
    found = daily(path(head), cfg)
    assert "inverse_head_shoulders" in found
    assert "double_bottom" not in found        # superseded by the fuller read

    # Three lows in a straight descent: the middle is not a head, it is a step.
    descent = ([100.0] + leg(100, 80, 14) + leg(80, 88, 10) + leg(88, 70, 10)
               + leg(70, 84, 10) + leg(84, 62, 10) + leg(62, 92, 12))
    assert "inverse_head_shoulders" not in daily(path(descent), cfg)


def test_a_cup_and_handle_needs_a_handle(cfg):
    # The rise into the rim matters: a peak on the first bar of a series is
    # never a pivot, because nothing to its left exists to make it one.
    cup = leg(88, 100, 8) + leg(100, 75, 26) + leg(75, 99, 26)
    with_handle = path(cup + leg(99, 94, 5) + leg(94, 104, 5))
    assert "cup_and_handle" in daily(with_handle, cfg)

    # Straight from the rim through it, with no pause: a recovery, not a cup
    # and handle. The handle is where the pattern gets its entry.
    assert "cup_and_handle" not in daily(path(cup + leg(99, 106, 6)), cfg)


def test_a_v_shaped_recovery_is_not_a_cup(cfg):
    """The low has to sit near the middle. A collapse followed by a long climb
    is the same two endpoints with none of the accumulation the shape claims,
    and it is the most common thing a loose cup test picks up."""
    v = leg(88, 100, 8) + leg(100, 74, 6) + leg(74, 99, 44)
    assert "cup_and_handle" not in daily(path(v + leg(99, 95, 4)
                                              + leg(95, 104, 4)), cfg)


def test_a_base_at_the_start_of_the_series_is_not_a_bottom(cfg):
    """Nothing declined into it. Without this the opening months of every
    history read as a base, because equal lows are equal lows whether or not
    anything was reversed."""
    flat_then_up = [60.0] * 3 + leg(60, 62, 10) + leg(62, 60.4, 10) \
        + leg(60.4, 63, 10) + leg(63, 60.2, 10) + leg(60.2, 70, 12)
    assert "double_bottom" not in daily(path(flat_then_up), cfg)


def test_pivots_collapse_a_flat_stretch_to_one_turning_point(cfg):
    """Every bar of an unchanged low is the minimum of its own window. Counted
    separately they would make one floor look like five tests of it."""
    lows = np.array([10, 9, 8, 8, 8, 8, 8, 9, 10, 11, 12], dtype=float)
    assert patterns._pivots(lows, 3, "low") == [3]   # where the floor was set


# ---------------------------------------------------------------------------
# Timeframes and confirmation
# ---------------------------------------------------------------------------

def test_weekly_bars_are_resampled_not_refetched(cfg):
    """Five daily bars become one weekly bar with the week's open, extremes
    and summed volume. A second fetch per symbol would double a scan's network
    cost for bars the daily series already determines."""
    df = frame([(10.0, 12.0, 9.0, 11.0), (11.0, 13.0, 10.5, 12.0),
                (12.0, 14.0, 11.0, 13.0), (13.0, 15.0, 12.0, 14.0),
                (14.0, 16.0, 13.0, 15.0)], volume=100.0, start="2025-01-06")
    wk = patterns.weekly_bars(df)
    assert len(wk) == 1
    row = wk.iloc[0]
    assert (row["open"], row["high"], row["low"], row["close"]) == (10.0, 16.0, 9.0, 15.0)
    assert row["volume"] == 500.0


def test_a_live_bar_makes_todays_pattern_unconfirmed(cfg):
    """An engulfing bar is only engulfing at the close. Mid-session the shape
    is worth seeing and is not yet worth trusting, and the difference has to
    be visible or it will be read as settled."""
    df = frame(flat(20) + [(100.0, 100.2, 95.0, 95.5), (95.0, 101.0, 94.8, 100.5)])
    live = [p for p in patterns.detect(df, cfg, is_live_bar=True)
            if p["bars_ago"] == 0 and p["timeframe"] == "daily"]
    assert live and not any(p["confirmed"] for p in live)
    closed = [p for p in patterns.detect(df, cfg, is_live_bar=False)
              if p["bars_ago"] == 0 and p["timeframe"] == "daily"]
    assert all(p["confirmed"] for p in closed)


def test_a_week_that_has_not_reached_friday_is_unconfirmed(cfg):
    """Without a holiday calendar a Wednesday close cannot be told from a week
    that ended early, so anything short of Friday counts as still open."""
    rows = flat(40) + [(100.0, 100.2, 95.0, 95.5), (95.0, 101.0, 94.8, 100.5)]
    # bdate_range from a Monday: 42 bars lands the last one on a Tuesday.
    df = frame(rows, start="2025-01-06")
    assert df.index[-1].weekday() != 4
    weekly = [p for p in patterns.detect(df, cfg) if p["timeframe"] == "weekly"]
    assert all(not p["confirmed"] for p in weekly if p["bars_ago"] == 0)


def test_patterns_beyond_the_lookback_are_not_reported(cfg):
    """A shape from a fortnight ago is describing bars that have since been
    overtaken."""
    df = frame(flat(20) + [(100.0, 100.2, 95.0, 95.5), (95.0, 101.0, 94.8, 100.5)]
               + flat(10, price=100.5))
    assert "bullish_engulfing" not in daily(df, cfg)


def test_detection_can_be_switched_off(cfg):
    off = {**cfg, "patterns": {**cfg["patterns"], "enabled": False}}
    df = frame(flat(20) + [(100.0, 100.2, 95.0, 95.5), (95.0, 101.0, 94.8, 100.5)])
    assert patterns.detect(df, off, False) == []


def test_a_disabled_pattern_stays_out(cfg):
    df = frame(flat(20) + [(100.0, 100.2, 95.0, 95.5), (95.0, 101.0, 94.8, 100.5)])
    assert "bullish_engulfing" in daily(df, cfg)
    off = {**cfg, "patterns": {**cfg["patterns"], "disabled": ["bullish_engulfing"]}}
    assert "bullish_engulfing" not in daily(df, off)


def test_short_history_is_not_an_error(cfg):
    """A recent listing has no year of bars. Every window-based detector has to
    decline rather than read off the start of the array."""
    assert patterns.detect(frame(flat(2)), cfg, False) == []
    assert isinstance(patterns.detect(frame(flat(6)), cfg, False), list)


# ---------------------------------------------------------------------------
# The boundary that matters
# ---------------------------------------------------------------------------

def test_nothing_a_pattern_produces_reaches_a_decision(cfg):
    """Grade, score, rank and sizing are computed by `evaluate` from a
    Snapshot, which has no pattern data on it at all. This asserts the shape
    of that boundary: patterns arrive on the Evaluation afterwards, so no
    check can read one even by accident."""
    from analyzer.core.indicators import Snapshot
    from analyzer.swing.evaluate import Evaluation, evaluate
    from test_framework import snap

    assert not any(f.startswith("pattern") for f in Snapshot.__dataclass_fields__)

    before = evaluate(snap(), nifty_ret=2.0, cfg=cfg)
    after = evaluate(snap(), nifty_ret=2.0, cfg=cfg)
    after.patterns = [{"id": "bullish_engulfing", "name": "Bullish engulfing"}]
    assert (after.setup, after.quality_score) == (before.setup, before.quality_score)
    assert [c.to_dict() for c in after.checks] == [c.to_dict() for c in before.checks]
    assert Evaluation(symbol="X", name="X", sector="X", snapshot=snap()).patterns == []


def test_the_catalogue_describes_every_shape_it_can_report(cfg):
    """The Learn gallery renders from this. A spec missing any of the four
    texts would show a named diagram with a gap where the explanation, the
    rule or the caveat should be — and the caveat is the one that keeps the
    gallery from reading as a list of reasons to trade."""
    cat = patterns.catalogue(cfg)
    assert len(cat) == len(patterns.SPECS)
    for entry in cat:
        assert set(entry) == {"id", "name", "kind", "what", "rule", "caveat"}
        for field in ("name", "what", "rule", "caveat"):
            assert entry[field].strip(), f"{entry['id']} has no {field}"
    off = patterns.catalogue({"patterns": {"disabled": ["hammer"]}})
    assert "hammer" not in [e["id"] for e in off]


def test_the_stated_rule_carries_the_profiles_own_thresholds(cfg):
    """The rules are templates filled from config. Written out as prose
    instead, they would keep describing the shipped defaults after a profile
    lowered one — which is worse than saying nothing, because it reads as
    authoritative."""
    tightened = {**cfg, "patterns": {**cfg["patterns"], "breakout_lookback":
                                     {"daily": 55, "weekly": 12}}}
    rule = next(e["rule"] for e in patterns.catalogue(tightened)
                if e["id"] == "range_breakout")
    assert "55 sessions" in rule
    assert "20 sessions" not in rule


def test_every_pattern_has_a_diagram_in_the_learn_module():
    """The gallery draws each shape from `PATTERN_SHAPES`, keyed by the
    detector's id. Add a detector without a diagram and the card renders with
    an apology where the picture should be — which nothing else would catch,
    since the two halves live in different languages."""
    import re

    ts = (Path(__file__).resolve().parent.parent
          / "frontend/src/lib/charts.ts").read_text()
    shapes = ts.split("PATTERN_SHAPES", 1)[1].split("PATTERN_COUNTERS", 1)[0]
    # The keys, whatever each entry is built from — a literal, or one of the
    # builders the longer structures use. Matching on the opening brace pinned
    # the test to one of those spellings and failed on the others.
    drawn = set(re.findall(r"^  (\w+):", shapes, re.MULTILINE))
    missing = [s.id for s in patterns.SPECS if s.id not in drawn]
    assert not missing, f"no diagram for {missing}"


def test_serialised_values_are_plain_python(cfg):
    """numpy types leak out of any comparison on a pandas value and the JSON
    encoder rejects them. The web layer has a backstop; the leak still belongs
    fixed at the source."""
    import json

    rising = [(100.0 + i, 100.5 + i, 99.5 + i, 100.4 + i) for i in range(300)]
    found = patterns.detect(frame(rising), cfg, False)
    assert found
    json.dumps(found)          # raises TypeError on a numpy scalar
    for p in found:
        assert type(p["bars_ago"]) is int
        assert type(p["confirmed"]) is bool
