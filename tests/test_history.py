"""Tests for the scan archive and the forward marking that feeds it.

The archive's whole value is that the numbers it accumulates are trustworthy
enough to change the framework on. Most of what is pinned here is therefore
about *not* recording something misleading: not double-counting a re-run, not
manufacturing a loss out of a split, not letting the scan bar contribute an
excursion no trade could have captured.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from analyzer.history import compare
from analyzer.history.analytics import analyse
from analyzer.history.store import ScanHistory, _scan_date
from analyzer.history.track import DEFAULT_HORIZONS, marks_for


@pytest.fixture
def hist(tmp_path):
    return ScanHistory(tmp_path / "scans.db")


def bars(closes, highs=None, lows=None, start="2026-01-01"):
    closes = np.asarray(closes, dtype=float)
    idx = pd.bdate_range(start=start, periods=len(closes), tz="Asia/Kolkata")
    return pd.DataFrame({
        "open": closes,
        "close": closes,
        "high": closes + 0.01 if highs is None else np.asarray(highs, dtype=float),
        "low": closes - 0.01 if lows is None else np.asarray(lows, dtype=float),
        "volume": np.full(len(closes), 1e6),
    }, index=idx)


def setup_dict(symbol="TEST", setup="A", close=100.0, stop=90.0, date="2026-01-01",
               **kw):
    d = {
        "symbol": symbol, "name": symbol.title(), "sector": "IT",
        "setup": setup, "close": close, "date": date, "atr": 5.0,
        "quality_score": 72.0, "rs": 18.0, "soft_conditions": 0,
        "cap_tier": "midcap", "market_cap_cr": 25000, "rank": 1,
        "rank_mode": "points", "rank_positions": {"points": 1, "quality": 3},
        "provisional_a": False,
        "risk": {"tradeable": True, "stop": stop},
    }
    d.update(kw)
    return d


def result_dict(setups, screen="nifty500", regime="full_risk", scanned=500):
    a = [s for s in setups if s["setup"] == "A"]
    b = [s for s in setups if s["setup"] == "B"]
    return {
        "screen": screen, "screen_label": screen.title(),
        "regime": {"regime": regime, "label": regime, "vix": 13.2,
                   "nifty_close": 24000.0, "as_of": "2026-01-01"},
        "a_setups": a, "b_setups": b, "eliminated": [], "skipped": [],
        "scanned": scanned,
        "counts": {"A": len(a), "B": len(b), "eliminated": 400, "skipped": 12},
        "started_at": "2026-01-01T18:00:00", "finished_at": "2026-01-01T18:02:00",
        "duration_s": 120.0, "ranking_mode": "points", "warnings": [],
    }


# ---------------------------------------------------------------------------
# Storage
# ---------------------------------------------------------------------------

def test_scan_date_is_the_bar_date_not_the_clock(hist):
    """A scan is keyed on the close it evaluated.

    If this fails, running the scanner twice on a Sunday records Friday's
    close as two observations and every average the archive computes is
    weighted by how often someone happened to press the button.
    """
    r = result_dict([setup_dict(date="2026-01-02"),
                     setup_dict(symbol="OTHER", date="2026-01-02")])
    assert _scan_date(r) == "2026-01-02"


def test_a_halted_symbol_does_not_move_the_scan_date(hist):
    """The modal snapshot date wins, not the maximum.

    A symbol carrying a stale last bar would otherwise drag the whole scan's
    key backwards and stop it lining up with its neighbours.
    """
    r = result_dict([setup_dict(symbol="A1", date="2026-01-05"),
                     setup_dict(symbol="A2", date="2026-01-05"),
                     setup_dict(symbol="STALE", date="2025-12-20")])
    assert _scan_date(r) == "2026-01-05"


def test_rerunning_the_same_close_replaces_rather_than_duplicates(hist):
    """Two runs over one bar date are one observation.

    Without this the second run of an evening doubles that day's weight in
    every split in `analytics`.
    """
    hist.record(result_dict([setup_dict(date="2026-01-02")]))
    hist.record(result_dict([setup_dict(date="2026-01-02", close=101.0)]))
    scans = hist.scans()
    assert len(scans) == 1
    assert hist.setups(scan_rowid=scans[0].id)[0].reference_price == 101.0


def test_different_screens_on_one_date_are_separate_scans(hist):
    hist.record(result_dict([setup_dict()], screen="nifty500"))
    hist.record(result_dict([setup_dict()], screen="niftysmallcap250"))
    assert len(hist.scans()) == 2


def test_screens_are_listed_most_recently_scanned_first(hist):
    """What the picker offers, and what everything else defaults to."""
    hist.record(result_dict([setup_dict()], screen="nifty500"))
    hist.record(result_dict([setup_dict(date="2026-01-02")], screen="nifty50"))
    hist.record(result_dict([setup_dict(date="2026-01-03")], screen="nifty500"))
    assert [s["screen"] for s in hist.screens()] == ["nifty500", "nifty50"]
    assert hist.screens()[0]["scans"] == 2
    assert hist.default_screen() == "nifty500"


def test_counts_can_be_scoped_to_one_screen(hist):
    """A screen-filtered table over archive-wide totals reads as a bug in the
    filter."""
    rowid = hist.record(result_dict([setup_dict("AAA")], screen="nifty500"))
    hist.save_marks(hist.setups(scan_rowid=rowid)[0].id,
                    {20: {"mark_date": "2026-02-01", "close": 110.0,
                          "ret_pct": 10.0, "mfe_pct": 11.0, "mae_pct": -1.0,
                          "r_multiple": 1.0, "stopped": False}}, None)
    hist.record(result_dict([setup_dict("BBB"), setup_dict("CCC")],
                            screen="nifty50"))
    assert hist.counts()["setups"] == 3
    narrow = hist.counts(screen="nifty50")
    assert (narrow["scans"], narrow["setups"], narrow["marks"]) == (1, 2, 0)
    assert hist.counts(screen="nifty500")["marks"] == 1


def test_every_ranking_mode_survives_the_round_trip(hist):
    """The positions of modes that were not active are what settle the
    ranking question later. Losing them makes the archive unable to answer
    the one thing it exists for."""
    hist.record(result_dict([setup_dict(
        rank_positions={"points": 1, "composite": 7, "quality": 3, "rs": 12})]))
    s = hist.setups()[0]
    assert s.ranks == {"points": 1, "composite": 7, "quality": 3, "rs": 12}


def test_pruning_keeps_setups_and_drops_only_the_blob(hist):
    for day in range(1, 6):
        hist.record(result_dict([setup_dict(date=f"2026-01-0{day}")],
                                screen=f"s{day}"))
    hist.prune(keep_full=2)
    scans = hist.scans()
    assert [s.has_result for s in scans] == [True, True, False, False, False]
    assert hist.result(scans[-1].id) is None
    # The analysis reads setups, not blobs; those must be untouched.
    assert len(hist.setups()) == 5


def test_deleting_a_scan_takes_its_setups_with_it(hist):
    rowid = hist.record(result_dict([setup_dict()]))
    hist.delete(rowid)
    assert hist.setups() == []


# ---------------------------------------------------------------------------
# Forward marking
# ---------------------------------------------------------------------------

def marked(hist, df, **kw):
    hist.record(result_dict([setup_dict(**kw)]))
    return marks_for(hist.setups()[0], df, DEFAULT_HORIZONS)


def test_return_is_measured_from_the_scan_bar_close(hist):
    df = bars([100.0] + [110.0] * 25)
    found, _ = marked(hist, df, close=100.0, date="2026-01-01")
    assert found[5]["ret_pct"] == 10.0
    assert found[20]["ret_pct"] == 10.0


def test_the_scan_bar_contributes_no_favourable_excursion(hist):
    """Its high printed alongside the close the setup was measured on.

    Counting it lets a setup book an excursion no position could have been
    open for — the same reason `exits.stop_state` exempts the entry bar. If
    this fails, every MFE in the archive is inflated by the scan bar's range.
    """
    closes = [100.0] + [100.0] * 25
    highs = [200.0] + [101.0] * 25          # a huge spike, on the scan bar only
    found, _ = marked(hist, bars(closes, highs=highs), close=100.0)
    assert found[5]["mfe_pct"] == 1.0


def test_the_scan_bar_cannot_stop_the_shadow_trade_out(hist):
    """The other half of the same exemption.

    A stop sitting inside the scan bar's own range is not a stop-out; the
    position did not exist yet. Without this, any setup whose 2xATR stop falls
    within the naming bar's low records -1R on day zero.
    """
    lows = [80.0] + [99.0] * 25             # only the scan bar breaks the stop
    found, _ = marked(hist, bars([100.0] * 26, lows=lows), close=100.0, stop=90.0)
    assert found[5]["stopped"] is False
    assert found[5]["r_multiple"] == 0.0


def test_a_stop_touched_inside_the_horizon_settles_at_minus_one_r(hist):
    """The trade was over when the stop was hit, whatever the price did after.

    Reporting the terminal close as the R multiple would credit the shadow
    trade with a recovery it was not in for.
    """
    closes = [100.0] + [95.0] * 3 + [130.0] * 22
    lows = [99.9] + [89.0] * 3 + [129.0] * 22
    found, _ = marked(hist, bars(closes, lows=lows), close=100.0, stop=90.0)
    assert found[20]["stopped"] is True
    assert found[20]["r_multiple"] == -1.0
    # The raw return still describes the name, which rose.
    assert found[20]["ret_pct"] == 30.0


def test_r_multiple_is_in_units_of_the_risk_the_scan_proposed(hist):
    df = bars([100.0] + [120.0] * 25)
    found, _ = marked(hist, df, close=100.0, stop=90.0)
    assert found[5]["r_multiple"] == 2.0     # +20 on 10 of risk


def test_a_split_after_the_scan_does_not_manufacture_a_loss(hist):
    """Bars come back split-adjusted; the archived price does not.

    A 1:5 split makes the stored reference price five times the series. If the
    return were computed against the stored price every pre-split setup would
    record roughly -80%, and the archive would quietly conclude the scanner
    picks disasters.
    """
    # Recorded at 500 with a 450 stop pre-split; today's adjusted series runs
    # at 100, so the stop scales to 90 and the risk stays 10% of price.
    df = bars([100.0] + [110.0] * 25)
    found, _ = marked(hist, df, close=500.0, stop=450.0)
    assert found[5]["ret_pct"] == 10.0
    assert found[5]["r_multiple"] == 1.0


def test_horizons_beyond_the_available_bars_are_left_unmarked(hist):
    """A setup keeps its short horizons and stays in the queue for the rest.

    Marking it complete early would freeze a 20-session figure computed from
    six sessions of data.
    """
    found, last = marked(hist, bars([100.0] + [105.0] * 8), close=100.0)
    assert set(found) == {5}
    assert last is None


def test_a_setup_is_final_only_once_every_horizon_printed(hist):
    found, last = marked(hist, bars([100.0] + [105.0] * 25), close=100.0)
    assert set(found) == set(DEFAULT_HORIZONS)
    assert last is not None


def test_a_missing_scan_session_is_skipped_not_guessed(hist):
    """No bar on the scan date means no mark.

    Falling back to a neighbouring bar would shift every horizon by one
    without saying so — a quiet corruption is worse than a lost observation.
    """
    df = bars([100.0] * 30, start="2026-03-02")
    found, last = marked(hist, df, close=100.0, date="2026-01-01")
    assert found == {}
    assert last is None


def test_marked_setups_leave_the_pending_queue(hist):
    hist.record(result_dict([setup_dict()]))
    s = hist.setups()[0]
    found, last = marks_for(s, bars([100.0] + [105.0] * 25), DEFAULT_HORIZONS)
    hist.save_marks(s.id, found, last)
    assert hist.counts()["pending"] == 0
    assert hist.unmarked(max_horizon=20) == []


def test_an_incomplete_setup_stays_pending(hist):
    hist.record(result_dict([setup_dict()]))
    s = hist.setups()[0]
    found, last = marks_for(s, bars([100.0] + [105.0] * 8), DEFAULT_HORIZONS)
    hist.save_marks(s.id, found, last)
    assert hist.counts()["pending"] == 1


# ---------------------------------------------------------------------------
# Comparison
# ---------------------------------------------------------------------------

def test_diff_separates_new_dropped_and_held(hist):
    hist.record(result_dict([setup_dict("AAA"), setup_dict("BBB")]))
    hist.record(result_dict([setup_dict("BBB", date="2026-01-02"),
                             setup_dict("CCC", date="2026-01-02")]))
    d = compare.diff(hist, hist.latest().id)
    assert [r["symbol"] for r in d["new"]] == ["CCC"]
    assert [r["symbol"] for r in d["dropped"]] == ["AAA"]
    assert [r["symbol"] for r in d["held"]] == ["BBB"]


def test_diff_flags_a_b_setup_that_became_an_a_setup(hist):
    """The most actionable thing a comparison can surface, and invisible in
    either scan on its own."""
    hist.record(result_dict([setup_dict("AAA", setup="B")]))
    hist.record(result_dict([setup_dict("AAA", setup="A", date="2026-01-02")]))
    d = compare.diff(hist, hist.latest().id)
    assert [r["symbol"] for r in d["upgraded"]] == ["AAA"]
    assert d["downgraded"] == []


def test_the_earliest_scan_has_nothing_to_compare_against(hist):
    rowid = hist.record(result_dict([setup_dict()]))
    d = compare.diff(hist, rowid)
    assert d["previous"] is None
    assert [r["symbol"] for r in d["new"]] == ["TEST"]


def test_a_streak_counts_consecutive_appearances_from_the_newest_scan(hist):
    for day in (1, 2, 5):
        hist.record(result_dict([setup_dict("HELD", date=f"2026-01-0{day}"),
                                 setup_dict(f"ONE{day}", date=f"2026-01-0{day}")]))
    rows = {r["symbol"]: r for r in compare.streaks(hist)}
    assert rows["HELD"]["streak"] == 3
    assert rows["HELD"]["appearances"] == 3
    assert rows["ONE5"]["streak"] == 1


def test_a_streak_counts_one_screen_and_not_two(hist):
    """A session both screens were run on is one session, not two.

    Nifty 50 sits inside Nifty 500, so a name in both is archived twice for
    the same close. Pooling counted that as two consecutive appearances and
    reported a run of 3 over two sessions — staying power the name never had.
    """
    for screen in ("nifty500", "nifty50"):
        hist.record(result_dict([setup_dict("HELD")], screen=screen))
    hist.record(result_dict([setup_dict("HELD", date="2026-01-02")],
                            screen="nifty500"))
    rows = {r["symbol"]: r for r in compare.streaks(hist)}
    assert rows["HELD"]["streak"] == 2
    assert rows["HELD"]["of_scans"] == 2


def test_a_streak_falls_back_to_the_newest_screen(hist):
    """With no screen named, the one most recently scanned is the subject —
    otherwise the table silently answers about a screen nobody chose."""
    hist.record(result_dict([setup_dict("WIDE")], screen="nifty500"))
    hist.record(result_dict([setup_dict("NARROW", date="2026-01-02")],
                            screen="nifty50"))
    assert [r["symbol"] for r in compare.streaks(hist)] == ["NARROW"]


def test_a_gap_ends_the_streak(hist):
    """A name absent from the newest scan has a run of zero, however long its
    earlier run was — otherwise the archive reports staying power a name no
    longer has."""
    hist.record(result_dict([setup_dict("GONE", date="2026-01-01")]))
    hist.record(result_dict([setup_dict("HERE", date="2026-01-02")]))
    rows = {r["symbol"]: r for r in compare.streaks(hist)}
    assert "GONE" not in rows
    assert rows["HERE"]["streak"] == 1


def test_regime_series_has_one_point_per_session_across_screens(hist):
    """Layer 0 does not vary by screen, so scanning three screens on one day
    is one point on the timeline, not three."""
    for screen in ("a", "b", "c"):
        hist.record(result_dict([setup_dict()], screen=screen))
    hist.record(result_dict([setup_dict(date="2026-01-02")], screen="a",
                            regime="half_risk"))
    series = compare.regime_series(hist)
    assert [p["date"] for p in series] == ["2026-01-01", "2026-01-02"]
    assert [p["regime"] for p in series] == ["full_risk", "half_risk"]


# ---------------------------------------------------------------------------
# Analytics
# ---------------------------------------------------------------------------

def fill(hist, n, setup="A", ret=10.0, mode_rank=1, date_from=1):
    """Record n setups on distinct dates and mark them all at every horizon.

    All on one screen: the analytics read one screen at a time, so a fixture
    spread over n of them measures nothing.
    """
    for i in range(n):
        day = date_from + i
        d = f"2026-{1 + day // 28:02d}-{1 + day % 28:02d}"
        rowid = hist.record(result_dict(
            [setup_dict(f"S{setup}{i}", setup=setup, date=d,
                        rank_positions={"points": mode_rank, "quality": 50})]))
        s = hist.setups(scan_rowid=rowid)[0]
        hist.save_marks(s.id, {h: {"mark_date": d, "close": 100 * (1 + ret / 100),
                                   "ret_pct": ret, "mfe_pct": ret + 1,
                                   "mae_pct": -1.0, "r_multiple": ret / 10,
                                   "stopped": False}
                               for h in DEFAULT_HORIZONS}, d)


def test_analytics_refuses_to_conclude_from_a_small_sample(hist):
    """Reporting a win rate off five setups without saying so is the main way
    an archive misleads the person keeping it."""
    fill(hist, 5)
    a = analyse(hist, horizon=20)
    assert a["ready"] is False
    assert any("noise" in n for n in a["notes"])


def test_analytics_reports_nothing_before_anything_is_marked(hist):
    hist.record(result_dict([setup_dict()]))
    a = analyse(hist, horizon=20)
    assert a["n"] == 0
    assert a["overall"] == {"n": 0}
    assert a["notes"]


def test_the_ranking_verdict_needs_both_bands_populated(hist):
    """A mode whose tail is empty has not been tested against anything."""
    fill(hist, 40, mode_rank=1)
    a = analyse(hist, horizon=20)
    assert a["ranking_verdict"]["leader"] is None


def test_the_ranking_verdict_picks_the_mode_with_the_widest_spread(hist):
    """The mode whose top ten beat its own tail by the most, not the one whose
    top ten simply returned the most — the modes rank the same pool, so a
    mode that looks good only because the month was good has shown nothing."""
    # points ranks the winners first; quality ranks them last. Both bands need
    # to clear MIN_SAMPLE or the verdict correctly declines to call it.
    for i in range(80):
        d = f"2026-{1 + i // 28:02d}-{1 + i % 28:02d}"
        winner = i < 40
        rowid = hist.record(result_dict(
            [setup_dict(f"S{i}", date=d,
                        rank_positions={"points": 1 if winner else 99,
                                        "quality": 99 if winner else 1})]))
        s = hist.setups(scan_rowid=rowid)[0]
        ret = 20.0 if winner else -5.0
        hist.save_marks(s.id, {h: {"mark_date": d, "close": 100 + ret,
                                   "ret_pct": ret, "mfe_pct": ret, "mae_pct": 0.0,
                                   "r_multiple": ret / 10, "stopped": False}
                               for h in DEFAULT_HORIZONS}, d)
    a = analyse(hist, horizon=20)
    assert a["ranking_verdict"]["leader"] == "points"
    assert a["by_rank"]["points"]["top_10"]["avg_ret_pct"] == 20.0
    assert a["by_rank"]["quality"]["top_10"]["avg_ret_pct"] == -5.0


def test_analytics_splits_a_setups_from_b_setups(hist):
    fill(hist, 35, setup="A", ret=12.0)
    fill(hist, 35, setup="B", ret=4.0, date_from=100)
    a = analyse(hist, horizon=20)
    assert a["by_setup"]["A"]["avg_ret_pct"] == 12.0
    assert a["by_setup"]["B"]["avg_ret_pct"] == 4.0
    assert any("A-setups led B-setups" in n for n in a["notes"])


def test_analytics_flags_a_gate_that_is_not_earning_its_priority(hist):
    """A-setups outrank B-setups unconditionally. If the evidence stops
    supporting that, the archive has to say so — that is the entire point of
    keeping it."""
    fill(hist, 35, setup="A", ret=2.0)
    fill(hist, 35, setup="B", ret=9.0, date_from=100)
    a = analyse(hist, horizon=20)
    assert any("not earning that" in n for n in a["notes"])


def test_shadow_performance_measures_one_screen(hist):
    """The screens overlap, so pooling them counts a name twice.

    Every Nifty 50 constituent is in Nifty 500. A day both were scanned files
    the same symbol, bar and forward return under each, and both copies land
    in whichever split that name belongs to — the sample grows while the
    evidence does not.
    """
    for screen in ("nifty500", "nifty50"):
        rowid = hist.record(result_dict([setup_dict("DUP")], screen=screen))
        hist.save_marks(hist.setups(scan_rowid=rowid)[0].id,
                        {20: {"mark_date": "2026-02-01", "close": 110.0,
                              "ret_pct": 10.0, "mfe_pct": 11.0, "mae_pct": -1.0,
                              "r_multiple": 1.0, "stopped": False}}, None)
    assert analyse(hist, horizon=20, screen="nifty500")["n"] == 1
    assert analyse(hist, horizon=20)["n"] == 1


def test_analytics_names_the_screen_it_fell_back_to(hist):
    """The caller has to be able to label the numbers it gets back."""
    hist.record(result_dict([setup_dict()], screen="nifty500"))
    hist.record(result_dict([setup_dict(date="2026-01-02")], screen="nifty50"))
    assert analyse(hist, horizon=20)["screen"] == "nifty50"


def test_horizons_are_reported_independently(hist):
    hist.record(result_dict([setup_dict()]))
    s = hist.setups()[0]
    hist.save_marks(s.id, {5: {"mark_date": "2026-01-08", "close": 105.0,
                               "ret_pct": 5.0, "mfe_pct": 6.0, "mae_pct": -1.0,
                               "r_multiple": 0.5, "stopped": False}}, None)
    assert analyse(hist, horizon=5)["n"] == 1
    assert analyse(hist, horizon=20)["n"] == 0
