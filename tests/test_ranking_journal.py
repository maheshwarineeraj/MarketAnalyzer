"""Tests for the ranking engine and the trade journal."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from analyzer.swing import ranking
from analyzer.core.config import load_config
from analyzer.swing.evaluate import evaluate
from analyzer.journal import (Journal, JournalError, Trade, analyse,
                               from_scan)
from test_framework import snap


@pytest.fixture(scope="module")
def cfg():
    return load_config()


@pytest.fixture
def jr(tmp_path):
    return Journal(tmp_path / "j.db")


def ev(cfg, **kw):
    e = evaluate(snap(**kw), nifty_ret=2.0, cfg=cfg)
    e.risk = {"tradeable": True}
    return e


# ---------------------------------------------------------------------------
# Ranking
# ---------------------------------------------------------------------------

def test_rs_curve_keeps_separating_past_the_quality_score_cap(cfg):
    """The quality score saturates at 15% RS; the ranking curve must not.

    On a live scan 36% of survivors sat above that cap spanning +15% to +104%,
    all scoring identically on the component that drives most of the framework.
    """
    scale = cfg["ranking"]["composite"]["rs_scale"]
    full = cfg["ranking"]["composite"]["rs_full_marks"]
    vals = [ranking._rs_component(x, scale, full) for x in (5, 15, 30, 50, 60)]
    assert vals == sorted(vals), "RS component must be monotonic"
    assert len(set(vals)) == len(vals), "RS component must not saturate early"
    # Diminishing returns: the first 15 points of RS are worth more than the last 15.
    assert (vals[1] - vals[0]) > (vals[4] - vals[3])
    # Saturates only at the configured ceiling.
    assert ranking._rs_component(200, scale, full) == pytest.approx(1.0)


def test_rs_component_ignores_negative_rs(cfg):
    assert ranking._rs_component(-5, 10, 60) == 0.0


def test_entry_location_prefers_the_ideal_band(cfg):
    ideal = ranking._location_component(1.0, cfg)
    ok = ranking._location_component(5.0, cfg)
    border = ranking._location_component(7.5, cfg)
    assert ideal == 1.0 > ok > border > 0
    assert ranking._location_component(9.0, cfg) == 0.0


def test_falling_adx_ranks_below_rising(cfg):
    rising = ranking._confirmation_component(ev(cfg, adx=35, adx_prev=30), cfg)
    falling = ranking._confirmation_component(ev(cfg, adx=35, adx_prev=42), cfg)
    assert falling < rising, "a decaying trend must rank below a building one"


def test_annotate_assigns_every_mode_and_a_rank(cfg):
    evs = [ev(cfg, ret_3m=r) for r in (30.0, 10.0, 50.0)]
    ranking.annotate(evs, cfg)
    for e in evs:
        assert set(e.ranks) == set(ranking.MODES)
        assert set(e.rank_positions) == set(ranking.MODES)
        assert e.rank_mode == cfg["ranking"]["mode"]
    # Ranks are 1..n with no gaps or ties.
    assert sorted(e.rank_positions["rs"] for e in evs) == [1, 2, 3]
    # Highest RS takes rank 1 under the rs mode.
    best = max(evs, key=lambda e: e.rs)
    assert best.rank_positions["rs"] == 1


def test_ranking_separates_where_the_quality_score_cannot(cfg):
    """Two names both past the quality score's RS cap must still be ordered.

    This is the concrete reason the quality score is not used as the ranker:
    above rs_full_marks_pct it gives identical marks to +18% and +53% RS.
    """
    strong = ev(cfg, ret_3m=55.0)                      # RS +53
    lesser = ev(cfg, ret_3m=20.0)                      # RS +18
    cap = cfg["scoring"]["rs_full_marks_pct"]
    assert strong.rs > cap and lesser.rs > cap

    # The quality score cannot tell them apart...
    assert strong.check("1").score == lesser.check("1").score

    # ...but the ranking can.
    ranking.annotate([strong, lesser], cfg)
    assert strong.rank_positions["composite"] == 1
    assert strong.ranks["composite"] > lesser.ranks["composite"]


def test_invalid_ranking_mode_is_rejected(cfg):
    import copy
    bad = copy.deepcopy(cfg)
    bad["ranking"]["mode"] = "vibes"
    with pytest.raises(ValueError, match="ranking.mode"):
        ranking.annotate([ev(cfg)], bad)


def test_sort_key_puts_blocked_last_and_never_overrides_rank(cfg):
    a, b = ev(cfg, ret_3m=50.0), ev(cfg, ret_3m=10.0)
    a.risk = {"tradeable": False}
    b.risk = {"tradeable": True}
    ranking.annotate([a, b], cfg)
    assert sorted([a, b], key=ranking.sort_key)[0] is b, "blocked setups sort last"

    a.risk = {"tradeable": True}
    # Provisional-A must not jump the ranking.
    b.provisional_a = True
    assert sorted([a, b], key=ranking.sort_key)[0] is a


# ---------------------------------------------------------------------------
# Journal
# ---------------------------------------------------------------------------

def test_round_trip_and_r_multiple(jr):
    t = Trade(symbol="test", setup="A", entry_date="2026-01-01",
              entry_price=1000, stop_price=940, quantity=166)
    tid = jr.add(t)
    got = jr.get(tid)
    assert got.symbol == "TEST"
    assert got.initial_risk == pytest.approx(60 * 166)
    assert got.is_open

    closed = jr.close(tid, exit_price=1120, exit_date="2026-01-15",
                      exit_reason="3x ATR target")
    assert closed.pnl == pytest.approx(120 * 166)
    # 120 gained against 60 risked = 2R.
    assert closed.r_multiple == pytest.approx(2.0)
    assert closed.days_held == 14
    assert not closed.is_open


def test_stop_above_entry_is_rejected(jr):
    with pytest.raises(JournalError, match="must be below entry"):
        jr.add(Trade(symbol="X", setup="A", entry_date="2026-01-01",
                     entry_price=100, stop_price=110, quantity=10))


def test_cannot_close_twice(jr):
    tid = jr.add(Trade(symbol="X", setup="A", entry_date="2026-01-01",
                       entry_price=100, stop_price=90, quantity=10))
    jr.close(tid, exit_price=110)
    with pytest.raises(JournalError, match="already closed"):
        jr.close(tid, exit_price=120)


def test_open_trades_feed_layer_5(jr):
    jr.add(Trade(symbol="AAA", setup="A", entry_date="2026-01-01",
                 entry_price=100, stop_price=90, quantity=10, sector="Healthcare"))
    tid = jr.add(Trade(symbol="BBB", setup="B", entry_date="2026-01-02",
                       entry_price=200, stop_price=180, quantity=5))
    jr.close(tid, exit_price=210)
    book = jr.open_positions_as_portfolio()
    assert [p["symbol"] for p in book] == ["AAA"], "closed trades must not hold a slot"


def test_from_scan_captures_every_journal_field(cfg):
    """The document lists 23 journal fields; a scan row must fill them."""
    e = ev(cfg)
    ranking.annotate([e], cfg)
    row = e.to_dict()
    row["risk"] = {"sizing": {"entry": 110.0, "stop": 104.0, "atr": 3.0,
                              "quantity": 100}}
    t = from_scan(row, {"vix": 12.5, "label": "Full Risk"})

    for field in ("rs_at_entry", "ema_band_at_entry", "rsi_at_entry",
                  "adx_at_entry", "plus_di_at_entry", "minus_di_at_entry",
                  "macd_line_at_entry", "macd_hist_at_entry", "volume_ratio",
                  "ema_stack", "vix_at_entry", "regime_at_entry",
                  "quality_score", "rank_at_entry"):
        assert getattr(t, field) is not None, f"{field} was not captured"
    # Every ranking mode's position is stored under one JSON column, so adding
    # a mode later needs no schema migration.
    assert set(t.ranks) == set(ranking.MODES)
    assert t.vix_at_entry == 12.5
    assert t.regime_at_entry == "Full Risk"
    assert t.ema_stack == "clean"


def test_from_scan_respects_the_actual_fill(cfg):
    e = ev(cfg)
    ranking.annotate([e], cfg)
    row = e.to_dict()
    row["risk"] = {"sizing": {"entry": 110.0, "stop": 104.0, "atr": 3.0,
                              "quantity": 100}}
    t = from_scan(row, {}, entry_price=112.5, quantity=80)
    assert t.entry_price == 112.5 and t.quantity == 80


# ---------------------------------------------------------------------------
# Analytics
# ---------------------------------------------------------------------------

def _seed(jr, specs):
    """specs: list of (setup, r_multiple, extra_fields)."""
    for i, (setup, r, extra) in enumerate(specs):
        entry, stop = 1000.0, 900.0
        t = Trade(symbol=f"S{i}", setup=setup, entry_date="2026-01-01",
                  entry_price=entry, stop_price=stop, quantity=10, **extra)
        tid = jr.add(t)
        jr.close(tid, exit_price=entry + r * (entry - stop),
                 exit_date="2026-01-20", exit_reason="stop hit" if r < 0 else "3x ATR target")


def test_analyse_is_honest_about_sample_size(jr):
    _seed(jr, [("A", 2.0, {})] * 3)
    a = analyse(jr)
    assert a["closed_count"] == 3
    assert not a["ready"]
    assert any("noise at this sample size" in n for n in a["notes"])


def test_analyse_splits_by_setup_and_computes_r(jr):
    _seed(jr, [("A", 2.0, {}), ("A", -1.0, {}), ("A", 1.0, {}),
               ("B", -1.0, {}), ("B", -1.0, {})])
    a = analyse(jr)
    assert a["by_setup"]["A"]["n"] == 3
    assert a["by_setup"]["A"]["avg_r"] == pytest.approx(2 / 3, abs=0.01)
    assert a["by_setup"]["B"]["avg_r"] == pytest.approx(-1.0)
    assert a["overall"]["total_r"] == pytest.approx(0.0)


def test_analyse_finds_which_signal_predicted(jr):
    # Trades with ADX >= 25 all win; the rest all lose.
    _seed(jr, [("A", 2.0, {"adx_at_entry": 30}) for _ in range(5)]
              + [("A", -1.0, {"adx_at_entry": 18}) for _ in range(5)])
    a = analyse(jr)
    sp = a["by_signal"]["ADX above 25"]
    assert sp["yes"]["avg_r"] == pytest.approx(2.0)
    assert sp["no"]["avg_r"] == pytest.approx(-1.0)
    assert sp["edge_r"] == pytest.approx(3.0)


def test_analyse_evaluates_each_ranking_mode(jr):
    _seed(jr, [("A", 2.0, {"ranks": {"composite": i, "quality": 50 - i, "rs": 25}})
               for i in range(1, 6)]
              + [("A", -1.0, {"ranks": {"composite": 40 + i, "quality": i, "rs": 25}})
                 for i in range(1, 6)])
    a = analyse(jr)
    # composite put the winners in its top 10; quality put the losers there.
    assert a["by_rank"]["composite"]["top_10"]["avg_r"] == pytest.approx(2.0)
    assert a["by_rank"]["quality"]["top_10"]["avg_r"] == pytest.approx(-1.0)


def test_analyse_flags_a_losing_B_bucket(jr):
    _seed(jr, [("A", 2.0, {})] * 10 + [("B", -1.0, {})] * 10)
    a = analyse(jr)
    assert a["reliable"]
    assert any("costing you" in n for n in a["notes"])


def test_analyse_on_an_empty_journal(jr):
    a = analyse(jr)
    assert a["closed_count"] == 0 and not a["ready"]
    assert a["notes"] and "No closed trades" in a["notes"][0]


# ---------------------------------------------------------------------------
# Points ranking — the 20-point specification
# ---------------------------------------------------------------------------

def test_v3_max_score_is_20(cfg):
    """A setup that is best-in-class on every component scores the full 20."""
    e = ev(cfg, ret_3m=52.0,                      # RS +50 -> 5
           close=100.0, ema20=99.0,               # band +1.0% -> 4
           sma50=94.0, sma200=88.0,               # wide clean stack -> 3
           rsi=55.0,                              # 50-60 -> 2
           adx=30.0, plus_di=32.0, minus_di=12.0, # ADX>25, gap>5 -> 2
           macd_line=2.0, macd_hist=0.5, macd_hist_prev=0.2,  # -> 1
           volume=2.5e6, avg_volume=1e6)          # 2.5x -> 3
    c = ranking.points_breakdown(e, cfg)
    assert c == {"rs": 5, "location": 4, "structure": 3, "rsi": 2, "adx": 2,
                 "macd": 1, "momentum": 5, "volume": 3}
    assert ranking.points_score(e, cfg) == 20.0
    assert ranking.tier(20.0)[0] == "Top tier"


def test_v3_component_bands(cfg):
    def comp(**kw):
        return ranking.points_breakdown(ev(cfg, **kw), cfg)

    # RS bands: >15 -> 5 | 10-15 -> 4 | 5-10 -> 3 | 2-5 -> 2 | 0-2 -> 1.
    # Values sit mid-band so the test does not hinge on boundary handling.
    for rs, pts in ((20.0, 5), (12.0, 4), (7.0, 3), (3.0, 2), (1.0, 1)):
        assert comp(ret_3m=rs + 2.0)["rs"] == pts, f"RS {rs}"
    # Boundaries are inclusive at the lower edge of each band.
    for rs, pts in ((15.0, 5), (10.0, 4), (5.0, 3), (2.0, 2)):
        assert comp(ret_3m=rs + 2.0)["rs"] == pts, f"RS boundary {rs}"

    # Location: lower is better
    for band, pts in ((1.0, 4), (4.0, 3), (5.5, 2), (7.0, 1)):
        assert comp(close=100 * (1 + band / 100), ema20=100.0,
                    sma50=94.0, sma200=88.0)["location"] == pts, f"band {band}"

    # RSI
    for rsi, pts in ((55, 2), (47, 1), (62, 1), (42, 0), (67, 0)):
        assert comp(rsi=rsi, rsi_prev=rsi)["rsi"] == pts, f"RSI {rsi}"

    # ADX / DI
    assert comp(adx=30, plus_di=30, minus_di=10)["adx"] == 2
    assert comp(adx=30, plus_di=22, minus_di=20)["adx"] == 1   # gap under 5
    assert comp(adx=22, plus_di=22, minus_di=20)["adx"] == 1
    assert comp(adx=15, plus_di=22, minus_di=20)["adx"] == 0

    # MACD needs all three: positive line, positive histogram, expanding
    assert comp(macd_line=2, macd_hist=0.5, macd_hist_prev=0.2)["macd"] == 1
    assert comp(macd_line=2, macd_hist=0.5, macd_hist_prev=0.9)["macd"] == 0
    assert comp(macd_line=-2, macd_hist=0.5, macd_hist_prev=0.2)["macd"] == 0

    # Volume
    for ratio, pts in ((2.5, 3), (1.7, 2), (1.2, 1), (0.8, 0)):
        assert comp(volume=ratio * 1e6, avg_volume=1e6)["volume"] == pts


def test_v3_thin_stack_scores_less_than_wide(cfg):
    wide = ranking.points_breakdown(
        ev(cfg, close=100.0, ema20=99.0, sma50=94.0, sma200=88.0), cfg)
    thin = ranking.points_breakdown(
        ev(cfg, close=100.0, ema20=99.0, sma50=98.6, sma200=88.0), cfg)
    recovering = ranking.points_breakdown(
        ev(cfg, close=100.0, ema20=99.0, sma50=101.0, sma200=88.0), cfg)
    assert wide["structure"] == 3
    assert thin["structure"] == 2
    assert recovering["structure"] == 1


def test_tiers(cfg):
    assert ranking.tier(18)[0] == "Top tier"
    assert ranking.tier(16)[0] == "Top tier"
    assert ranking.tier(15)[0] == "Strong"
    assert ranking.tier(12)[0] == "Strong"
    assert ranking.tier(11)[0] == "Acceptable"
    assert ranking.tier(8)[0] == "Acceptable"
    assert ranking.tier(7)[0] == "Skip today"


def _a_and_higher_scoring_b(c):
    """An A-setup that scores LOWER than a B-setup.

    The A gives up volume points; the B gives up its MACD point (fading
    histogram caps it at B) but more than makes it back on volume.
    """
    a = ev(c, volume=1.2e6, avg_volume=1e6)
    b = ev(c, macd_hist=-0.2, macd_hist_prev=0.1,
           volume=2.5e6, avg_volume=1e6)
    assert a.setup == "A" and b.setup == "B"
    assert ranking.points_score(b, c) > ranking.points_score(a, c)
    return a, b


def test_a_setup_outranks_a_higher_scoring_b(cfg):
    """The spec's hard rule: an A at 12 ranks above a B at 15.

    The score ranks WITHIN a classification tier, never across it.
    """
    a, b = _a_and_higher_scoring_b(cfg)
    ranking.annotate([a, b], cfg)
    assert a.ranks["points"] == 18.0 and b.ranks["points"] == 19.0
    assert a.rank == 1 and b.rank == 2, "grade is a hard tier above the score"


def test_grade_tier_can_be_disabled(cfg):
    import copy
    c = copy.deepcopy(cfg)
    c["ranking"]["a_setups_outrank_b"] = False
    a, b = _a_and_higher_scoring_b(c)
    ranking.annotate([a, b], c)
    assert b.rank == 1, "with the tier rule off, the higher score wins"


def test_v3_tiebreakers_in_order(cfg):
    """Equal scores break on RS, then band, then ADX, then market cap."""
    hi_rs = ev(cfg, ret_3m=52.0)
    lo_rs = ev(cfg, ret_3m=20.0)
    ranking.annotate([lo_rs, hi_rs], cfg)
    assert hi_rs.ranks["points"] == lo_rs.ranks["points"], "scores must tie for this test"
    assert hi_rs.rank == 1, "higher RS breaks the tie first"

    # Same RS band, different location.
    near = ev(cfg, ret_3m=22.0, close=100.5, ema20=100.0, sma50=94.0, sma200=88.0)
    far = ev(cfg, ret_3m=22.0, close=102.5, ema20=100.0, sma50=94.0, sma200=88.0)
    ranking.annotate([far, near], cfg)
    if near.ranks["points"] == far.ranks["points"] and near.rs == far.rs:
        assert near.rank == 1, "lower EMA band breaks the tie second"


def test_every_mode_is_recorded_including_v3(cfg):
    evs = [ev(cfg, ret_3m=r) for r in (30.0, 10.0, 50.0)]
    ranking.annotate(evs, cfg)
    for e in evs:
        assert "points" in e.ranks and "points" in e.rank_positions
        assert e.tier
        assert set(e.points_breakdown) >= {"rs", "location", "structure",
                                        "momentum", "volume"}
