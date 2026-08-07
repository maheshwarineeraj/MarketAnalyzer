"""Framework conformance tests.

These cover the paths a single live scan cannot exercise — the regime table has
four branches but any given day only takes one, and Layer 5 enforcement needs a
book with positions in it.

Run:  .venv/bin/python -m pytest tests/ -q
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from analyzer.core import indicators as ind
from analyzer.core.config import load_config
from analyzer.swing.evaluate import (ELIMINATED, HARD_FAIL, PARTIAL, PASS, SETUP_A,
                                SETUP_B, evaluate)
from analyzer.core.indicators import Snapshot
from analyzer.swing.regime import FULL_RISK, HALF_RISK, NO_NEW_LONGS, assess
from analyzer.swing.risk import Portfolio, Position, apply, load_portfolio, size_position


@pytest.fixture(scope="module")
def cfg():
    return load_config()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def series(values, start="2024-01-01"):
    idx = pd.bdate_range(start=start, periods=len(values), tz="Asia/Kolkata")
    return pd.DataFrame({"close": values, "open": values,
                         "high": values, "low": values,
                         "volume": [1e6] * len(values)}, index=idx)


def make_nifty(last: float, ma_level: float, slope: str, n: int = 300,
               period: int = 50, lookback: int = 5):
    """Build a Nifty series with an exactly controlled 50 DMA slope.

    The 50 DMA today minus the 50 DMA `lookback` sessions ago depends only on
    the bars entering and leaving the window:

        ma_now - ma_then = (sum(last `lookback` bars)
                            - sum(the `lookback` bars that dropped out)) / period

    So the series is held flat at `ma_level`, the final close is set to the
    level the test wants, and one of the bars that drops out of the window is
    adjusted to make the difference positive, zero, or negative on purpose.
    """
    base = np.full(n, ma_level, dtype=float)
    base[-1] = last

    entering = base[-lookback:].sum()
    # Index of a bar that is inside the older window but not the newer one.
    drop_idx = -(period + lookback)
    others = base[drop_idx + 1:drop_idx + lookback].sum()

    if slope == "rising":
        leaving = entering - ma_level * 0.02 * period
    elif slope == "falling":
        leaving = entering + ma_level * 0.02 * period
    else:
        leaving = entering                      # exactly flat
    base[drop_idx] = leaving - others

    df = series(base)
    ma = df["close"].rolling(period).mean()
    actual = ma.iloc[-1] - ma.iloc[-1 - lookback]
    expect = {"rising": lambda v: v > 0, "falling": lambda v: v < 0,
              "flat": lambda v: abs(v) < 1e-9}[slope]
    assert expect(actual), f"helper built slope {actual:+.4f} for '{slope}'"
    return df


def make_vix(level: float, direction: str, n: int = 60):
    if direction == "rising":
        vals = np.linspace(level - 3, level, n)
    elif direction == "falling":
        vals = np.linspace(level + 3, level, n)
    else:
        vals = np.full(n, level, dtype=float)
    return series(vals)


def snap(**kw) -> Snapshot:
    """A Snapshot that passes every check, with overrides applied."""
    base = dict(
        symbol="TEST", date=pd.Timestamp("2026-08-06", tz="Asia/Kolkata"),
        close=110.0, prev_close=109.0,
        ema20=108.0, sma50=104.0, sma200=100.0,
        rsi=55.0, rsi_prev=54.0,
        adx=30.0, adx_prev=28.0, plus_di=30.0, minus_di=15.0,
        macd_line=2.0, macd_signal=1.5, macd_hist=0.5, macd_hist_prev=0.3,
        atr=3.0, volume=2e6, avg_volume=1e6, turnover_cr=50.0,
        ret_3m=20.0, bars=500, is_live_bar=False,
    )
    base.update(kw)
    return Snapshot(**base)


# ---------------------------------------------------------------------------
# Indicators — validated against the `ta` package where available
# ---------------------------------------------------------------------------

def test_rsi_matches_textbook_wilder():
    rng = np.random.default_rng(42)
    close = pd.Series(100 + np.cumsum(rng.normal(0, 1, 400)))

    def loop(c, p=14):
        d = c.diff().to_numpy()
        g = np.where(d > 0, d, 0.0)
        l = np.where(d < 0, -d, 0.0)
        out = np.full(len(c), np.nan)
        ag, al = np.nanmean(g[1:p + 1]), np.nanmean(l[1:p + 1])
        out[p] = 100 - 100 / (1 + ag / al) if al else 100
        for i in range(p + 1, len(c)):
            ag = (ag * (p - 1) + g[i]) / p
            al = (al * (p - 1) + l[i]) / p
            out[i] = 100 - 100 / (1 + ag / al) if al else 100
        return pd.Series(out, index=c.index)

    assert abs(ind.rsi(close, 14).iloc[-1] - loop(close).iloc[-1]) < 1e-9


def test_rsi_bounds_and_all_up_series():
    up = pd.Series(np.arange(100, 200, dtype=float))
    r = ind.rsi(up, 14).dropna()
    assert (r <= 100.0 + 1e-9).all() and (r >= 0.0 - 1e-9).all()
    # An unbroken run of up closes is RSI 100, not NaN.
    assert r.iloc[-1] == pytest.approx(100.0)


def test_atr_and_adx_against_ta_if_available():
    ta = pytest.importorskip("ta")
    rng = np.random.default_rng(7)
    close = pd.Series(100 + np.cumsum(rng.normal(0, 1.5, 500)))
    high = close + rng.uniform(0.2, 2.0, 500)
    low = close - rng.uniform(0.2, 2.0, 500)

    mine = ind.atr(high, low, close, 14).iloc[-1]
    theirs = ta.volatility.AverageTrueRange(high, low, close, 14).average_true_range().iloc[-1]
    assert mine == pytest.approx(theirs, rel=1e-6)

    a, p, m = ind.adx(high, low, close, 14)
    t = ta.trend.ADXIndicator(high, low, close, 14)
    assert a.iloc[-1] == pytest.approx(t.adx().iloc[-1], rel=1e-6)
    assert p.iloc[-1] == pytest.approx(t.adx_pos().iloc[-1], rel=1e-6)
    assert m.iloc[-1] == pytest.approx(t.adx_neg().iloc[-1], rel=1e-6)


def test_indicators_blank_warmup():
    close = pd.Series(np.arange(300, dtype=float))
    assert ind.sma(close, 200).iloc[:199].isna().all()
    assert ind.ema(close, 20).iloc[:19].isna().all()
    assert ind.rsi(close, 14).iloc[:13].isna().all()


# ---------------------------------------------------------------------------
# LAYER 0 — the full regime table
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("nifty_pos,ma_slope,vix,vix_dir,expected", [
    # Row 1: above a rising 50 DMA + VIX < 15 -> Full Risk
    ("above", "rising", 12.0, "falling", FULL_RISK),
    ("above", "rising", 12.0, "rising", FULL_RISK),
    # Row 2: above the 50 DMA + VIX 15-20 -> Half Risk
    ("above", "rising", 17.0, "rising", HALF_RISK),
    ("above", "rising", 15.0, "falling", HALF_RISK),
    # Row 3: below the 50 DMA -> No New Longs, whatever VIX does
    ("below", "rising", 12.0, "falling", NO_NEW_LONGS),
    ("below", "falling", 25.0, "rising", NO_NEW_LONGS),
    # Row 3: VIX above 20 and rising -> No New Longs
    ("above", "rising", 25.0, "rising", NO_NEW_LONGS),
    # Row 4: VIX above 20 but falling + rising 50 DMA -> Half Risk
    ("above", "rising", 25.0, "falling", HALF_RISK),
    # Row 4 needs BOTH conditions: falling VIX but a flat MA does not qualify
    ("above", "flat", 25.0, "falling", NO_NEW_LONGS),
    # Documented gap: above a flat/falling 50 DMA with calm VIX -> Half Risk
    ("above", "flat", 12.0, "falling", HALF_RISK),
    ("above", "falling", 12.0, "falling", HALF_RISK),
])
def test_regime_table(cfg, nifty_pos, ma_slope, vix, vix_dir, expected):
    ma_level = 20000.0
    last = ma_level * (1.03 if nifty_pos == "above" else 0.97)
    nifty = make_nifty(last, ma_level, ma_slope)
    v = make_vix(vix, vix_dir)
    r = assess(nifty, v, cfg)
    assert r.regime == expected, (
        f"nifty={nifty_pos}/{ma_slope} vix={vix}/{vix_dir}: "
        f"got {r.regime}, expected {expected}. Reason: {r.reason}"
    )


def test_regime_caps_match_config(cfg):
    nifty = make_nifty(20600, 20000, "rising")
    r = assess(nifty, make_vix(12, "falling"), cfg)
    assert r.regime == FULL_RISK
    assert r.max_positions == cfg["regime"]["caps"]["FULL_RISK"]["max_positions"]
    assert r.max_total_risk_pct == cfg["regime"]["caps"]["FULL_RISK"]["max_total_risk_pct"]
    assert r.allows_new_entries

    r2 = assess(nifty, make_vix(25, "rising"), cfg)
    assert r2.regime == NO_NEW_LONGS
    assert r2.max_positions == 0
    assert not r2.allows_new_entries


def test_regime_warns_on_mismatched_sessions(cfg):
    nifty = make_nifty(20600, 20000, "rising")
    vix = make_vix(12, "falling")
    vix = vix.iloc[:-3]          # VIX is three sessions stale
    r = assess(nifty, vix, cfg)
    assert any("mixes two sessions" in w for w in r.warnings)


# ---------------------------------------------------------------------------
# LAYERS 1-4
# ---------------------------------------------------------------------------

def test_clean_setup_is_an_A(cfg):
    ev = evaluate(snap(), nifty_ret=2.0, cfg=cfg)
    assert ev.setup == SETUP_A, ev.eliminated_by
    assert ev.soft_conditions == 0


def test_negative_rs_hard_eliminates(cfg):
    ev = evaluate(snap(ret_3m=1.0), nifty_ret=5.0, cfg=cfg)
    assert ev.setup == ELIMINATED
    assert ev.check("1").state == HARD_FAIL
    assert "Relative strength" in ev.eliminated_by


def test_below_200dma_hard_eliminates(cfg):
    ev = evaluate(snap(close=95.0, sma200=100.0), nifty_ret=2.0, cfg=cfg)
    assert ev.setup == ELIMINATED
    assert ev.check("2A").state == HARD_FAIL


def test_extended_band_hard_eliminates(cfg):
    # 10% above the 20 EMA -> chasing
    ev = evaluate(snap(close=110.0, ema20=100.0, sma50=95.0, sma200=90.0),
                  nifty_ret=2.0, cfg=cfg)
    assert ev.setup == ELIMINATED
    assert ev.check("2B").state == HARD_FAIL


def test_price_below_20ema_hard_eliminates_by_default(cfg):
    """Shipped default is the strict reading of check 2B.

    "Within 8% ABOVE the 20 EMA" is read as requiring price at or above it —
    below the 20 EMA the short-term trend anchor is gone.
    """
    assert cfg["structure"]["band_min"] == 0.0
    ev = evaluate(snap(close=97.0, ema20=100.0, sma50=95.0, sma200=90.0),
                  nifty_ret=2.0, cfg=cfg)
    assert ev.setup == ELIMINATED
    assert ev.check("2B").state == HARD_FAIL


def test_band_min_can_allow_pullbacks_below_the_ema(cfg):
    import copy
    c = copy.deepcopy(cfg)
    c["structure"]["band_min"] = -4.0
    ev = evaluate(snap(close=97.0, ema20=100.0, sma50=95.0, sma200=90.0),
                  nifty_ret=2.0, cfg=c)
    assert ev.check("2B").state == PARTIAL
    assert ev.setup == SETUP_B


def test_band_boundaries(cfg):
    s = cfg["structure"]
    for band, expected in [(1.0, PASS), (s["band_ideal_max"], PASS),
                           (5.0, PASS), (s["band_acceptable_max"], PASS),
                           (7.0, PARTIAL), (s["band_borderline_max"], PARTIAL)]:
        ema20 = 100.0
        ev = evaluate(snap(close=ema20 * (1 + band / 100), ema20=ema20,
                           sma50=95.0, sma200=90.0), nifty_ret=2.0, cfg=cfg)
        assert ev.check("2B").state == expected, f"band {band}% -> {ev.check('2B').state}"


def test_rsi_zones(cfg):
    cases = [(35, "FAIL"), (42, PARTIAL), (50, PASS), (65, PASS),
             (75, HARD_FAIL)]
    for rsi, expected in cases:
        ev = evaluate(snap(rsi=rsi, rsi_prev=rsi), nifty_ret=2.0, cfg=cfg)
        assert ev.check("3A").state == expected, f"RSI {rsi} -> {ev.check('3A').state}"

    # 65-70 is a partial only when RSI is coming down from higher.
    assert evaluate(snap(rsi=67, rsi_prev=72), nifty_ret=2.0, cfg=cfg).check("3A").state == PARTIAL
    assert evaluate(snap(rsi=67, rsi_prev=62), nifty_ret=2.0, cfg=cfg).check("3A").state == "FAIL"


def test_rsi_40_45_counts_only_when_other_signals_are_strong(cfg):
    """Framework 3A: 40-45 is "✓ — only if other signals strong"."""
    # ADX and MACD both full passes -> the recovering RSI counts.
    strong = evaluate(snap(rsi=42.0, rsi_prev=41.0), nifty_ret=2.0, cfg=cfg)
    assert strong.check("3A").state == PARTIAL
    assert "both full passes" in strong.check("3A").detail

    # ADX only partial -> the RSI concession no longer applies.
    weak = evaluate(snap(rsi=42.0, rsi_prev=41.0, adx=22.0), nifty_ret=2.0, cfg=cfg)
    assert weak.check("3B").state == PARTIAL
    assert weak.check("3A").state == "FAIL"
    assert "only if the other signals are strong" in weak.check("3A").detail

    # RSI now fails, but ADX is still partial and MACD passes — two of three
    # hold, so the framework's own rule makes this a B, not an elimination.
    assert weak.setup == SETUP_B
    assert weak.layer3_ok_count == 2

    # Knock out MACD too and only one signal survives -> eliminated.
    dead = evaluate(snap(rsi=42.0, rsi_prev=41.0, adx=22.0,
                         macd_line=2.0, macd_hist=-0.2), nifty_ret=2.0, cfg=cfg)
    assert dead.check("3A").state == "FAIL"
    assert dead.setup == SETUP_B  # MACD line>0/hist<0 is PARTIAL, so 2 still hold

    # Now make MACD fail outright.
    gone = evaluate(snap(rsi=42.0, rsi_prev=41.0, adx=15.0,
                         macd_line=-1.0, macd_hist=0.1, macd_hist_prev=0.3),
                    nifty_ret=2.0, cfg=cfg)
    assert gone.setup == ELIMINATED
    assert "only" in gone.eliminated_by


def test_rsi_45_65_is_unconditional(cfg):
    """The healthy band carries no such condition — only 40-45 does."""
    ev = evaluate(snap(rsi=55.0, adx=22.0), nifty_ret=2.0, cfg=cfg)
    assert ev.check("3A").state == PASS


def test_adx_requires_di_direction(cfg):
    # -DI above +DI fails regardless of ADX strength
    ev = evaluate(snap(adx=40, plus_di=15, minus_di=30), nifty_ret=2.0, cfg=cfg)
    assert ev.check("3B").state == "FAIL"
    # ADX between 20 and 25 with +DI leading is a partial, not a full pass
    ev = evaluate(snap(adx=22), nifty_ret=2.0, cfg=cfg)
    assert ev.check("3B").state == PARTIAL
    # Below 20 there is no trend
    ev = evaluate(snap(adx=15), nifty_ret=2.0, cfg=cfg)
    assert ev.check("3B").state == "FAIL"


def test_macd_states(cfg):
    both_neg = evaluate(snap(macd_line=-1, macd_hist=-0.2), nifty_ret=2.0, cfg=cfg)
    assert both_neg.check("3C").state == HARD_FAIL
    assert both_neg.setup == ELIMINATED

    recovering = evaluate(snap(macd_line=-1, macd_hist=0.3, macd_hist_prev=0.1),
                          nifty_ret=2.0, cfg=cfg)
    assert recovering.check("3C").state == PARTIAL

    stalling = evaluate(snap(macd_line=-1, macd_hist=0.1, macd_hist_prev=0.3),
                        nifty_ret=2.0, cfg=cfg)
    assert stalling.check("3C").state == "FAIL"

    fading = evaluate(snap(macd_line=2, macd_hist=-0.2), nifty_ret=2.0, cfg=cfg)
    assert fading.check("3C").state == PARTIAL


def test_two_of_three_layer3_is_a_B(cfg):
    # ADX fails, RSI and MACD pass -> B, never A
    ev = evaluate(snap(adx=15), nifty_ret=2.0, cfg=cfg)
    assert ev.setup == SETUP_B
    assert ev.layer3_ok_count == 2
    assert any("ADX" in u for u in ev.upgrade_triggers)


def test_one_of_three_layer3_eliminates(cfg):
    ev = evaluate(snap(adx=15, rsi=35, rsi_prev=35), nifty_ret=2.0, cfg=cfg)
    assert ev.setup == ELIMINATED
    assert "only 1 of 3" in ev.eliminated_by


def test_broken_stack_caps_at_B(cfg):
    # 20 EMA below the 50 SMA — recovering, not confirmed
    ev = evaluate(snap(close=110.0, ema20=108.0, sma50=112.0, sma200=100.0),
                  nifty_ret=2.0, cfg=cfg)
    assert ev.setup == SETUP_B
    assert ev.check("2C").state == PARTIAL
    assert any("50 SMA" in u for u in ev.upgrade_triggers)


def test_volume_below_average_blocks_A(cfg):
    ev = evaluate(snap(volume=5e5, avg_volume=1e6), nifty_ret=2.0, cfg=cfg)
    assert ev.setup == SETUP_B
    assert ev.check("VOL").state == "FAIL"


def test_live_bar_marks_provisional_a(cfg):
    ev = evaluate(snap(volume=3e5, avg_volume=1e6, is_live_bar=True),
                  nifty_ret=2.0, cfg=cfg)
    assert ev.setup == SETUP_B
    assert ev.provisional_a
    # The unconfirmed volume check must not count against the setup.
    assert ev.soft_conditions == 0
    assert any("15:30" in w for w in ev.warnings)


def test_soft_condition_limit_can_tighten_B(cfg):
    import copy
    tight = copy.deepcopy(cfg)
    tight["classification"]["max_soft_conditions_for_B"] = 1

    # Two soft conditions: ADX partial + stack partial
    s = snap(adx=22, ema20=108.0, sma50=112.0, sma200=100.0)
    loose_ev = evaluate(s, nifty_ret=2.0, cfg=cfg)
    tight_ev = evaluate(s, nifty_ret=2.0, cfg=tight)
    assert loose_ev.setup == SETUP_B and loose_ev.soft_conditions == 2
    assert tight_ev.setup == ELIMINATED
    assert "conditions short of a full pass" in tight_ev.eliminated_by


def test_score_is_bounded_and_ranks(cfg):
    strong = evaluate(snap(), nifty_ret=2.0, cfg=cfg)
    weaker = evaluate(snap(adx=22, ret_3m=6.0), nifty_ret=2.0, cfg=cfg)
    assert 0 <= weaker.quality_score < strong.quality_score <= 100


# ---------------------------------------------------------------------------
# Extensions — RS quality, fragile checks, ADX trajectory
# ---------------------------------------------------------------------------

def test_return_concentration_isolates_a_spike():
    """Twelve flat weeks plus one +12% week: the week is the whole move."""
    flat = [100.0] * 40
    spike = [100 * 1.023 ** i for i in range(1, 6)]      # ~+12% over 5 sessions
    after = [spike[-1]] * 19
    close = pd.Series(flat + spike + after)
    vol = pd.Series([1e6] * 40 + [5e6] * 5 + [1e6] * 19)

    r = ind.return_concentration(close, vol, lookback=63, window=5)
    assert r["spike_ret"] == pytest.approx(12.0, abs=0.5)
    # Everything outside the spike is flat.
    assert abs(r["ret_3m_ex_spike"]) < 0.01
    assert r["spike_share"] == pytest.approx(100.0, abs=1.0)
    assert r["spike_vol_ratio"] > 3.0


def test_return_concentration_leaves_a_steady_trend_alone():
    """A steady climb: no single week dominates."""
    close = pd.Series([100 * 1.002 ** i for i in range(64)])
    vol = pd.Series([1e6] * 64)
    r = ind.return_concentration(close, vol, lookback=63, window=5)
    # A steady 12.6% climb over 63 sessions; one week is ~1%, so most survives.
    assert r["ret_3m_ex_spike"] > 0
    assert r["spike_share"] < 20.0


def test_spike_filter_is_off_by_default(cfg):
    """The RS-quality check is opt-in. Shipped behaviour is pure framework.

    Every other check tests current state; this one tests provenance. On a
    live scan, eliminating on it removed 40 names that passed every framework
    check — 38 already carried a soft condition the framework had flagged
    anyway, and the other 2 were clean setups. It stays available but off.
    """
    assert cfg["relative_strength"]["spike_filter"]["action"] == "off"
    s = snap(ret_3m=12.0, ret_3m_ex_spike=0.5, spike_ret=11.5,
             spike_share=96.0, spike_vol_ratio=4.2)
    ev = evaluate(s, nifty_ret=2.0, cfg=cfg)
    assert ev.check("1Q") is None
    assert ev.setup == SETUP_A


def test_spike_carried_rs_caps_at_B(cfg):
    import copy
    c = copy.deepcopy(cfg)
    c["relative_strength"]["spike_filter"]["action"] = "flag"
    # Whole 3M move came from one week, on event-like volume.
    s = snap(ret_3m=12.0, ret_3m_ex_spike=0.5, spike_ret=11.5,
             spike_share=96.0, spike_date="2026-06-19", spike_vol_ratio=4.2)
    ev = evaluate(s, nifty_ret=2.0, cfg=c)
    q = ev.check("1Q")
    assert q is not None and q.state == PARTIAL
    assert ev.setup == SETUP_B, "a spike-carried move must not qualify as an A"
    assert "one event" in q.detail


def test_concentrated_move_on_normal_volume_is_not_flagged(cfg):
    """Returns are lumpy. Without outsized volume it is not an event.

    Dropping the best 5 of 63 sessions drags most stocks negative, so the
    return test alone would flag roughly half the market.
    """
    import copy
    c = copy.deepcopy(cfg)
    c["relative_strength"]["spike_filter"]["action"] = "flag"
    s = snap(ret_3m=12.0, ret_3m_ex_spike=0.5, spike_ret=11.5,
             spike_share=96.0, spike_vol_ratio=1.1)
    ev = evaluate(s, nifty_ret=2.0, cfg=c)
    assert ev.check("1Q").state == PASS
    assert "ordinary lumpiness" in ev.check("1Q").detail
    assert ev.setup == SETUP_A


def test_spike_filter_can_eliminate(cfg):
    import copy
    c = copy.deepcopy(cfg)
    c["relative_strength"]["spike_filter"]["action"] = "eliminate"
    s = snap(ret_3m=12.0, ret_3m_ex_spike=0.5, spike_ret=11.5,
             spike_share=96.0, spike_vol_ratio=4.2)
    ev = evaluate(s, nifty_ret=2.0, cfg=c)
    assert ev.setup == ELIMINATED
    assert "RS quality" in ev.eliminated_by


def test_spike_filter_can_be_enabled(cfg):
    import copy
    c = copy.deepcopy(cfg)
    c["relative_strength"]["spike_filter"]["action"] = "off"
    s = snap(ret_3m=12.0, ret_3m_ex_spike=0.5, spike_ret=11.5,
             spike_share=96.0, spike_vol_ratio=4.2)
    ev = evaluate(s, nifty_ret=2.0, cfg=c)
    assert ev.check("1Q") is None
    assert ev.setup == SETUP_A


def test_steady_trend_passes_quality(cfg):
    import copy
    c = copy.deepcopy(cfg)
    c["relative_strength"]["spike_filter"]["action"] = "flag"
    s = snap(ret_3m=12.0, ret_3m_ex_spike=10.0, spike_ret=2.0, spike_share=17.0)
    ev = evaluate(s, nifty_ret=2.0, cfg=c)
    assert ev.check("1Q").state == PASS
    assert ev.setup == SETUP_A


def test_rsi_passing_by_a_hair_is_flagged(cfg):
    """RSI 45.03 and RSI 55 both tick the box; only one is one bad day away."""
    edge = evaluate(snap(rsi=45.03, rsi_prev=52.0), nifty_ret=2.0, cfg=cfg)
    comfy = evaluate(snap(rsi=55.0, rsi_prev=54.0), nifty_ret=2.0, cfg=cfg)

    assert edge.check("3A").state == PASS and comfy.check("3A").state == PASS
    assert edge.check("3A").fragile
    assert not comfy.check("3A").fragile
    assert edge.check("3A").margin == pytest.approx(0.03, abs=0.01)
    assert any("Passing narrowly" in w for w in edge.warnings)
    assert not any("Passing narrowly" in w for w in comfy.warnings)


def test_adx_just_over_threshold_is_flagged(cfg):
    ev = evaluate(snap(adx=25.4, adx_prev=30.0), nifty_ret=2.0, cfg=cfg)
    assert ev.check("3B").state == PASS
    assert ev.check("3B").fragile


def test_adx_trajectory_is_reported(cfg):
    falling = evaluate(snap(adx=37.0, adx_prev=45.0), nifty_ret=2.0, cfg=cfg)
    rising = evaluate(snap(adx=37.0, adx_prev=30.0), nifty_ret=2.0, cfg=cfg)
    assert "decaying" in falling.check("3B").detail
    assert "rising" in rising.check("3B").detail
    # Trajectory is context, not a pass/fail change — the framework tests level.
    assert falling.check("3B").state == PASS == rising.check("3B").state


# ---------------------------------------------------------------------------
# LAYER 5
# ---------------------------------------------------------------------------

def test_sizing_matches_framework_example():
    """The worked example from the framework document.

    Account ₹10 lakh, 1% risk, entry ₹1,000, ATR ₹30 -> stop ₹940,
    ₹60 risk per share, 166 shares.
    """
    r = size_position(entry=1000.0, atr=30.0, account=1_000_000,
                      risk_pct=1.0, stop_multiple=2.0)
    assert r["stop"] == 940.0
    assert r["risk_per_share"] == 60.0
    assert r["quantity"] == 166
    assert r["target_3atr"] == 1090.0
    assert r["breakeven_trigger"] == 1030.0


def test_smallcap_haircut():
    full = size_position(1000.0, 30.0, 1_000_000, 1.0, 2.0, haircut_pct=0)
    cut = size_position(1000.0, 30.0, 1_000_000, 1.0, 2.0, haircut_pct=15)
    assert cut["quantity"] == int(full["quantity"] * 0.85)


class _Regime:
    def __init__(self, max_positions=5, max_total_risk_pct=5.0, allows=True,
                 label="Full Risk", size_multiplier=1.0):
        self.max_positions = max_positions
        self.max_total_risk_pct = max_total_risk_pct
        self.allows_new_entries = allows
        self.label = label
        self.size_multiplier = size_multiplier


def test_half_risk_halves_position_size(cfg):
    """Framework VIX table: Half Risk means "half position sizes".

    Capping only the aggregate is not enough — a single A-setup would still
    take full size on a half-risk day.
    """
    ev_full = evaluate(snap(), nifty_ret=2.0, cfg=cfg)
    apply(ev_full, _Regime(5, 5.0, label="Full Risk", size_multiplier=1.0),
          Portfolio(), cfg)
    ev_half = evaluate(snap(), nifty_ret=2.0, cfg=cfg)
    apply(ev_half, _Regime(3, 2.5, label="Half Risk", size_multiplier=0.5),
          Portfolio(), cfg)

    f, h = ev_full.risk["sizing"], ev_half.risk["sizing"]
    assert f["risk_pct"] == 1.0 and h["risk_pct"] == 0.5
    assert h["quantity"] == f["quantity"] // 2
    assert h["capital_at_risk"] == pytest.approx(f["capital_at_risk"] / 2, rel=0.01)
    # An A-setup in Half Risk is sized exactly like a Full Risk B-setup.
    assert h["risk_pct"] == cfg["account"]["risk_per_trade_pct"]["B"]


def test_regime_caps_carry_the_size_multiplier(cfg):
    caps = cfg["regime"]["caps"]
    assert caps["FULL_RISK"]["size_multiplier"] == 1.0
    assert caps["HALF_RISK"]["size_multiplier"] == 0.5

    nifty = make_nifty(20600, 20000, "rising")
    assert assess(nifty, make_vix(12, "falling"), cfg).size_multiplier == 1.0
    assert assess(nifty, make_vix(17, "rising"), cfg).size_multiplier == 0.5


def test_half_risk_can_reject_a_setups_literally(cfg):
    import copy
    c = copy.deepcopy(cfg)
    assert cfg["regime"]["half_risk_rejects_a_setups"] is False
    c["regime"]["half_risk_rejects_a_setups"] = True

    ev = evaluate(snap(), nifty_ret=2.0, cfg=c)
    assert ev.setup == SETUP_A
    apply(ev, _Regime(3, 2.5, label="Half Risk", size_multiplier=0.5), Portfolio(), c)
    assert any("B-setups only" in b for b in ev.risk["blockers"])


def test_5a_position_cap_blocks(cfg):
    pf = Portfolio([Position(f"S{i}", entry_price=100, stop_price=95, quantity=10)
                    for i in range(5)])
    ev = evaluate(snap(), nifty_ret=2.0, cfg=cfg, sector="Healthcare")
    apply(ev, _Regime(max_positions=5), pf, cfg)
    assert not ev.risk["tradeable"]
    assert any(b.startswith("5A") for b in ev.risk["blockers"])


def test_5b_sector_cap_blocks(cfg):
    pf = Portfolio([
        Position("A", entry_price=100, stop_price=95, quantity=10, sector="Capital Goods"),
        Position("B", entry_price=100, stop_price=95, quantity=10, sector="Capital Goods"),
    ])
    ev = evaluate(snap(), nifty_ret=2.0, cfg=cfg, sector="Capital Goods")
    apply(ev, _Regime(), pf, cfg)
    assert any(b.startswith("5B") for b in ev.risk["blockers"])

    ev2 = evaluate(snap(), nifty_ret=2.0, cfg=cfg, sector="Healthcare")
    apply(ev2, _Regime(), pf, cfg)
    assert not any(b.startswith("5B") for b in ev2.risk["blockers"])


def test_5c_earnings_blackout(cfg):
    ev = evaluate(snap(), nifty_ret=2.0, cfg=cfg)
    apply(ev, _Regime(), Portfolio(), cfg, earnings_sessions=1)
    assert any(b.startswith("5C") for b in ev.risk["blockers"])

    ev2 = evaluate(snap(), nifty_ret=2.0, cfg=cfg)
    apply(ev2, _Regime(), Portfolio(), cfg, earnings_sessions=6)
    assert not any(b.startswith("5C") for b in ev2.risk["blockers"])


def test_5e_total_risk_cap(cfg):
    # 5% of a 10 lakh account is ₹50,000. Fill it with ₹49,000 of open risk.
    pf = Portfolio([Position("X", entry_price=1000, stop_price=902, quantity=500)])
    assert pf.total_risk == 49000
    ev = evaluate(snap(), nifty_ret=2.0, cfg=cfg)
    apply(ev, _Regime(max_positions=10), pf, cfg)
    assert any(b.startswith("5E") for b in ev.risk["blockers"])


def test_no_new_longs_blocks_everything(cfg):
    ev = evaluate(snap(), nifty_ret=2.0, cfg=cfg)
    apply(ev, _Regime(max_positions=0, max_total_risk_pct=0.0, allows=False,
                      label="No New Longs"), Portfolio(), cfg)
    assert not ev.risk["tradeable"]
    assert ev.risk["blockers"][0].startswith("Layer 0")


def test_partial_holding_leaves_room_to_add(cfg):
    """Holding a name is a capacity question, not a yes/no gate.

    The risk budget is per NAME, so a small existing position leaves headroom.
    Reporting that as "blocked" hides a position the framework would allow.
    """
    # 10 shares risking ₹5 each = ₹50 against a ₹10,000 budget (1% of ₹10L).
    pf = Portfolio([Position("TEST", entry_price=100, stop_price=95, quantity=10)])
    ev = evaluate(snap(), nifty_ret=2.0, cfg=cfg)
    apply(ev, _Regime(), pf, cfg)

    s = ev.risk["sizing"]
    assert s["held_qty"] == 10
    assert s["held_risk"] == pytest.approx(50.0)
    assert s["remaining_qty"] > 0, "a 10-share position should not exhaust the budget"
    assert s["is_topup"] is True
    assert not any("already" in b.lower() for b in ev.risk["blockers"])
    assert ev.risk["tradeable"]

    check = next(c for c in ev.risk["checks"] if c["id"] == "5F")
    assert check["pass"] and "room for" in check["value"]


def test_full_position_is_blocked(cfg):
    """Once the name's whole risk budget is committed, adding more is refused."""
    ev0 = evaluate(snap(), nifty_ret=2.0, cfg=cfg)
    apply(ev0, _Regime(), Portfolio(), cfg)
    full = ev0.risk["sizing"]["quantity"]
    rps = ev0.risk["sizing"]["risk_per_share"]

    pf = Portfolio([Position("TEST", entry_price=110, stop_price=110 - rps,
                             quantity=full)])
    ev = evaluate(snap(), nifty_ret=2.0, cfg=cfg)
    apply(ev, _Regime(), pf, cfg)

    assert ev.risk["sizing"]["remaining_qty"] == 0
    assert any("full size" in b for b in ev.risk["blockers"])
    assert not ev.risk["tradeable"]


