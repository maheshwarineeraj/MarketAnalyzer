"""LAYERS 1-4 — relative strength, structure, momentum, classification.

Each check resolves to one of four states:

    PASS       full tick — counts toward an A-setup
    PARTIAL    the framework's "✓ but caps at B" cases
    FAIL       check not met, but not disqualifying on its own
    HARD_FAIL  the framework's "hard eliminated" cases — stop immediately

A-setup requires every check at PASS. B-setup tolerates PARTIALs and needs at
least two of the three Layer 3 signals at PASS or PARTIAL. Any HARD_FAIL
anywhere eliminates the stock regardless of everything else, which is the
framework's core rule: one failure = no trade.

The 0-100 score never changes a pass/fail decision. It exists only to rank
setups against each other inside the A and B buckets.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..core.indicators import Snapshot

PASS = "PASS"
PARTIAL = "PARTIAL"
FAIL = "FAIL"
HARD_FAIL = "HARD_FAIL"

SETUP_A = "A"
SETUP_B = "B"
ELIMINATED = "ELIMINATED"

STATE_SYMBOL = {PASS: "✓", PARTIAL: "~", FAIL: "✗", HARD_FAIL: "✗✗"}


@dataclass
class Check:
    id: str
    layer: str
    name: str
    state: str
    value: str
    detail: str
    score: float = 0.0
    max_score: float = 0.0
    upgrade: str | None = None      # what must happen for this check to reach PASS
    # How far the measured value sits from the threshold it cleared, in the
    # check's own units. A check that passes by a hair is not the same as one
    # that passes comfortably, and the framework's tables hide that.
    margin: float | None = None
    margin_note: str | None = None
    # The mirror of `margin`: how far a failing check sits *below* the
    # threshold it needed, in the check's own units, and that distance
    # expressed in units of one ordinary session's move for this check.
    # The ratio is the only figure comparable across checks — 0.8 points of
    # RS and 1.5 points of ADX are not the same distance in any other sense.
    shortfall: float | None = None
    shortfall_ratio: float | None = None

    @property
    def ok(self) -> bool:
        return self.state in (PASS, PARTIAL)

    @property
    def fragile(self) -> bool:
        """Passing, but one ordinary session could flip it.

        Coerced to a real bool: margin originates from pandas/numpy, so the
        comparison yields np.bool_, which the JSON encoder rejects.
        """
        return bool(self.state == PASS and self.margin is not None
                    and self.margin >= 0)

    @property
    def symbol_mark(self) -> str:
        return STATE_SYMBOL[self.state]

    def to_dict(self) -> dict:
        return {
            "id": self.id, "layer": self.layer, "name": self.name,
            "state": self.state, "mark": self.symbol_mark, "value": self.value,
            "detail": self.detail, "score": round(self.score, 2),
            "max_score": self.max_score, "upgrade": self.upgrade,
            "margin": None if self.margin is None else round(self.margin, 3),
            "margin_note": self.margin_note, "fragile": self.fragile,
            "shortfall": None if self.shortfall is None else round(self.shortfall, 3),
            "shortfall_ratio": (None if self.shortfall_ratio is None
                                else round(self.shortfall_ratio, 3)),
        }


@dataclass
class Evaluation:
    symbol: str
    name: str
    sector: str
    snapshot: Snapshot
    checks: list[Check] = field(default_factory=list)

    setup: str = ELIMINATED
    quality_score: float = 0.0
    rs: float | None = None
    eliminated_by: str | None = None
    upgrade_triggers: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    # True when the only thing keeping this off the A list is that the session
    # has not closed yet, so the volume check cannot be confirmed.
    provisional_a: bool = False
    # How many checks sit short of a full PASS. The framework describes a
    # B-setup as "one specific condition failing", so this is the distance
    # from an A-setup.
    soft_conditions: int = 0
    market_cap_cr: float | None = None
    cap_tier: str = "unknown"

    # Everything standing between this stock and a B-setup, by check name.
    blocked_by: list[str] = field(default_factory=list)
    # Populated only when exactly one of those blockers is the difference —
    # see `_near_miss`. Empty on anything that is further away than that.
    near_miss: dict[str, Any] = field(default_factory=dict)

    # Filled in by Layer 5.
    risk: dict[str, Any] = field(default_factory=dict)

    # Candle and range shapes on the recent daily and weekly bars, filled in
    # by the scanner. Context for the reader and nothing else: no check, no
    # score, no rank and no sizing decision reads this, which is why it is set
    # after `evaluate` has finished rather than passed into it.
    patterns: list[dict[str, Any]] = field(default_factory=list)

    # Filled in by the ranking pass. Every mode's value is kept, not only the
    # active one, so a trade logged today can be re-analysed later against a
    # ranking that was not in use when it was taken.
    ranks: dict[str, float] = field(default_factory=dict)
    rank_positions: dict[str, int] = field(default_factory=dict)
    rank_components: dict[str, float] = field(default_factory=dict)
    rank_mode: str = ""
    rank_value: float = 0.0
    rank: int = 0
    points_breakdown: dict[str, float] = field(default_factory=dict)
    tier: str = ""
    tier_note: str = ""

    def check(self, cid: str) -> Check | None:
        return next((c for c in self.checks if c.id == cid), None)

    @property
    def layer3_ok_count(self) -> int:
        return sum(1 for c in self.checks if c.layer == "3" and c.ok)

    @property
    def failed_checks(self) -> list[Check]:
        return [c for c in self.checks if not c.ok]

    def to_dict(self) -> dict:
        s = self.snapshot
        return {
            "symbol": self.symbol,
            "name": self.name,
            "sector": self.sector,
            "setup": self.setup,
            "provisional_a": self.provisional_a,
            "soft_conditions": self.soft_conditions,
            "quality_score": round(self.quality_score, 1),
            "rank": self.rank,
            "rank_mode": self.rank_mode,
            "rank_value": self.rank_value,
            "ranks": self.ranks,
            "rank_positions": self.rank_positions,
            "rank_components": self.rank_components,
            "points_breakdown": self.points_breakdown,
            "tier": self.tier,
            "tier_note": self.tier_note,
            "rs": None if self.rs is None else round(self.rs, 2),
            "eliminated_by": self.eliminated_by,
            "blocked_by": self.blocked_by,
            "near_miss": self.near_miss,
            "upgrade_triggers": self.upgrade_triggers,
            "warnings": self.warnings,
            "market_cap_cr": None if self.market_cap_cr is None else round(self.market_cap_cr),
            "cap_tier": self.cap_tier,
            "checks": [c.to_dict() for c in self.checks],
            "risk": self.risk,
            "patterns": self.patterns,
            "date": str(s.date.date()),
            "close": round(s.close, 2),
            "ema20": round(s.ema20, 2),
            "sma50": round(s.sma50, 2),
            "sma200": round(s.sma200, 2),
            "ema_band_pct": round(s.ema_band_pct, 2),
            "rsi": round(s.rsi, 1),
            "adx": round(s.adx, 1),
            "plus_di": round(s.plus_di, 1),
            "minus_di": round(s.minus_di, 1),
            "macd_line": round(s.macd_line, 2),
            "macd_hist": round(s.macd_hist, 3),
            "atr": round(s.atr, 2),
            "volume": int(s.volume) if s.volume == s.volume else 0,
            "avg_volume": int(s.avg_volume) if s.avg_volume == s.avg_volume else 0,
            "turnover_cr": round(s.turnover_cr, 1),
            "is_live_bar": s.is_live_bar,
        }


# ---------------------------------------------------------------------------
# Layer checks
# ---------------------------------------------------------------------------

# How close to a threshold counts as "one session could flip this", in each
# check's own units. Also the denominator that makes shortfalls on different
# checks comparable — see `Check.shortfall_ratio`.
FRAGILE_TOL = {"rsi": 2.0, "adx": 2.0, "band": 0.5, "rs": 2.0,
               "dma": 2.0, "vol": 0.15}


def _mark_fragile(check: Check, margin: float, tol: float, note: str) -> Check:
    """Record how narrowly a check cleared its threshold, when it was narrow.

    The framework's tables are pass/fail, so RSI 45.03 and RSI 58 both read as
    a clean tick. They are not the same bet, and the difference is invisible
    unless it is stated.
    """
    if 0 <= margin <= tol:
        check.margin = float(margin)
        check.margin_note = note
        check.detail += f" — but only by {margin:.2f}; {note}"
    return check


def _mark_shortfall(check: Check, shortfall: float, tol: float) -> Check:
    """Record how far a failing check sits below what it needed.

    The mirror of `_mark_fragile`, and the reason the eliminated list can be
    ordered at all. Every check is pass/fail on its own, so a stock that
    missed by 0.3 points and one that missed by 30 are both simply "failed" —
    yet the first is a watchlist entry and the second is not.

    Unlike a margin, this is always recorded however large it is; the caller
    decides what counts as close. It is not set at all where the units are not
    comparable between stocks — see `_layer3c_macd`.
    """
    if shortfall >= 0:
        check.shortfall = float(shortfall)
        check.shortfall_ratio = float(shortfall / tol) if tol else None
    return check

def _layer1_rs(snap: Snapshot, nifty_ret: float, cfg: dict, w: float) -> tuple[Check, float]:
    look = cfg["relative_strength"]["lookback_sessions"]
    min_rs = float(cfg["relative_strength"]["min_rs_pct"])
    months = round(look / 21)

    if snap.ret_3m is None:
        return Check("1", "1", f"Relative strength ({months}M vs Nifty)", HARD_FAIL,
                     "n/a", "Could not compute the stock's return over the lookback",
                     0.0, w, "Needs a longer price history"), 0.0

    rs = snap.ret_3m - nifty_ret
    detail = (f"Stock {snap.ret_3m:+.1f}% vs Nifty {nifty_ret:+.1f}% over "
              f"{look} sessions (~{months}M)")

    if rs > min_rs:
        full = float(cfg["scoring"]["rs_full_marks_pct"])
        score = min(rs / full, 1.0) * w if full > 0 else w
        c = Check("1", "1", f"Relative strength ({months}M vs Nifty)", PASS,
                  f"{rs:+.2f}%", detail + " — outperforming", score, w)
        return _mark_fragile(c, rs - min_rs, FRAGILE_TOL["rs"],
                             "a flat week would put it behind the index"), rs

    c = Check("1", "1", f"Relative strength ({months}M vs Nifty)", HARD_FAIL,
              f"{rs:+.2f}%", detail + " — not outperforming the index",
              0.0, w,
              f"Stock must outperform Nifty over {look} sessions "
              f"(currently {rs:+.2f}%)")
    return _mark_shortfall(c, min_rs - rs, FRAGILE_TOL["rs"]), rs


def _layer1_quality(snap: Snapshot, nifty_ret: float, cfg: dict) -> Check | None:
    """1Q — is the outperformance a trend, or one event?

    EXTENSION beyond the framework. Layer 1 compares two endpoints and cannot
    tell a steady climb from twelve flat weeks plus one news gap. The second
    is usually a post-event drift, and the drift is what you would be buying.
    """
    sc = cfg["relative_strength"].get("spike_filter", {}) or {}
    action = sc.get("action", "off")
    if action == "off" or snap.ret_3m_ex_spike is None:
        return None

    window = int(sc.get("window_sessions", 5))
    max_share = float(sc.get("max_share_of_move_pct", 80))
    rs_ex = snap.ret_3m_ex_spike - nifty_ret
    share = snap.spike_share
    vol = snap.spike_vol_ratio

    name = "RS quality (excluding best week)"
    val = f"{rs_ex:+.2f}% ex-spike"
    detail = (f"Best {window}-session block ({snap.spike_date}) returned "
              f"{snap.spike_ret:+.1f}%")
    if vol:
        detail += f" on {vol:.1f}x average volume"
    detail += (f". Excluding it, the stock returned {snap.ret_3m_ex_spike:+.1f}% "
               f"vs Nifty {nifty_ret:+.1f}% — RS {rs_ex:+.1f}%")

    # Two independent conditions must both hold. Returns are lumpy by nature —
    # dropping the best 5 of 63 sessions pushes most stocks negative — so the
    # return test alone is not evidence of an event. Outsized volume is.
    min_vol = float(sc.get("min_spike_vol_ratio", 2.0))
    return_carried = rs_ex <= 0 or (share is not None and share > max_share)
    event_volume = vol is None or vol >= min_vol

    if not return_carried:
        return Check("1Q", "1", name, PASS, val,
                     detail + ". Outperformance survives without the best week.",
                     0.0, 0.0)

    if not event_volume:
        return Check("1Q", "1", name, PASS, val,
                     detail + f". The move is concentrated, but that week traded on "
                              f"only {vol:.1f}x average volume — ordinary lumpiness "
                              f"rather than a news event.",
                     0.0, 0.0)

    why = ("the outperformance disappears without it" if rs_ex <= 0
           else f"it accounts for {share:.0f}% of the move")
    upgrade = ("Needs fresh outperformance built outside the spike window — "
               "re-check once the spike rolls out of the lookback")

    if action == "eliminate":
        return Check("1Q", "1", name, HARD_FAIL, val,
                     detail + f". The move is one event, not a trend — {why}.",
                     0.0, 0.0, upgrade)
    return Check("1Q", "1", name, PARTIAL, val,
                 detail + f". The move is carried by one event — {why}. "
                          f"Caps at B; treat as post-event drift until price "
                          f"proves otherwise.",
                 0.0, 0.0, upgrade)


def _layer2a_200dma(snap: Snapshot) -> Check:
    """2A is a pure gate — it carries no score weight, it either passes or eliminates."""
    gap = (snap.close - snap.sma200) / snap.sma200 * 100
    if snap.above_200dma:
        return Check("2A", "2", "Price above 200 DMA", PASS,
                     f"₹{snap.close:,.2f} vs ₹{snap.sma200:,.2f}",
                     f"{gap:+.1f}% above the 200 DMA — long-term uptrend intact", 0.0, 0.0)
    c = Check("2A", "2", "Price above 200 DMA", HARD_FAIL,
              f"₹{snap.close:,.2f} vs ₹{snap.sma200:,.2f}",
              f"{gap:+.1f}% — below the 200 DMA, fighting the dominant trend", 0.0, 0.0,
              f"Price must reclaim the 200 DMA at ₹{snap.sma200:,.2f}")
    return _mark_shortfall(c, -gap, FRAGILE_TOL["dma"])


def _layer2b_band(snap: Snapshot, cfg: dict, w: float) -> Check:
    s = cfg["structure"]
    band = snap.ema_band_pct
    ideal, ok_max, border = s["band_ideal_max"], s["band_acceptable_max"], s["band_borderline_max"]
    floor = s["band_min"]
    val = f"{band:+.2f}%"
    name = "EMA band (entry location)"
    up = f"Wait for a pullback to within {ok_max:.0f}% of the 20 EMA (₹{snap.ema20 * (1 + ok_max / 100):,.2f})"

    if band > border:
        c = Check("2B", "2", name, HARD_FAIL, val,
                  f"{band:.1f}% above the 20 EMA — extended, this is chasing", 0.0, w, up)
        # Measured to the acceptable ceiling, not the borderline one: clearing
        # `border` only reaches PARTIAL, and the near-miss list is about
        # reaching a setup, not about reaching the next state along.
        return _mark_shortfall(c, band - ok_max, FRAGILE_TOL["band"])
    if band < floor:
        c = Check("2B", "2", name, HARD_FAIL, val,
                  f"{band:.1f}% below the 20 EMA — the pullback has gone too deep, "
                  f"the short-term trend anchor is lost", 0.0, w,
                  f"Price must recover to the 20 EMA at ₹{snap.ema20:,.2f}")
        return _mark_shortfall(c, floor - band, FRAGILE_TOL["band"])
    if band < 0:
        # Not covered by the framework's table; see config.structure.band_min.
        return Check("2B", "2", name, PARTIAL, val,
                     f"{abs(band):.1f}% below the 20 EMA — a deeper pullback than the "
                     f"framework's table covers. Allowed but capped at B.", 0.70 * w, w,
                     f"Price must reclaim the 20 EMA at ₹{snap.ema20:,.2f}")
    if band <= ideal:
        c = Check("2B", "2", name, PASS, val,
                  f"{band:.1f}% above the 20 EMA — ideal entry zone", w, w)
        return _mark_fragile(c, band, FRAGILE_TOL["band"],
                             "price is sitting right on the 20 EMA")
    if band <= ok_max:
        c = Check("2B", "2", name, PASS, val,
                  f"{band:.1f}% above the 20 EMA — acceptable, slightly extended",
                  0.75 * w, w)
        return _mark_fragile(c, ok_max - band, FRAGILE_TOL["band"],
                             f"it is close to the {ok_max:.0f}% A-setup ceiling")
    return Check("2B", "2", name, PARTIAL, val,
                 f"{band:.1f}% above the 20 EMA — borderline. Wait 1-2 days for a "
                 f"pullback if possible; B-setup only.", 0.40 * w, w, up)


def _layer2c_stack(snap: Snapshot, w: float) -> Check:
    val = f"20EMA ₹{snap.ema20:,.0f} / 50SMA ₹{snap.sma50:,.0f} / 200DMA ₹{snap.sma200:,.0f}"
    if snap.ema_stack_clean:
        return Check("2C", "2", "EMA stack", PASS, val,
                     "20 EMA > 50 SMA > 200 DMA — all three timeframes aligned up", w, w)

    if snap.ema20 <= snap.sma50:
        broken = "20 EMA is below the 50 SMA"
        up = f"20 EMA (₹{snap.ema20:,.2f}) must cross above the 50 SMA (₹{snap.sma50:,.2f})"
    else:
        broken = "50 SMA is below the 200 DMA"
        up = f"50 SMA (₹{snap.sma50:,.2f}) must cross above the 200 DMA (₹{snap.sma200:,.2f})"
    return Check("2C", "2", "EMA stack", PARTIAL, val,
                 f"{broken} — structure is recovering but not confirmed. Caps at B.",
                 0.40 * w, w, up)


def _layer3a_rsi(snap: Snapshot, cfg: dict, w: float) -> Check:
    m = cfg["momentum"]
    weak, recov = m["rsi_weak_below"], m["rsi_recovering_below"]
    healthy, border = m["rsi_healthy_max"], m["rsi_borderline_max"]
    look = m["rsi_falling_lookback"]
    r = snap.rsi
    val = f"{r:.1f}"
    name = f"RSI({m['rsi_period']})"

    if r > border:
        c = Check("3A", "3", name, HARD_FAIL, val,
                  f"RSI {r:.1f} is above {border:.0f} — overbought and extended", 0.0, w,
                  f"RSI must cool below {healthy:.0f}")
        return _mark_shortfall(c, r - healthy, FRAGILE_TOL["rsi"])
    if r < weak:
        c = Check("3A", "3", name, FAIL, val,
                  f"RSI {r:.1f} is below {weak:.0f} — no momentum", 0.0, w,
                  f"RSI must recover above {recov:.0f}")
        return _mark_shortfall(c, recov - r, FRAGILE_TOL["rsi"])
    if r < recov:
        return Check("3A", "3", name, PARTIAL, val,
                     f"RSI {r:.1f} is recovering ({weak:.0f}-{recov:.0f}) — only counts if "
                     f"the other signals are strong", 0.45 * w, w,
                     f"RSI must move into the {recov:.0f}-{healthy:.0f} zone")
    if r <= healthy:
        # Score peaks in the middle of the healthy band and tapers toward its edges.
        mid = (recov + healthy) / 2
        closeness = 1.0 - abs(r - mid) / ((healthy - recov) / 2)
        c = Check("3A", "3", name, PASS, val,
                  f"RSI {r:.1f} is in the {recov:.0f}-{healthy:.0f} healthy zone",
                  (0.80 + 0.20 * closeness) * w, w)
        # Distance to whichever edge of the healthy band is nearer.
        lower, upper = r - recov, healthy - r
        edge = "floor" if lower <= upper else "ceiling"
        return _mark_fragile(
            c, min(lower, upper), FRAGILE_TOL["rsi"],
            f"one session could push it through the {recov:.0f}-{healthy:.0f} "
            f"{edge}")
    # border zone: healthy < r <= border
    if snap.rsi_falling:
        return Check("3A", "3", name, PARTIAL, val,
                     f"RSI {r:.1f} is in the {healthy:.0f}-{border:.0f} band but coming down "
                     f"from {snap.rsi_prev:.1f} {look} sessions ago — B-setup only",
                     0.40 * w, w, f"RSI must pull back below {healthy:.0f}")
    c = Check("3A", "3", name, FAIL, val,
              f"RSI {r:.1f} is in the {healthy:.0f}-{border:.0f} band and still rising "
              f"(was {snap.rsi_prev:.1f}) — extended", 0.0, w,
              f"RSI must pull back below {healthy:.0f}")
    return _mark_shortfall(c, r - healthy, FRAGILE_TOL["rsi"])


def _layer3b_adx(snap: Snapshot, cfg: dict, w: float) -> Check:
    m = cfg["momentum"]
    exists, strong = m["adx_trend_exists"], m["adx_strong"]
    a, p, n = snap.adx, snap.plus_di, snap.minus_di
    val = f"ADX {a:.1f}, +DI {p:.1f}, -DI {n:.1f}"
    name = f"ADX({m['adx_period']}) + DI"

    if p <= n:
        c = Check("3B", "3", name, FAIL, val,
                  f"-DI ({n:.1f}) is above +DI ({p:.1f}) — selling pressure still "
                  f"exceeds buying, direction not confirmed", 0.0, w,
                  f"+DI must cross above -DI (needs {n - p:.1f} points)")
        return _mark_shortfall(c, n - p, FRAGILE_TOL["adx"])
    if a < exists:
        c = Check("3B", "3", name, FAIL, val,
                  f"ADX {a:.1f} is below {exists:.0f} — no trend, just noise "
                  f"(+DI does lead -DI)", 0.0, w,
                  f"ADX must rise above {exists:.0f}")
        return _mark_shortfall(c, exists - a, FRAGILE_TOL["adx"])
    # Trend strength is only half the story — a high ADX that is rolling over
    # is a trend running out, which the framework's level test cannot see.
    if snap.adx_rising:
        traj = f"ADX is rising (from {snap.adx_prev:.1f})"
    else:
        traj = f"ADX is falling (from {snap.adx_prev:.1f}) — trend strength decaying"

    if a < strong:
        c = Check("3B", "3", name, PARTIAL, val,
                  f"ADX {a:.1f} confirms a trend exists (>{exists:.0f}) with +DI leading, "
                  f"but it is not yet strong (<{strong:.0f}). {traj}.", 0.55 * w, w,
                  f"ADX must rise above {strong:.0f}")
        return _mark_fragile(c, a - exists, FRAGILE_TOL["adx"],
                             f"it is close to dropping back under {exists:.0f}")

    # Full pass; scale the score with trend strength, saturating at ADX 40.
    strength = min((a - strong) / (40 - strong), 1.0)
    spread = min((p - n) / 20.0, 1.0)
    c = Check("3B", "3", name, PASS, val,
              f"ADX {a:.1f} is a strong trend (>{strong:.0f}) and +DI leads -DI by "
              f"{p - n:.1f} points. {traj}.",
              (0.70 + 0.15 * strength + 0.15 * spread) * w, w)
    return _mark_fragile(c, a - strong, FRAGILE_TOL["adx"],
                         f"it is close to slipping back under {strong:.0f}")


def _layer3c_macd(snap: Snapshot, cfg: dict, w: float) -> Check:
    m = cfg["momentum"]
    line, hist = snap.macd_line, snap.macd_hist
    val = f"line {line:+.2f}, hist {hist:+.3f}"
    name = f"MACD({m['macd_fast']},{m['macd_slow']},{m['macd_signal']})"

    if line < 0 and hist < 0:
        # No shortfall: the histogram is in price units, so the distance to
        # zero is proportional to the share price and cannot be compared
        # between stocks the way an RSI or ADX gap can.
        return Check("3C", "3", name, HARD_FAIL, val,
                     "MACD line and histogram are both negative — momentum is falling",
                     0.0, w, "Histogram must turn positive")
    if line > 0 and hist > 0:
        return Check("3C", "3", name, PASS, val,
                     "MACD line and histogram both positive — strong momentum", w, w)
    if line < 0 and hist > 0:
        if snap.macd_hist_expanding:
            return Check("3C", "3", name, PARTIAL, val,
                         f"MACD line still negative but the histogram is positive and "
                         f"expanding (from {snap.macd_hist_prev:+.3f}) — momentum recovering. "
                         f"Caps at B.", 0.50 * w, w,
                         "MACD line must cross above zero")
        return Check("3C", "3", name, FAIL, val,
                     f"MACD line is negative and the histogram, while positive, is "
                     f"contracting (from {snap.macd_hist_prev:+.3f}) — the recovery is stalling",
                     0.0, w, "MACD histogram must expand and the line must turn positive")
    # line > 0, hist < 0
    return Check("3C", "3", name, PARTIAL, val,
                 "MACD line is positive but the histogram has turned negative — "
                 "momentum is fading. B at best.", 0.35 * w, w,
                 "MACD histogram must turn positive again")


def _volume(snap: Snapshot, cfg: dict, w: float) -> Check:
    ratio = snap.volume / snap.avg_volume if snap.avg_volume else 0.0
    period = cfg["volume"]["avg_period"]
    val = f"{ratio:.2f}x avg"
    name = f"Volume vs {period}-session average"

    if snap.is_live_bar:
        return Check("VOL", "4", name, PARTIAL, val,
                     f"Session is still open — today's volume is {ratio:.2f}x the "
                     f"{period}-day average so far, but the framework requires this "
                     f"confirmed at the close. Re-check after 15:30 IST.",
                     0.5 * w, w, "Confirm after the session closes")
    if snap.volume_above_avg:
        return Check("VOL", "4", name, PASS, val,
                     f"Today's volume is {ratio:.2f}x the {period}-session average — "
                     f"demand is showing up", min(ratio / 1.5, 1.0) * w, w)
    c = Check("VOL", "4", name, FAIL, val,
              f"Today's volume is {ratio:.2f}x the {period}-session average — "
              f"below average, no confirmation", 0.0, w,
              f"Needs a close with volume above the {period}-session average")
    return _mark_shortfall(c, 1.0 - ratio, FRAGILE_TOL["vol"])


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------

def evaluate(snap: Snapshot, nifty_ret: float, cfg: dict,
             name: str = "", sector: str = "Unclassified",
             market_cap_cr: float | None = None,
             cap_tier: str = "unknown") -> Evaluation:
    """Run Layers 1-4 for one stock."""
    w = cfg["scoring"]["weights"]
    ev = Evaluation(symbol=snap.symbol, name=name or snap.symbol, sector=sector,
                    snapshot=snap, market_cap_cr=market_cap_cr, cap_tier=cap_tier)

    c1, rs = _layer1_rs(snap, nifty_ret, cfg, w["relative_strength"])
    ev.rs = rs
    cq = _layer1_quality(snap, nifty_ret, cfg)
    ev.checks = [
        c1,
        *([cq] if cq else []),
        _layer2a_200dma(snap),
        _layer2b_band(snap, cfg, w["ema_band"]),
        _layer2c_stack(snap, w["ema_stack"]),
        _layer3a_rsi(snap, cfg, w["rsi"]),
        _layer3b_adx(snap, cfg, w["adx"]),
        _layer3c_macd(snap, cfg, w["macd"]),
        _volume(snap, cfg, w["volume"]),
    ]

    if snap.is_live_bar:
        ev.warnings.append(
            "Evaluated on a still-forming session bar — volume and today's close "
            "are not final."
        )

    # Must run before fragility and classification — it can flip 3A to FAIL.
    _resolve_conditional_rsi(ev, cfg)

    fragile = [c for c in ev.checks if c.fragile]
    if fragile:
        ev.warnings.append(
            "Passing narrowly on " + ", ".join(
                f"{c.name} (by {c.margin:.2f})" for c in fragile
            ) + " — one ordinary session could flip this."
        )

    _classify(ev, cfg)
    _near_miss(ev, cfg)
    ev.quality_score = round(sum(c.score for c in ev.checks), 2)
    return ev


def _resolve_conditional_rsi(ev: Evaluation, cfg: dict) -> None:
    """Framework 3A: RSI 40-45 is "✓ — only if other signals strong".

    That condition depends on the other two Layer 3 signals, which the RSI
    check cannot see in isolation, so it is settled here once ADX and MACD
    have been evaluated. "Strong" is read as both at a full pass — a recovering
    RSI leaning on another merely-partial signal is not what the rule means.
    """
    m = cfg["momentum"]
    r = ev.snapshot.rsi
    if not (m["rsi_weak_below"] <= r < m["rsi_recovering_below"]):
        return
    c = ev.check("3A")
    if c is None or c.state != PARTIAL:
        return

    others = [ev.check("3B"), ev.check("3C")]
    if all(o is not None and o.state == PASS for o in others):
        c.detail += " — ADX and MACD are both full passes, so it counts"
        return

    weak = [o.name for o in others if o is None or o.state != PASS]
    c.state = FAIL
    c.score = 0.0
    c.detail = (f"RSI {r:.1f} is recovering ({m['rsi_weak_below']:.0f}-"
                f"{m['rsi_recovering_below']:.0f}), which the framework counts only "
                f"if the other signals are strong — but "
                f"{' and '.join(weak)} {'is' if len(weak) == 1 else 'are'} "
                f"not a full pass")


def _soft_checks(ev: Evaluation, exempt: Check | None = None) -> list[Check]:
    """Checks short of a full pass, ignoring an unconfirmable volume reading.

    Mid-session the volume check cannot be confirmed, which is a fact about
    the clock rather than the setup, so it never counts toward the distance
    from an A.
    """
    return [c for c in ev.checks
            if c.state != PASS and c is not exempt
            and not (c.id == "VOL" and ev.snapshot.is_live_bar)]


def _b_blockers(ev: Evaluation, cfg: dict,
                exempt: Check | None = None) -> list[Check]:
    """Which checks stand between this stock and a B-setup.

    `exempt` is treated as though it passed. That is what makes "one check
    away" answerable without duplicating the classification rules: run it once
    with nothing exempt to get the blockers, then once per blocker to find
    whether that one alone was the difference.
    """
    limit = int(cfg.get("classification", {}).get("max_soft_conditions_for_B", 0) or 0)
    out: list[Check] = [c for c in ev.checks
                        if c.state == HARD_FAIL and c is not exempt]

    l3 = [c for c in ev.checks if c.layer == "3"]
    if sum(1 for c in l3 if c.ok or c is exempt) <= 1:
        out.extend(c for c in l3 if not c.ok and c is not exempt)

    soft = _soft_checks(ev, exempt)
    if limit and len(soft) > limit:
        out.extend(soft)

    seen: dict[int, Check] = {}
    for c in out:
        seen.setdefault(id(c), c)
    return list(seen.values())


def _near_miss(ev: Evaluation, cfg: dict) -> None:
    """How close an eliminated stock came, and what would have to change.

    The funnel's output is pass/fail, so a stock that missed on relative
    strength by 0.3 points and one that missed by 30 are recorded identically
    — yet the first belongs on a watchlist and the second does not. Six
    hundred names in and a handful out, the ones that only just missed are the
    most useful thing in the discarded pile, and they are invisible without
    this.

    "One check away" is deliberately literal: exactly one failing check, which
    on its own would have been enough for a B-setup. It is not a softer grade
    and does not relax anything — `setup` stays ELIMINATED and Layer 5 never
    sees these.
    """
    if ev.setup != ELIMINATED:
        return
    blockers = _b_blockers(ev, cfg)
    ev.blocked_by = [c.name for c in blockers]

    unlocking = [c for c in blockers if not _b_blockers(ev, cfg, exempt=c)]
    if len(blockers) < 1 or not unlocking:
        return

    # Where several single checks would each do it, the nearest one is the one
    # worth watching. Checks whose distance is not comparable between stocks
    # sort last rather than being dropped — see `_mark_shortfall`.
    def distance(c: Check) -> tuple[int, float]:
        return (1, 0.0) if c.shortfall_ratio is None else (0, c.shortfall_ratio)

    c = min(unlocking, key=distance)
    ev.near_miss = {
        "check": c.id,
        "layer": c.layer,
        "name": c.name,
        "value": c.value,
        "needs": c.upgrade,
        "shortfall": None if c.shortfall is None else round(c.shortfall, 3),
        # In units of one ordinary session's move for this check, which is the
        # only figure that means the same thing across checks.
        "distance": (None if c.shortfall_ratio is None
                     else round(c.shortfall_ratio, 3)),
        "alternatives": [x.name for x in unlocking if x is not c],
    }


def _classify(ev: Evaluation, cfg: dict) -> None:
    """LAYER 4 — setup classification."""
    hard = [c for c in ev.checks if c.state == HARD_FAIL]
    if hard:
        ev.setup = ELIMINATED
        ev.eliminated_by = f"Layer {hard[0].layer} — {hard[0].name}: {hard[0].detail}"
        return

    l3 = [c for c in ev.checks if c.layer == "3"]
    l3_ok = sum(1 for c in l3 if c.ok)
    l3_full = sum(1 for c in l3 if c.state == PASS)

    if l3_ok <= 1:
        ev.setup = ELIMINATED
        failed = ", ".join(c.name for c in l3 if not c.ok)
        ev.eliminated_by = (f"Layer 3 — only {l3_ok} of 3 momentum signals passing "
                            f"(failing: {failed})")
        return

    band = ev.check("2B")
    stack = ev.check("2C")
    vol = ev.check("VOL")
    band_pct = ev.snapshot.ema_band_pct
    band_a_max = cfg["structure"]["band_acceptable_max"]
    require_vol = cfg["volume"].get("require_above_avg_for_A", True)

    # The RS-quality extension, when enabled, gates an A the same way the
    # framework's own soft checks do: a spike-carried move caps at B.
    quality = ev.check("1Q")

    # Everything an A-setup needs apart from the volume confirmation.
    a_structure = (
        l3_full == 3
        and band.state == PASS
        and 0 <= band_pct <= band_a_max
        and stack.state == PASS
        and (quality is None or quality.state == PASS)
    )

    if a_structure and (not require_vol or vol.state == PASS):
        ev.setup = SETUP_A
        return

    # B requires at least two Layer 3 signals and an intact-or-recovering stack.
    ev.setup = SETUP_B

    # Mid-session the volume check cannot be confirmed, so a stock that is
    # otherwise a clean A lands in B for a reason that has nothing to do with
    # the setup. Flag it rather than letting it look like a genuine B.
    if a_structure and ev.snapshot.is_live_bar:
        ev.provisional_a = True
        ev.warnings.append(
            "Every A-setup condition is met except the volume confirmation, which "
            "the framework requires at the close. Re-run after 15:30 IST to confirm."
        )

    # Distance from an A-setup. An unconfirmed volume check on a live bar is a
    # data artifact, not a flaw in the setup, so it does not count.
    soft = _soft_checks(ev)
    ev.soft_conditions = len(soft)

    limit = int(cfg.get("classification", {}).get("max_soft_conditions_for_B", 0) or 0)
    if limit and ev.soft_conditions > limit:
        ev.setup = ELIMINATED
        weak = ", ".join(c.name for c in soft)
        ev.eliminated_by = (
            f"Layer 4 — {ev.soft_conditions} conditions short of a full pass "
            f"({weak}); config allows at most {limit} for a B-setup"
        )
        return

    ev.upgrade_triggers = [
        f"{c.name}: {c.upgrade}" for c in ev.checks if c.state != PASS and c.upgrade
    ]
    if not ev.upgrade_triggers:
        ev.upgrade_triggers = ["All checks pass individually but the setup did not "
                               "meet every A-setup condition simultaneously."]
