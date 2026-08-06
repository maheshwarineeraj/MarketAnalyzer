"""Ranking — deciding WHICH setups get the slots.

The framework defines what qualifies and is silent on how to choose among the
survivors. On a typical Nifty 500 scan that leaves ~140 qualifying setups for
5 positions, so the ranking rule drives most of the outcome and deserves to be
explicit rather than incidental.

Three modes ship, because no ranking here is validated yet:

    composite  (default) RS-weighted, adjusted for entry location and
               momentum confirmation
    score      the framework-quality score — how cleanly a setup passes
    rs         pure relative strength, the framework's own core thesis

Every mode's value is recorded on each evaluation and written to the journal at
entry, so that after enough closed trades the journal can answer which ranking
actually predicted — which is the framework's own stated way of settling
questions like this.

Why not just rank on the quality score: it saturates. `rs_full_marks_pct`
defaults to 15%, and on a live scan 36% of survivors sat at or above it,
spanning +15% to +104% RS — all scoring identically on the single component
that does most of the framework's filtering. It also puts 45 of its 100 points
on Layer 3, which eliminated 27 of 500 names. It is a good measure of "how
cleanly does this pass" and a poor measure of "which of these should I own".
"""

from __future__ import annotations

import math
from typing import Any

from .evaluate import Evaluation

MODE_POINTS = "points"
MODE_COMPOSITE = "composite"
MODE_QUALITY = "quality"
MODE_RS = "rs"
MODES = (MODE_POINTS, MODE_COMPOSITE, MODE_QUALITY, MODE_RS)

# Score bands from the ranking specification.
TIERS = [
    (16, "Top tier", "All signals firing strongly — take first"),
    (12, "Strong", "Take after the top tier if positions allow"),
    (8, "Acceptable", "Take only if the regime allows and position count is low"),
    (0, "Skip today", "Passes technically but weak across too many dimensions"),
]


def _band(value: float, bands: list) -> float:
    """Score a value against [threshold, points] bands, highest threshold first."""
    for threshold, points in bands:
        if value >= threshold:
            return float(points)
    return 0.0


def points_breakdown(ev: Evaluation, cfg: dict) -> dict[str, float]:
    """The five ranking components, each scored on its own scale.

    Deliberately coarse and discrete: the bands mirror the framework's own
    table style, so a score can be reproduced by hand from the journal row.
    """
    s = ev.snapshot
    v = (cfg.get("ranking", {}) or {}).get("points", {}) or {}

    # 1. Relative strength (max 5)
    rs = _band(ev.rs or 0.0, v.get("rs_bands", [[15, 5], [10, 4], [5, 3], [2, 2], [0, 1]]))

    # 2. Entry location (max 4). Unlike the others, lower is better, so the
    # bands are ceilings rather than floors.
    band = s.ema_band_pct
    lb = v.get("location_ceilings", {"ideal": 3.0, "good": 5.0,
                                     "ok": 6.0, "borderline": 8.0})
    if band < 0:
        loc = 0.0                       # below the 20 EMA — the anchor is lost
    elif band <= lb["ideal"]:
        loc = 4.0
    elif band <= lb["good"]:
        loc = 3.0
    elif band <= lb["ok"]:
        loc = 2.0
    elif band <= lb["borderline"]:
        loc = 1.0
    else:
        loc = 0.0

    # 3. Trend structure (max 3) — a wide stack means a trend built over time.
    thin_pct = float(v.get("thin_stack_pct", 1.0))
    if s.ema_stack_clean:
        sep = (s.ema20 - s.sma50) / s.close * 100.0 if s.close else 0.0
        struct = 3.0 if sep >= thin_pct else 2.0
    else:
        struct = 1.0

    # 4. Momentum (max 5) = RSI 2 + ADX 2 + MACD 1
    r = s.rsi
    rsi_pts = 2.0 if 50 <= r <= 60 else 1.0 if (45 <= r < 50 or 60 < r <= 65) else 0.0

    gap = s.plus_di - s.minus_di
    if s.adx > 25 and gap > float(v.get("di_gap_strong", 5.0)):
        adx_pts = 2.0
    elif s.adx > 20 and gap > 0:
        adx_pts = 1.0
    else:
        adx_pts = 0.0

    macd_pts = 1.0 if (s.macd_line > 0 and s.macd_hist > 0
                       and s.macd_hist_expanding) else 0.0

    # 5. Volume (max 3)
    ratio = s.volume / s.avg_volume if s.avg_volume else 0.0
    vol = _band(ratio, v.get("volume_bands", [[2.0, 3], [1.5, 2], [1.0, 1]]))

    return {
        "rs": rs, "location": loc, "structure": struct,
        "rsi": rsi_pts, "adx": adx_pts, "macd": macd_pts,
        "momentum": rsi_pts + adx_pts + macd_pts, "volume": vol,
    }


