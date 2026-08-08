"""STOPS AND EXITS — managing a position after the fill.

Layers 0-5 decide what to buy and how much of it. This is the other half of the
framework: the stop that goes in immediately, the two stages that move it, and
the five triggers that trim or close the position.

    initial     entry - 2x ATR, from the moment the order fills
    breakeven   once the trade is 1x ATR in profit
    trailing    after 2x ATR of profit, 1x ATR below the most recent swing low

Nothing here is stored. Every level is replayed from the bars since entry each
time it is asked for. A saved stop would be a second copy of something the
price history already determines, and the two would disagree the first time an
entry price or date was corrected. Replaying also puts the ratchet on the
actual path the trade took: the stop is the running maximum of the rule, not
its value today, and a stop-out is dated to the session whose low reached it
rather than only noticed on the day someone looks.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

import pandas as pd

from ..core.datafeed import DataFeed, bar_is_live, sessions_until
from ..core.indicators import (InsufficientData, Snapshot, compute, _as_date,
                               _label, swing_low_pivots)
from .risk import Portfolio, Position

log = logging.getLogger(__name__)

STAGE_INITIAL = "initial"
STAGE_BREAKEVEN = "breakeven"
STAGE_TRAILING = "trailing"

# What the framework tells you to do, not how bad it is. A trigger that says
# "consider trimming" is not a lesser version of "exit full position".
ACTION_EXIT = "exit"
ACTION_TRIM = "trim"
ACTION_TIGHTEN = "tighten"
ACTION_HOLD = "hold"

ACTION_RANK = {ACTION_EXIT: 3, ACTION_TRIM: 2, ACTION_TIGHTEN: 1, ACTION_HOLD: 0}


@dataclass
class StopState:
    """Where the stop sits today, and every level behind that answer."""

    stage: str
    price: float
    basis: str
    initial: float
    breakeven: float | None = None       # None until the 1x ATR milestone
    trail: float | None = None           # None until the 2x ATR milestone
    swing_low: float | None = None
    swing_low_date: str | None = None
    peak: float = 0.0
    peak_date: str | None = None
    mfe_atr: float = 0.0                 # best excursion since entry, in ATRs
    hit_date: str | None = None          # the session whose low reached the stop
    hit_price: float | None = None

    @property
    def moved(self) -> bool:
        return round(self.price, 2) != round(self.initial, 2)

    def to_dict(self) -> dict[str, Any]:
        return {
            "stage": self.stage, "price": round(self.price, 2),
            "basis": self.basis, "initial": round(self.initial, 2),
            "breakeven": None if self.breakeven is None else round(self.breakeven, 2),
            "trail": None if self.trail is None else round(self.trail, 2),
            "swing_low": None if self.swing_low is None else round(self.swing_low, 2),
            "swing_low_date": self.swing_low_date,
            "peak": round(self.peak, 2), "peak_date": self.peak_date,
            "mfe_atr": round(self.mfe_atr, 2), "moved": self.moved,
            "hit_date": self.hit_date,
            "hit_price": None if self.hit_price is None else round(self.hit_price, 2),
        }


def _pivot_offsets(df: pd.DataFrame, start: int, pivot_bars: int
                   ) -> list[tuple[int, float, str]]:
    """Swing lows printed on or after `start`, as (row, low, date).

    Pivots are found on the whole history so a low sitting near the entry still
    has its left-hand neighbours, but only those printed since entry are
    offered to the trail — an earlier one describes a move this position was
    not in.
    """
    mask = swing_low_pivots(df["low"], pivot_bars).to_numpy()
    lows = df["low"].to_numpy()
    return [(i, float(lows[i]), _label(df.index[i]))
            for i in range(start, len(df)) if mask[i]]


def stop_state(df: pd.DataFrame, start: int, entry: float, initial: float,
               atr: float, cfg: dict) -> StopState:
    """Replay the stop rules bar by bar from `start` to the last session.

    Walking rather than evaluating today alone is what makes the ratchet real:
    the trail follows the *most recent* swing low, which can print lower than
    an earlier one, so today's rule and the highest level the rule ever reached
    are different numbers.
    """
    e = cfg["exits"]
    be_at = float(e["breakeven_at_atr"])
    trail_at = float(e["trail_after_atr"])
    offset = float(e["trail_below_swing_low_atr"]) * atr
    ratchet = bool(e.get("stop_never_loosens", True))
    on_high = e.get("milestone_basis", "high") == "high"

    favour = (df["high"] if on_high else df["close"]).to_numpy()
    lows, closes = df["low"].to_numpy(), df["close"].to_numpy()
    pivots = _pivot_offsets(df, start, int(e["swing_pivot_bars"]))
    lag = int(e["swing_pivot_bars"])

    st = StopState(stage=STAGE_INITIAL, price=initial, initial=initial, basis="",
                   peak=float(closes[start]), peak_date=_label(df.index[start]))
    seen = 0

    for i in range(start, len(df)):
        # The stop in force during a session is the one earlier bars set, so the
        # hit is tested before this bar updates anything. The entry bar itself
        # is exempt: a fill price says nothing about where in that day's range
        # the position was opened.
        if i > start and lows[i] <= st.price:
            st.hit_date, st.hit_price = _label(df.index[i]), st.price
            break

        # ...and for the same reason the entry bar's high is not profit. A scan
        # is end-of-day, so most of that range printed before the fill; counting
        # it can move the stop to breakeven on day one off a move the position
        # was never in.
        value = float(closes[i] if i == start else favour[i])
        if value > st.peak:
            st.peak, st.peak_date = value, _label(df.index[i])
        st.mfe_atr = (st.peak - entry) / atr if atr > 0 else 0.0

        # A swing low is only knowable `lag` sessions after it prints.
        while seen < len(pivots) and pivots[seen][0] + lag <= i:
            _, st.swing_low, st.swing_low_date = pivots[seen]
            seen += 1

        # The peak only rises, so a stage is never given back once reached.
        if st.mfe_atr >= trail_at and st.swing_low is not None:
            st.stage = STAGE_TRAILING
            st.trail = st.swing_low - offset
            candidate = st.trail
        elif st.mfe_atr >= be_at:
            st.stage = STAGE_BREAKEVEN
            candidate = entry
        else:
            candidate = initial
        if st.mfe_atr >= be_at:
            st.breakeven = entry

        st.price = max(st.price, candidate) if ratchet else candidate

    st.basis = _stop_basis(st, entry, atr, cfg)
    return st


def _stop_basis(st: StopState, entry: float, atr: float, cfg: dict) -> str:
    """One sentence saying why the stop is where it is."""
    e = cfg["exits"]
    if st.stage == STAGE_TRAILING:
        line = (f"Trailing {e['trail_below_swing_low_atr']}x ATR below the "
                f"{st.swing_low_date} swing low of ₹{st.swing_low:,.2f}")
        if st.trail is not None and round(st.price, 2) > round(st.trail, 2):
            line += (f" — that computes ₹{st.trail:,.2f}, below the ₹{st.price:,.2f} "
                     f"already in place, so the higher level stands")
        return line
    if st.stage == STAGE_BREAKEVEN:
        line = (f"At breakeven — the trade reached {e['breakeven_at_atr']}x ATR "
                f"in profit, so the entry price is the stop")
        if st.mfe_atr >= float(e["trail_after_atr"]):
            line += (f". Past {e['trail_after_atr']}x ATR, but no swing low has "
                     f"printed since entry for the trail to sit under")
        return line
    return (f"Initial stop: {cfg['portfolio']['atr_stop_multiple']}x ATR "
            f"(₹{atr:,.2f}) below the ₹{entry:,.2f} entry. Best excursion so far "
            f"is {st.mfe_atr:.2f}x ATR, short of the {e['breakeven_at_atr']}x "
            f"that moves it")


def _trigger(tid: str, name: str, fired: bool, action: str, value: str,
             detail: str, exit_reason: str | None = None) -> dict[str, Any]:
    return {"id": tid, "name": name, "fired": bool(fired),
            "action": action if fired else ACTION_HOLD, "value": value,
            "detail": detail, "exit_reason": exit_reason}


def exit_triggers(st: StopState, snap: Snapshot, entry: float, atr: float,
                  regime: Any, cfg: dict,
                  earnings_sessions: int | None = None) -> list[dict[str, Any]]:
    """The stop, plus the framework's five exit triggers, fired or not.

    Every trigger is reported either way. A checklist that only lists what fired
    cannot tell you the difference between "checked and clear" and "not checked".
    """
    e = cfg["exits"]
    target = entry + float(e["target_atr"]) * atr
    rsi_max = float(e["rsi_exit_above"])
    within = int(e["results_exit_sessions"])
    out: list[dict[str, Any]] = []

    out.append(_trigger(
        "X0", "Stop", st.hit_date is not None, ACTION_EXIT,
        f"₹{st.price:,.2f} ({st.stage})",
        (f"The {st.hit_date} session traded down to the ₹{st.hit_price:,.2f} stop — "
         f"this position should already be out; record the exit."
         if st.hit_date else
         f"The stop has trailed above the last close of ₹{snap.close:,.2f} — it "
         f"fills on the next session unless price recovers first."
         if st.price >= snap.close else
         f"Last close ₹{snap.close:,.2f} is "
         f"{(snap.close - st.price) / snap.close * 100:.1f}% above the stop."),
        exit_reason="stop hit"))

    hit_target = st.peak >= target
    out.append(_trigger(
        "X1", f"{e['target_atr']}x ATR profit target", hit_target, ACTION_TRIM,
        f"target ₹{target:,.2f}",
        (f"Reached ₹{st.peak:,.2f} on {st.peak_date}. Take half off and trail "
         f"the rest." if hit_target else
         f"Best so far ₹{st.peak:,.2f} ({st.mfe_atr:.2f}x ATR) against "
         f"₹{target:,.2f} ({e['target_atr']}x)."),
        exit_reason=f"{e['target_atr']:g}x ATR target"))

    hot = snap.rsi > rsi_max
    out.append(_trigger(
        "X2", f"RSI above {rsi_max:g}", hot, ACTION_TRIM, f"RSI {snap.rsi:.1f}",
        (f"Momentum is overheated at RSI {snap.rsi:.1f} — consider trimming."
         if hot else
         f"RSI {snap.rsi:.1f} is below the {rsi_max:g} line."),
        exit_reason=f"RSI above {rsi_max:g} — trimmed"))

    due = earnings_sessions is not None and earnings_sessions <= within
    out.append(_trigger(
        "X3", "Results while holding", due, ACTION_EXIT,
        ("unknown" if earnings_sessions is None
         else f"~{earnings_sessions} session(s) away"),
        ("Results are due — the framework says consider exiting before the "
         "close of the session before, since a gap cannot be managed with a stop."
         if due else
         "No result date available from the quote feed. Confirm on the exchange "
         "site before assuming the position is clear."
         if earnings_sessions is None else
         f"Results are ~{earnings_sessions} sessions away."),
        exit_reason="results due"))

    broken = snap.ema20 < snap.sma50
    out.append(_trigger(
        "X4", "EMA stack break", broken, ACTION_EXIT,
        f"20 EMA ₹{snap.ema20:,.2f} vs 50 SMA ₹{snap.sma50:,.2f}",
        ("The 20 EMA has crossed below the 50 SMA — exit the full position."
         if broken else
         f"The 20 EMA leads the 50 SMA by "
         f"{(snap.ema20 - snap.sma50) / snap.sma50 * 100:.1f}%."),
        exit_reason="EMA stack broke"))

    no_longs = not getattr(regime, "allows_new_entries", True)
    out.append(_trigger(
        "X5", "Regime turned", no_longs, ACTION_TIGHTEN,
        getattr(regime, "label", "unknown"),
        ("The market regime is No New Longs — tighten stops on everything open "
         "and do not add." if no_longs else
         f"Regime is {getattr(regime, 'label', 'unknown')}; open positions are "
         f"managed as normal."),
        exit_reason="regime turned"))
    return out


@dataclass
class PositionReview:
    """One open position, measured against the framework's exit rules."""

    symbol: str
    setup: str
    quantity: int
    entry_date: str
    entry_price: float
    recorded_stop: float
    stop: StopState
    triggers: list[dict[str, Any]]
    last_close: float
    as_of: str
    action: str
    headline: str
    atr: float
    atr_source: str
    open_pnl: float
    open_pnl_pct: float
    open_r: float
    initial_risk: float
    risk_now: float
    locked_in: float
    days_held: int | None = None
    sector: str | None = None
    trade_id: int | None = None
    is_live_bar: bool = False
    warnings: list[str] = field(default_factory=list)

    @property
    def fired(self) -> list[dict[str, Any]]:
        return [t for t in self.triggers if t["fired"]]

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol, "setup": self.setup, "quantity": self.quantity,
            "entry_date": self.entry_date, "entry_price": round(self.entry_price, 2),
            "recorded_stop": round(self.recorded_stop, 2),
            "stop": self.stop.to_dict(), "triggers": self.triggers,
            "fired": self.fired,
            "last_close": round(self.last_close, 2), "as_of": self.as_of,
            "action": self.action, "headline": self.headline,
            "atr": round(self.atr, 2), "atr_source": self.atr_source,
            "open_pnl": round(self.open_pnl, 2),
            "open_pnl_pct": round(self.open_pnl_pct, 2),
            "open_r": round(self.open_r, 2),
            "initial_risk": round(self.initial_risk, 2),
            "risk_now": round(self.risk_now, 2),
            "locked_in": round(self.locked_in, 2),
            "days_held": self.days_held, "sector": self.sector,
            "trade_id": self.trade_id, "is_live_bar": self.is_live_bar,
            "warnings": self.warnings,
        }


