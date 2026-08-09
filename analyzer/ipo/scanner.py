"""Section 8 — the daily execution sequence.

The fourteen steps run in the order the spec lists them, and the order matters
in two places:

* Step 12, the exit review, runs whether or not step 5's regime gate blocked
  new entries. Exits are never gated, so the review is invoked before the
  regime's verdict is allowed to short-circuit anything.
* Steps 6 and 7 evaluate every gate on every stock even after one has rejected,
  because step 14's data-integrity report has to name every missing field
  rather than the first one encountered.

The scan is read-only with respect to money. In `shadow` mode a fired trigger
is recorded as a signal and marked forward on the module's own rules; in `live`
mode the same signal is additionally offered for entry. Nothing here writes to
the swing framework's journal or open book in either mode.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Callable

import pandas as pd

from ..core.datafeed import DataFeed, bar_is_live, sessions_until
from ..core.indicators import atr
from ..core.nsedata import NSEArchive
from ..core.universe import Universe
from . import base as base_mod
from . import exits as exit_mod
from . import regime as regime_mod
from . import score as score_mod
from . import sizing as sizing_mod
from . import trigger as trigger_mod
from . import unlocks as unlock_mod
from .checks import REJECT_DATA, UNVERIFIED
from .facts import FactsStore, SymbolFacts
from .gates import GateInputs, evaluate as evaluate_gates
from .lifecycle import GRADUATED, TRACKING, State, state_for
from .regime import CohortMember
from .store import SHADOW, ModuleStore, ModuleTrade

log = logging.getLogger(__name__)


@dataclass
class Candidate:
    """One listing, as far through the funnel as it got."""

    symbol: str
    name: str
    state: State
    sector: str | None = None
    market_cap_cr: float | None = None
    last_close: float | None = None
    median_turnover_cr: float | None = None
    series: str | None = None

    gates: dict[str, Any] = field(default_factory=dict)
    base: dict[str, Any] | None = None
    base_checks: list[dict] = field(default_factory=list)
    score: dict[str, Any] | None = None
    trigger: dict[str, Any] | None = None
    trigger_checks: list[dict] = field(default_factory=list)
    sizing: dict[str, Any] | None = None
    unlocks: list[dict] = field(default_factory=list)
    missing_facts: list[str] = field(default_factory=list)
    unverified: list[str] = field(default_factory=list)
    #: How far it got: gates | base | trigger | signal
    stage: str = "gates"
    blocked_by: str | None = None
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol, "name": self.name, "sector": self.sector,
            "state": self.state.to_dict(),
            "market_cap_cr": (None if self.market_cap_cr is None
                              else round(self.market_cap_cr)),
            "last_close": (None if self.last_close is None
                           else round(self.last_close, 2)),
            "median_turnover_cr": (None if self.median_turnover_cr is None
                                   else round(self.median_turnover_cr, 1)),
            "series": self.series,
            "gates": self.gates, "base": self.base,
            "base_checks": self.base_checks, "score": self.score,
            "trigger": self.trigger, "trigger_checks": self.trigger_checks,
            "sizing": self.sizing, "unlocks": self.unlocks,
            "missing_facts": self.missing_facts, "unverified": self.unverified,
            "stage": self.stage, "blocked_by": self.blocked_by,
            "reason": self.reason,
        }


@dataclass
class IPOScanResult:
    regime: dict[str, Any] = field(default_factory=dict)
    mode: str = SHADOW
    signals: list[Candidate] = field(default_factory=list)
    watchlist: list[Candidate] = field(default_factory=list)
    tracking: list[Candidate] = field(default_factory=list)
    rejected: list[Candidate] = field(default_factory=list)
    exits: list[dict] = field(default_factory=list)
    kill_switches: dict[str, Any] = field(default_factory=dict)
    benchmark: dict[str, Any] = field(default_factory=dict)
    funnel: dict[str, int] = field(default_factory=dict)
    data_integrity: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    scanned: int = 0
    started_at: str = ""
    finished_at: str = ""
    duration_s: float = 0.0
    scan_date: str = ""

    def to_dict(self, include_rejected: bool = True) -> dict[str, Any]:
        out = {
            "regime": self.regime,
            "mode": self.mode,
            "signals": [c.to_dict() for c in self.signals],
            "watchlist": [c.to_dict() for c in self.watchlist],
            "tracking": [c.to_dict() for c in self.tracking],
            "exits": self.exits,
            "kill_switches": self.kill_switches,
            "benchmark": self.benchmark,
            "funnel": self.funnel,
            "data_integrity": self.data_integrity,
            "warnings": self.warnings,
            "scanned": self.scanned,
            "counts": {
                "signals": len(self.signals),
                "watchlist": len(self.watchlist),
                "tracking": len(self.tracking),
                "rejected": len(self.rejected),
                "exits": len(self.exits),
            },
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "duration_s": round(self.duration_s, 1),
            "scan_date": self.scan_date,
        }
        if include_rejected:
            out["rejected"] = [c.to_dict() for c in self.rejected]
        return out


class IPOScanner:
    def __init__(self, cfg: dict, feed: DataFeed | None = None,
                 archive: NSEArchive | None = None,
                 universe: Universe | None = None):
        self.cfg = cfg
        self.feed = feed or DataFeed(cfg)
        self.archive = archive or NSEArchive(cfg)
        self.universe = universe or Universe(cfg)

    # -- steps 1-3 ---------------------------------------------------------

    def _cohort(self, today: date) -> list:
        ucfg = (self.cfg.get("ipo", {}) or {}).get("universe", {}) or {}
        window = int(ucfg.get("max_listing_age_days", 330))
        return self.archive.recent_listings(window, today)

    def scan(self, ctx: Any = None, use_cache: bool = True,
             progress: Callable[..., None] | None = None) -> IPOScanResult:
        started = datetime.now()
        cfg = self.cfg
        icfg = cfg.get("ipo", {}) or {}
        mode = str(icfg.get("mode", SHADOW)).lower()
        today = date.today()

        result = IPOScanResult(mode=mode,
                               started_at=started.isoformat(timespec="seconds"))
        funnel = {k: 0 for k in ("universe", "state", "gates", "base",
                                 "trigger", "sized")}

        def emit(stage: str, done: int = 0, total: int = 0) -> None:
            if progress:
                try:
                    progress(stage, done, total, dict(funnel))
                except TypeError:
                    progress(stage, done, total)

        facts_store = FactsStore(ctx.ipo_facts_path) if ctx is not None else None
        module_store = ModuleStore(ctx.ipo_trades_path) if ctx is not None else None

        # -- step 1-2: ingest and refresh the universe --------------------
        emit("Refreshing the listing register")
        listings = self._cohort(today)
        result.scanned = len(listings)
        funnel["universe"] = len(listings)
        symbols = [l.symbol for l in listings]
        by_symbol = {l.symbol: l for l in listings}

        emit("Fetching price history", 0, len(symbols))
        hist = self.feed.history_many(
            symbols, use_cache,
            progress=lambda d, t, s: emit("Fetching price history", d, t))

        emit("Fetching NSE delivery data")
        ucfg = icfg.get("universe", {}) or {}
        sessions = int(ucfg.get("history_sessions", 70))
        latest = self.archive.latest_session(today)
        bhav_today = latest[1] if latest else None
        if latest is None:
            result.warnings.append(
                "No NSE bhavcopy could be fetched, so segment (R101), traded "
                "value (R103) and the delivery trend (R305) are all unread.")
        delivery = self.archive.delivery_series(set(hist), sessions, today)
        turnover = self._turnover_medians(set(hist), sessions, today)

        emit("Fetching market caps", 0, len(hist))
        quotes = self.feed.quotes(list(hist), use_cache)
        sectors = self.universe.sector_map()
        names = self.universe.name_map()

        facts = (facts_store.load(list(hist)) if facts_store
                 else {s: SymbolFacts(symbol=s) for s in hist})

        # -- step 3: lifecycle states -------------------------------------
        states: dict[str, State] = {}
        for sym, df in hist.items():
            states[sym] = state_for(df, by_symbol[sym].listing_date, cfg)

        # -- step 4: unlock calendars -------------------------------------
        if facts_store is not None:
            emit("Building unlock calendars")
            for sym, st in states.items():
                if st.state != GRADUATED:
                    try:
                        facts[sym].unlocks = unlock_mod.ensure_calendar(
                            facts_store, sym, by_symbol[sym].listing_date, cfg)
                    except Exception as exc:
                        log.debug("unlock calendar failed for %s: %s", sym, exc)

        # -- step 5: the regime gate --------------------------------------
        emit("Checking the module regime")
        nifty = self.feed.history(cfg["regime"]["nifty_symbol"], use_cache)
        vix = self.feed.history(cfg["regime"]["vix_symbol"], use_cache)
        cohort = self._cohort_members(hist, states, by_symbol, facts)
        module_regime = regime_mod.assess(nifty, vix, cohort, cfg,
                                          self._pop_history(facts, hist, by_symbol))
        result.regime = module_regime.to_dict()

        # -- step 12 (run first, never gated) -----------------------------
        if module_store is not None:
            emit("Reviewing open module positions")
            result.exits = self._review_open(module_store, hist, states, facts,
                                             cfg, today, mode)
            closed = [t.to_dict() for t in module_store.closed_trades(mode)]
            result.kill_switches = {
                k: v.to_dict()
                for k, v in exit_mod.evaluate_kill_switches(closed, cfg).items()}
            result.benchmark = exit_mod.benchmark_test(closed, cfg)
            book = self._book(module_store, sectors, mode, cfg)
        else:
            book = sizing_mod.ModuleBook()

        # -- steps 6-11: per stock ----------------------------------------
        emit("Evaluating rules", 0, len(hist))
        tiers_on = icfg.get("tiers", {}) or {}
        done = 0
        for sym, df in hist.items():
            done += 1
            if done % 20 == 0:
                emit("Evaluating rules", done, len(hist))

            st = states[sym]
            listing = by_symbol[sym]
            q = quotes.get(sym)
            cand = Candidate(
                symbol=sym, name=listing.name or names.get(sym, sym),
                state=st, sector=sectors.get(sym),
                market_cap_cr=q.market_cap_cr if q else None,
                last_close=float(df["close"].iloc[-1]),
                median_turnover_cr=turnover.get(sym),
                series=(bhav_today.at[sym, "series"]
                        if bhav_today is not None and sym in bhav_today.index
                        else None),
                missing_facts=facts[sym].missing(),
                unlocks=unlock_mod.upcoming(
                    facts[sym].unlocks, cfg, today,
                    total_equity_shares=facts[sym].value("total_equity_shares")),
            )

            if st.state in (TRACKING, GRADUATED):
                cand.stage = "state"
                cand.blocked_by = "R108"
                cand.reason = (f"{st.label} — session {st.session_age}. "
                               + ("Watchlist only; this is when the unlock "
                                  "calendar gets built."
                                  if st.state == TRACKING
                                  else "Past session 200; the swing framework "
                                       "owns this name."))
                (result.tracking if st.state == TRACKING
                 else result.rejected).append(cand)
                continue
            funnel["state"] += 1

            # -- step 6-7: R1xx exclusions (R109 carries R2xx) ------------
            g = GateInputs(
                symbol=sym, state=st, facts=facts[sym], bars=df,
                series=cand.series, median_turnover_cr=turnover.get(sym),
                unlocks=facts[sym].unlocks,
                results_in_sessions=(sessions_until(q.earnings_timestamp)
                                     if q else None),
                today=today)
            verdict = evaluate_gates(g, cfg)
            cand.gates = verdict.to_dict()
            cand.unverified = [c.id for c in verdict.unverified]
            if verdict.rejected:
                blocking = verdict.rejected_by
                cand.blocked_by = blocking.id
                cand.reason = blocking.detail
                result.rejected.append(cand)
                continue
            funnel["gates"] += 1
            cand.stage = "base"

            # -- step 8: base detection ----------------------------------
            detected, bverdict = base_mod.detect(df, st.session_age, st.state, cfg)
            cand.base_checks = [c.to_dict() for c in bverdict.checks]
            if detected is None:
                blocking = bverdict.rejected_by
                cand.blocked_by = blocking.id if blocking else "R301"
                cand.reason = blocking.detail if blocking else "No base."
                result.watchlist.append(cand)
                continue
            cand.base = detected.to_dict()
            funnel["base"] += 1
            cand.stage = "trigger"

            # -- step 9: confidence score --------------------------------
            sc = score_mod.compute(df, detected, facts[sym], st.session_age,
                                   delivery.get(sym), cfg)
            cand.score = sc.to_dict()

            # -- step 10: the trigger ------------------------------------
            tier = st.tier
            if not tier or not tiers_on.get(tier, tier == "A"):
                cand.blocked_by = "tier"
                cand.reason = (f"Tier {tier} is switched off in config — a base "
                               f"is formed but no trigger is evaluated.")
                result.watchlist.append(cand)
                continue

            trig, tverdict = trigger_mod.evaluate(df, detected, tier, cfg)
            cand.trigger_checks = [c.to_dict() for c in tverdict.checks]
            if trig is None:
                blocking = tverdict.rejected_by
                cand.blocked_by = blocking.id if blocking else "R401"
                cand.reason = blocking.detail if blocking else "No trigger."
                result.watchlist.append(cand)
                continue
            cand.trigger = trig.to_dict()
            funnel["trigger"] += 1
            cand.stage = "signal"

            # -- step 11: sizing -----------------------------------------
            if not module_regime.allows_entries:
                cand.blocked_by = "R0xx"
                cand.reason = (f"Trigger fired, but the module regime is shut: "
                               f"{module_regime.reason}")
                result.watchlist.append(cand)
                continue

            score_mult, score_why = score_mod.score_multiplier(sc.total, cfg)
            a14 = float(atr(df["high"], df["low"], df["close"], 14).iloc[-1])
            sized = sizing_mod.apply(
                trig, detected, trig.limit_price, a14, score_mult,
                module_regime.size_mult, st.state, book, cand.sector,
                cand.market_cap_cr, cfg)
            cand.sizing = sized.to_dict()
            cand.sizing["score_reason"] = score_why

            if not sized.tradeable:
                cand.blocked_by = sized.blocked_by
                cand.reason = sized.reason
                result.watchlist.append(cand)
                continue

            funnel["sized"] += 1
            result.signals.append(cand)

            if module_store is not None:
                self._record_signal(module_store, cand, detected, sc, trig,
                                    sized, facts[sym], listing, st, mode, today)
                book.open_tier_a += 1 if tier == "A" else 0
                book.open_tier_b += 1 if tier == "B" else 0
                book.open_risk_pct += sized.risk_pct
                if cand.sector:
                    book.sectors.add(cand.sector)

        # -- step 13-14 ---------------------------------------------------
        if module_store is not None:
            emit("Resolving pending orders")
            self._resolve_pending(module_store, hist, mode)

        result.funnel = funnel
        result.data_integrity = self._integrity_report(
            result, facts, self.archive.cache_stats())
        result.scan_date = self._scan_date(hist)

        for c in (result.signals + result.watchlist):
            if bar_is_live(hist.get(c.symbol)):
                result.warnings.append(
                    f"{c.symbol}: today's bar is still forming, so its volume "
                    f"is understated and R401/R404 may change at the close.")
                break

        finished = datetime.now()
        result.finished_at = finished.isoformat(timespec="seconds")
        result.duration_s = (finished - started).total_seconds()
        emit("Done")
        return result

    # -- helpers -----------------------------------------------------------

    def _turnover_medians(self, symbols: set[str], sessions: int,
                          end: date) -> dict[str, float]:
        """20-session median traded value per symbol, from the bhavcopy files.

        R103 is expressed in traded value, not in price times volume, and the
        two differ on a day with a wide range. The archive publishes the real
        figure, so it is used rather than reconstructed.
        """
        window = int(((self.cfg.get("ipo", {}) or {}).get("base", {}) or {})
                     .get("avg_volume_sessions", 20))
        days = self.archive.sessions_back(min(sessions, window), end)
        collected: dict[str, list[float]] = {s: [] for s in symbols}
        for day in days:
            df = self.archive.bhavcopy(day)
            if df is None:
                continue
            for sym in df.index.intersection(list(symbols)):
                val = df.at[sym, "turnover_cr"]
                if val is not None and not pd.isna(val):
                    collected[sym].append(float(val))
        return {s: float(pd.Series(v).median()) for s, v in collected.items() if v}

    def _cohort_members(self, hist: dict, states: dict, by_symbol: dict,
                        facts: dict) -> list[CohortMember]:
        out = []
        for sym, df in hist.items():
            st = states.get(sym)
            if st is None or df.empty:
                continue
            out.append(CohortMember(
                symbol=sym, session_age=st.session_age,
                listing_day_close=float(df["close"].iloc[0]),
                last_close=float(df["close"].iloc[-1]),
                listing_date=by_symbol[sym].listing_date,
                issue_price=facts[sym].value("issue_price")))
        return out

    def _pop_history(self, facts: dict, hist: dict, by_symbol: dict) -> list[float]:
        """Listing pops for every name an issue price is on file for.

        R004 wants three years of them. The module keeps whatever it has and
        the rule stands down below its own minimum, rather than inventing a
        percentile from four observations.
        """
        pops: list[float] = []
        for sym, df in hist.items():
            issue = facts[sym].value("issue_price")
            if issue and not df.empty:
                pops.append((float(df["close"].iloc[0]) / issue - 1.0) * 100.0)
        return pops

    def _book(self, store: ModuleStore, sectors: dict, mode: str,
              cfg: dict) -> sizing_mod.ModuleBook:
        book = sizing_mod.ModuleBook()
        capital = float(cfg.get("account", {}).get("size", 0) or 0)
        for t in store.open_trades(mode):
            if t.tier == "A":
                book.open_tier_a += 1
            else:
                book.open_tier_b += 1
            book.symbols.add(t.symbol)
            sec = t.sector or sectors.get(t.symbol)
            if sec:
                book.sectors.add(sec)
            if capital and t.entry_price and t.stop_price and t.qty:
                book.open_risk_pct += (
                    t.qty * max(t.entry_price - t.stop_price, 0) / capital * 100.0)
        return book

    def _review_open(self, store: ModuleStore, hist: dict, states: dict,
                     facts: dict, cfg: dict, today: date, mode: str) -> list[dict]:
        """Step 12 — R6xx over every open position, gated by nothing."""
        out: list[dict] = []
        for t in store.open_trades(mode):
            df = hist.get(t.symbol)
            if df is None:
                df = self.feed.history(t.symbol)
            if df is None or df.empty:
                out.append({"symbol": t.symbol, "error": "no price history"})
                continue

            f = facts.get(t.symbol)
            events = f.unlocks if f else []
            total = f.value("total_equity_shares") if f else None
            blackouts = unlock_mod.active_blackouts(events, cfg, today, total)
            anchor = unlock_mod.anchor_deadline(events, today)
            st = states.get(t.symbol)

            pos = exit_mod.PositionState(
                symbol=t.symbol, tier=t.tier, entry_date=t.entry_date or "",
                entry_price=t.entry_price or 0.0, stop_price=t.stop_price or 0.0,
                quantity=t.qty or 0, base_high=t.base_high or 0.0,
                state_at_entry=t.state_at_entry,
                current_state=st.state if st else None)
            rev = exit_mod.review(
                pos, df, cfg, in_blackout=bool(blackouts),
                anchor_deadline_hit=(t.tier == "B" and anchor is not None),
                graduated=bool(st and st.state == GRADUATED))
            row = rev.to_dict()
            row["trade_id"] = t.id
            row["tier"] = t.tier
            row["mode"] = mode
            out.append(row)

            # In shadow mode the tracker acts on the signal itself; a live
            # position is the user's to close, so it is only reported.
            if mode == SHADOW and rev.signal and rev.signal.action == exit_mod.FULL_EXIT:
                store.close(t.id, today.isoformat(), rev.last_close,
                            rev.signal.rule)
        return out

    def _record_signal(self, store: ModuleStore, cand: Candidate, detected,
                       sc, trig, sized, facts: SymbolFacts, listing, st: State,
                       mode: str, today: date) -> None:
        nearest, days = unlock_mod.nearest(facts.unlocks, today)
        comp = {c.key: c for c in sc.components}
        store.record_signal(ModuleTrade(
            symbol=cand.symbol, tier=trig.tier, mode=mode,
            state_at_entry=st.state, session_age_at_entry=st.session_age,
            listing_date=listing.listing_date.isoformat(),
            signal_date=today.isoformat(),
            name=cand.name, sector=cand.sector,
            stop_price=sized.stop, qty=sized.quantity,
            risk_pct=sized.risk_pct, regime_mult=sized.regime_mult,
            score=sc.total, score_mult=sized.score_mult,
            stop_source=sized.stop_source,
            base_len=detected.base_len, base_high=detected.base_high,
            base_low=detected.base_low, base_depth_pct=detected.depth_pct,
            atr_contraction=detected.atr_ratio, volume_dryup=detected.volume_ratio,
            delivery_slope=sc.delivery_slope,
            updown_vol_ratio=_component_number(comp.get("updown_volume")),
            distribution_days=_component_int(comp.get("distribution_days")),
            float_turnover=_component_number(comp.get("float_turnover")),
            breakout_volume_mult=trig.volume_mult,
            candlestick_tag=trig.candlestick_tag,
            nearest_unlock_event=(None if nearest is None else nearest.event_type),
            days_to_nearest_unlock=days,
            unverified_rules=",".join(cand.unverified) or None,
        ))

    def _resolve_pending(self, store: ModuleStore, hist: dict, mode: str) -> None:
        """Apply R404/R405 to yesterday's signals using today's bar.

        A signal is an order for the *next* session, so it is resolved on the
        first bar dated after the signal — never on the signal bar itself.
        """
        for t in store.pending_signals(mode):
            df = hist.get(t.symbol)
            if df is None or df.empty or not t.base_high:
                continue
            signal_day = date.fromisoformat(t.signal_date[:10])
            after = [i for i, d in enumerate(
                [x.date() if hasattr(x, "date") else x for x in df.index])
                if d > signal_day]
            if not after:
                continue
            # The stored signal carries the stop, not the limit, so R404's
            # order is rebuilt from the close it was derived from.
            close_at_signal = self._close_on(df, signal_day)
            if close_at_signal is None:
                continue
            frozen = ((self.cfg.get("ipo", {}) or {}).get("frozen", {}) or {})
            i = after[0]
            row = df.iloc[i]
            trig = trigger_mod.Trigger(
                tier=t.tier, trigger_close=close_at_signal,
                base_high=t.base_high, volume=0.0, avg_volume_20=0.0,
                volume_mult=t.breakout_volume_mult or 0.0,
                limit_price=close_at_signal * (
                    1.0 + float(frozen.get("entry_limit_premium_pct", 0.5)) / 100.0),
                max_open_price=close_at_signal * (
                    1.0 + float(frozen.get("max_gap_above_trigger_pct", 3.0)) / 100.0))

            fill = trigger_mod.fill_price(trig, float(row["open"]), float(row["low"]))
            day = df.index[i]
            day_s = (day.date() if hasattr(day, "date") else day).isoformat()
            if fill is None:
                rule = ("R405" if float(row["open"]) > trig.max_open_price
                        else "R404")
                store.mark_unfilled(
                    t.id, rule,
                    "Gapped beyond the limit — skipped entirely."
                    if rule == "R405" else
                    "Never traded down to the limit. Cancelled, no chase.")
            else:
                store.mark_filled(t.id, day_s, fill)

    @staticmethod
    def _close_on(df: pd.DataFrame, day: date) -> float | None:
        for i, d in enumerate([x.date() if hasattr(x, "date") else x
                               for x in df.index]):
            if d == day:
                return float(df["close"].iloc[i])
        return None

    @staticmethod
    def _scan_date(hist: dict) -> str:
        """The modal last-bar date across the cohort.

        Modal rather than maximum: one halted symbol carrying a stale bar must
        not drag the key, and one symbol whose feed ran ahead must not either.
        """
        if not hist:
            return date.today().isoformat()
        dates = [df.index[-1] for df in hist.values() if len(df)]
        if not dates:
            return date.today().isoformat()
        norm = [(d.date() if hasattr(d, "date") else d) for d in dates]
        return max(set(norm), key=norm.count).isoformat()

    def _integrity_report(self, result: IPOScanResult, facts: dict,
                          cache: dict) -> dict[str, Any]:
        """Step 14 — every REJECT_DATA with the field that caused it."""
        by_field: dict[str, list[str]] = {}
        unverified: dict[str, list[str]] = {}
        for cand in (result.rejected + result.watchlist + result.signals):
            for c in (cand.gates.get("checks") or []):
                if c["state"] == REJECT_DATA and c.get("missing_field"):
                    by_field.setdefault(c["missing_field"], []).append(cand.symbol)
                elif c["state"] == UNVERIFIED:
                    unverified.setdefault(c["id"], []).append(cand.symbol)

        needs_entry = sorted(
            ({"symbol": s, "missing": f.missing()}
             for s, f in facts.items() if f.missing()),
            key=lambda r: len(r["missing"]), reverse=True)

        return {
            "missing_by_field": {k: sorted(set(v))[:60] for k, v in by_field.items()},
            "missing_counts": {k: len(set(v)) for k, v in by_field.items()},
            "unverified_by_rule": {k: sorted(set(v))[:60]
                                   for k, v in unverified.items()},
            "unverified_counts": {k: len(set(v)) for k, v in unverified.items()},
            "needs_manual_entry": needs_entry[:80],
            "needs_manual_entry_total": len(needs_entry),
            "archive_cache": cache,
        }


def _component_number(component) -> float | None:
    if component is None:
        return None
    try:
        return float(str(component.value).rstrip("x%"))
    except ValueError:
        return None


def _component_int(component) -> int | None:
    n = _component_number(component)
    return None if n is None else int(n)
