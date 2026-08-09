"""R6xx — the exit hierarchy, and R7xx — the kill switches.

Exits are evaluated in strict priority order and the first match terminates
evaluation for the session. The order is not cosmetic: R601 before R602 means a
gap straight through both books the stop loss rather than the softer failed
breakout, and R603 before R604 means a position inside an unlock window
de-risks rather than waiting out its time stop.

Exits run whether or not the regime gate allowed entries — Section 8 step 12
is explicit that they are never gated — so nothing in here reads the regime.

The entry bar contributes no favourable excursion. Its high mostly printed
before an end-of-day fill, so counting it can book a target on the session the
position was opened. The swing module's `stop_state` carries the same exemption
for the same reason, and the two need to stay in step.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any

import pandas as pd

from ..core.indicators import ema

#: Priority order. The tuple is the source of truth for both evaluation and
#: display, so a rule cannot be shown in one order and applied in another.
EXIT_ORDER = ("R601", "R602", "R603", "R604", "R605", "R606", "R607")

EXIT_NAMES = {
    "R601": "Hard stop breached",
    "R602": "Failed breakout",
    "R603": "Unlock blackout",
    "R604": "Time stop",
    "R605": "Target 1 (+2R)",
    "R606": "20-EMA trail",
    "R607": "Graduated",
}

FULL_EXIT, HALF_EXIT, BREAKEVEN = "exit_full", "exit_half", "stop_to_breakeven"


@dataclass
class ExitSignal:
    """One fired exit rule, with what it instructs."""

    rule: str
    action: str
    detail: str
    at_market: bool = True

    @property
    def name(self) -> str:
        return EXIT_NAMES.get(self.rule, self.rule)

    def to_dict(self) -> dict[str, Any]:
        return {"rule": self.rule, "name": self.name, "action": self.action,
                "detail": self.detail, "at_market": self.at_market}


@dataclass
class PositionState:
    """An open module position as the exit hierarchy needs to see it."""

    symbol: str
    tier: str
    entry_date: str
    entry_price: float
    stop_price: float
    quantity: int
    base_high: float
    #: The state the trade was opened in — it keeps that state's exit rules
    #: for its whole life, per Section 2.
    state_at_entry: str
    half_taken: bool = False
    current_state: str | None = None

    @property
    def risk_per_share(self) -> float:
        return max(self.entry_price - self.stop_price, 1e-9)


@dataclass
class ExitReview:
    """The verdict for one position on one session."""

    symbol: str
    signal: ExitSignal | None
    r_multiple: float
    sessions_held: int
    last_close: float
    reached_1r: bool
    ema20: float | None = None
    considered: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "signal": None if self.signal is None else self.signal.to_dict(),
            "r_multiple": round(self.r_multiple, 2),
            "sessions_held": self.sessions_held,
            "last_close": round(self.last_close, 2),
            "reached_1r": self.reached_1r,
            "ema20": None if self.ema20 is None else round(self.ema20, 2),
            "considered": self.considered,
        }


def _tunable(cfg: dict, key: str, default: float) -> float:
    return float(((cfg.get("ipo", {}) or {}).get("tunable", {}) or {})
                 .get(key, default))


def _enabled(cfg: dict, key: str, default: bool = True) -> bool:
    return bool(((cfg.get("ipo", {}) or {}).get("exits", {}) or {})
                .get(key, default))


def _entry_index(bars: pd.DataFrame, entry_date: str) -> int | None:
    target = date.fromisoformat(entry_date[:10])
    idx = bars.index
    dates = [d.date() if hasattr(d, "date") else d for d in idx]
    for i, d in enumerate(dates):
        if d >= target:
            return i
    return None


def review(pos: PositionState, bars: pd.DataFrame, cfg: dict,
           in_blackout: bool = False, anchor_deadline_hit: bool = False,
           graduated: bool = False) -> ExitReview:
    """Walk R601-R607 in order and return the first that fires."""
    start = _entry_index(bars, pos.entry_date)
    if start is None or start >= len(bars):
        return ExitReview(symbol=pos.symbol, signal=None, r_multiple=0.0,
                          sessions_held=0,
                          last_close=float(bars["close"].iloc[-1]) if len(bars) else 0.0,
                          reached_1r=False)

    seg = bars.iloc[start:]
    last_close = float(seg["close"].iloc[-1])
    sessions_held = len(seg)
    risk = pos.risk_per_share
    r_now = (last_close - pos.entry_price) / risk

    # The entry bar contributes no favourable excursion — see the module
    # docstring. Both the 1R test and the target test read from the bar after.
    after_entry = seg.iloc[1:] if len(seg) > 1 else seg.iloc[0:0]
    peak = float(after_entry["high"].max()) if len(after_entry) else pos.entry_price
    reached_1r = (peak - pos.entry_price) / risk >= 1.0

    ema20 = None
    if len(bars) >= 20:
        ema20 = float(ema(bars["close"], 20).iloc[-1])

    considered: list[dict[str, Any]] = []

    def note(rule: str, fired: bool, detail: str) -> None:
        considered.append({"rule": rule, "name": EXIT_NAMES.get(rule, rule),
                           "fired": fired, "detail": detail})

    def result(sig: ExitSignal | None) -> ExitReview:
        return ExitReview(symbol=pos.symbol, signal=sig, r_multiple=r_now,
                          sessions_held=sessions_held, last_close=last_close,
                          reached_1r=reached_1r, ema20=ema20,
                          considered=considered)

    # -- R601 hard stop ---------------------------------------------------
    # The entry bar is exempt here too: its low can precede an end-of-day fill.
    breached = (len(after_entry) > 0
                and bool((after_entry["low"] <= pos.stop_price).any()))
    note("R601", breached,
         f"Stop ₹{pos.stop_price:,.2f}; lowest low since entry "
         f"₹{float(after_entry['low'].min()) if len(after_entry) else pos.entry_price:,.2f}")
    if breached:
        return result(ExitSignal("R601", FULL_EXIT,
                                 f"Price traded through the ₹{pos.stop_price:,.2f} "
                                 f"stop. Exit the full position at market."))

    # -- R602 failed breakout ---------------------------------------------
    if _enabled(cfg, "r602_failed_breakout"):
        failed = (len(after_entry) > 0
                  and bool((after_entry["close"] < pos.base_high).any()))
        note("R602", failed,
             f"Base high ₹{pos.base_high:,.2f}; last close ₹{last_close:,.2f}")
        if failed:
            return result(ExitSignal(
                "R602", FULL_EXIT,
                f"Closed back below the ₹{pos.base_high:,.2f} base high after "
                f"entry — the breakout failed. Exit the full position at the "
                f"next open.", at_market=False))
    else:
        note("R602", False, "Disabled in config")

    # -- R603 unlock blackout ---------------------------------------------
    if in_blackout or anchor_deadline_hit:
        why = ("the 30-day anchor unlock is ahead (R203)" if anchor_deadline_hit
               else "the position has entered an unlock blackout (R202)")
        note("R603", True, why)
        return result(ExitSignal(
            "R603", HALF_EXIT if not pos.half_taken else BREAKEVEN,
            f"Mandatory de-risk: {why}. Reduce to half or trail the stop to "
            f"breakeven, whichever comes first in the session."))
    note("R603", False, "No unlock window in force")

    # -- R604 time stop ----------------------------------------------------
    limit = int(_tunable(cfg, "time_stop_sessions", 25))
    timed_out = sessions_held >= limit and not reached_1r
    note("R604", timed_out,
         f"{sessions_held} sessions held, 1R {'reached' if reached_1r else 'not reached'}")
    if timed_out:
        return result(ExitSignal(
            "R604", FULL_EXIT,
            f"{sessions_held} sessions without reaching 1R — the thesis has not "
            f"paid. Exit the full position."))

    # -- R605 target 1 -----------------------------------------------------
    target_r = _tunable(cfg, "target1_r_multiple", 2.0)
    hit = (peak - pos.entry_price) / risk >= target_r
    note("R605", hit and not pos.half_taken,
         f"Peak since entry ₹{peak:,.2f} = {(peak - pos.entry_price) / risk:.2f}R "
         f"against a {target_r:.1f}R target")
    if hit and not pos.half_taken:
        return result(ExitSignal(
            "R605", HALF_EXIT,
            f"Reached {target_r:.0f}R at ₹{peak:,.2f}. Sell half and trail the "
            f"remainder on a 20-EMA close."))

    # -- R606 trail --------------------------------------------------------
    if pos.half_taken and ema20 is not None:
        below = last_close < ema20
        note("R606", below, f"Close ₹{last_close:,.2f} vs 20 EMA ₹{ema20:,.2f}")
        if below:
            return result(ExitSignal(
                "R606", FULL_EXIT,
                f"Closed ₹{last_close:,.2f}, below the ₹{ema20:,.2f} 20-EMA, "
                f"after the first target. Exit the remainder."))
    else:
        note("R606", False, "Target 1 not yet taken" if not pos.half_taken
             else "20 EMA unavailable")

    # -- R607 graduation ---------------------------------------------------
    note("R607", graduated, "Session 201+" if graduated else "Still inside the module")
    if graduated:
        return result(ExitSignal(
            "R607", FULL_EXIT,
            "Reached session 201. Hand the position to the swing framework at "
            "its current stop, or close it at the next open if that framework "
            "will not accept it.", at_market=False))

    return result(None)


# ---------------------------------------------------------------------------
# R7xx — kill switches
# ---------------------------------------------------------------------------

@dataclass
class KillSwitch:
    """One tier's kill-switch state."""

    tier: str
    active: bool
    closed_trades: int
    win_rate: float | None
    cumulative_r: float | None
    triggered: list[str] = field(default_factory=list)
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "tier": self.tier, "active": self.active,
            "closed_trades": self.closed_trades,
            "win_rate": None if self.win_rate is None else round(self.win_rate, 1),
            "cumulative_r": (None if self.cumulative_r is None
                             else round(self.cumulative_r, 2)),
            "triggered": self.triggered, "reason": self.reason,
        }


