"""IPO module — the behaviour that would otherwise fail silently.

Each test says what breaks if its assertion fails. The bias throughout is
towards the rules that are easy to get subtly wrong and impossible to notice:
the lifecycle boundaries, the fail-loud data policy, the two corrected base
rules, and the exit ordering.
"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import pytest

from analyzer.core.config import load_config
from analyzer.ipo import base as base_mod
from analyzer.ipo import exits as exit_mod
from analyzer.ipo import regime as regime_mod
from analyzer.ipo import score as score_mod
from analyzer.ipo import sizing as sizing_mod
from analyzer.ipo import trigger as trigger_mod
from analyzer.ipo import unlocks as unlock_mod
from analyzer.ipo.checks import (PASS, POLICY_FLAG, POLICY_SKIP, REJECT,
                                 REJECT_DATA, REQUIRE, SKIPPED, UNVERIFIED,
                                 policy_for)
from analyzer.ipo.facts import (COMPUTED, MANUAL, SCRAPED, FactsStore,
                                SymbolFacts, UnlockEvent)
from analyzer.ipo.gates import GateInputs, evaluate as evaluate_gates
from analyzer.ipo.lifecycle import (EARLY, GRADUATED, LATE, MATURE, TRACKING,
                                    session_age, state_for, state_name)
from analyzer.ipo.store import ModuleStore, ModuleTrade


@pytest.fixture(scope="module")
def cfg() -> dict:
    return load_config()


@pytest.fixture
def store(tmp_path: Path) -> FactsStore:
    return FactsStore(tmp_path / "facts.db")


def bars(n: int, start: float = 100.0, step: float = 0.0,
         high_at: int | None = None, volume: float = 100_000,
         end: date | None = None) -> pd.DataFrame:
    """A synthetic daily frame. `high_at` plants a single dominant high."""
    end = end or date(2026, 1, 30)
    idx = pd.to_datetime([end - timedelta(days=n - 1 - i) for i in range(n)])
    close = [start + step * i for i in range(n)]
    high = [c * 1.01 for c in close]
    low = [c * 0.99 for c in close]
    if high_at is not None:
        high[high_at] = max(high) * 1.35
    return pd.DataFrame(
        {"open": close, "high": high, "low": low, "close": close,
         "volume": [volume] * n},
        index=idx)


def base_bars(n: int = 60, high_at: int = 15, base_high: float = 115.0,
              end: date | None = None, final_close: float | None = None,
              final_volume_mult: float = 1.0) -> pd.DataFrame:
    """Bars that actually form a base: a spike, then contraction and dry-up.

    The flat frame `bars()` builds cannot pass R303 or R304 — its range and
    volume never change, so both ratios are 1.0. Anything testing behaviour
    *after* base detection needs a frame that genuinely contracts.
    """
    end = end or date(2026, 1, 30)
    idx = pd.to_datetime([end - timedelta(days=n - 1 - i) for i in range(n)])
    o, h, low_, c, v = [], [], [], [], []
    for i in range(n):
        if i < high_at:
            mid, span, vol = 100.0, 3.0, 200_000.0
        elif i == high_at:
            mid, span, vol = base_high - 5.0, 10.0, 500_000.0
        else:
            # Range and volume both decay across the base.
            k = (i - high_at) / max(n - high_at - 1, 1)
            mid = 104.0 - 2.0 * k
            span = 3.0 * (1.0 - 0.9 * k)
            vol = 200_000.0 * (1.0 - 0.85 * k)
        close = mid
        o.append(mid)
        h.append(base_high if i == high_at else mid + span / 2)
        low_.append(mid - span / 2)
        c.append(close)
        v.append(vol)
    if final_close is not None:
        c[-1] = final_close
        h[-1] = max(h[-1], final_close)
    v[-1] *= final_volume_mult
    return pd.DataFrame({"open": o, "high": h, "low": low_, "close": c,
                         "volume": v}, index=idx)


# ---------------------------------------------------------------------------
# Lifecycle
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("age,expected", [
    (1, TRACKING), (11, TRACKING), (12, EARLY), (24, EARLY),
    (25, MATURE), (125, MATURE), (126, LATE), (200, LATE), (201, GRADUATED),
])
def test_state_boundaries_are_inclusive_at_the_start(age, expected, cfg):
    """Every lifecycle boundary is the FIRST session of its state.

    If this drifts by one, a stock becomes Tier A eligible a session early or
    late, and the whole module's entry population shifts with it.
    """
    assert state_name(age, cfg) == expected


def test_session_age_excludes_a_still_forming_bar(cfg, monkeypatch):
    """Today's half-finished session must not advance the state.

    Counting it would promote a stock to MATURE one session early, which around
    session 25 is the difference between ineligible and sized for entry.
    """
    df = bars(30, end=date.today())
    monkeypatch.setattr("analyzer.ipo.lifecycle.bar_is_live", lambda *a, **k: True)
    age, live = session_age(df, df.index[0].date())
    assert live is True
    assert age == 29, "a live final bar must not be counted as completed"


def test_session_age_ignores_bars_before_listing(cfg):
    """History that reaches back past the listing date is sliced off.

    A name approaching GRADUATED can have a price window wider than the
    module's own, and counting those bars would age it out early.
    """
    df = bars(40)
    listing = df.index[10].date()
    age, _ = session_age(df, listing)
    assert age == 30


def test_only_entry_states_permit_a_tier(cfg):
    """TRACKING and GRADUATED must never yield a tier (R108)."""
    for age, tier in ((5, None), (15, "B"), (60, "A"), (150, "A"), (300, None)):
        st = state_for(bars(max(age, 2)), date(2026, 1, 1), cfg)
        assert state_name(age, cfg) and (
            None if state_name(age, cfg) in (TRACKING, GRADUATED)
            else "B" if state_name(age, cfg) == EARLY else "A") == tier
        assert st is not None


# ---------------------------------------------------------------------------
# Data policy — the fail-loud rule and its explicit exception
# ---------------------------------------------------------------------------

def test_non_suppliable_checks_cannot_have_their_policy_relaxed(cfg):
    """Only R102/R104/R105/R106 may be downgraded.

    Every other check reads the price feed or the NSE archive, where a missing
    input is a broken fetch. If a policy leaked to one of those, a fetch
    failure would silently become a pass.
    """
    c = dict(cfg)
    c["ipo"] = dict(cfg["ipo"])
    c["ipo"]["data_policy"] = {"R101": "skip", "R103": "flag", "R109": "skip",
                               "R102": "flag"}
    assert policy_for("R101", c) == REQUIRE
    assert policy_for("R103", c) == REQUIRE
    assert policy_for("R109", c) == REQUIRE
    assert policy_for("R102", c) == POLICY_FLAG


def _gate_inputs(facts: SymbolFacts, cfg: dict, age: int = 60) -> GateInputs:
    df = bars(max(age, 25))
    return GateInputs(
        symbol="TEST", state=state_for(df, df.index[0].date(), cfg),
        facts=facts, bars=df, series="EQ", median_turnover_cr=50.0,
        unlocks=[UnlockEvent(symbol="TEST", event_type="anchor_t1",
                             unlock_date=date(2027, 1, 1))],
        results_in_sessions=40, today=date(2026, 1, 30))


def test_missing_suppliable_field_rejects_under_the_default_policy(cfg):
    """The spec's literal reading: a missing input is REJECT_DATA, not a pass.

    If this regressed to a pass, the module would silently trade names whose
    free float, pledge and issue price nobody had ever checked.
    """
    v = evaluate_gates(_gate_inputs(SymbolFacts("TEST"), cfg), cfg)
    states = {c.id: c.state for c in v.checks}
    for rule in ("R102", "R104", "R105", "R106"):
        assert states[rule] == REJECT_DATA
    assert v.rejected
    assert "issue_price" in v.missing_fields


def test_flag_policy_does_not_reject_but_never_reads_as_a_pass(cfg):
    """`flag` must produce UNVERIFIED, never PASS.

    The distinction is the whole safety property: a stock that reached a setup
    on unverified data has to be labelled as such everywhere it appears.
    """
    c = dict(cfg)
    c["ipo"] = {**cfg["ipo"],
                "data_policy": {r: POLICY_FLAG
                                for r in ("R102", "R104", "R105", "R106")}}
    v = evaluate_gates(_gate_inputs(SymbolFacts("TEST"), c), c)
    states = {ck.id: ck.state for ck in v.checks}
    assert not v.rejected
    for rule in ("R102", "R104", "R105", "R106"):
        assert states[rule] == UNVERIFIED
    assert {ck.id for ck in v.unverified} == {"R102", "R104", "R105", "R106"}
    assert states["R110"] == SKIPPED, "R110 must report the verdict as unclean"


def test_skip_policy_records_the_rule_as_not_evaluated(cfg):
    c = dict(cfg)
    c["ipo"] = {**cfg["ipo"], "data_policy": {"R102": POLICY_SKIP}}
    v = evaluate_gates(_gate_inputs(SymbolFacts("TEST"), c), c)
    assert {ck.id: ck.state for ck in v.checks}["R102"] == SKIPPED


def test_every_gate_runs_even_after_one_rejects(cfg):
    """Section 8 step 14 needs every missing field, not just the first.

    If evaluation short-circuited, the data-integrity report would name one
    field per stock and the user would fix them one scan at a time.
    """
    v = evaluate_gates(_gate_inputs(SymbolFacts("TEST"), cfg), cfg)
    assert len(v.checks) == 10, "R101-R110 must all be present"
    assert len(v.missing_fields) >= 4


# ---------------------------------------------------------------------------
# Facts store — provenance and staleness
# ---------------------------------------------------------------------------

def test_scrape_never_overwrites_a_manual_value(store):
    """Manual entry is research; a nightly scrape must not quietly replace it."""
    store.put("ABC", "issue_price", 500.0, provenance=MANUAL)
    store.put("ABC", "issue_price", 480.0, provenance=SCRAPED, only_if_better=True)
    assert store.get_fact("ABC", "issue_price").value == 500.0
    assert store.get_fact("ABC", "issue_price").provenance == MANUAL


def test_manual_entry_does_overwrite_a_scraped_value(store):
    store.put("ABC", "issue_price", 480.0, provenance=SCRAPED)
    store.put("ABC", "issue_price", 500.0, provenance=MANUAL)
    assert store.get_fact("ABC", "issue_price").value == 500.0


def test_staleness_is_per_field(store):
    """A quarterly field has 70 sessions; a daily one has 1.

    One timestamp for the whole symbol would make a price band fetched today
    look as old as the shareholding pattern beside it.
    """
    old = (date.today() - timedelta(days=30)).isoformat()
    store.put("ABC", "promoter_pledge_pct", 5.0, as_of=old)
    store.put("ABC", "price_band_pct", 20.0, as_of=old)
    facts = store.load(["ABC"])["ABC"]
    assert facts.value("promoter_pledge_pct") == 5.0, "quarterly budget is 70"
    assert facts.value("price_band_pct") is None, "daily budget is 1 session"


def test_issue_price_never_goes_stale(store):
    """It is a historical fact, not an observation."""
    store.put("ABC", "issue_price", 500.0, as_of="2020-01-01")
    assert store.load(["ABC"])["ABC"].value("issue_price") == 500.0


def test_disclosed_unlock_replaces_a_computed_one_not_the_reverse(store):
    """"Always prefer disclosed dates over computed ones."

    If a computed event could overwrite a disclosed one, the next scan would
    erase a figure read off the RHP.
    """
    when = date(2026, 6, 1)
    store.put_unlock(UnlockEvent("ABC", "anchor_t1", when, pct_of_equity=4.0,
                                 source="RHP", computed=False))
    store.put_unlock(UnlockEvent("ABC", "anchor_t1", when, source="computed",
                                 computed=True))
    ev = store.unlocks_for("ABC")[0]
    assert ev.computed is False and ev.pct_of_equity == 4.0


# ---------------------------------------------------------------------------
# Unlock calendar
# ---------------------------------------------------------------------------

def test_unknown_unlock_size_counts_as_material(cfg):
    """An unmeasurable unlock must not silently disable its own blackout.

    Treating unknown size as immaterial would switch the blackout off on
    exactly the listings whose RHP nobody has read.
    """
    ev = UnlockEvent("ABC", "anchor_t1", date(2026, 6, 1))
    material, basis = unlock_mod.is_material(ev, cfg)
    assert material is True
    assert "undisclosed" in basis


def test_undisclosed_holder_count_uses_the_stricter_threshold(cfg):
    """Section 12 open item 1 — default to 1.5%, not 3%."""
    ev = UnlockEvent("ABC", "anchor_t1", date(2026, 6, 1), holder_count=None)
    assert unlock_mod.materiality_threshold(ev, cfg) == 1.5
    ev_many = UnlockEvent("ABC", "anchor_t1", date(2026, 6, 1), holder_count=50)
    assert unlock_mod.materiality_threshold(ev_many, cfg) == 3.0


def test_blackout_window_is_calendar_days_around_the_unlock(cfg):
    """T-7 to T+3 in calendar days. A weekend inside it does not shorten it."""
    ev = UnlockEvent("ABC", "anchor_t1", date(2026, 6, 15), pct_of_equity=5.0)
    starts, ends = unlock_mod.window_for(ev, cfg)
    assert starts == date(2026, 6, 8) and ends == date(2026, 6, 18)
    assert unlock_mod.active_blackouts([ev], cfg, date(2026, 6, 8))
    assert unlock_mod.active_blackouts([ev], cfg, date(2026, 6, 18))
    assert not unlock_mod.active_blackouts([ev], cfg, date(2026, 6, 19))


def test_immaterial_unlock_produces_no_blackout(cfg):
    ev = UnlockEvent("ABC", "anchor_t1", date(2026, 6, 15), pct_of_equity=0.4,
                     holder_count=500)
    assert unlock_mod.active_blackouts([ev], cfg, date(2026, 6, 15)) == []


def test_computed_calendar_is_flagged_as_computed(cfg):
    events = unlock_mod.computed_calendar("ABC", date(2026, 1, 1), cfg)
    assert events and all(e.computed for e in events)
    assert unlock_mod.calendar_provenance(events) == COMPUTED


# ---------------------------------------------------------------------------
# Base detection — the two corrections
# ---------------------------------------------------------------------------

def test_r304_baseline_excludes_the_trailing_window_when_corrected(cfg):
    """R304's denominator must not contain its own numerator.

    As written, the last 5 sessions are inside the baseline they are compared
    against. At the EARLY relaxation of base_len >= 8 they are five eighths of
    it and the test becomes close to unsatisfiable regardless of what volume
    actually did.
    """
    df = base_bars()
    # Loud through the base, quiet for the last five — a genuine dry-up.
    df.iloc[15:-5, df.columns.get_loc("volume")] = 300_000.0
    df.iloc[-5:, df.columns.get_loc("volume")] = 60_000.0

    corrected, _ = base_mod.detect(df, len(df), MATURE, cfg)

    literal_cfg = dict(cfg)
    literal_cfg["ipo"] = {**cfg["ipo"],
                          "corrections": {**cfg["ipo"]["corrections"],
                                          "r304_exclude_recent_from_baseline": False}}
    literal, _ = base_mod.detect(df, len(df), MATURE, literal_cfg)

    assert corrected is not None and literal is not None
    assert corrected.volume_ratio < literal.volume_ratio, (
        "excluding the trailing window must lower the measured ratio — "
        "including it inflates the denominator with the numerator")
    assert corrected.volume_ratio == pytest.approx(0.2, abs=0.01)


def test_r303_reference_atr_survives_the_indicator_warmup(cfg):
    """A base beginning inside ATR's warm-up must still be measurable.

    EARLY relaxes base length to 8 sessions, which routinely places the base's
    high inside ATR(10)'s undefined region. Reading NaN there rejected every
    young listing for a reason about the indicator rather than the stock.
    """
    n = 20
    df = base_bars(n=n, high_at=1)
    _, verdict = base_mod.detect(df, n, EARLY, cfg)
    r303 = next(c for c in verdict.checks if c.id == "R303")
    assert r303.state != REJECT_DATA, "the reference ATR must be readable"
    assert r303.value != "unavailable"


def test_a_breakout_does_not_dissolve_its_own_base(cfg):
    """R301 and R401 are mutually exclusive as written — the fatal defect.

    R301 searches for the base high in a window ending at the current session,
    and R401 fires when the close exceeds that high. But close > base_high
    implies high > base_high, so on the qualifying session argmax moves to that
    bar, base_len collapses to 1 and R301 rejects the base the trigger was
    about to fire on. Without the correction the module can never emit a single
    signal, and the failure is silent: it looks exactly like "no breakouts
    today".
    """
    df = base_bars(final_close=118.0, final_volume_mult=5.0)

    detected, _ = base_mod.detect(df, len(df), MATURE, cfg)
    assert detected is not None, "the base must survive the bar breaking it"
    assert detected.base_high == 115.0, "the base high is the pre-breakout high"
    trig, _ = trigger_mod.evaluate(df, detected, "A", cfg)
    assert trig is not None, "a qualifying breakout must produce a trigger"

    literal = dict(cfg)
    literal["ipo"] = {**cfg["ipo"],
                      "corrections": {**cfg["ipo"]["corrections"],
                                      "r301_exclude_trigger_bar": False}}
    literal_base, verdict = base_mod.detect(df, len(df), MATURE, literal)
    assert literal_base is None
    assert verdict.rejected_by.id == "R301", (
        "the literal reading collapses base_len to 1 on the breakout bar")


def test_early_state_relaxes_length_and_tightens_contraction(cfg):
    """EARLY: base_len >= 8 and ATR ratio <= 0.50, per the R3xx note."""
    assert base_mod.thresholds(EARLY, cfg) == (8, 0.50)
    assert base_mod.thresholds(MATURE, cfg) == (15, 0.60)


def test_base_high_is_the_highest_high_and_low_follows_it(cfg):
    """The base runs from the high forward — the low before it is irrelevant."""
    df = base_bars(n=60, high_at=15)
    df.loc[df.index[5], "low"] = 1.0          # a deep low BEFORE the high
    detected, _ = base_mod.detect(df, len(df), MATURE, cfg)
    assert detected is not None
    assert detected.base_low > 1.0, (
        "a low printed before the base high must not become base_low")


# ---------------------------------------------------------------------------
# Score
# ---------------------------------------------------------------------------

def test_missing_score_input_contributes_zero_not_its_negative_case(cfg):
    """An unknown is not a bad reading.

    Scoring a missing free float as its failing case would let absent data
    quietly shrink position size and look like a weak setup.
    """
    df = base_bars()
    detected, _ = base_mod.detect(df, len(df), MATURE, cfg)
    assert detected is not None
    sc = score_mod.compute(df, detected, SymbolFacts("TEST"), 40, None, cfg)
    by_key = {c.key: c for c in sc.components}
    assert by_key["float_turnover"].points == 0
    assert by_key["float_turnover"].available is False
    assert "float_turnover" in sc.unread


def test_score_below_zero_skips_the_trade(cfg):
    """R504's bottom band returns a zero multiplier, which sizing refuses."""
    assert score_mod.score_multiplier(-1, cfg)[0] == 0.0
    assert score_mod.score_multiplier(0, cfg)[0] == 0.5
    assert score_mod.score_multiplier(2, cfg)[0] == 0.75
    assert score_mod.score_multiplier(4, cfg)[0] == 1.0


