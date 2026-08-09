"""R4xx — trigger and execution.

The trigger is evaluated on the close and produces an order for the *next*
session, so nothing here reads a price that would not have been available when
the decision was made. That matters more than usual in this module: a breakout
on a thin recent listing looks very different intraday from how it settles, and
R403 exists to stop the difference being traded.

R407's candlestick tag is recorded and deliberately inert. Section 11 lists
candlestick patterns as excluded because they are untested here, and Section 10
sets the procedure for promoting one — split hit rate by tag over 30-40 closed
trades and check the separation survives significance. Until then the tag rides
along in the journal and is read by nothing, which is the same arrangement the
swing module uses for its own chart patterns.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pandas as pd

from ..core.patterns import _Bars, _bullish_engulfing, _hammer, _inside_bar_breakout
from .base import Base
from .checks import Check, PASS, REJECT, REJECT_DATA, Verdict

TIER_A, TIER_B = "A", "B"


@dataclass
class Trigger:
    """A fired breakout, with the order it implies."""

    tier: str
    trigger_close: float
    base_high: float
    volume: float
    avg_volume_20: float
    volume_mult: float
    limit_price: float
    max_open_price: float
    vwap_since_listing: float | None = None
    candlestick_tag: str = "none"

    def to_dict(self) -> dict[str, Any]:
        return {
            "tier": self.tier,
            "trigger_close": round(self.trigger_close, 2),
            "base_high": round(self.base_high, 2),
            "volume": int(self.volume),
            "avg_volume_20": int(self.avg_volume_20),
            "volume_mult": round(self.volume_mult, 2),
            "limit_price": round(self.limit_price, 2),
            "max_open_price": round(self.max_open_price, 2),
            "vwap_since_listing": (None if self.vwap_since_listing is None
                                   else round(self.vwap_since_listing, 2)),
            "candlestick_tag": self.candlestick_tag,
        }


def _tunable(cfg: dict, key: str, default: float) -> float:
    return float(((cfg.get("ipo", {}) or {}).get("tunable", {}) or {})
                 .get(key, default))


def _frozen(cfg: dict, key: str, default: float) -> float:
    return float(((cfg.get("ipo", {}) or {}).get("frozen", {}) or {})
                 .get(key, default))


def vwap_since_listing(bars: pd.DataFrame) -> float | None:
    """Volume-weighted average price across the whole listed history.

    Tier B's extra condition. On a listing this is a meaningful level — it is
    the average price every share that changed hands since day one was bought
    at, which for a stock with no other history is the closest thing to a
    cost basis for the float.
    """
    vol = bars["volume"].fillna(0.0)
    total = float(vol.sum())
    if total <= 0:
        return None
    typical = (bars["high"] + bars["low"] + bars["close"]) / 3.0
    return float((typical * vol).sum() / total)


def candlestick_tag(bars: pd.DataFrame, cfg: dict) -> str:
    """R407 — name the trigger candle. Recorded, never acted on.

    Reuses the swing module's own detectors rather than defining a second set
    of thresholds for the same shapes; a tag that meant something different
    here than on the stock's chart would be worse than no tag.
    """
    if len(bars) < 3:
        return "none"
    p = ((cfg.get("patterns", {}) or {}).get("daily", {}) or {})
    b = _Bars(bars)
    i = len(bars) - 1
    for name, fn in (("bullish_engulfing", _bullish_engulfing),
                     ("inside_bar_breakout", _inside_bar_breakout),
                     ("hammer", _hammer)):
        try:
            if fn(b, i, p):
                return name
        except Exception:
            continue
    # Marubozu is not in the shared catalogue: a body spanning nearly the whole
    # range is trivial to state and the spec names it explicitly.
    o, h, low, c = (float(bars["open"].iloc[i]), float(bars["high"].iloc[i]),
                    float(bars["low"].iloc[i]), float(bars["close"].iloc[i]))
    rng = h - low
    if rng > 0 and c > o and (c - o) / rng >= float(p.get("marubozu_body", 0.9)):
        return "marubozu"
    return "none"


def evaluate(bars: pd.DataFrame, base: Base, tier: str, cfg: dict
             ) -> tuple[Trigger | None, Verdict]:
    """R401/R402 on today's close, plus the order R404/R405 imply."""
    v = Verdict()
    vol_window = int(((cfg.get("ipo", {}) or {}).get("base", {}) or {})
                     .get("avg_volume_sessions", 20))

    if len(bars) < vol_window + 1:
        v.add(Check(id="R401", name="Breakout trigger", state=REJECT_DATA,
                    value=f"{len(bars)} bars",
                    detail=f"Needs {vol_window + 1} bars for a "
                           f"{vol_window}-session average volume.",
                    missing_field="ohlcv"))
        return None, v

    close = float(bars["close"].iloc[-1])
    volume = float(bars["volume"].iloc[-1])
    avg20 = float(bars["volume"].iloc[-(vol_window + 1):-1].mean())
    rule = "R401" if tier == TIER_A else "R402"
    needed = _tunable(cfg,
                      "breakout_volume_mult_tierA" if tier == TIER_A
                      else "breakout_volume_mult_tierB",
                      1.80 if tier == TIER_A else 2.50)

    broke = close > base.base_high
    mult = volume / avg20 if avg20 else 0.0
    heavy = mult >= needed

    if not broke:
        v.add(Check(id=rule, name=f"Tier {tier} trigger", state=REJECT,
                    value=f"₹{close:,.2f} vs ₹{base.base_high:,.2f}",
                    detail=(f"The close is {(close / base.base_high - 1) * 100:+.2f}% "
                            f"against the base high — no breakout. R403: intraday "
                            f"breaches do not count.")))
        return None, v
    if not heavy:
        v.add(Check(id=rule, name=f"Tier {tier} trigger", state=REJECT,
                    value=f"{mult:.2f}x",
                    detail=(f"Closed above the base high but on {mult:.2f}x the "
                            f"{vol_window}-session average volume, short of the "
                            f"{needed:.2f}x this tier needs.")))
        return None, v

    vwap = None
    if tier == TIER_B:
        vwap = vwap_since_listing(bars)
        if vwap is None:
            v.add(Check(id="R402", name="Tier B trigger", state=REJECT_DATA,
                        value="no vwap",
                        detail="VWAP since listing could not be computed.",
                        missing_field="ohlcv"))
            return None, v
        if close <= vwap:
            v.add(Check(id="R402", name="Tier B trigger", state=REJECT,
                        value=f"₹{close:,.2f} vs VWAP ₹{vwap:,.2f}",
                        detail=("Broke out on volume but is still below the "
                                "volume-weighted average price since listing — "
                                "the average holder is under water.")))
            return None, v

    v.add(Check(id=rule, name=f"Tier {tier} trigger", state=PASS,
                value=f"{mult:.2f}x on a ₹{close:,.2f} close",
                detail=(f"Closed ₹{close:,.2f} above the ₹{base.base_high:,.2f} "
                        f"base high on {mult:.2f}x average volume"
                        + (f", and above the ₹{vwap:,.2f} listing VWAP." if vwap
                           else "."))))

    limit_pct = float(_frozen(cfg, "entry_limit_premium_pct", 0.5))
    gap_pct = _frozen(cfg, "max_gap_above_trigger_pct", 3.0)
    trig = Trigger(
        tier=tier, trigger_close=close, base_high=base.base_high, volume=volume,
        avg_volume_20=avg20, volume_mult=mult,
        limit_price=close * (1.0 + limit_pct / 100.0),
        max_open_price=close * (1.0 + gap_pct / 100.0),
        vwap_since_listing=vwap,
        candlestick_tag=candlestick_tag(bars, cfg))
    return trig, v