def _entry_row(df: pd.DataFrame, entry_date: str) -> tuple[int, str | None]:
    """Row index of the entry session, and a warning if it had to be guessed."""
    try:
        want = date.fromisoformat(str(entry_date)[:10])
    except ValueError:
        return len(df) - 1, (f"Entry date '{entry_date}' is not a date, so the "
                             f"stop ladder starts from the last session only.")
    dates = [_as_date(t) for t in df.index]
    if want < dates[0]:
        # data.history_range does not reach back to the fill, so bar 0 is not
        # the entry bar and the excursion would be measured from the wrong place.
        return 0, (f"Price history only goes back to {dates[0]}, after the "
                   f"{entry_date} entry — the ladder is measured from there, so "
                   f"the peak and the stop stage may both be understated.")
    for i, d in enumerate(dates):
        if d >= want:
            return i, None
    # Entry recorded after the last bar — a future date, or the fill happened
    # today and the session has not printed yet.
    return len(df) - 1, (f"No session on or after the {entry_date} entry date; "
                         f"the ladder is measured from {dates[-1]}.")


def review_position(holding: Position, df: pd.DataFrame, regime: Any, cfg: dict,
                    earnings_sessions: int | None = None) -> PositionReview:
    """Apply the stop rules and the five exit triggers to one open position."""
    snap = compute(holding.symbol, df, cfg, is_live_bar=bar_is_live(df))
    warnings: list[str] = []

    basis = cfg["exits"].get("atr_basis", "entry")
    if basis == "entry" and holding.atr_at_entry:
        atr, atr_source = float(holding.atr_at_entry), "at entry"
    else:
        atr, atr_source = snap.atr, "current"
        if basis == "entry":
            warnings.append(
                "No ATR was recorded at entry — this trade was logged by hand — "
                "so the milestones are measured in today's ATR instead.")

    entry = float(holding.entry_price)
    initial = float(holding.stop_price)
    if initial <= 0:
        initial = entry - float(cfg["portfolio"]["atr_stop_multiple"]) * atr
        warnings.append(
            f"No stop was recorded, so the ladder starts from the framework's "
            f"own {cfg['portfolio']['atr_stop_multiple']}x ATR level, "
            f"₹{initial:,.2f}.")

    start, note = _entry_row(df, holding.entry_date)
    if note:
        warnings.append(note)

    st = stop_state(df, start, entry, initial, atr, cfg)
    triggers = exit_triggers(st, snap, entry, atr, regime, cfg, earnings_sessions)

    qty = int(holding.quantity)
    risk_per_share = max(entry - initial, 0.0)
    open_pnl = (snap.close - entry) * qty

    worst = max(triggers, key=lambda t: ACTION_RANK[t["action"]])
    action = worst["action"]
    if action == ACTION_HOLD:
        headline = (f"Hold. Stop at ₹{st.price:,.2f} ({st.stage}); no exit "
                    f"trigger has fired.")
    else:
        others = [t["name"] for t in triggers
                  if t["fired"] and t["id"] != worst["id"]]
        headline = worst["detail"]
        if others:
            headline += f" Also firing: {', '.join(others)}."

    try:
        days = (_as_date(df.index[-1]) - date.fromisoformat(
            str(holding.entry_date)[:10])).days
    except (ValueError, TypeError):
        days = None

    if snap.is_live_bar:
        warnings.append(
            "The last bar is today's unfinished session, so the close, RSI and "
            "the stack reading can all still change before the bell.")

    return PositionReview(
        symbol=holding.symbol, setup=holding.setup, quantity=qty,
        entry_date=holding.entry_date, entry_price=entry, recorded_stop=initial,
        stop=st, triggers=triggers, last_close=snap.close,
        as_of=_label(df.index[-1]), action=action, headline=headline,
        atr=atr, atr_source=atr_source,
        open_pnl=open_pnl,
        open_pnl_pct=(snap.close / entry - 1.0) * 100.0 if entry else 0.0,
        open_r=open_pnl / (risk_per_share * qty) if risk_per_share and qty else 0.0,
        initial_risk=risk_per_share * qty,
        risk_now=max(entry - st.price, 0.0) * qty,
        locked_in=max(st.price - entry, 0.0) * qty,
        days_held=days, sector=holding.sector, trade_id=holding.trade_id,
        is_live_bar=snap.is_live_bar, warnings=warnings,
    )


