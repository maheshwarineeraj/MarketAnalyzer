"""R3xx — base detection.

The base runs from the highest high in the trailing lookback to the current
session. Two consequences of that definition are worth stating, because they
are not obvious and they shape everything downstream:

* `base_len >= 15` (R301) means the stock has *not* made a new high for
  fifteen sessions. Combined with R401's "close above base_high", the module
  buys a new multi-week high out of a quiet, shallow consolidation, and by
  construction it can never buy a stock that keeps printing new highs.
* The base's own high is the trigger level, so a base that never formed has no
  level to break, which is why R301-R304 are gates rather than score inputs.

Three defects in the rules as written change what they measure. All three are
corrected by default and each correction can be switched off, so the literal
spec remains reachable and the difference is measurable rather than argued
about.

**The base includes the bar that breaks it.** This one is fatal rather than
merely inaccurate. `base_high_idx = argmax(high[-lookback:])` searches a window
that ends at the current session, and R401 fires when `close > base_high`. But
a close above the base high implies a *high* above it too, so on the session a
breakout qualifies, `argmax` moves to that bar, `base_len` collapses to 1, and
R301 rejects the base the trigger was about to fire on. R301 and R401 are
mutually exclusive as specified, and the module can never produce a signal. The
correction searches for the base high among the bars *before* the current one,
which is what "does today close above the structure that already existed" has
to mean for the question to be answerable at all.

**R303's denominator is one bar.** `ATR(10)[base_high_idx]` samples volatility
at the base's highest bar — typically its widest, since a high is usually made
on an expansion. That inflates the denominator and passes the contraction test
for the wrong reason. The correction averages the ATR over the first few bars
of the base.

**R304's denominator contains its numerator.** `mean(volume[-5:]) <=
mean(volume[base_high_idx:]) * 0.70` measures the last five sessions against a
window that includes those same five sessions. At the EARLY relaxation of
`base_len >= 8` they are five eighths of it, and the test becomes close to
unsatisfiable regardless of what volume actually did. The correction excludes
the trailing window from the baseline.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pandas as pd

from ..core.indicators import atr
from .checks import Check, PASS, REJECT, REJECT_DATA, Verdict
from .lifecycle import EARLY


@dataclass
class Base:
    """A detected consolidation, and the readings that qualified it."""

    base_high: float
    base_low: float
    base_len: int
    #: Absolute row offset of the base's high bar within the bar frame.
    high_index: int
    depth_pct: float
    atr_now: float
    atr_reference: float
    atr_ratio: float
    volume_recent: float
    volume_baseline: float
    volume_ratio: float
    relaxed: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "base_high": round(self.base_high, 2),
            "base_low": round(self.base_low, 2),
            "base_len": self.base_len,
            "depth_pct": round(self.depth_pct, 2),
            "atr_ratio": round(self.atr_ratio, 3),
            "atr_now": round(self.atr_now, 2),
            "atr_reference": round(self.atr_reference, 2),
            "volume_ratio": round(self.volume_ratio, 3),
            "relaxed": self.relaxed,
        }


def _tunable(cfg: dict, key: str, default: float) -> float:
    return float(((cfg.get("ipo", {}) or {}).get("tunable", {}) or {})
                 .get(key, default))


def _correction(cfg: dict, key: str, default: bool = True) -> bool:
    return bool(((cfg.get("ipo", {}) or {}).get("corrections", {}) or {})
                .get(key, default))


def thresholds(state: str, cfg: dict) -> tuple[int, float]:
    """Minimum base length and ATR contraction ceiling for a lifecycle state.

    EARLY relaxes the length to 8 and tightens the contraction to 0.50 — the
    early tier gets less structure to read, so the spec asks the structure it
    does have to be quieter.
    """
    bcfg = (cfg.get("ipo", {}) or {}).get("base", {}) or {}
    if state == EARLY:
        return (int(bcfg.get("early_min_sessions", 8)),
                float(bcfg.get("early_atr_contraction_ratio", 0.50)))
    return (int(_tunable(cfg, "base_min_sessions", 15)),
            _tunable(cfg, "atr_contraction_ratio", 0.60))


def detect(bars: pd.DataFrame, session_age: int, state: str, cfg: dict
           ) -> tuple[Base | None, Verdict]:
    """Run R301-R304 and return the base when all four pass.

    The verdict is returned whether or not a base was found: knowing that a
    stock failed on depth rather than on length is most of the value of the
    watchlist.
    """
    v = Verdict()
    bcfg = (cfg.get("ipo", {}) or {}).get("base", {}) or {}
    min_len, atr_ceiling = thresholds(state, cfg)
    relaxed = state == EARLY

    max_lookback = int(bcfg.get("max_lookback_sessions", 60))
    lookback = min(max(session_age - 1, 0), max_lookback, len(bars))
    atr_period = int(bcfg.get("atr_period", 10))

    if lookback < 2 or len(bars) < atr_period + 2:
        v.add(Check(id="R301", name="Base length", state=REJECT_DATA,
                    value=f"{len(bars)} bars",
                    detail=(f"Needs at least {atr_period + 2} bars to measure a "
                            f"base; {len(bars)} available."),
                    missing_field="ohlcv"))
        return None, v

    # The current session is the candidate breakout, so it cannot also be the
    # structure being broken — see this module's docstring.
    searchable = (bars.iloc[:-1] if _correction(cfg, "r301_exclude_trigger_bar")
                  and len(bars) > 2 else bars)
    lookback = min(lookback, len(searchable))
    window = searchable.iloc[-lookback:]
    high_offset = int(window["high"].values.argmax())
    gi = len(searchable) - lookback + high_offset

    base_high = float(bars["high"].iloc[gi])
    base_low = float(bars["low"].iloc[gi:].min())
    base_len = len(bars) - gi

    # -- R301 base length ------------------------------------------------
    ok = base_len >= min_len
    v.add(Check(id="R301", name="Base length", state=PASS if ok else REJECT,
                value=f"{base_len} sessions",
                detail=(f"The high of the last {lookback} sessions was "
                        f"{base_len} sessions ago, "
                        f"{'at or past' if ok else 'short of'} the {min_len}-session "
                        f"minimum{' (EARLY relaxation)' if relaxed else ''}.")))
    if not ok:
        return None, v

    # -- R302 depth ------------------------------------------------------
    depth = (base_high - base_low) / base_high * 100.0
    max_depth = _tunable(cfg, "base_max_depth_pct", 25.0)
    ok = depth <= max_depth
    v.add(Check(id="R302", name="Base depth", state=PASS if ok else REJECT,
                value=f"{depth:.1f}%",
                detail=(f"₹{base_high:,.2f} down to ₹{base_low:,.2f} is "
                        f"{depth:.1f}%, {'within' if ok else 'beyond'} the "
                        f"{max_depth:.0f}% limit. Deeper implies mispricing "
                        f"rather than accumulation.")))
    if not ok:
        return None, v

    # -- R303 ATR contraction --------------------------------------------
    a = atr(bars["high"], bars["low"], bars["close"], atr_period)
    atr_now = float(a.iloc[-1])
    # In EARLY the base can begin inside the ATR warm-up, where the indicator
    # is not yet defined. Reading the reference from the first bar that IS
    # defined keeps the rule measurable on exactly the young listings it was
    # relaxed for; the alternative is to reject them for a reason that is about
    # the indicator rather than the stock. The window is short there, so the
    # basis string names which bars were actually used.
    defined = a.iloc[gi:].dropna()
    smooth = _correction(cfg, "r303_smooth_reference_atr")
    if smooth:
        span = int(bcfg.get("atr_reference_bars", 5))
        ref_slice = defined.iloc[:span]
        atr_ref = float(ref_slice.mean()) if len(ref_slice) else float("nan")
        basis = (f"mean ATR({atr_period}) over the first {len(ref_slice)} "
                 f"measurable bars of the base")
    else:
        atr_ref = float(defined.iloc[0]) if len(defined) else float("nan")
        basis = f"ATR({atr_period}) at the base's high bar"

    if not atr_ref or pd.isna(atr_ref) or pd.isna(atr_now):
        v.add(Check(id="R303", name="ATR contraction", state=REJECT_DATA,
                    value="unavailable",
                    detail="ATR could not be computed across the base.",
                    missing_field="ohlcv"))
        return None, v

    ratio = atr_now / atr_ref
    ok = ratio <= atr_ceiling
    v.add(Check(id="R303", name="ATR contraction", state=PASS if ok else REJECT,
                value=f"{ratio:.2f}",
                detail=(f"ATR({atr_period}) is {atr_now:.2f} against {atr_ref:.2f} "
                        f"({basis}) — a ratio of {ratio:.2f} against a ceiling of "
                        f"{atr_ceiling:.2f}. "
                        f"{'Volatility has contracted.' if ok else 'Still too wide.'}")))
    if not ok:
        return None, v

    # -- R304 volume dry-up ----------------------------------------------
    recent_n = int(bcfg.get("dryup_recent_sessions", 5))
    recent = float(bars["volume"].iloc[-recent_n:].mean())
    exclude = _correction(cfg, "r304_exclude_recent_from_baseline")
    if exclude and base_len > recent_n:
        baseline_slice = bars["volume"].iloc[gi:-recent_n]
        basis = (f"the base's first {len(baseline_slice)} sessions, excluding the "
                 f"trailing {recent_n}")
    else:
        baseline_slice = bars["volume"].iloc[gi:]
        basis = f"all {len(baseline_slice)} sessions of the base"
    baseline = float(baseline_slice.mean()) if len(baseline_slice) else 0.0

    if not baseline:
        v.add(Check(id="R304", name="Volume dry-up", state=REJECT_DATA,
                    value="no baseline",
                    detail="The base has no volume history to compare against.",
                    missing_field="ohlcv"))
        return None, v

    vol_ratio = recent / baseline
    ceiling = _tunable(cfg, "volume_dryup_ratio", 0.70)
    ok = vol_ratio <= ceiling
    v.add(Check(id="R304", name="Volume dry-up", state=PASS if ok else REJECT,
                value=f"{vol_ratio:.2f}",
                detail=(f"The last {recent_n} sessions averaged "
                        f"{recent:,.0f} shares against {baseline:,.0f} across "
                        f"{basis} — {vol_ratio:.2f} against a ceiling of "
                        f"{ceiling:.2f}. "
                        f"{'Supply has dried up.' if ok else 'Still distributing.'}")))
    if not ok:
        return None, v

    return Base(base_high=base_high, base_low=base_low, base_len=base_len,
                high_index=gi, depth_pct=depth, atr_now=atr_now,
                atr_reference=atr_ref, atr_ratio=ratio, volume_recent=recent,
                volume_baseline=baseline, volume_ratio=vol_ratio,
                relaxed=relaxed), v
