"""Stops and exits — the framework's position-management rules.

The stop ladder is path-dependent: what it says today depends on the order the
bars arrived in, so almost none of it can be checked by inspecting a live
position. These build the paths deliberately.

Run:  .venv/bin/python -m pytest tests/ -q
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from analyzer.core.config import load_config
from analyzer.core.indicators import recent_swing_low, swing_low_pivots
from analyzer.swing import exits
from analyzer.swing.exits import (ACTION_EXIT, ACTION_HOLD, ACTION_TIGHTEN,
                                  ACTION_TRIM, STAGE_BREAKEVEN, STAGE_INITIAL,
                                  STAGE_TRAILING, exit_triggers, stop_state)
from analyzer.swing.risk import Portfolio, Position

ENTRY = 100.0
ATR = 5.0
INITIAL = ENTRY - 2 * ATR       # the framework's 2x ATR stop


@pytest.fixture(scope="module")
def cfg():
    return load_config()


def bars(closes, highs=None, lows=None, start="2026-01-01"):
    """A price frame from closes, with the range defaulting to +/- 0.01."""
    closes = np.asarray(closes, dtype=float)
    idx = pd.bdate_range(start=start, periods=len(closes), tz="Asia/Kolkata")
    return pd.DataFrame({
        "open": closes,
        "close": closes,
        "high": closes + 0.01 if highs is None else np.asarray(highs, dtype=float),
        "low": closes - 0.01 if lows is None else np.asarray(lows, dtype=float),
        "volume": np.full(len(closes), 1e6),
    }, index=idx)


# ---------------------------------------------------------------------------
# Swing lows
# ---------------------------------------------------------------------------

def test_pivot_low_needs_higher_lows_on_both_sides():
    """A pivot with fewer than `pivot_bars` bars either side is not a pivot.

    If this fails the trail will anchor to the lowest bar of an incomplete
    pattern, which on a falling series is simply the latest bar.
    """
    lows = [100, 98, 96, 94, 92, 90, 92, 94, 96, 98, 100]
    marked = swing_low_pivots(pd.Series(lows, dtype=float), 2)
    assert list(marked[marked].index) == [5]


def test_pivot_is_only_confirmed_after_the_bars_to_its_right_print():
    """The last `pivot_bars` sessions can never be pivots yet.

    Treating them as confirmed would let today's low set today's stop, which
    is a trailing stop that can never be hit.
    """
    falling = pd.Series([100, 98, 96, 94, 92, 90], dtype=float)
    assert not swing_low_pivots(falling, 2).any()


def test_recent_swing_low_ignores_lows_from_before_entry():
    """A low that printed before the fill describes a move this trade missed."""
    lows = pd.Series([100, 90, 100, 101, 102, 95, 103, 104, 105], dtype=float)
    idx = pd.bdate_range("2026-01-01", periods=len(lows), tz="Asia/Kolkata")
    lows.index = idx
    assert recent_swing_low(lows, 1) == (95.0, "2026-01-08")
    # Entering after the second dip leaves nothing to trail under.
    assert recent_swing_low(lows, 1, since=idx[7].date()) is None


# ---------------------------------------------------------------------------
# The stop ladder
# ---------------------------------------------------------------------------

def test_stop_stays_initial_below_the_breakeven_milestone(cfg):
    """Under 1x ATR of profit the stop does not move. No exceptions."""
    st = stop_state(bars([100, 102, 104, 103, 104]), 0, ENTRY, INITIAL, ATR, cfg)
    assert st.stage == STAGE_INITIAL
    assert st.price == INITIAL
    assert not st.moved


def test_stop_moves_to_breakeven_at_one_atr(cfg):
    """+1x ATR moves the stop to the entry price — the trade can no longer lose."""
    st = stop_state(bars([100, 103, 105, 104]), 0, ENTRY, INITIAL, ATR, cfg)
    assert st.stage == STAGE_BREAKEVEN
    assert st.price == ENTRY
    assert st.breakeven == ENTRY


def test_entry_bar_range_is_not_treated_as_profit(cfg):
    """The entry bar's own high must not move the stop.

    A scan is end-of-day, so most of that day's range printed before the fill.
    Counting it moved a real position to a breakeven stop on day one and then
    reported a stop-out on the next day's wick.
    """
    df = bars([100, 100.5], highs=[130, 101], lows=[99, 95])
    st = stop_state(df, 0, ENTRY, INITIAL, ATR, cfg)
    assert st.stage == STAGE_INITIAL
    assert st.hit_date is None


def test_trail_sits_one_atr_below_the_most_recent_swing_low(cfg):
    """After 2x ATR the stop leaves breakeven and follows the swing lows."""
    # Up past +2 ATR, a pullback that prints a pivot low at 108, then up again.
    closes = [100, 105, 111, 114, 112, 110, 108, 112, 115, 118, 120, 122]
    st = stop_state(bars(closes), 0, ENTRY, INITIAL, ATR, cfg)
    assert st.stage == STAGE_TRAILING
    assert st.swing_low == pytest.approx(108 - 0.01)
    assert st.trail == pytest.approx(108 - 0.01 - ATR)
    assert st.price == pytest.approx(st.trail)
    assert st.price > ENTRY          # past breakeven: the trade is now free


def test_the_stop_ratchets_and_never_loosens(cfg):
    """A swing low below the level already in place must not drag the stop down.

    The trail follows the MOST RECENT swing low, which can print lower than an
    earlier one. Taking it literally would widen a stop mid-trade.
    """
    closes = [100, 108, 116, 124, 132, 128, 124, 130, 138, 136,
              120, 118, 126, 134, 140, 142]
    st = stop_state(bars(closes), 0, ENTRY, INITIAL, ATR, cfg)
    loose = dict(cfg, exits=dict(cfg["exits"], stop_never_loosens=False))
    st_loose = stop_state(bars(closes), 0, ENTRY, INITIAL, ATR, loose)
    assert st.price >= st_loose.price
    assert st.price == pytest.approx(max(st_loose.price, st.breakeven))


def test_a_stop_out_is_dated_to_the_session_that_reached_it(cfg):
    """The hit is tested against the stop earlier bars set, never this bar's.

    Testing against a stop computed from the same bar's high is a lookahead:
    the session's own rally would raise the stop that its low then breaks.
    """
    df = bars([100, 106, 104, 96, 99], lows=[99, 105, 103, 88, 98])
    st = stop_state(df, 0, ENTRY, INITIAL, ATR, cfg)
    assert st.hit_date == "2026-01-06"       # the 4th bdate from 2026-01-01
    assert st.hit_price == pytest.approx(ENTRY)


def test_a_trade_entered_today_has_a_ladder(cfg):
    """One bar of history is enough to report the initial stop, not an error."""
    st = stop_state(bars([100]), 0, ENTRY, INITIAL, ATR, cfg)
    assert st.stage == STAGE_INITIAL
    assert st.price == INITIAL
    assert st.hit_date is None


def test_milestone_basis_close_ignores_the_wick(cfg):
    """`close` demands a finished session; `high` accepts the intraday touch."""
    df = bars([100, 101], highs=[100, 130], lows=[99, 100])
    on_close = dict(cfg, exits=dict(cfg["exits"], milestone_basis="close"))
    assert stop_state(df, 0, ENTRY, INITIAL, ATR, on_close).stage == STAGE_INITIAL
    assert stop_state(df, 0, ENTRY, INITIAL, ATR, cfg).stage == STAGE_BREAKEVEN


# ---------------------------------------------------------------------------
# Exit triggers
# ---------------------------------------------------------------------------

class _Regime:
    def __init__(self, allows=True, label="Full Risk"):
        self.allows_new_entries = allows
        self.label = label


class _Snap:
    """Only the readings the exit triggers look at."""

    def __init__(self, close=110.0, rsi=60.0, ema20=105.0, sma50=100.0):
        self.close, self.rsi, self.ema20, self.sma50 = close, rsi, ema20, sma50


def fired(triggers, tid):
    return next(t for t in triggers if t["id"] == tid)


def test_all_five_triggers_are_reported_whether_or_not_they_fire(cfg):
    """A checklist that lists only what fired cannot show what was checked."""
    st = stop_state(bars([100, 101]), 0, ENTRY, INITIAL, ATR, cfg)
    ts = exit_triggers(st, _Snap(), ENTRY, ATR, _Regime(), cfg, earnings_sessions=30)
    assert [t["id"] for t in ts] == ["X0", "X1", "X2", "X3", "X4", "X5"]
    assert not any(t["fired"] for t in ts)
    assert all(t["action"] == ACTION_HOLD for t in ts)


def test_three_atr_target_fires_on_the_peak_not_the_last_close(cfg):
    """The target is 'price hits' — reaching it counts even if price came back."""
    st = stop_state(bars([100, 108, 116, 112]), 0, ENTRY, INITIAL, ATR, cfg)
    t = fired(exit_triggers(st, _Snap(close=112), ENTRY, ATR, _Regime(), cfg), "X1")
    assert t["fired"] and t["action"] == ACTION_TRIM
    assert t["exit_reason"] == "3x ATR target"


def test_rsi_above_75_asks_for_a_trim(cfg):
    st = stop_state(bars([100, 101]), 0, ENTRY, INITIAL, ATR, cfg)
    ts = exit_triggers(st, _Snap(rsi=78), ENTRY, ATR, _Regime(), cfg)
    assert fired(ts, "X2")["fired"] and fired(ts, "X2")["action"] == ACTION_TRIM


def test_ema_stack_break_exits_the_full_position(cfg):
    """20 EMA below the 50 SMA is the one trigger the framework calls final."""
    st = stop_state(bars([100, 101]), 0, ENTRY, INITIAL, ATR, cfg)
    t = fired(exit_triggers(st, _Snap(ema20=99, sma50=101), ENTRY, ATR,
                            _Regime(), cfg), "X4")
    assert t["fired"] and t["action"] == ACTION_EXIT


def test_results_fire_with_a_session_left_to_act_in(cfg):
    """'Exit before the close the day before' needs a day before to exist."""
    st = stop_state(bars([100, 101]), 0, ENTRY, INITIAL, ATR, cfg)
    args = (st, _Snap(), ENTRY, ATR, _Regime(), cfg)
    assert fired(exit_triggers(*args, earnings_sessions=1), "X3")["fired"]
    assert not fired(exit_triggers(*args, earnings_sessions=3), "X3")["fired"]
    # An unknown date is not a clear one; it says so instead of passing quietly.
    assert "Confirm" in fired(exit_triggers(*args), "X3")["detail"]


def test_no_new_longs_tightens_rather_than_exits(cfg):
    """The regime rule is 'tighten stops, do not add' — it is not an exit."""
    st = stop_state(bars([100, 101]), 0, ENTRY, INITIAL, ATR, cfg)
    t = fired(exit_triggers(st, _Snap(), ENTRY, ATR,
                            _Regime(allows=False, label="No New Longs"), cfg), "X5")
    assert t["fired"] and t["action"] == ACTION_TIGHTEN


def test_a_hit_stop_reports_the_exit_reason_the_journal_uses(cfg):
    """Exit reasons must match journal.EXIT_REASONS or the analytics split up."""
    from analyzer.journal import EXIT_REASONS
    st = stop_state(bars([100, 106, 104, 96], lows=[99, 105, 103, 88]),
                    0, ENTRY, INITIAL, ATR, cfg)
    ts = exit_triggers(st, _Snap(), ENTRY, ATR, _Regime(), cfg)
    assert fired(ts, "X0")["fired"]
    for t in ts:
        assert t["exit_reason"] in EXIT_REASONS


# ---------------------------------------------------------------------------
# Whole positions
# ---------------------------------------------------------------------------

def _holding(**kw) -> Position:
    base = dict(symbol="TEST", setup="A", entry_date="2026-01-01",
                entry_price=ENTRY, stop_price=INITIAL, quantity=100,
                atr_at_entry=ATR)
    return Position(**{**base, **kw})


def _history(closes) -> pd.DataFrame:
    """Enough warm-up for compute(), then the closes under test."""
    warm = list(np.linspace(60, ENTRY, 260))
    return bars(warm + list(closes), start="2025-01-01")


def test_review_measures_open_risk_against_the_managed_stop(cfg):
    """Once the stop is at breakeven the position no longer consumes 5E budget.

    Layer 5E sums (entry - stop) x quantity. Reading that from the entry stop
    forever overstates open risk and blocks entries the book has room for.
    """
    df = _history([100, 103, 106, 108])
    r = exits.review_position(_holding(entry_date=str(df.index[-4].date())),
                              df, _Regime(), cfg)
    assert r.stop.stage == STAGE_BREAKEVEN
    assert r.initial_risk == pytest.approx(10 * 100)
    assert r.risk_now == 0.0
    assert r.open_r == pytest.approx((108 - 100) / 10)


def test_review_falls_back_to_todays_atr_and_says_so(cfg):
    """A hand-logged trade has no ATR at entry; silently using zero is worse."""
    df = _history([100, 101, 102])
    r = exits.review_position(
        _holding(atr_at_entry=None, entry_date=str(df.index[-3].date())),
        df, _Regime(), cfg)
    assert r.atr_source == "current"
    assert any("logged by hand" in w for w in r.warnings)


def test_book_totals_split_risk_from_what_the_stops_gave_back(cfg):
    review = exits.BookReview(regime=_Regime())
    df = _history([100, 103, 106, 108])
    review.reviews = [exits.review_position(
        _holding(entry_date=str(df.index[-4].date())), df, _Regime(), cfg)]
    t = review.totals()
    assert t["risk_at_entry_stops"] == pytest.approx(1000)
    assert t["risk_at_managed_stops"] == 0
    assert t["risk_released"] == pytest.approx(1000)
    assert t["stops_moved"] == 1


def test_an_empty_book_reviews_without_touching_the_network(cfg):
    """A flat book is the normal state most days, not an error path."""
    out = exits.review_book(Portfolio(), _Regime(), cfg, feed=None)
    assert out.reviews == []
    assert out.totals()["positions"] == 0