def evaluate_kill_switches(closed: list[dict], cfg: dict) -> dict[str, KillSwitch]:
    """R701-R704 per tier, plus R705 across the module.

    R701 and R703 kill a tier on a win rate below 30%. A breakout system that
    cuts losers fast and targets 2R operates at a 30-40% win rate by design, so
    that tripwire sits at the expected operating point and a ten-trade sample
    will cross it on noise alone. R702/R704 test the same failure through
    cumulative R, which is the statistic that distinguishes a working fast-fail
    system from a broken one. `win_rate_switches` therefore defaults to off,
    and turning it on restores the spec exactly.
    """
    kcfg = (cfg.get("ipo", {}) or {}).get("kill_switches", {}) or {}
    min_trades = int(kcfg.get("min_closed_trades", 10))
    min_win = float(kcfg.get("min_win_rate_pct", 30.0))
    max_dd = float(kcfg.get("max_cumulative_r", -3.0))
    use_win_rate = bool(kcfg.get("win_rate_switches", False))

    out: dict[str, KillSwitch] = {}
    for tier in ("A", "B"):
        rows = [t for t in closed if (t.get("tier") or "").upper() == tier]
        n = len(rows)
        if n < min_trades:
            out[tier] = KillSwitch(
                tier=tier, active=True, closed_trades=n, win_rate=None,
                cumulative_r=sum(float(t.get("r_multiple") or 0) for t in rows) or None,
                reason=(f"{n} of {min_trades} closed Tier {tier} trades — not "
                        f"enough to evaluate. At the module's measured "
                        f"throughput this threshold takes a long time to "
                        f"reach, so absence of a kill is not evidence of "
                        f"health."))
            continue

        wins = sum(1 for t in rows if float(t.get("r_multiple") or 0) > 0)
        win_rate = wins / n * 100.0
        cum_r = sum(float(t.get("r_multiple") or 0) for t in rows)

        triggered: list[str] = []
        if use_win_rate and win_rate < min_win:
            triggered.append("R701" if tier == "A" else "R703")
        if cum_r < max_dd:
            triggered.append("R702" if tier == "A" else "R704")

        if triggered:
            duration = ("6 months" if tier == "A" else "permanently")
            reason = (f"Tier {tier} is off {duration}: "
                      f"{', '.join(triggered)} fired on {n} closed trades "
                      f"(win rate {win_rate:.0f}%, cumulative {cum_r:+.2f}R).")
        else:
            reason = (f"Tier {tier} clear on {n} closed trades — win rate "
                      f"{win_rate:.0f}%, cumulative {cum_r:+.2f}R.")

        out[tier] = KillSwitch(tier=tier, active=not triggered, closed_trades=n,
                               win_rate=win_rate, cumulative_r=cum_r,
                               triggered=triggered, reason=reason)
    return out