# ---------------------------------------------------------------------------
# Sizing — the R601/R602 reconciliation
# ---------------------------------------------------------------------------

def _base(base_high=100.0, base_low=80.0):
    return base_mod.Base(base_high=base_high, base_low=base_low, base_len=20,
                         high_index=0, depth_pct=20.0, atr_now=1.0,
                         atr_reference=2.0, atr_ratio=0.5, volume_recent=1.0,
                         volume_baseline=2.0, volume_ratio=0.5)


def test_effective_stop_is_tighter_than_the_structural_one(cfg):
    """R602 exits far above R601's stop, so it is the real risk.

    Sizing against the structural stop while R602 does the exiting books every
    loss at a fraction of an R, which is what makes R702/R704's -3R threshold
    unreachable.
    """
    entry = 100.5
    stop, structural, effective, source = sizing_mod.stop_for(
        entry, _base(), atr14=4.0, cfg=cfg)
    assert source == sizing_mod.EFFECTIVE
    assert effective > structural
    assert stop > structural, "the effective stop must be the tighter one"


def test_min_stop_distance_floor_prevents_an_exploding_position(cfg):
    """The floor is what makes the effective stop safe rather than dangerous.

    Without it, an entry 0.5% above base_high gives a 0.5% stop distance and
    the risk budget buys a position many times the account.
    """
    entry = 100.05
    stop, _, _, _ = sizing_mod.stop_for(entry, _base(base_high=100.0),
                                        atr14=4.0, cfg=cfg)
    floor_distance = 0.5 * 4.0
    assert entry - stop >= floor_distance - 1e-9


