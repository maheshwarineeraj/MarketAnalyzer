"""LAYER 0 — Market regime.

Run before looking at any stock. The regime sets how much risk is allowed for
the session; individual setups do not override it.

The framework's regime table has one gap: it specifies Full Risk as "Nifty
above a RISING 50 DMA + VIX below 15", but does not say what happens when
Nifty is above a FLAT or FALLING 50 DMA with VIX below 15. Step 1 of the
document resolves it — "50 DMA slope is flat/falling -> market structure is
weak, reduce risk" — so that case is mapped to Half Risk. The reasoning
output always states which rule fired.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import pandas as pd

from ..core.indicators import sma

FULL_RISK = "FULL_RISK"
HALF_RISK = "HALF_RISK"
NO_NEW_LONGS = "NO_NEW_LONGS"

REGIME_LABEL = {
    FULL_RISK: "Full Risk",
    HALF_RISK: "Half Risk",
    NO_NEW_LONGS: "No New Longs",
}


@dataclass
class Regime:
    regime: str
    max_positions: int
    max_total_risk_pct: float

    nifty_close: float
    nifty_ma: float
    nifty_above_ma: bool
    nifty_ma_slope: float          # change in the 50 DMA over the lookback
    nifty_ma_rising: bool

    vix: float
    vix_prev: float
    vix_rising: bool

    reason: str
    # Scales per-trade risk. The framework's VIX table calls for half position
    # sizes in the Half Risk regime, which an aggregate cap alone does not
    # deliver — one A-setup would otherwise still take full size.
    size_multiplier: float = 1.0
    checks: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    as_of: str = ""

    @property
    def label(self) -> str:
        return REGIME_LABEL.get(self.regime, self.regime)

    @property
    def allows_new_entries(self) -> bool:
        return self.regime != NO_NEW_LONGS

    def to_dict(self) -> dict:
        return {
            "regime": self.regime,
            "label": self.label,
            "max_positions": self.max_positions,
            "max_total_risk_pct": self.max_total_risk_pct,
            "size_multiplier": self.size_multiplier,
            "nifty_close": round(self.nifty_close, 2),
            "nifty_ma": round(self.nifty_ma, 2),
            "nifty_above_ma": self.nifty_above_ma,
            "nifty_ma_slope": round(self.nifty_ma_slope, 2),
            "nifty_ma_rising": self.nifty_ma_rising,
            "vix": round(self.vix, 2),
            "vix_prev": round(self.vix_prev, 2),
            "vix_rising": self.vix_rising,
            "reason": self.reason,
            "checks": self.checks,
            "warnings": self.warnings,
            "as_of": self.as_of,
            "allows_new_entries": self.allows_new_entries,
        }


def assess(nifty: pd.DataFrame, vix: pd.DataFrame, cfg: dict) -> Regime:
    """Evaluate Layer 0 from Nifty 50 and India VIX daily history."""
    r = cfg["regime"]
    period = int(r["nifty_ma_period"])
    slope_look = int(r["nifty_slope_lookback"])
    vix_look = int(r["vix_direction_lookback"])

    warnings: list[str] = []

    if nifty is None or len(nifty) < period + slope_look:
        raise ValueError(
            f"Nifty history too short for a {period} DMA with a "
            f"{slope_look}-session slope (need {period + slope_look} bars)"
        )

    ma = sma(nifty["close"], period)
    nifty_close = float(nifty["close"].iloc[-1])
    nifty_ma = float(ma.iloc[-1])
    ma_then = float(ma.iloc[-1 - slope_look])
    slope = nifty_ma - ma_then
    above = nifty_close > nifty_ma
    rising = slope > 0

    if vix is None or len(vix) < vix_look + 1:
        raise ValueError(f"India VIX history too short (need {vix_look + 1} bars)")

    vix_now = float(vix["close"].iloc[-1])
    vix_then = float(vix["close"].iloc[-1 - vix_look])
    vix_rising = vix_now > vix_then

    # The two series must be looking at the same session, or the regime is a
    # blend of two different days.
    n_date, v_date = nifty.index[-1].date(), vix.index[-1].date()
    if n_date != v_date:
        warnings.append(
            f"Nifty last bar is {n_date} but India VIX last bar is {v_date}. "
            f"The regime call mixes two sessions — re-run once both update."
        )

    full_below = float(r["vix_full_risk_below"])
    half_below = float(r["vix_half_risk_below"])

    # Decision order follows the framework's regime table. Row 3 (sit out) is
    # evaluated before row 4 (the VIX-falling exception) can rescue it.
    if not above:
        regime = NO_NEW_LONGS
        reason = (f"Nifty {nifty_close:,.0f} is below its {period} DMA "
                  f"{nifty_ma:,.0f} — market structure is broken. No new longs.")
    elif vix_now > half_below:
        if not vix_rising and rising:
            regime = HALF_RISK
            reason = (f"VIX {vix_now:.2f} is above {half_below:.0f} but falling "
                      f"(was {vix_then:.2f} {vix_look} sessions ago) and Nifty holds a "
                      f"rising {period} DMA — fear is resolving. Half risk, B-setups only.")
        else:
            regime = NO_NEW_LONGS
            if vix_rising:
                reason = (f"VIX {vix_now:.2f} is above {half_below:.0f} and rising "
                          f"(was {vix_then:.2f}) — stops get hit randomly. Sit out.")
            else:
                reason = (f"VIX {vix_now:.2f} is above {half_below:.0f} and falling, but the "
                          f"{period} DMA is not rising (slope {slope:+.1f}) — the "
                          f"framework's exception needs both. Sit out.")
    elif vix_now >= full_below:
        regime = HALF_RISK
        reason = (f"Nifty is above its {period} DMA and VIX {vix_now:.2f} is in the "
                  f"{full_below:.0f}-{half_below:.0f} band — half risk, B-setups only.")
    elif rising:
        regime = FULL_RISK
        reason = (f"Nifty {nifty_close:,.0f} is above a rising {period} DMA "
                  f"(slope {slope:+.1f} over {slope_look} sessions) and VIX {vix_now:.2f} "
                  f"is below {full_below:.0f} — full risk.")
    else:
        # Above the MA, calm VIX, but the MA itself is flat or rolling over.
        regime = HALF_RISK
        reason = (f"Nifty is above its {period} DMA and VIX {vix_now:.2f} is calm, but the "
                  f"{period} DMA slope is {slope:+.1f} over {slope_look} sessions — flat or "
                  f"falling. Framework Step 1 calls this weak structure: half risk.")

    caps = cfg["regime"]["caps"][regime]

    checks = [
        {
            "id": "0.1",
            "name": f"Nifty vs {period} DMA",
            "value": f"{nifty_close:,.0f} vs {nifty_ma:,.0f}",
            "pass": above,
            "detail": (f"Nifty is {'above' if above else 'below'} its {period} DMA by "
                       f"{abs(nifty_close - nifty_ma) / nifty_ma * 100:.2f}%"),
        },
        {
            "id": "0.2",
            "name": f"{period} DMA slope",
            "value": f"{slope:+.1f} over {slope_look} sessions",
            "pass": rising,
            "detail": ("Rising — trend intact" if rising
                       else "Flat or falling — structure weakening"),
        },
        {
            "id": "0.3",
            "name": "India VIX level",
            "value": f"{vix_now:.2f}",
            "pass": vix_now < half_below,
            "detail": (f"Below {full_below:.0f}: calm, full risk" if vix_now < full_below
                       else f"{full_below:.0f}-{half_below:.0f}: elevated, half risk"
                       if vix_now < half_below
                       else f"Above {half_below:.0f}: volatile"),
        },
        {
            "id": "0.4",
            "name": "India VIX direction",
            "value": f"{vix_now:.2f} vs {vix_then:.2f} ({vix_look}d ago)",
            "pass": not vix_rising,
            "detail": "Rising — fear building" if vix_rising else "Falling — fear resolving",
        },
    ]

    return Regime(
        regime=regime,
        max_positions=int(caps["max_positions"]),
        max_total_risk_pct=float(caps["max_total_risk_pct"]),
        size_multiplier=float(caps.get("size_multiplier", 1.0)),
        nifty_close=nifty_close,
        nifty_ma=nifty_ma,
        nifty_above_ma=above,
        nifty_ma_slope=slope,
        nifty_ma_rising=rising,
        vix=vix_now,
        vix_prev=vix_then,
        vix_rising=vix_rising,
        reason=reason,
        checks=checks,
        warnings=warnings,
        as_of=str(n_date),
    )
