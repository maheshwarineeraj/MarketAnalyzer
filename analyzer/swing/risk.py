"""LAYER 5 — Portfolio and risk management.

Runs after classification, before an order would be placed. Unlike Layers 1-4,
these checks are portfolio-relative: the same stock can pass on a day when you
hold nothing and fail on a day when you already hold two names in its sector.

Position sizing is risk-based, never conviction-based:

    stop      = entry - (atr_stop_multiple x ATR)
    size      = (account x risk%) / (entry - stop)

with a haircut below the small-cap market-cap threshold to allow for gap risk.
"""

from __future__ import annotations

import json
import logging
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .evaluate import ELIMINATED, SETUP_A, Evaluation
from ..core.universe import TIER_MICRO, TIER_SMALL

log = logging.getLogger(__name__)


@dataclass
class Position:
    symbol: str
    setup: str = "A"
    entry_date: str = ""
    entry_price: float = 0.0
    stop_price: float = 0.0
    quantity: int = 0
    sector: str | None = None
    upgrade_trigger: str | None = None
    # Neither of these affects Layer 5. They are what the exit rules need to
    # manage the position afterwards: the ATR the stop was set from, and the
    # journal row to close when a trigger fires.
    atr_at_entry: float | None = None
    trade_id: int | None = None

    @property
    def risk_amount(self) -> float:
        """Rupees at risk if the stop fills."""
        return max(self.entry_price - self.stop_price, 0.0) * self.quantity

    def to_dict(self) -> dict:
        return {
            "symbol": self.symbol, "setup": self.setup, "entry_date": self.entry_date,
            "entry_price": self.entry_price, "stop_price": self.stop_price,
            "quantity": self.quantity, "sector": self.sector,
            "upgrade_trigger": self.upgrade_trigger,
            "atr_at_entry": self.atr_at_entry, "trade_id": self.trade_id,
            "risk_amount": round(self.risk_amount, 2),
        }


@dataclass
class Portfolio:
    positions: list[Position] = field(default_factory=list)
    load_error: str | None = None

    @property
    def count(self) -> int:
        return len(self.positions)

    @property
    def total_risk(self) -> float:
        return sum(p.risk_amount for p in self.positions)

    def sector_counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for p in self.positions:
            key = p.sector or "Unclassified"
            counts[key] = counts.get(key, 0) + 1
        return counts

    def holds(self, symbol: str) -> bool:
        return self.position(symbol) is not None

    def position(self, symbol: str) -> Position | None:
        """The open position in this name, if any.

        Callers need the size, not just the fact — a partial position leaves
        headroom to add, which a boolean cannot express.
        """
        want = symbol.upper()
        return next((p for p in self.positions if p.symbol.upper() == want), None)

    def to_dict(self) -> dict:
        return {
            "count": self.count,
            "total_risk": round(self.total_risk, 2),
            "positions": [p.to_dict() for p in self.positions],
            "sector_counts": self.sector_counts(),
            "load_error": self.load_error,
        }


def portfolio_from_rows(rows: list[dict], sector_map: dict[str, str] | None = None
                        ) -> Portfolio:
    """Build a Portfolio from plain dicts — used by the journal-backed path."""
    out = []
    for r in rows:
        sym = str(r.get("symbol", "")).strip().upper()
        if not sym:
            continue
        out.append(Position(
            symbol=sym,
            setup=str(r.get("setup", "A")).upper(),
            entry_date=str(r.get("entry_date", "")),
            entry_price=float(r.get("entry_price") or 0),
            stop_price=float(r.get("stop_price") or 0),
            quantity=int(r.get("quantity") or 0),
            sector=r.get("sector") or (sector_map or {}).get(sym),
            upgrade_trigger=r.get("upgrade_trigger"),
            atr_at_entry=_as_float(r.get("atr_at_entry")),
            trade_id=r.get("id"),
        ))
    return Portfolio(positions=out)