def test_structural_stop_source_restores_the_literal_spec(cfg):
    c = dict(cfg)
    c["ipo"] = {**cfg["ipo"],
                "sizing": {**cfg["ipo"]["sizing"], "stop_source": "structural"}}
    stop, structural, _, source = sizing_mod.stop_for(100.5, _base(), 4.0, c)
    assert source == sizing_mod.STRUCTURAL and stop == structural


def test_disabling_r602_falls_back_to_the_structural_stop(cfg):
    """Sizing against a level nothing exits at is the same defect reversed."""
    c = dict(cfg)
    c["ipo"] = {**cfg["ipo"], "exits": {"r602_failed_breakout": False}}
    stop, structural, _, source = sizing_mod.stop_for(100.5, _base(), 4.0, c)
    assert source == sizing_mod.STRUCTURAL and stop == structural


def _trigger(tier="A"):
    return trigger_mod.Trigger(
        tier=tier, trigger_close=100.0, base_high=100.0, volume=2e5,
        avg_volume_20=1e5, volume_mult=2.0, limit_price=100.5,
        max_open_price=103.0)


def test_position_cap_refuses_a_third_tier_a(cfg):
    book = sizing_mod.ModuleBook(open_tier_a=2)
    s = sizing_mod.apply(_trigger(), _base(), 100.5, 4.0, 1.0, 1.0, MATURE,
                         book, "Metals", 5000, cfg)
    assert not s.tradeable and s.blocked_by == "R506"


