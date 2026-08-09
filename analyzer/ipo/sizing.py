"""R5xx — stop placement, position size and the portfolio caps.

The stop is where this module has to make a decision the spec left inconsistent,
so it is worth stating plainly.

R502 places the stop at `max(base_low - tick, entry - 1.5 x ATR)`. R602 exits
the whole position on a *close back below `base_high`*. For a breakout entry
just above `base_high`, R602 sits far tighter than R502 and therefore fires
first in almost every losing trade. Two consequences follow:

* R601's stop is close to unreachable. The position is sized as though it risks
  the distance down to `base_low`, while the exit that actually happens is a
  fraction of that.
* Every R multiple in the journal is measured against a denominator the trade
  never risked. R702 and R704 kill a tier at "cumulative < -3R", and if a
  typical loss books at a tenth of an R, thirty losing trades are needed to
  reach a threshold meant to be reached by three. The kill switch cannot fire.

`stop_source` chooses which reading applies:

    structural   the spec as written — size against `max(base_low - tick,
                 entry - stop_atr_mult x ATR)`.
    effective    size against the level that will actually exit the trade,
                 which is `base_high` while R602 is enabled.

`effective` is the default because it is the one under which the recorded R
means what the kill switches assume. It makes the stop distance small, so it is
paired with `min_stop_distance_atr`: without a floor, a 0.5% stop distance
turns into a position many times the account. The floor is the reason this is a
safe correction rather than a dangerous one.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .base import Base
from .checks import Check, PASS, REJECT, Verdict
from .lifecycle import LATE
from .trigger import TIER_A, Trigger

STRUCTURAL, EFFECTIVE = "structural", "effective"


@dataclass
class Sizing:
    """A sized order, or a refusal with the rule that refused it."""

    tradeable: bool
    tier: str
    entry: float
    stop: float
    quantity: int = 0
    risk_pct: float = 0.0
    risk_rupees: float = 0.0
    regime_mult: float = 1.0
    score_mult: float = 1.0
    state_mult: float = 1.0
    gap_haircut: bool = False
    stop_source: str = EFFECTIVE
    structural_stop: float | None = None
    effective_stop: float | None = None
    position_value: float = 0.0
    blocked_by: str | None = None
    reason: str = ""
    checks: list[Check] = field(default_factory=list)

    @property
    def stop_distance(self) -> float:
        return max(self.entry - self.stop, 0.0)

    def to_dict(self) -> dict[str, Any]:
        return {
            "tradeable": self.tradeable,
            "tier": self.tier,
            "entry": round(self.entry, 2),
            "stop": round(self.stop, 2),
            "stop_distance": round(self.stop_distance, 2),
            "stop_distance_pct": (round(self.stop_distance / self.entry * 100, 2)
                                  if self.entry else 0.0),
            "quantity": self.quantity,
            "risk_pct": round(self.risk_pct, 3),
            "risk_rupees": round(self.risk_rupees, 2),
            "regime_mult": round(self.regime_mult, 3),
            "score_mult": round(self.score_mult, 3),
            "state_mult": round(self.state_mult, 3),
            "gap_haircut": self.gap_haircut,
            "stop_source": self.stop_source,
            "structural_stop": (None if self.structural_stop is None
                                else round(self.structural_stop, 2)),
            "effective_stop": (None if self.effective_stop is None
                               else round(self.effective_stop, 2)),
            "position_value": round(self.position_value, 2),
            "blocked_by": self.blocked_by,
            "reason": self.reason,
            "checks": [c.to_dict() for c in self.checks],
        }


@dataclass
class ModuleBook:
    """Open module positions, as R506-R508 need to see them."""

    open_tier_a: int = 0
    open_tier_b: int = 0
    open_risk_pct: float = 0.0
    sectors: set[str] = field(default_factory=set)
    symbols: set[str] = field(default_factory=set)

    def to_dict(self) -> dict[str, Any]:
        return {
            "open_tier_a": self.open_tier_a,
            "open_tier_b": self.open_tier_b,
            "open_risk_pct": round(self.open_risk_pct, 3),
            "sectors": sorted(self.sectors),
            "symbols": sorted(self.symbols),
        }


def _frozen(cfg: dict, key: str, default: float) -> float:
    return float(((cfg.get("ipo", {}) or {}).get("frozen", {}) or {})
                 .get(key, default))


def _tunable(cfg: dict, key: str, default: float) -> float:
    return float(((cfg.get("ipo", {}) or {}).get("tunable", {}) or {})
                 .get(key, default))


def stop_for(entry: float, base: Base, atr14: float, cfg: dict
             ) -> tuple[float, float, float, str]:
    """R502 — returns (stop, structural, effective, source).

    `structural` is the spec's literal reading; `effective` is the R602 level.
    Both are always computed so the screen can show the pair and the journal
    can record which one sized the trade.
    """
    scfg = (cfg.get("ipo", {}) or {}).get("sizing", {}) or {}
    source = str(scfg.get("stop_source", EFFECTIVE)).lower()
    tick = float(scfg.get("tick_size", 0.05))

    atr_stop = entry - _tunable(cfg, "stop_atr_mult", 1.5) * atr14
    structural = max(base.base_low - tick, atr_stop)
    effective = base.base_high - tick

    if source != EFFECTIVE:
        return structural, structural, effective, STRUCTURAL

    # R602 only exits at base_high while it is switched on; with it disabled
    # the structural stop is the only one there is, and sizing against a level
    # nothing exits at would be the same defect in the other direction.
    if not bool(((cfg.get("ipo", {}) or {}).get("exits", {}) or {})
                .get("r602_failed_breakout", True)):
        return structural, structural, effective, STRUCTURAL

    floor_atr = float(scfg.get("min_stop_distance_atr", 0.5))
    floor = entry - floor_atr * atr14
    chosen = min(effective, floor)
    # Never wider than the structural stop: R601 still exits there, so risking
    # more than that distance would be risk the trade cannot actually take.
    chosen = max(chosen, structural)
    return chosen, structural, effective, EFFECTIVE


def apply(trig: Trigger, base: Base, entry: float, atr14: float,
          score_mult: float, regime_mult: float, state: str,
          book: ModuleBook, sector: str | None, market_cap_cr: float | None,
          cfg: dict) -> Sizing:
    """R501-R509 in order, stopping at the first constraint that refuses."""
    v = Verdict()
    tier = trig.tier
    capital = float(cfg.get("account", {}).get("size", 0) or 0)

    stop, structural, effective, source = stop_for(entry, base, atr14, cfg)
    sizing = Sizing(tradeable=False, tier=tier, entry=entry, stop=stop,
                    regime_mult=regime_mult, score_mult=score_mult,
                    stop_source=source, structural_stop=structural,
                    effective_stop=effective, checks=v.checks)

    if stop >= entry:
        sizing.blocked_by = "R502"
        sizing.reason = (f"Stop ₹{stop:,.2f} is not below the ₹{entry:,.2f} entry — "
                         f"the trade has no defined risk.")
        v.add(Check(id="R502", name="Stop placement", state=REJECT,
                    value=f"₹{stop:,.2f}", detail=sizing.reason))
        return sizing

    v.add(Check(id="R502", name="Stop placement", state=PASS,
                value=f"₹{stop:,.2f}",
                detail=(f"Structural stop ₹{structural:,.2f} (the wider of "
                        f"base low and {_tunable(cfg, 'stop_atr_mult', 1.5):.1f} "
                        f"ATR), R602 exit level ₹{effective:,.2f}. Sized "
                        f"against the {source} stop, "
                        f"{sizing.stop_distance / entry * 100:.2f}% away.")))

    # -- R504 score multiplier -------------------------------------------
    if score_mult <= 0:
        sizing.blocked_by = "R504"
        sizing.reason = "Confidence score is below zero — R504 skips the trade."
        v.add(Check(id="R504", name="Score multiplier", state=REJECT,
                    value=f"{score_mult:.2f}", detail=sizing.reason))
        return sizing
    v.add(Check(id="R504", name="Score multiplier", state=PASS,
                value=f"{score_mult:.2f}x", detail="Score band applied."))

    # -- R509 LATE cap ---------------------------------------------------
    state_mult = 1.0
    if state == LATE:
        cap = float(((cfg.get("ipo", {}) or {}).get("sizing", {}) or {})
                    .get("late_state_max_mult", 0.5))
        state_mult = min(1.0, cap)
        v.add(Check(id="R509", name="LATE state cap", state=PASS,
                    value=f"{state_mult:.2f}x",
                    detail=(f"Past session {int(_frozen(cfg, 'late_state_start', 126))} "
                            f"the size multiplier is capped at {cap:.2f} "
                            f"regardless of score.")))
    sizing.state_mult = state_mult

    # -- R506 position caps ----------------------------------------------
    max_a = int(_frozen(cfg, "max_open_positions_tierA", 2))
    max_b = int(_frozen(cfg, "max_open_positions_tierB", 1))
    held, cap = ((book.open_tier_a, max_a) if tier == TIER_A
                 else (book.open_tier_b, max_b))
    if held >= cap:
        sizing.blocked_by = "R506"
        sizing.reason = (f"Already holding {held} Tier {tier} position"
                         f"{'s' if held != 1 else ''}, the cap is {cap}.")
        v.add(Check(id="R506", name="Position cap", state=REJECT,
                    value=f"{held}/{cap}", detail=sizing.reason))
        return sizing
    v.add(Check(id="R506", name="Position cap", state=PASS, value=f"{held}/{cap}",
                detail=f"Room for another Tier {tier} position."))

    # -- R508 sector cap -------------------------------------------------
    if sector and sector != "Unclassified":
        if sector in book.sectors:
            sizing.blocked_by = "R508"
            sizing.reason = f"Already holding a module position in {sector}."
            v.add(Check(id="R508", name="Sector cap", state=REJECT, value=sector,
                        detail=sizing.reason))
            return sizing
        v.add(Check(id="R508", name="Sector cap", state=PASS, value=sector,
                    detail=f"No other module position in {sector}."))
    else:
        # New listings are in no NSE index, so the constituent files that give
        # every other module its sector map have nothing to say about them.
        v.add(Check(id="R508", name="Sector cap", state=PASS, value="unclassified",
                    detail=("Sector is unknown — a listing this recent is in no "
                            "NSE index, so the concentration cap cannot be "
                            "enforced for it.")))

    # -- R501/R503 size ---------------------------------------------------
    risk_pct = _frozen(cfg, f"risk_per_trade_pct_tier{tier}",
                       0.50 if tier == TIER_A else 0.25)
    effective_pct = risk_pct * regime_mult * score_mult * state_mult
    risk_rupees = capital * effective_pct / 100.0
    qty = int(risk_rupees // sizing.stop_distance) if sizing.stop_distance else 0

    # -- R505 gap-risk overlay -------------------------------------------
    gap_pct = None
    if market_cap_cr is not None:
        if market_cap_cr < _frozen(cfg, "gap_risk_mcap_small_cr", 3000):
            gap_pct = _frozen(cfg, "gap_risk_pct_under_3k_cr", 25.0)
        elif market_cap_cr < _frozen(cfg, "gap_risk_mcap_mid_cr", 10000):
            gap_pct = _frozen(cfg, "gap_risk_pct_under_10k_cr", 15.0)

    if gap_pct is not None and qty > 0:
        worst = qty * entry * gap_pct / 100.0
        limit = float(((cfg.get("ipo", {}) or {}).get("sizing", {}) or {})
                      .get("gap_risk_multiple", 2.0)) * risk_rupees
        if worst > limit:
            qty //= 2
            sizing.gap_haircut = True
            v.add(Check(id="R505", name="Gap-risk overlay", state=PASS,
                        value=f"{gap_pct:.0f}% assumed gap",
                        detail=(f"A {gap_pct:.0f}% overnight gap on ₹{market_cap_cr:,.0f} "
                                f"Cr market cap costs ₹{worst:,.0f}, more than "
                                f"{limit / risk_rupees:.0f}x the ₹{risk_rupees:,.0f} "
                                f"intended risk — size halved.")))
        else:
            v.add(Check(id="R505", name="Gap-risk overlay", state=PASS,
                        value=f"{gap_pct:.0f}% assumed gap",
                        detail=f"Worst-case gap loss ₹{worst:,.0f} is within "
                               f"{limit / risk_rupees:.0f}x intended risk."))

    if qty <= 0:
        sizing.blocked_by = "R503"
        sizing.reason = (f"Risk budget ₹{risk_rupees:,.0f} does not cover one "
                         f"share at a ₹{sizing.stop_distance:,.2f} stop distance.")
        v.add(Check(id="R503", name="Position size", state=REJECT, value="0",
                    detail=sizing.reason))
        return sizing

    # -- R507 module risk cap ---------------------------------------------
    actual_pct = qty * sizing.stop_distance / capital * 100.0 if capital else 0.0
    ceiling = _frozen(cfg, "max_module_open_risk_pct", 1.5)
    if book.open_risk_pct + actual_pct > ceiling:
        room = max(0.0, ceiling - book.open_risk_pct)
        allowed = int((capital * room / 100.0) // sizing.stop_distance)
        if allowed <= 0:
            sizing.blocked_by = "R507"
            sizing.reason = (f"Module open risk is already {book.open_risk_pct:.2f}% "
                             f"of the {ceiling:.2f}% cap.")
            v.add(Check(id="R507", name="Module risk cap", state=REJECT,
                        value=f"{book.open_risk_pct:.2f}%", detail=sizing.reason))
            return sizing
        qty = allowed
        actual_pct = qty * sizing.stop_distance / capital * 100.0
        v.add(Check(id="R507", name="Module risk cap", state=PASS,
                    value=f"{book.open_risk_pct + actual_pct:.2f}%/{ceiling:.2f}%",
                    detail=(f"Trimmed to {qty} shares so total module risk stays "
                            f"inside the {ceiling:.2f}% cap. This counts inside "
                            f"the swing framework's own cap, not on top of it.")))
    else:
        v.add(Check(id="R507", name="Module risk cap", state=PASS,
                    value=f"{book.open_risk_pct + actual_pct:.2f}%/{ceiling:.2f}%",
                    detail="Within the module's total open-risk cap."))

    sizing.tradeable = True
    sizing.quantity = qty
    sizing.risk_pct = actual_pct
    sizing.risk_rupees = qty * sizing.stop_distance
    sizing.position_value = qty * entry
    sizing.reason = (f"{qty} shares at ₹{entry:,.2f}, stop ₹{stop:,.2f} — "
                     f"₹{sizing.risk_rupees:,.0f} at risk, {actual_pct:.2f}% of "
                     f"capital.")
    return sizing