def _as_float(value: Any) -> float | None:
    """A missing or unparseable optional number is absent, not zero."""
    try:
        return None if value in (None, "") else float(value)
    except (TypeError, ValueError):
        return None


def load_portfolio(path: Path | str, sector_map: dict[str, str] | None = None) -> Portfolio:
    """Read positions.json. A missing file means a flat book, not an error."""
    path = Path(path)
    if not path.exists():
        return Portfolio()
    try:
        with open(path) as fh:
            raw = json.load(fh)
    except json.JSONDecodeError as exc:
        return Portfolio(load_error=f"positions.json is not valid JSON: {exc}")

    rows = raw.get("positions", []) if isinstance(raw, dict) else raw
    out, problems = [], []
    for i, r in enumerate(rows):
        if not isinstance(r, dict):
            continue
        sym = str(r.get("symbol", "")).strip().upper()
        # The shipped file carries an EXAMPLE row; ignore it rather than
        # letting a placeholder consume a slot in the regime position cap.
        if not sym or sym == "EXAMPLE":
            continue
        try:
            p = Position(
                symbol=sym,
                setup=str(r.get("setup", "A")).upper(),
                entry_date=str(r.get("entry_date", "")),
                entry_price=float(r.get("entry_price") or 0),
                stop_price=float(r.get("stop_price") or 0),
                quantity=int(r.get("quantity") or 0),
                sector=r.get("sector") or (sector_map or {}).get(sym),
                upgrade_trigger=r.get("upgrade_trigger"),
                atr_at_entry=_as_float(r.get("atr_at_entry")),
            )
        except (TypeError, ValueError) as exc:
            problems.append(f"row {i} ({sym}): {exc}")
            continue
        if p.entry_price and p.stop_price >= p.entry_price:
            problems.append(
                f"{sym}: stop ₹{p.stop_price:,.2f} is at or above entry "
                f"₹{p.entry_price:,.2f} — open risk will read as zero"
            )
        out.append(p)

    return Portfolio(positions=out,
                     load_error="; ".join(problems) if problems else None)


# ---------------------------------------------------------------------------

# Exit ladder, in ATR multiples above entry. The stop sits `stop_multiple` ATRs
# below, so that distance is 1R and every rung's reward:risk follows from it.
EXIT_LADDER = [
    (1.0, "Move stop to breakeven", "framework: once up 1x ATR"),
    (2.0, "First scale-out", "1:1 — take something off if the move stalls"),
    (3.0, "Framework target", "take half off, trail the rest"),
    (4.0, "Extended", "for trades that keep trending"),
    (6.0, "Runner", "trail only — rarely reached"),
]


def entry_zone(ema20: float, cfg: dict, setup: str) -> dict[str, Any]:
    """The price band where this setup is still a valid entry.

    A single "entry price" is the last close, which is a snapshot, not a rule.
    Check 2B actually defines a zone above the 20 EMA, so the tradeable range
    is that zone — and where inside it you buy decides your reward:risk.
    """
    s = cfg["structure"]
    ideal = float(s["band_ideal_max"])
    a_max = float(s["band_acceptable_max"])
    b_max = float(s["band_borderline_max"])
    floor_pct = float(s.get("band_min", 0.0))
    # An A-setup must stay within the acceptable band; a B may run to the
    # borderline ceiling before the framework calls it chasing.
    ceiling = a_max if setup == SETUP_A else b_max
    return {
        "anchor": round(ema20, 2),
        "floor": round(ema20 * (1 + floor_pct / 100.0), 2),
        "ideal_to": round(ema20 * (1 + ideal / 100.0), 2),
        "max": round(ema20 * (1 + ceiling / 100.0), 2),
        "ideal_pct": ideal,
        "max_pct": ceiling,
    }