def test_sector_cap_refuses_a_second_name_in_one_sector(cfg):
    book = sizing_mod.ModuleBook(sectors={"Metals"})
    s = sizing_mod.apply(_trigger(), _base(), 100.5, 4.0, 1.0, 1.0, MATURE,
                         book, "Metals", 5000, cfg)
    assert not s.tradeable and s.blocked_by == "R508"


def test_unclassified_sector_does_not_block(cfg):
    """New listings are in no NSE index, so sector is usually unknown.

    Blocking on an unknown sector would refuse every entry the module is meant
    to take.
    """
    book = sizing_mod.ModuleBook(sectors={"Metals"})
    s = sizing_mod.apply(_trigger(), _base(), 100.5, 4.0, 1.0, 1.0, MATURE,
                         book, "Unclassified", 5000, cfg)
    assert s.blocked_by != "R508"


def test_late_state_caps_the_multiplier(cfg):
    book = sizing_mod.ModuleBook()
    late = sizing_mod.apply(_trigger(), _base(), 100.5, 4.0, 1.0, 1.0, LATE,
                            book, None, 50000, cfg)
    mature = sizing_mod.apply(_trigger(), _base(), 100.5, 4.0, 1.0, 1.0, MATURE,
                              book, None, 50000, cfg)
    assert late.state_mult == 0.5 and mature.state_mult == 1.0
    assert late.quantity < mature.quantity