def test_entry_zone_follows_the_2b_band(cfg):
    ev = evaluate(snap(), nifty_ret=2.0, cfg=cfg)
    apply(ev, _Regime(), Portfolio(), cfg)
    z = ev.risk["sizing"]["entry_zone"]
    ema = ev.snapshot.ema20

    assert z["anchor"] == pytest.approx(ema, abs=0.01)
    assert z["ideal_to"] == pytest.approx(
        ema * (1 + cfg["structure"]["band_ideal_max"] / 100), abs=0.01)
    # An A-setup may not exceed the acceptable band; a B may run to borderline.
    assert z["max_pct"] == cfg["structure"]["band_acceptable_max"]
    assert z["floor"] < z["ideal_to"] < z["max"]


def test_exit_ladder_reward_to_risk(cfg):
    """R is the stop distance, so an exit N ATRs up is N / stop_multiple in R."""
    ev = evaluate(snap(), nifty_ret=2.0, cfg=cfg)
    apply(ev, _Regime(), Portfolio(), cfg)
    s = ev.risk["sizing"]
    exits = s["exits"]

    assert [e["atr_multiple"] for e in exits] == [1.0, 2.0, 3.0, 4.0, 6.0]
    mult = s["stop_multiple"]
    for e in exits:
        assert e["r_multiple"] == pytest.approx(e["atr_multiple"] / mult, abs=0.01)
        assert e["price"] == pytest.approx(s["entry"] + e["atr_multiple"] * s["atr"],
                                           abs=0.01)
    # The framework's own 3x ATR target must appear, and match the old field.
    target = next(e for e in exits if e["atr_multiple"] == 3.0)
    assert target["price"] == pytest.approx(s["target_3atr"], abs=0.01)
    # Reward:risk rises monotonically up the ladder.
    rr = [e["r_multiple"] for e in exits]
    assert rr == sorted(rr)