def size_position(entry: float, atr: float, account: float, risk_pct: float,
                  stop_multiple: float, haircut_pct: float = 0.0,
                  held_qty: int = 0, held_risk: float = 0.0) -> dict[str, Any]:
    """Framework 5D. Returns the sizing breakdown, not just a share count.

    `held_qty`/`held_risk` describe an existing position in the same name. The
    risk budget is per NAME, not per order, so an existing holding consumes
    part of it and the remainder is what may still be added.
    """
    stop = entry - stop_multiple * atr
    risk_per_share = entry - stop
    risk_budget = account * risk_pct / 100.0

    if risk_per_share <= 0:
        return {"error": "ATR is zero or negative — cannot size this position"}

    raw_qty = risk_budget / risk_per_share
    qty = int(math.floor(raw_qty * (1 - haircut_pct / 100.0)))
    qty = max(qty, 0)

    # What is left of this name's budget after what is already committed.
    remaining_budget = max(risk_budget - held_risk, 0.0)
    can_add = int(math.floor(
        remaining_budget / risk_per_share * (1 - haircut_pct / 100.0)))
    can_add = max(min(can_add, qty - held_qty) if held_qty else can_add, 0)

    out = {
        "entry": round(entry, 2),
        "stop": round(stop, 2),
        "atr": round(atr, 2),
        "stop_multiple": stop_multiple,
        "risk_per_share": round(risk_per_share, 2),
        "risk_pct": risk_pct,
        "risk_budget": round(risk_budget, 2),
        "haircut_pct": haircut_pct,
        "quantity": qty,
        "capital_required": round(qty * entry, 2),
        "capital_at_risk": round(qty * risk_per_share, 2),
        "breakeven_trigger": round(entry + atr, 2),
        "target_3atr": round(entry + 3 * atr, 2),
        # Top-up view
        "held_qty": held_qty,
        "held_risk": round(held_risk, 2),
        "remaining_qty": can_add,
        "remaining_budget": round(remaining_budget, 2),
        "remaining_capital": round(can_add * entry, 2),
        "is_topup": held_qty > 0,
    }

    # Exit ladder. R is the stop distance, so an exit N ATRs up is
    # N / stop_multiple in R.
    out["exits"] = [{
        "atr_multiple": n,
        "price": round(entry + n * atr, 2),
        "gain_pct": round(n * atr / entry * 100, 2),
        "r_multiple": round(n / stop_multiple, 2),
        "label": label,
        "note": note,
        "profit_at_full_size": round(qty * n * atr, 2),
    } for n, label, note in EXIT_LADDER]
    return out