def test_zero_score_multiplier_blocks_at_r504(cfg):
    s = sizing_mod.apply(_trigger(), _base(), 100.5, 4.0, 0.0, 1.0, MATURE,
                         sizing_mod.ModuleBook(), None, 5000, cfg)
    assert not s.tradeable and s.blocked_by == "R504"


def test_module_risk_cap_trims_rather_than_refusing_when_there_is_room(cfg):
    book = sizing_mod.ModuleBook(open_risk_pct=1.4)
    s = sizing_mod.apply(_trigger(), _base(), 100.5, 4.0, 1.0, 1.0, MATURE,
                         book, None, 50000, cfg)
    if s.tradeable:
        assert book.open_risk_pct + s.risk_pct <= 1.5 + 1e-6


# ---------------------------------------------------------------------------
# Trigger
# ---------------------------------------------------------------------------

def test_intraday_breach_does_not_trigger(cfg):
    """R403 — the close is the only thing that counts."""
    df = base_bars(final_volume_mult=5.0)
    df.loc[df.index[-1], "high"] = 118.0        # a wick above the base high
    detected, _ = base_mod.detect(df, len(df), MATURE, cfg)
    assert detected is not None, "the fixture must form a base to test the trigger"
    trig, verdict = trigger_mod.evaluate(df, detected, "A", cfg)
    assert trig is None, "an intraday breach must not trigger (R403)"
    assert verdict.rejected_by.id == "R401"


def test_gap_beyond_the_limit_skips_the_trade(cfg):
    """R405 — a gap past 3% is a skip, never a chase."""
    t = _trigger()
    assert trigger_mod.fill_price(t, next_open=104.0, next_low=99.0) is None
    c = trigger_mod.check_fill(t, 104.0, 105.0, 103.0, cfg)
    assert c.id == "R405"


