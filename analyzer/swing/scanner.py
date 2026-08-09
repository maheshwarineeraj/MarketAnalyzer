"""Scan orchestration.

Pipeline, in the order the framework prescribes:

    Layer 0   regime           -> if No New Longs, stocks are still scored but
                                  every setup is marked not-tradeable
    liquidity pre-filter       -> market cap and turnover gate
    Layers 1-4  per stock      -> classification + score
    Layer 5   portfolio        -> sizing and portfolio constraints

Stocks dropped by the pre-filter or eliminated by a layer are retained in the
result with the reason, because knowing why a name failed is most of the value.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from . import ranking
from . import risk as risk_mod
from ..core.config import POSITIONS_PATH, Screen
from ..core.datafeed import DataFeed, bar_is_live, sessions_until
from .evaluate import ELIMINATED, SETUP_A, Evaluation, evaluate
from ..core.indicators import InsufficientData, compute
from ..core.patterns import detect as detect_patterns
from .regime import Regime, assess
from .risk import Portfolio, load_portfolio, portfolio_health
from ..core.universe import TIER_UNKNOWN, Universe, resolve_symbols

log = logging.getLogger(__name__)


def open_book(cfg: dict, sectors: dict[str, str] | None = None,
              ctx: Any = None) -> Portfolio:
    """The open positions Layer 5 enforces against.

    Prefers the journal when it is configured as the source of truth, so there
    is one place to maintain rather than two. Falls back to positions.json.

    `ctx` is a ProfileContext when one exists; without it the paths fall back
    to the project root, which is what the CLI uses for a single-profile run.
    """
    jcfg = cfg.get("journal", {}) or {}
    if ctx is not None:
        journal_path, positions_path = ctx.journal_path, ctx.positions_path
    else:
        root = Path(cfg.get("_profile_dir") or cfg.get("_project_root", "."))
        journal_path = root / jcfg.get("path", "journal.db")
        positions_path = root / POSITIONS_PATH.name

    if jcfg.get("use_as_positions", False):
        try:
            from ..journal import Journal
            rows = Journal(journal_path).open_positions_as_portfolio()
            return risk_mod.portfolio_from_rows(rows, sectors)
        except Exception as exc:
            log.warning("Journal unavailable (%s) — falling back to positions.json",
                        exc)
    return load_portfolio(positions_path, sectors)


def _tally_funnel(funnel: dict[str, int], ev: Evaluation) -> None:
    """Record how far this stock got.

    Each layer counts the stocks that SURVIVED it, not the ones that reached
    it — otherwise the layer that does the eliminating appears to eliminate
    nothing, and the drop shows up one row too late.
    """
    layer_of = {"1": 1, "2": 2, "3": 3}
    stopped_at = 4
    if ev.eliminated_by:
        for c in ev.checks:
            if c.state == "HARD_FAIL":
                stopped_at = layer_of.get(c.layer, 4)
                break
        else:
            stopped_at = 3          # "only N of 3 momentum signals" case
    # stopped_at is the layer that killed it, or 4 if it survived. A stock
    # survives layer N when it was stopped strictly later than N.
    for depth, key in ((2, "layer1"), (3, "layer2"), (4, "layer3")):
        if stopped_at >= depth:
            funnel[key] += 1
    if not ev.eliminated_by:
        funnel["layer4"] += 1


@dataclass
class Skipped:
    symbol: str
    reason: str
    stage: str

    def to_dict(self) -> dict:
        return {"symbol": self.symbol, "reason": self.reason, "stage": self.stage}


def _near_miss_row(e: Evaluation) -> dict:
    """A near miss as the watchlist needs it — not the whole evaluation.

    The blocking check's fields are named explicitly rather than merged in:
    both a stock and a check have a `name`, and splatting one over the other
    silently replaces every symbol's name with "EMA band (entry location)".
    """
    nm = e.near_miss
    return {
        "symbol": e.symbol, "name": e.name, "sector": e.sector,
        "close": round(e.snapshot.close, 2),
        "quality_score": round(e.quality_score, 1),
        "rs": None if e.rs is None else round(e.rs, 2),
        "cap_tier": e.cap_tier,
        "market_cap_cr": (None if e.market_cap_cr is None
                          else round(e.market_cap_cr)),
        "check": nm.get("check"),
        "check_name": nm.get("name"),
        "layer": nm.get("layer"),
        "value": nm.get("value"),
        "needs": nm.get("needs"),
        "shortfall": nm.get("shortfall"),
        "distance": nm.get("distance"),
        "alternatives": nm.get("alternatives") or [],
    }


@dataclass
class ScanResult:
    screen: str
    screen_label: str
    regime: Regime
    a_setups: list[Evaluation] = field(default_factory=list)
    b_setups: list[Evaluation] = field(default_factory=list)
    eliminated: list[Evaluation] = field(default_factory=list)
    skipped: list[Skipped] = field(default_factory=list)
    portfolio: Portfolio = field(default_factory=Portfolio)
    health: dict[str, Any] = field(default_factory=dict)
    scanned: int = 0
    started_at: str = ""
    finished_at: str = ""
    duration_s: float = 0.0
    ranking_mode: str = ""
    warnings: list[str] = field(default_factory=list)
    #: Cutoff for `near_misses`, in units of one ordinary session's move for
    #: the blocking check. Zero keeps every near miss, negative turns the list
    #: off entirely. Set from config by the scanner so a result stays
    #: self-describing once it has been serialised.
    near_miss_max_distance: float = 0.0

    @property
    def tradeable(self) -> list[Evaluation]:
        return [e for e in self.a_setups + self.b_setups
                if e.risk.get("tradeable")]

    @property
    def near_misses(self) -> list[Evaluation]:
        """Eliminated names that one check stands between and a B-setup.

        Nearest first, measured in units of one ordinary session's move for
        the blocking check so that names blocked on different checks can be
        ordered against each other at all. Checks whose distance is not
        comparable between stocks sort last rather than being hidden.

        Being one check away is common — a third of the eliminated pile on a
        typical run — so the list is only useful once it is cut down to the
        genuinely close, which is what `near_miss_max_distance` does.
        """
        if self.near_miss_max_distance < 0:
            return []
        found = [e for e in self.eliminated if e.near_miss]
        if self.near_miss_max_distance > 0:
            found = [e for e in found
                     if (e.near_miss.get("distance") is not None
                         and e.near_miss["distance"] <= self.near_miss_max_distance)]
        return sorted(found, key=lambda e: (
            e.near_miss.get("distance") is None,
            e.near_miss.get("distance") or 0.0,
            -e.quality_score,
        ))

    def to_dict(self, include: str = "eliminated") -> dict:
        out = {
            "screen": self.screen,
            "screen_label": self.screen_label,
            "regime": self.regime.to_dict(),
            "a_setups": [e.to_dict() for e in self.a_setups],
            "b_setups": [e.to_dict() for e in self.b_setups],
            "portfolio": self.portfolio.to_dict(),
            "health": self.health,
            "scanned": self.scanned,
            "counts": {
                "A": len(self.a_setups),
                "B": len(self.b_setups),
                "eliminated": len(self.eliminated),
                "skipped": len(self.skipped),
                "tradeable": len(self.tradeable),
                "near_miss": len(self.near_misses),
            },
            # Always included, whatever `include` says — this is the part of
            # the eliminated pile most likely to be wanted, and it is short
            # once the distance cutoff has been applied. Compact rather than
            # full evaluations, because when `include` is "eliminated" the
            # same stocks are already in that list in full.
            "near_misses": [_near_miss_row(e) for e in self.near_misses],
            "near_miss_max_distance": self.near_miss_max_distance,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "duration_s": round(self.duration_s, 1),
            "ranking_mode": self.ranking_mode,
            "warnings": self.warnings,
        }
        if include in ("eliminated", "all"):
            out["eliminated"] = [e.to_dict() for e in self.eliminated]
            out["skipped"] = [s.to_dict() for s in self.skipped]
        return out


class Scanner:
    def __init__(self, cfg: dict, feed: DataFeed | None = None,
                 universe: Universe | None = None):
        self.cfg = cfg
        self.feed = feed or DataFeed(cfg)
        self.universe = universe or Universe(cfg)

    # -- Layer 0 -----------------------------------------------------------

    def regime(self, use_cache: bool = True) -> Regime:
        r = self.cfg["regime"]
        nifty = self.feed.history(r["nifty_symbol"], use_cache)
        vix = self.feed.history(r["vix_symbol"], use_cache)
        if nifty is None:
            raise RuntimeError(f"Could not fetch Nifty ({r['nifty_symbol']}) — "
                               f"Layer 0 cannot be evaluated, so no scan can run.")
        if vix is None:
            raise RuntimeError(f"Could not fetch India VIX ({r['vix_symbol']}) — "
                               f"Layer 0 cannot be evaluated, so no scan can run.")
        return assess(nifty, vix, self.cfg)

    # -- full scan ---------------------------------------------------------

    def scan(self, screen: Screen, use_cache: bool = True,
             progress: Callable[..., None] | None = None,
             ctx: Any = None) -> ScanResult:
        cfg = screen.config(self.cfg)
        started = datetime.now()

        # Counts for the funnel the UI animates. Updating a few integers costs
        # nothing next to the network and indicator work already happening.
        funnel = {s: 0 for s in ("universe", "liquidity", "layer1", "layer2",
                                 "layer3", "layer4", "layer5")}

        def emit(stage: str, done: int = 0, total: int = 0) -> None:
            if not progress:
                return
            try:
                progress(stage, done, total, dict(funnel))
            except TypeError:
                # Callers that predate the funnel argument still work.
                progress(stage, done, total)

        emit("Checking market regime")
        regime = self.regime(use_cache)

        emit("Resolving universe")
        symbols = resolve_symbols(screen, self.universe)
        sectors = self.universe.sector_map()
        names = self.universe.name_map()
        tiers = self.universe.cap_tiers()

        result = ScanResult(
            screen=screen.name, screen_label=screen.label, regime=regime,
            scanned=len(symbols), started_at=started.isoformat(timespec="seconds"),
        )
        result.warnings.extend(regime.warnings)

        # Nifty's own return over the RS lookback is the Layer 1 benchmark.
        nifty_df = self.feed.history(cfg["regime"]["nifty_symbol"], use_cache)
        look = cfg["relative_strength"]["lookback_sessions"]
        base = float(nifty_df["close"].iloc[-(look + 1)])
        nifty_ret = (float(nifty_df["close"].iloc[-1]) / base - 1.0) * 100.0

        emit("Fetching price history", 0, len(symbols))
        hist = self.feed.history_many(
            symbols, use_cache,
            progress=lambda d, t, s: emit("Fetching price history", d, t))

        for s in symbols:
            if s not in hist:
                result.skipped.append(Skipped(s, "No price history returned", "fetch"))

        emit("Fetching market caps", 0, len(hist))
        quotes = self.feed.quotes(list(hist), use_cache)
        if quotes and all(q.market_cap is None for q in quotes.values()):
            result.warnings.append(
                "Market cap and earnings dates were unavailable for every symbol "
                "(Yahoo quote endpoint refused the request). Layer 5C is unverified "
                "and the small-cap haircut falls back to index membership."
            )

        liq = cfg["liquidity"]
        min_mcap = float(liq.get("min_mcap_cr", 0) or 0)
        min_turn = float(liq.get("min_turnover_cr", 0) or 0)
        on_unknown = liq.get("on_unknown_mcap", "flag")

        funnel["universe"] = len(symbols)
        emit("Evaluating layers", 0, len(hist))
        done = 0
        for sym, df in hist.items():
            done += 1
            if done % 10 == 0:
                emit("Evaluating layers", done, len(hist))

            q = quotes.get(sym)
            mcap = q.market_cap_cr if q else None

            try:
                snap = compute(sym, df, cfg, is_live_bar=bar_is_live(df))
            except InsufficientData as exc:
                result.skipped.append(Skipped(sym, str(exc), "history"))
                continue
            except Exception as exc:
                log.debug("indicator failure for %s: %s", sym, exc)
                result.skipped.append(Skipped(sym, f"Indicator error: {exc}", "indicators"))
                continue

            # -- liquidity pre-filter --------------------------------------
            if min_turn > 0 and snap.turnover_cr < min_turn:
                result.skipped.append(Skipped(
                    sym, f"Median turnover ₹{snap.turnover_cr:,.1f} Cr is below the "
                         f"₹{min_turn:,.0f} Cr floor", "liquidity"))
                continue
            if min_mcap > 0:
                if mcap is None:
                    if on_unknown == "fail":
                        result.skipped.append(Skipped(
                            sym, "Market cap unavailable and on_unknown_mcap is 'fail'",
                            "liquidity"))
                        continue
                elif mcap < min_mcap:
                    result.skipped.append(Skipped(
                        sym, f"Market cap ₹{mcap:,.0f} Cr is below the "
                             f"₹{min_mcap:,.0f} Cr floor", "liquidity"))
                    continue

            funnel["liquidity"] += 1
            ev = evaluate(
                snap, nifty_ret, cfg,
                name=names.get(sym, sym),
                sector=sectors.get(sym, "Unclassified"),
                market_cap_cr=mcap,
                cap_tier=tiers.get(sym, TIER_UNKNOWN),
            )
            # Attached after the verdict, never before it: patterns describe
            # the chart for whoever opens the stock, and no layer, score or
            # rank is allowed to have seen them.
            try:
                ev.patterns = detect_patterns(df, cfg, snap.is_live_bar)
            except Exception as exc:
                log.debug("pattern detection failed for %s: %s", sym, exc)

            if mcap is None and min_mcap > 0 and on_unknown == "flag":
                ev.warnings.append(
                    f"Market cap unknown — the ₹{min_mcap:,.0f} Cr liquidity floor "
                    f"could not be verified for this symbol."
                )

            # Funnel counts: how far this stock got before it stopped. Each
            # layer counts everything that reached it, so the series is
            # monotonically decreasing and reads as a funnel.
            _tally_funnel(funnel, ev)

            if ev.setup == ELIMINATED:
                result.eliminated.append(ev)
            elif ev.setup == SETUP_A:
                result.a_setups.append(ev)
            else:
                result.b_setups.append(ev)

        # -- Layer 5 ------------------------------------------------------
        emit("Applying portfolio rules", 0, 0)
        portfolio = open_book(cfg, sectors, ctx)
        result.portfolio = portfolio
        result.health = portfolio_health(portfolio, regime, cfg)
        if portfolio.load_error:
            result.warnings.append(f"positions.json: {portfolio.load_error}")

        for ev in result.a_setups + result.b_setups:
            q = quotes.get(ev.symbol)
            risk_mod.apply(ev, regime, portfolio, cfg,
                           earnings_sessions=sessions_until(q.earnings_timestamp) if q else None)

        # Rank across ALL surviving setups together — the position cap applies
        # to the book, not to each bucket, so A and B must share one ordering
        # for "rank 1" to mean anything.
        funnel["layer5"] = sum(1 for e in result.a_setups + result.b_setups
                               if e.risk.get("tradeable"))
        emit("Ranking", 0, 0)
        ranking.annotate(result.a_setups + result.b_setups, cfg)
        result.ranking_mode = (cfg.get("ranking", {}) or {}).get("mode", "composite")
        nm = cfg.get("near_miss", {}) or {}
        result.near_miss_max_distance = (
            float(nm.get("max_distance") or 0.0) if nm.get("enabled", True) else -1.0)
        result.a_setups.sort(key=ranking.sort_key)
        result.b_setups.sort(key=ranking.sort_key)
        result.eliminated.sort(key=lambda e: -e.quality_score)

        finished = datetime.now()
        result.finished_at = finished.isoformat(timespec="seconds")
        result.duration_s = (finished - started).total_seconds()
        emit("Done")
        return result