def apply(ev: Evaluation, regime, portfolio: Portfolio, cfg: dict,
          earnings_sessions: int | None = None) -> None:
    """Run Layer 5 for one evaluated stock and attach the result to `ev.risk`."""
    if ev.setup == ELIMINATED:
        return

    acct = cfg["account"]
    pf = cfg["portfolio"]
    account = float(acct["size"])
    base_risk_pct = float(acct["risk_per_trade_pct"][ev.setup])
    # The framework sizes by setup grade AND by regime: "half position sizes"
    # in Half Risk. Capping only the aggregate would still let a lone A-setup
    # take full size on a half-risk day.
    mult = float(getattr(regime, "size_multiplier", 1.0))
    risk_pct = base_risk_pct * mult
    blackout = int(pf["earnings_blackout_sessions"])

    checks: list[dict[str, Any]] = []
    blockers: list[str] = []

    # Optional literal reading of "B-setups only" in the Half Risk regime.
    if (ev.setup == SETUP_A and mult < 1.0
            and cfg["regime"].get("half_risk_rejects_a_setups", False)):
        blockers.append(
            f"Layer 0: {regime.label} accepts B-setups only (config "
            f"regime.half_risk_rejects_a_setups)"
        )

    # -- 5A position count ------------------------------------------------
    cap = regime.max_positions
    at_cap = portfolio.count >= cap
    checks.append({
        "id": "5A", "name": "Position count within regime cap",
        "pass": not at_cap,
        "value": f"{portfolio.count} open / {cap} allowed",
        "detail": (f"At the {regime.label} cap — close a position before adding"
                   if at_cap else
                   f"Room for {cap - portfolio.count} more position(s) in {regime.label}"),
    })
    if at_cap:
        blockers.append(f"5A: already holding {portfolio.count} of {cap} allowed positions")

    # -- 5B sector concentration -----------------------------------------
    max_sector = int(pf["max_per_sector"])
    held = portfolio.sector_counts().get(ev.sector, 0)
    sector_full = held >= max_sector
    unclassified = ev.sector in (None, "", "Unclassified")
    checks.append({
        "id": "5B", "name": "Sector concentration",
        "pass": not sector_full,
        "value": f"{held} held in {ev.sector} / {max_sector} allowed",
        "detail": (f"Already at the limit of {max_sector} in {ev.sector}"
                   if sector_full else
                   f"{ev.sector}: {held} of {max_sector} slots used"),
        "warning": ("Sector is unclassified — this symbol is outside the NSE index "
                    "lists, so the concentration cap cannot be enforced for it."
                    if unclassified else None),
    })
    if sector_full:
        blockers.append(f"5B: already holding {held} positions in {ev.sector}")

    # -- 5C results blackout ---------------------------------------------
    if earnings_sessions is None:
        checks.append({
            "id": "5C", "name": "Result date check", "pass": True,
            "value": "no date available",
            "detail": "No upcoming result date found. Confirm manually before entering.",
            "warning": "Earnings date unknown — verify on the exchange site.",
        })
    else:
        clear = earnings_sessions > blackout
        checks.append({
            "id": "5C", "name": "Result date check", "pass": clear,
            "value": f"~{earnings_sessions} session(s) away",
            "detail": (f"Results are ~{earnings_sessions} sessions away — outside the "
                       f"{blackout}-session blackout" if clear else
                       f"Results due in ~{earnings_sessions} session(s) — a gap either way "
                       f"cannot be managed with a stop"),
        })
        if not clear:
            blockers.append(f"5C: results due in ~{earnings_sessions} session(s)")

    # -- 5D position sizing ----------------------------------------------
    haircut = 0.0
    cap_note = ""
    threshold = float(acct["smallcap_mcap_cr"])
    if ev.market_cap_cr is not None:
        if ev.market_cap_cr < threshold:
            haircut = float(acct["smallcap_haircut_pct"])
            cap_note = (f"Market cap ₹{ev.market_cap_cr:,.0f} Cr is below "
                        f"₹{threshold:,.0f} Cr — {haircut:.0f}% size haircut applied")
    elif ev.cap_tier in (TIER_SMALL, TIER_MICRO):
        haircut = float(acct["smallcap_haircut_pct"])
        cap_note = (f"Market cap unavailable; index membership implies a "
                    f"{ev.cap_tier}-cap — {haircut:.0f}% size haircut applied")

    existing = portfolio.position(ev.symbol)
    sizing = size_position(
        entry=ev.snapshot.close,
        atr=ev.snapshot.atr,
        account=account,
        risk_pct=risk_pct,
        stop_multiple=float(pf["atr_stop_multiple"]),
        haircut_pct=haircut,
        held_qty=existing.quantity if existing else 0,
        held_risk=existing.risk_amount if existing else 0.0,
    )
    sizing["entry_zone"] = entry_zone(ev.snapshot.ema20, cfg, ev.setup)
    if cap_note:
        sizing["cap_note"] = cap_note
    sizing["base_risk_pct"] = base_risk_pct
    sizing["regime_multiplier"] = mult

    if mult == 1.0:
        risk_desc = f"Risk {risk_pct:g}% of ₹{account:,.0f}"
    else:
        risk_desc = (f"Risk {base_risk_pct:g}% x {mult:g} ({regime.label}) "
                     f"= {risk_pct:g}% of ₹{account:,.0f}")

    checks.append({
        "id": "5D", "name": "Position sizing",
        "pass": "error" not in sizing and sizing.get("quantity", 0) > 0,
        "value": (f"{sizing.get('quantity', 0)} shares"
                  if "error" not in sizing else sizing["error"]),
        "detail": (f"{risk_desc} = ₹{sizing.get('risk_budget', 0):,.0f}; "
                   f"stop ₹{sizing.get('stop', 0):,.2f} "
                   f"({pf['atr_stop_multiple']}x ATR ₹{ev.snapshot.atr:,.2f} below entry); "
                   f"₹{sizing.get('risk_per_share', 0):,.2f} risk per share"
                   if "error" not in sizing else sizing["error"]),
    })

    # -- 5E total open risk ----------------------------------------------
    new_risk = sizing.get("capital_at_risk", 0.0)
    cur_risk = portfolio.total_risk
    max_risk = account * regime.max_total_risk_pct / 100.0
    projected = cur_risk + new_risk
    within = projected <= max_risk
    checks.append({
        "id": "5E", "name": "Total open risk",
        "pass": within,
        "value": f"₹{projected:,.0f} / ₹{max_risk:,.0f}",
        "detail": (f"Open risk ₹{cur_risk:,.0f} + this trade ₹{new_risk:,.0f} = "
                   f"₹{projected:,.0f}, against the {regime.label} cap of "
                   f"{regime.max_total_risk_pct}% (₹{max_risk:,.0f})"),
    })
    if not within:
        blockers.append(
            f"5E: total open risk would reach ₹{projected:,.0f} against a "
            f"₹{max_risk:,.0f} cap"
        )

    # -- already held ------------------------------------------------------
    #
    # Holding a name is not a reason to stop. The risk budget is per NAME, so
    # a partial position leaves headroom; what matters is how much of that
    # budget is still free, not whether the symbol appears in the book.
    if existing:
        room = sizing.get("remaining_qty", 0)
        full = sizing.get("quantity", 0)
        if room > 0:
            checks.append({
                "id": "5F", "name": "Existing position", "pass": True,
                "value": f"holding {existing.quantity} of {full} — room for {room} more",
                "detail": (
                    f"₹{existing.risk_amount:,.0f} of this name's "
                    f"₹{sizing['risk_budget']:,.0f} risk budget is committed. "
                    f"You can add up to {room} more share(s) "
                    f"(₹{sizing['remaining_capital']:,.0f}) at today's price "
                    f"while staying inside the same {risk_pct:g}% risk."),
            })
        else:
            blockers.append(
                f"{ev.symbol} is already at full size "
                f"({existing.quantity} share(s))")
            checks.append({
                "id": "5F", "name": "Existing position", "pass": False,
                "value": f"holding {existing.quantity} — at full size",
                "detail": (
                    f"₹{existing.risk_amount:,.0f} already committed against a "
                    f"₹{sizing['risk_budget']:,.0f} budget. Adding more would "
                    f"push this name past its {risk_pct:g}% risk allocation."),
            })

    ev.risk = {
        "checks": checks,
        "sizing": sizing,
        "blockers": blockers,
        "tradeable": not blockers and regime.allows_new_entries,
        "regime_blocks": not regime.allows_new_entries,
    }
    if not regime.allows_new_entries:
        ev.risk["blockers"] = ([f"Layer 0: regime is {regime.label} — no new entries"]
                               + blockers)


def portfolio_health(portfolio: Portfolio, regime, cfg: dict) -> dict[str, Any]:
    """Standalone portfolio view for the dashboard and CLI header."""
    account = float(cfg["account"]["size"])
    max_risk = account * regime.max_total_risk_pct / 100.0
    over_sector = {s: n for s, n in portfolio.sector_counts().items()
                   if n > int(cfg["portfolio"]["max_per_sector"])}
    return {
        "open_positions": portfolio.count,
        "max_positions": regime.max_positions,
        "slots_free": max(regime.max_positions - portfolio.count, 0),
        "total_risk": round(portfolio.total_risk, 2),
        "max_total_risk": round(max_risk, 2),
        "risk_used_pct": (round(portfolio.total_risk / max_risk * 100, 1)
                          if max_risk else None),
        "over_concentrated_sectors": over_sector,
        "load_error": portfolio.load_error,
    }