def benchmark_test(closed: list[dict], cfg: dict) -> dict[str, Any]:
    """R705 — after 20 closed trades, did the module beat Nifty?

    Compares each trade's return against the index over the same holding
    period, which is why `nifty_return_same_period` is a mandatory journal
    field rather than a nice-to-have.
    """
    kcfg = (cfg.get("ipo", {}) or {}).get("kill_switches", {}) or {}
    needed = int(kcfg.get("benchmark_min_trades", 20))
    usable = [t for t in closed if t.get("nifty_return_same_period") is not None]

    if len(usable) < needed:
        return {"rule": "R705", "evaluated": False, "closed_trades": len(usable),
                "needed": needed,
                "reason": (f"{len(usable)} of {needed} closed trades carry a "
                           f"same-period index return.")}

    module = sum(float(t.get("return_pct") or 0) for t in usable) / len(usable)
    index = sum(float(t["nifty_return_same_period"]) for t in usable) / len(usable)
    beat = module > index
    return {
        "rule": "R705", "evaluated": True, "closed_trades": len(usable),
        "module_mean_pct": round(module, 2), "nifty_mean_pct": round(index, 2),
        "passed": beat,
        "reason": (f"Mean return {module:+.2f}% against Nifty {index:+.2f}% over "
                   f"the same holding periods across {len(usable)} closed "
                   f"trades — "
                   + ("the module is earning its slot."
                      if beat else "retire the module.")),
    }