@dataclass
class BookReview:
    """Every open position, reviewed together."""

    regime: Any
    reviews: list[PositionReview] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    as_of: str = ""

    @property
    def needs_action(self) -> list[PositionReview]:
        return sorted((r for r in self.reviews if r.action != ACTION_HOLD),
                      key=lambda r: -ACTION_RANK[r.action])

    def totals(self) -> dict[str, Any]:
        """Open risk before and after the stops moved.

        Layer 5E sums (entry - stop) x quantity across the book. Once stops
        start trailing that sum falls, and the difference is the part of the
        risk budget the trades have handed back.
        """
        at_entry = sum(r.initial_risk for r in self.reviews)
        now = sum(r.risk_now for r in self.reviews)
        return {
            "positions": len(self.reviews),
            "risk_at_entry_stops": round(at_entry, 2),
            "risk_at_managed_stops": round(now, 2),
            "risk_released": round(at_entry - now, 2),
            "locked_in": round(sum(r.locked_in for r in self.reviews), 2),
            "open_pnl": round(sum(r.open_pnl for r in self.reviews), 2),
            "open_r": round(sum(r.open_r for r in self.reviews), 2),
            "stops_moved": sum(1 for r in self.reviews if r.stop.moved),
            "actions": {a: sum(1 for r in self.reviews if r.action == a)
                        for a in (ACTION_EXIT, ACTION_TRIM, ACTION_TIGHTEN,
                                  ACTION_HOLD)},
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "regime": self.regime.to_dict() if hasattr(self.regime, "to_dict")
                      else None,
            "as_of": self.as_of,
            "reviews": [r.to_dict() for r in self.reviews],
            "totals": self.totals(),
            "warnings": self.warnings,
        }


