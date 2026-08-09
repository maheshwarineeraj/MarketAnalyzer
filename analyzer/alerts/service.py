"""One unprompted run: review the book, scan, alert on what changed.

This is what the scheduled job executes and what `analyzer watch` runs by
hand. The order matters — the position review comes first and is never
skipped, because it is the half where being late costs money, and a scan that
fails on a network hiccup must not take the review down with it.

Every stage is independently failable and reported. A run that could not fetch
the universe still reviews the book, still writes its alerts, and says what it
could not do.
"""

from __future__ import annotations

import logging
from typing import Any, Callable

from ..core.context import ProfileContext, resolve_screen
from ..core.universe import Universe
from ..history import compare as history_compare
from ..history import service as history_service
from ..swing import exits
from ..swing.scanner import Scanner, open_book
from . import notify
from .rules import evaluate_book, evaluate_scan, summarise
from .store import CRITICAL, AlertStore

log = logging.getLogger(__name__)


def settings(cfg: dict) -> dict[str, Any]:
    a = cfg.get("alerts") or {}
    return {
        "enabled": a.get("enabled", True),
        "screen": a.get("screen") or "nifty500",
        "review_positions": a.get("review_positions", True),
        "run_scan": a.get("run_scan", True),
        "notify": a.get("notify", True),
        "notify_levels": list(a.get("notify_levels") or ["critical", "warning"]),
    }


def open_store(ctx: ProfileContext) -> AlertStore:
    return AlertStore(ctx.alerts_path)


def run(ctx: ProfileContext, screen: str | None = None,
        review_positions: bool | None = None, run_scan: bool | None = None,
        do_notify: bool | None = None, use_cache: bool = True,
        progress: Callable[[str], None] | None = None) -> dict[str, Any]:
    """Do the unprompted check. Returns what happened, for the CLI to print."""
    opts = settings(ctx.config)
    screen = screen or opts["screen"]
    if review_positions is None:
        review_positions = opts["review_positions"]
    if run_scan is None:
        run_scan = opts["run_scan"]
    if do_notify is None:
        do_notify = opts["notify"]

    def say(stage: str) -> None:
        if progress:
            progress(stage)

    out: dict[str, Any] = {"screen": screen, "stages": {}, "warnings": [],
                           "alerts": [], "new": 0, "notified": 0}
    store = open_store(ctx)
    scanner = Scanner(ctx.config)
    found = []

    regime = None
    try:
        say("Market regime")
        regime = scanner.regime(use_cache=use_cache)
        out["regime"] = regime.to_dict()
        out["stages"]["regime"] = "ok"
    except Exception as exc:
        # Layer 0 gates a scan but not a position review — the stops on what is
        # already open do not depend on it.
        out["stages"]["regime"] = f"failed: {exc}"
        out["warnings"].append(f"Could not evaluate the market regime: {exc}")

    if review_positions:
        try:
            say("Open positions")
            book = open_book(ctx.config, Universe(ctx.config).sector_map(), ctx)
            if book.positions:
                review = exits.review_book(book, regime, ctx.config,
                                           scanner.feed, use_cache=use_cache)
                found += evaluate_book(review)
                out["stages"]["positions"] = f"reviewed {len(review.reviews)}"
                out["warnings"] += review.warnings
                out["review"] = review.to_dict()
            else:
                out["stages"]["positions"] = "nothing open"
        except Exception as exc:
            log.exception("position review failed")
            out["stages"]["positions"] = f"failed: {exc}"
            out["warnings"].append(f"Could not review open positions: {exc}")

    if run_scan and regime is not None:
        try:
            say(f"Scanning {screen}")
            result = scanner.scan(resolve_screen(ctx, screen),
                                  use_cache=use_cache, ctx=ctx)
            archived = history_service.record_scan(
                ctx, result.to_dict(include=ctx.config["output"]["include_in_report"]),
                feed=scanner.feed)
            out["archived"] = archived
            out["stages"]["scan"] = (
                f"{len(result.a_setups)}A {len(result.b_setups)}B, "
                f"{len(result.near_misses)} one check away")

            rowid = archived.get("scan_rowid")
            if rowid:
                history = history_service.open_history(ctx)
                diff = history_compare.diff(history, rowid)
                upgrades = history_compare.near_miss_upgrades(history, rowid)
                out["diff"] = diff
                out["near_miss_upgrades"] = upgrades
                found += evaluate_scan(diff, upgrades, regime)
        except Exception as exc:
            log.exception("scheduled scan failed")
            out["stages"]["scan"] = f"failed: {exc}"
            out["warnings"].append(f"Scan failed: {exc}")
    elif run_scan:
        out["stages"]["scan"] = "skipped — Layer 0 could not be evaluated"

    fresh = store.add(found)
    out["alerts"] = [a.to_dict() for a in fresh]
    out["new"] = len(fresh)

    if do_notify and fresh:
        out["notified"] = _deliver(store, fresh, opts["notify_levels"])
    store.save()
    out["summary"] = store.summary()
    return out


def _deliver(store: AlertStore, fresh: list, levels: list[str]) -> int:
    """Post a notification for anything new that clears the level bar.

    The menu bar app takes precedence when it is running: its notifications
    carry the app's own name and icon, and two processes posting the same
    alert is worse than one posting it plainly. The alerts stay unflagged so
    the app picks them up on its next tick.
    """
    worth = [a for a in fresh if a.level in levels]
    if not worth:
        return 0
    if notify.menubar_running():
        return 0

    # One notification for a batch. Six separate banners for six positions is
    # how a channel gets muted.
    critical = [a for a in worth if a.level == CRITICAL]
    lead = critical[0] if critical else worth[0]
    if len(worth) == 1:
        posted = notify.post("Market Analyzer", lead.title, lead.body)
    else:
        posted = notify.post(
            "Market Analyzer", f"{len(worth)} alerts — {summarise(worth)}",
            "; ".join(a.title for a in worth[:4]))
    if posted:
        store.mark_notified(worth)
        return len(worth)
    return 0