def test_positions_loader_ignores_example_row(tmp_path):
    p = tmp_path / "positions.json"
    p.write_text(json.dumps({"positions": [
        {"symbol": "EXAMPLE", "entry_price": 1000, "stop_price": 940, "quantity": 166},
        {"symbol": "real", "entry_price": 200, "stop_price": 190, "quantity": 50},
    ]}))
    pf = load_portfolio(p)
    assert pf.count == 1
    assert pf.positions[0].symbol == "REAL"
    assert pf.total_risk == 500


def test_positions_loader_flags_bad_stop(tmp_path):
    p = tmp_path / "positions.json"
    p.write_text(json.dumps({"positions": [
        {"symbol": "BAD", "entry_price": 100, "stop_price": 120, "quantity": 10}]}))
    pf = load_portfolio(p)
    assert pf.load_error and "at or above entry" in pf.load_error


def test_missing_positions_file_is_a_flat_book(tmp_path):
    pf = load_portfolio(tmp_path / "nope.json")
    assert pf.count == 0 and pf.load_error is None


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

def test_scoring_weights_sum_to_100(cfg):
    assert sum(cfg["scoring"]["weights"].values()) == 100


def test_bad_config_is_rejected(tmp_path):
    import yaml
    base = load_config()
    base.pop("_project_root", None)
    base["scoring"]["weights"]["rsi"] = 99
    p = tmp_path / "bad.yaml"
    p.write_text(yaml.safe_dump(base))
    with pytest.raises(ValueError, match="must sum to 100"):
        load_config(p)