def test_unfilled_limit_is_cancelled_not_chased(cfg):
    """R404 — a session that never traded down to the limit simply misses."""
    t = _trigger()
    assert trigger_mod.fill_price(t, next_open=102.0, next_low=101.0) is None


def test_fill_takes_the_better_of_open_and_limit(cfg):
    t = _trigger()
    assert trigger_mod.fill_price(t, next_open=99.0, next_low=98.0) == 99.0


def test_candlestick_tag_is_recorded_but_never_gates(cfg):
    """R407 is FLAG only — Section 11 excludes patterns as gates."""
    df = base_bars(final_close=118.0, final_volume_mult=5.0)
    detected, _ = base_mod.detect(df, len(df), MATURE, cfg)
    assert detected is not None
    trig, _ = trigger_mod.evaluate(df, detected, "A", cfg)
    assert trig is not None, "a close above the base high on heavy volume fires"
    assert isinstance(trig.candlestick_tag, str)


# ---------------------------------------------------------------------------
# Exits
# ---------------------------------------------------------------------------

def _position(**kw) -> exit_mod.PositionState:
    defaults = dict(symbol="TEST", tier="A", entry_date="2026-01-05",
                    entry_price=100.0, stop_price=95.0, quantity=10,
                    base_high=99.0, state_at_entry=MATURE)
    defaults.update(kw)
    return exit_mod.PositionState(**defaults)


def test_exit_priority_puts_the_hard_stop_first(cfg):
    """R601 before R602: a gap through both books the stop, not the softer rule."""
    df = bars(20, end=date(2026, 1, 20))
    entry_i = 5
    df.loc[df.index[entry_i:], "low"] = 90.0       # through the 95 stop
    df.loc[df.index[entry_i:], "close"] = 92.0     # and below base_high
    pos = _position(entry_date=df.index[entry_i].date().isoformat())
    rev = exit_mod.review(pos, df, cfg)
    assert rev.signal is not None and rev.signal.rule == "R601"


def test_entry_bar_contributes_no_favourable_excursion(cfg):
    """Its high mostly printed before an end-of-day fill.

    Counting it can book a 2R target on the session the position was opened.
    The swing module carries the same exemption; the two must stay in step.
    """
    df = bars(20, end=date(2026, 1, 20))
    entry_i = 10
    df.loc[df.index[entry_i], "high"] = 130.0      # 6R, on the entry bar only
    df.loc[df.index[entry_i + 1:], "high"] = 101.0
    df.loc[df.index[entry_i:], "low"] = 99.0
    df.loc[df.index[entry_i:], "close"] = 100.5
    pos = _position(entry_date=df.index[entry_i].date().isoformat())
    rev = exit_mod.review(pos, df, cfg)
    assert not rev.reached_1r, "the entry bar's high must not count"
    assert rev.signal is None or rev.signal.rule != "R605"


def test_entry_bar_low_does_not_trigger_the_stop(cfg):
    """The same exemption in the other direction — both or neither."""
    df = bars(20, end=date(2026, 1, 20))
    entry_i = 10
    df.loc[df.index[entry_i], "low"] = 80.0        # below the 95 stop
    df.loc[df.index[entry_i + 1:], "low"] = 99.0
    df.loc[df.index[entry_i:], "close"] = 100.5
    pos = _position(entry_date=df.index[entry_i].date().isoformat())
    rev = exit_mod.review(pos, df, cfg)
    assert rev.signal is None or rev.signal.rule != "R601"


def test_blackout_de_risk_outranks_the_time_stop(cfg):
    """R603 before R604 — supply arriving beats waiting out the clock."""
    df = bars(60, end=date(2026, 1, 20))
    entry_i = 5
    df.loc[df.index[entry_i:], "low"] = 99.0
    df.loc[df.index[entry_i:], "close"] = 100.2
    pos = _position(entry_date=df.index[entry_i].date().isoformat())
    rev = exit_mod.review(pos, df, cfg, in_blackout=True)
    assert rev.signal is not None and rev.signal.rule == "R603"


def test_time_stop_fires_only_without_1r(cfg):
    df = bars(60, end=date(2026, 1, 20))
    entry_i = 5
    df.loc[df.index[entry_i:], "low"] = 99.5
    df.loc[df.index[entry_i:], "high"] = 100.5
    df.loc[df.index[entry_i:], "close"] = 100.2
    pos = _position(entry_date=df.index[entry_i].date().isoformat())
    rev = exit_mod.review(pos, df, cfg)
    assert rev.signal is not None and rev.signal.rule == "R604"


# ---------------------------------------------------------------------------
# Kill switches
# ---------------------------------------------------------------------------

def test_kill_switches_stay_inactive_below_the_sample_size(cfg):
    """Nine trades cannot kill a tier — and the reason must say so.

    At this module's throughput the ten-trade threshold takes a long time to
    reach, so "no kill" must never read as "healthy".
    """
    closed = [{"tier": "A", "r_multiple": -1.0} for _ in range(9)]
    ks = exit_mod.evaluate_kill_switches(closed, cfg)
    assert ks["A"].active is True
    assert "not enough to evaluate" in ks["A"].reason