def points_score(ev: Evaluation, cfg: dict) -> float:
    c = points_breakdown(ev, cfg)
    return round(c["rs"] + c["location"] + c["structure"]
                 + c["momentum"] + c["volume"], 1)


def tier(score: float) -> tuple[str, str]:
    for threshold, label, meaning in TIERS:
        if score >= threshold:
            return label, meaning
    return TIERS[-1][1], TIERS[-1][2]


def _rs_component(rs: float, scale: float, full: float) -> float:
    """Diminishing-returns curve on relative strength, 0..1.

    Linear scaling either saturates early (losing the top of the range) or lets
    one outlier dominate. A log curve keeps separating names across the whole
    practical range while treating the gap between +10% and +30% as worth more
    than the gap between +80% and +100%.
    """
    if rs <= 0:
        return 0.0
    if full <= 0 or scale <= 0:
        return 1.0
    return min(math.log1p(rs / scale) / math.log1p(full / scale), 1.0)


def _location_component(band: float, cfg: dict) -> float:
    """Entry location, 0..1. Closer to the 20 EMA is a better entry."""
    s = cfg["structure"]
    ideal, ok, border = (s["band_ideal_max"], s["band_acceptable_max"],
                         s["band_borderline_max"])
    if band < 0:
        # Below the 20 EMA. Only reachable when band_min allows it; the trend
        # anchor is lost, so this ranks below any in-band entry.
        return 0.15
    if band <= ideal:
        return 1.0
    if band <= ok:
        return 1.0 - 0.4 * (band - ideal) / max(ok - ideal, 1e-9)
    if band <= border:
        return 0.6 - 0.4 * (band - ok) / max(border - ok, 1e-9)
    return 0.0


def _confirmation_component(ev: Evaluation, cfg: dict) -> float:
    """Momentum confirmation, 0..1 — trend strength, direction, MACD, RSI."""
    s = ev.snapshot
    m = cfg["momentum"]
    exists = m["adx_trend_exists"]

    # ADX: nothing below "trend exists", saturating at 40.
    adx = min(max(s.adx - exists, 0.0) / max(40.0 - exists, 1e-9), 1.0)
    if not s.adx_rising:
        adx *= 0.8          # a decaying trend is worth less than a building one

    di = min(max(s.plus_di - s.minus_di, 0.0) / 20.0, 1.0)

    if s.macd_hist > 0:
        macd = 1.0 if s.macd_hist_expanding else 0.75
    elif s.macd_line > 0:
        macd = 0.35         # positive line, fading histogram
    else:
        macd = 0.0

    # RSI: peaks mid healthy band, tapers to its edges.
    recov, healthy = m["rsi_recovering_below"], m["rsi_healthy_max"]
    if recov <= s.rsi <= healthy:
        mid = (recov + healthy) / 2
        rsi = 1.0 - abs(s.rsi - mid) / max((healthy - recov) / 2, 1e-9) * 0.4
    else:
        rsi = 0.3

    return 0.35 * adx + 0.20 * di + 0.30 * macd + 0.15 * rsi


