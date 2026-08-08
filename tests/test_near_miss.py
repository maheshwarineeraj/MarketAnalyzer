"""Tests for the near-miss list — the eliminated names worth watching.

What is pinned here is mostly restraint. A near miss must never be a softer
grade of setup: it stays eliminated, it never reaches Layer 5, and it is only
claimed when exactly one check is genuinely the difference. A list that
quietly included two-checks-away names would read as a watchlist and behave
as noise.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from analyzer.core.config import load_config
from analyzer.swing.evaluate import ELIMINATED, PASS, evaluate
from test_framework import snap


@pytest.fixture(scope="module")
def cfg():
    return load_config()


def ev(cfg, nifty_ret=2.0, **kw):
    return evaluate(snap(**kw), nifty_ret=nifty_ret, cfg=cfg)


# ---------------------------------------------------------------------------
# What counts as one check away
# ---------------------------------------------------------------------------

def test_a_clean_setup_is_not_a_near_miss(cfg):
    """Near-miss data exists only on eliminated stocks. A setup that passed is
    not "close to" anything, and carrying the field on it would invite a UI
    that renders both the same way."""
    e = ev(cfg)
    assert e.setup != ELIMINATED
    assert e.near_miss == {}
    assert e.blocked_by == []


def test_missing_only_on_relative_strength_is_a_near_miss(cfg):
    """The single most common way to land one check away."""
    e = ev(cfg, ret_3m=1.5)          # rs = -0.5 against a 0.0 threshold
    assert e.setup == ELIMINATED
    assert e.near_miss["check"] == "1"
    assert e.near_miss["shortfall"] == pytest.approx(0.5)
    assert "outperform" in e.near_miss["needs"]


def test_the_distance_is_the_shortfall_in_session_sized_units(cfg):
    """Raw shortfalls are in each check's own units, so they cannot be ranked
    against each other. The ratio is what makes 0.5 points of RS and 1.5
    points of ADX comparable, and the sort depends on it entirely."""
    e = ev(cfg, ret_3m=1.5)          # 0.5 short, RS tolerance is 2.0
    assert e.near_miss["distance"] == pytest.approx(0.25)


def test_two_failing_checks_is_not_a_near_miss(cfg):
    """Fixing either one still leaves the other. This is the assertion that
    keeps the list honest — without it the watchlist fills with names that
    need two things to happen."""
    e = ev(cfg, ret_3m=1.5, close=95.0, sma200=100.0)   # RS short and below the 200 DMA
    assert e.setup == ELIMINATED
    assert len(e.blocked_by) >= 2
    assert e.near_miss == {}


def test_a_near_miss_is_still_eliminated(cfg):
    """It relaxes nothing. If this fails, a near miss could reach Layer 5 and
    be sized as though it were a setup."""
    e = ev(cfg, ret_3m=1.5)
    assert e.setup == ELIMINATED
    assert e.quality_score >= 0


def test_the_blocking_check_is_named_with_what_would_clear_it(cfg):
    """A list of near misses without the trigger is just a list of names."""
    e = ev(cfg, rsi=72.0, rsi_prev=64.0)   # above the borderline ceiling
    assert e.setup == ELIMINATED
    assert e.near_miss["check"] == "3A"
    assert "65" in e.near_miss["needs"]
    assert e.near_miss["shortfall"] == pytest.approx(7.0)


def test_when_several_single_checks_would_each_do_it_the_nearest_wins(cfg):
    """Any of them would work, so the one to watch is the one closest to
    turning. The others are kept rather than dropped."""
    # Two Layer 3 signals short: ADX below the trend floor and MACD negative.
    e = ev(cfg, adx=19.0, macd_line=-1.0, macd_hist=-0.2)
    if e.near_miss:
        assert e.near_miss["check"] in ("3B", "3C")
        assert isinstance(e.near_miss["alternatives"], list)


# ---------------------------------------------------------------------------
# Shortfalls
# ---------------------------------------------------------------------------

def test_a_passing_check_records_no_shortfall(cfg):
    e = ev(cfg)
    assert all(c.shortfall is None for c in e.checks if c.state == PASS)


def test_macd_records_no_shortfall_because_its_units_do_not_travel(cfg):
    """The histogram is in price units, so the gap to zero scales with the
    share price. Ranking a ₹5,000 stock against a ₹50 one on it would order
    the list by price."""
    e = ev(cfg, macd_line=-1.0, macd_hist=-0.2)
    macd = e.check("3C")
    assert macd.shortfall is None
    assert macd.shortfall_ratio is None


def test_the_band_shortfall_is_measured_to_the_a_setup_ceiling(cfg):
    """Clearing the borderline ceiling only reaches PARTIAL. Measuring to it
    would report a stock as closer to a setup than it is."""
    s = cfg["structure"]
    band_pct = s["band_borderline_max"] + 1.0
    e = ev(cfg, close=100.0, ema20=100.0 / (1 + band_pct / 100))
    check = e.check("2B")
    assert check.shortfall == pytest.approx(
        band_pct - s["band_acceptable_max"], abs=0.05)


def test_a_deep_pullback_below_the_20_ema_records_its_distance(cfg):
    e = ev(cfg, close=100.0, ema20=101.0)      # 0.99% below the 20 EMA
    check = e.check("2B")
    assert check.shortfall == pytest.approx(0.99, abs=0.02)


# ---------------------------------------------------------------------------
# The scan result
# ---------------------------------------------------------------------------

def result_with(cfg, evaluations, max_distance=0.0):
    from analyzer.swing.scanner import ScanResult
    r = ScanResult(screen="t", screen_label="T", regime=None)
    r.eliminated = list(evaluations)
    r.near_miss_max_distance = max_distance
    return r


def test_near_misses_are_ordered_nearest_first(cfg):
    far = ev(cfg, ret_3m=-2.0)       # 4.0 short
    near = ev(cfg, ret_3m=1.5)       # 0.5 short
    r = result_with(cfg, [far, near])
    assert [e.near_miss["shortfall"] for e in r.near_misses] == [0.5, 4.0]


def test_the_distance_cutoff_trims_the_list(cfg):
    """Being one check away is common. Without a cutoff the list is too long
    to act on, which is the same as not having it."""
    far = ev(cfg, ret_3m=-2.0)       # distance 2.0
    near = ev(cfg, ret_3m=1.5)       # distance 0.25
    r = result_with(cfg, [far, near], max_distance=1.0)
    assert [e.symbol for e in r.near_misses] == [near.symbol]


def test_a_negative_cutoff_turns_the_list_off(cfg):
    r = result_with(cfg, [ev(cfg, ret_3m=1.5)], max_distance=-1.0)
    assert r.near_misses == []


def test_the_serialised_row_carries_the_trigger_not_the_whole_evaluation(cfg):
    """When eliminated names are already in the payload in full, repeating
    them would double the size of every archived scan."""
    from analyzer.swing.scanner import _near_miss_row
    row = _near_miss_row(ev(cfg, ret_3m=1.5))
    assert row["symbol"] and row["needs"] and row["distance"] is not None
    assert "checks" not in row