def review_book(portfolio: Portfolio, regime: Any, cfg: dict,
                feed: DataFeed | None = None, use_cache: bool = True
                ) -> BookReview:
    """Review every open position. A symbol that cannot be priced is reported."""
    feed = feed or DataFeed(cfg)
    out = BookReview(regime=regime, as_of=datetime.now().isoformat(timespec="seconds"))
    if not portfolio.positions:
        return out

    symbols = [p.symbol for p in portfolio.positions]
    hist = feed.history_many(symbols, use_cache)
    quotes = feed.quotes(list(hist), use_cache)

    for p in portfolio.positions:
        df = hist.get(p.symbol)
        if df is None or df.empty:
            out.warnings.append(f"{p.symbol}: no price history returned — this "
                                f"position could not be reviewed.")
            continue
        q = quotes.get(p.symbol)
        try:
            out.reviews.append(review_position(
                p, df, regime, cfg,
                earnings_sessions=sessions_until(q.earnings_timestamp) if q else None))
        except InsufficientData as exc:
            out.warnings.append(f"{p.symbol}: {exc}")
        except Exception as exc:
            # One unreviewable symbol must not cost the rest of the book its
            # review — the whole point is to see every open position at once.
            log.debug("review failed for %s: %s", p.symbol, exc)
            out.warnings.append(f"{p.symbol}: could not be reviewed ({exc})")

    out.reviews.sort(key=lambda r: (-ACTION_RANK[r.action], r.symbol))
    if portfolio.load_error:
        out.warnings.append(portfolio.load_error)
    return out