def composite(ev: Evaluation, cfg: dict) -> float:
    """0-100, absolute so it is comparable across days, not just within a scan."""
    rk = cfg.get("ranking", {}) or {}
    comp = rk.get("composite", {}) or {}
    w = comp.get("weights", {}) or {}
    w_rs = float(w.get("relative_strength", 45))
    w_loc = float(w.get("entry_location", 30))
    w_conf = float(w.get("confirmation", 25))

    rs = _rs_component(ev.rs or 0.0,
                       float(comp.get("rs_scale", 10.0)),
                       float(comp.get("rs_full_marks", 60.0)))
    loc = _location_component(ev.snapshot.ema_band_pct, cfg)
    conf = _confirmation_component(ev, cfg)

    total = w_rs * rs + w_loc * loc + w_conf * conf
    denom = w_rs + w_loc + w_conf
    return round(total / denom * 100.0, 2) if denom else 0.0


def components(ev: Evaluation, cfg: dict) -> dict[str, float]:
    """Per-component breakdown, so a ranking can be explained rather than trusted."""
    rk = cfg.get("ranking", {}) or {}
    comp = rk.get("composite", {}) or {}
    return {
        "relative_strength": round(_rs_component(
            ev.rs or 0.0, float(comp.get("rs_scale", 10.0)),
            float(comp.get("rs_full_marks", 60.0))) * 100, 1),
        "entry_location": round(_location_component(
            ev.snapshot.ema_band_pct, cfg) * 100, 1),
        "confirmation": round(_confirmation_component(ev, cfg) * 100, 1),
    }


def value(ev: Evaluation, cfg: dict, mode: str) -> float:
    if mode == MODE_POINTS:
        return points_score(ev, cfg)
    if mode == MODE_QUALITY:
        return ev.quality_score
    if mode == MODE_RS:
        return ev.rs or 0.0
    return composite(ev, cfg)


def _tiebreak(ev: Evaluation) -> tuple[float, ...]:
    """Tiebreakers, applied in order when scores are equal.

    1. Higher RS — the most durable signal in the framework
    2. Lower EMA band — better location, better reward:risk
    3. Higher ADX — stronger trend behind the move
    4. Larger market cap — less gap risk
    """
    s = ev.snapshot
    return (-(ev.rs or 0.0), s.ema_band_pct, -s.adx, -(ev.market_cap_cr or 0.0))


def _grade_tier(ev: Evaluation, cfg: dict) -> int:
    """0 for A-setups, 1 for B — lower sorts first.

    The specification treats Layer 4 classification as a hard gate: an
    A-setup scoring 12 outranks a B-setup scoring 15, because the score ranks
    WITHIN a classification tier, not across it. Fill A slots first.
    """
    if not (cfg.get("ranking", {}) or {}).get("a_setups_outrank_b", True):
        return 0
    from .evaluate import SETUP_A
    return 0 if ev.setup == SETUP_A else 1


def annotate(evaluations: list[Evaluation], cfg: dict) -> None:
    """Attach every mode's value, the active mode, and the resulting rank.

    All modes are stored, not just the active one, so a trade recorded today
    can later be analysed against rankings that were not in use at the time.
    """
    mode = (cfg.get("ranking", {}) or {}).get("mode", MODE_COMPOSITE)
    if mode not in MODES:
        raise ValueError(f"ranking.mode must be one of {MODES}, got '{mode}'")

    for ev in evaluations:
        ev.ranks = {m: round(value(ev, cfg, m), 2) for m in MODES}
        ev.rank_components = components(ev, cfg)
        ev.points_breakdown = points_breakdown(ev, cfg)
        ev.tier, ev.tier_note = tier(ev.ranks[MODE_POINTS])
        ev.rank_mode = mode
        ev.rank_value = ev.ranks[mode]

    # Rank within each mode so the journal can record all of them. Grade tier
    # and tiebreakers apply to every mode so the comparison stays like-for-like.
    for m in MODES:
        ordered = sorted(evaluations,
                         key=lambda e: (_grade_tier(e, cfg), -e.ranks[m], *_tiebreak(e)))
        for i, ev in enumerate(ordered, 1):
            ev.rank_positions[m] = i

    for ev in evaluations:
        ev.rank = ev.rank_positions[mode]


def sort_key(ev: Evaluation) -> tuple[Any, ...]:
    """Display order: blocked last, then by the rank already assigned.

    `rank` already encodes the grade tier and every tiebreaker, so sorting on
    it keeps the table consistent with the rank column.
    """
    return (not ev.risk.get("tradeable", False),
            getattr(ev, "rank", 0) or 10**6)