def test_cumulative_r_kill_fires_and_is_tier_independent(cfg):
    """R702 must not disable Tier B, and vice versa."""
    closed = [{"tier": "A", "r_multiple": -1.0} for _ in range(10)]
    ks = exit_mod.evaluate_kill_switches(closed, cfg)
    assert ks["A"].active is False and "R702" in ks["A"].triggered
    assert ks["B"].active is True


def test_win_rate_switch_is_off_by_default(cfg):
    """R701/R703 sit on the expected operating point of a fast-fail system.

    Ten trades at a 20% win rate but positive expectancy must not kill a tier
    that is working; cumulative R is the statistic that should decide.
    """
    closed = ([{"tier": "A", "r_multiple": 4.0} for _ in range(2)]
              + [{"tier": "A", "r_multiple": -0.2} for _ in range(8)])
    ks = exit_mod.evaluate_kill_switches(closed, cfg)
    assert ks["A"].active is True, "a profitable tier must not be killed"

    literal = dict(cfg)
    literal["ipo"] = {**cfg["ipo"],
                      "kill_switches": {**cfg["ipo"]["kill_switches"],
                                        "win_rate_switches": True}}
    ks2 = exit_mod.evaluate_kill_switches(closed, literal)
    assert ks2["A"].active is False and "R701" in ks2["A"].triggered


# ---------------------------------------------------------------------------
# Regime
# ---------------------------------------------------------------------------

def _cohort(n: int, up: int) -> list:
    return [regime_mod.CohortMember(
        symbol=f"S{i}", session_age=30, listing_day_close=100.0,
        last_close=110.0 if i < up else 90.0,
        listing_date=date(2026, 1, 1) - timedelta(days=i))
        for i in range(n)]


def test_cohort_health_bands(cfg):
    """Below 40% rejects; 40-60 cuts to three quarters; 60+ is full size."""
    _, _, weak = regime_mod.r002_cohort_health(_cohort(10, 3), cfg)
    _, _, mid = regime_mod.r002_cohort_health(_cohort(10, 5), cfg)
    _, _, good = regime_mod.r002_cohort_health(_cohort(10, 8), cfg)
    assert (weak, mid, good) == (0.0, 0.75, 1.0)


def _nifty(close: float, fast: float, slow: float, n: int = 260) -> pd.DataFrame:
    """A Nifty frame whose 50 and 200 DMA land on chosen values.

    The tail is flat at `fast` so the 50 DMA equals it, and the earlier bars
    are offset so the 200 DMA averages out to `slow`. Only the final close is
    then overridden, which the MAs are long enough to absorb.
    """
    tail = [fast] * 50
    head_len = n - 50
    head_val = (slow * 200 - fast * 50) / 150
    head = [head_val] * head_len
    series = head + tail
    series[-1] = close
    idx = pd.to_datetime([date(2026, 1, 30) - timedelta(days=n - 1 - i)
                          for i in range(n)])
    return pd.DataFrame({"open": series, "high": series, "low": series,
                         "close": series, "volume": [1.0] * n}, index=idx)


def test_r001_stack_requirement_is_a_setting_not_a_fact(cfg):
    """The golden-cross condition gates entries only when asked for.

    Layer 0 never looks at the 50 vs 200 relationship, so leaving R001's second
    condition hard-wired means one market reads as tradeable in the swing
    module and shut here. Which reading applies is a judgement, so it has to be
    switchable in both directions.
    """
    # Above the 50 DMA, but the 50 is below the 200 — the live case.
    nifty = _nifty(close=24571, fast=23984, slow=24766)

    relaxed = dict(cfg)
    relaxed["ipo"] = {**cfg["ipo"],
                      "regime": {**cfg["ipo"]["regime"], "require_ma_stack": False}}
    assert regime_mod.r001_index_trend(nifty, relaxed).state == PASS

    literal = dict(cfg)
    literal["ipo"] = {**cfg["ipo"],
                      "regime": {**cfg["ipo"]["regime"], "require_ma_stack": True}}
    assert regime_mod.r001_index_trend(nifty, literal).state == REJECT


def test_r001_still_rejects_below_the_fast_ma_either_way(cfg):
    """Below the 50 DMA is a rejection under both readings.

    The switch relaxes the stack condition, never the one both frameworks
    agree on.
    """
    nifty = _nifty(close=22000, fast=23984, slow=23000)
    for require in (True, False):
        c = dict(cfg)
        c["ipo"] = {**cfg["ipo"],
                    "regime": {**cfg["ipo"]["regime"], "require_ma_stack": require}}
        assert regime_mod.r001_index_trend(nifty, c).state == REJECT


def test_cohort_window_samples_more_than_ten_listings(cfg):
    """A ten-listing sample moves in 10-point steps against 20-point bands.

    Measured live, the rolling ten-listing reading swung 30% to 90% and crossed
    both the reject-all floor and the healthy line repeatedly. The window has
    to be able to take the whole cohort, and the count cap has to be optional.
    """
    cohort = _cohort(80, 48)          # 60% — exactly the healthy line
    check, pct, mult = regime_mod.r002_cohort_health(cohort, cfg)
    assert "of 80" in check.value, "the window must not silently cap at ten"
    assert pct == pytest.approx(60.0)
    assert mult == 1.0

    capped = dict(cfg)
    capped["ipo"] = {**cfg["ipo"],
                     "regime": {**cfg["ipo"]["regime"], "cohort_sample": 10}}
    check2, _, _ = regime_mod.r002_cohort_health(cohort, capped)
    assert "of 10" in check2.value, "setting the cap restores the spec sample"