def check_fill(trig: Trigger, next_open: float, next_high: float,
               next_low: float, cfg: dict) -> Check:
    """R404/R405 applied to the following session — did the order fill?

    Used by the shadow tracker to decide whether a signalled trade would have
    become a position. A gap beyond the limit is a skip, not a chase, and a
    session that never traded down to the limit simply did not fill.
    """
    if next_open > trig.max_open_price:
        return Check(id="R405", name="Gap skip", state=REJECT,
                     value=f"open ₹{next_open:,.2f}",
                     detail=(f"Opened above ₹{trig.max_open_price:,.2f} "
                             f"({(next_open / trig.trigger_close - 1) * 100:+.1f}% "
                             f"on the trigger close) — the edge is already "
                             f"spent, skip the trade entirely."))
    if next_low > trig.limit_price:
        return Check(id="R404", name="Execution", state=REJECT,
                     value=f"low ₹{next_low:,.2f}",
                     detail=(f"Never traded down to the ₹{trig.limit_price:,.2f} "
                             f"limit. Cancel, no chase."))
    fill = min(trig.limit_price, next_open) if next_open <= trig.limit_price \
        else trig.limit_price
    return Check(id="R404", name="Execution", state=PASS,
                 value=f"filled ₹{fill:,.2f}",
                 detail=f"Limit at ₹{trig.limit_price:,.2f} filled at ₹{fill:,.2f}.")


def fill_price(trig: Trigger, next_open: float, next_low: float) -> float | None:
    """The price R404 would have filled at, or None when it would not have."""
    if next_open > trig.max_open_price or next_low > trig.limit_price:
        return None
    return min(trig.limit_price, next_open)