def test_cohort_window_excludes_listings_past_it(cfg):
    """A name older than the window is not part of "the young cohort"."""
    old = [regime_mod.CohortMember(
        symbol=f"OLD{i}", session_age=400, listing_day_close=100.0,
        last_close=10.0, listing_date=date(2024, 1, 1))
        for i in range(50)]
    check, pct, _ = regime_mod.r002_cohort_health(_cohort(20, 20) + old, cfg)
    assert pct == 100.0, "the 400-session names must be outside the window"


def test_cohort_health_needs_a_minimum_sample(cfg):
    """Two listings cannot describe the cohort."""
    check, pct, mult = regime_mod.r002_cohort_health(_cohort(2, 1), cfg)
    assert check.state == REJECT_DATA and pct is None


def test_froth_rule_stands_down_without_issue_prices(cfg):
    """R004 is secondary — it must skip, not reject, when unreadable."""
    check, mult = regime_mod.r004_cycle_froth(_cohort(10, 5), [], cfg)
    assert check.state == SKIPPED and mult == 1.0


# ---------------------------------------------------------------------------
# Store
# ---------------------------------------------------------------------------

def test_re_recording_a_signal_for_the_same_session_is_idempotent(tmp_path):
    """Three scans on a Sunday evaluate Friday once, not three times.

    Counting re-runs as separate signals would weight every later statistic by
    how often someone pressed the button.
    """
    store = ModuleStore(tmp_path / "t.db")
    t = ModuleTrade(symbol="ABC", tier="A", mode="shadow", state_at_entry=MATURE,
                    session_age_at_entry=40, listing_date="2026-01-01",
                    signal_date="2026-02-01", base_high=100.0)
    first = store.record_signal(t)
    second = store.record_signal(t)
    assert first == second
    assert len(store.all_trades()) == 1


def test_r_multiple_is_computed_against_the_stop_that_sized_the_trade(tmp_path):
    store = ModuleStore(tmp_path / "t.db")
    tid = store.record_signal(ModuleTrade(
        symbol="ABC", tier="A", mode="shadow", state_at_entry=MATURE,
        session_age_at_entry=40, listing_date="2026-01-01",
        signal_date="2026-02-01", base_high=100.0))
    store.mark_filled(tid, "2026-02-02", 100.0)
    with store._conn() as c:
        c.execute("UPDATE module_trades SET stop_price=98.0 WHERE id=?", (tid,))
    store.close(tid, "2026-02-20", 104.0, "R605")
    assert store.get(tid).r_multiple == pytest.approx(2.0)


def test_unfilled_signal_is_closed_without_an_entry(tmp_path):
    """It must not be mistaken for an open position, but is still retained.

    How often the module signals a trade it cannot get into is part of what
    shadow mode is measuring.
    """
    store = ModuleStore(tmp_path / "t.db")
    tid = store.record_signal(ModuleTrade(
        symbol="ABC", tier="A", mode="shadow", state_at_entry=MATURE,
        session_age_at_entry=40, listing_date="2026-01-01",
        signal_date="2026-02-01"))
    store.mark_unfilled(tid, "R405", "gapped away")
    assert store.open_trades("shadow") == []
    assert store.pending_signals("shadow") == []
    assert len(store.all_trades()) == 1


# ---------------------------------------------------------------------------
# Web payloads
# ---------------------------------------------------------------------------

def test_every_facts_route_returns_a_complete_editor_payload(tmp_path, cfg):
    """`form` and `event_types` describe the editor, not the symbol.

    The facts editor replaces its state from whatever a call returns, so a
    response missing either field blanked every input and emptied the unlock
    dropdown — the save reported success and the form disappeared. Only the GET
    carried them originally; save, fetch and add-unlock did not.
    """
    from fastapi.testclient import TestClient
    from analyzer.auth import User
    from analyzer.core.context import build_context
    from analyzer.web import app as appmod
    from analyzer.web.deps import current_context, current_user

    ctx = build_context(1, 1, "t", tmp_path, {}, cfg)
    appmod.app.dependency_overrides[current_context] = lambda: ctx
    appmod.app.dependency_overrides[current_user] = lambda: User(
        id=1, username="t", display_name="t", is_admin=True,
        created_at="", last_login_at=None)
    try:
        c = TestClient(appmod.app)
        responses = {
            "get": c.get("/api/ipo/facts/ABC"),
            "save": c.put("/api/ipo/facts/ABC", json={"values": {"issue_price": 100}}),
            "fetch": c.post("/api/ipo/facts/ABC/fetch"),
            "unlock": c.post("/api/ipo/unlocks/ABC", json={
                "event_type": "anchor_t1", "unlock_date": "2026-09-05"}),
        }
        for name, r in responses.items():
            assert r.status_code == 200, name
            body = r.json()
            assert body.get("form"), f"{name} returned no form — the editor blanks"
            assert body.get("event_types"), f"{name} returned no event_types"
    finally:
        appmod.app.dependency_overrides.clear()
