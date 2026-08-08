"""One call each for the two things every caller of the archive wants.

The CLI and the web server both finish a scan the same way and both want the
archive kept current, so the policy — is it enabled, what gets pruned, does
marking run now — lives here rather than being duplicated and drifting.

Archiving never raises. A scan that ran is a result the user is waiting for,
and losing it to a failure in the bookkeeping that comes after it would be a
poor trade.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Callable

from ..core.context import ProfileContext
from ..core.datafeed import DataFeed
from .store import ScanHistory
from .track import DEFAULT_HORIZONS, mark_pending

log = logging.getLogger(__name__)


def settings(cfg: dict) -> dict[str, Any]:
    h = cfg.get("history") or {}
    return {
        "enabled": h.get("enabled", True),
        "horizons": sorted(set(int(x) for x in
                               (h.get("horizons") or DEFAULT_HORIZONS))),
        "keep_full_results": int(h.get("keep_full_results", 60)),
        "mark_after_scan": h.get("mark_after_scan", True),
    }


def open_history(ctx: ProfileContext) -> ScanHistory:
    return ScanHistory(ctx.history_path)


def record_scan(ctx: ProfileContext, result: dict, scan_id: str | None = None,
                funnel: dict | None = None, feed: DataFeed | None = None,
                mark: bool | None = None,
                progress: Callable[[int, int, str], None] | None = None
                ) -> dict[str, Any]:
    """Archive a finished scan, prune, and mark whatever is now due."""
    opts = settings(ctx.config)
    if not opts["enabled"]:
        return {"archived": False, "reason": "history.enabled is false"}

    out: dict[str, Any] = {"archived": False}
    try:
        history = open_history(ctx)
        out["scan_rowid"] = history.record(result, scan_id=scan_id, funnel=funnel)
        out["archived"] = True
        out["pruned"] = history.prune(opts["keep_full_results"])
    except Exception as exc:
        log.warning("could not archive scan: %s", exc)
        out["error"] = str(exc)
        return out

    if mark is False or (mark is None and not opts["mark_after_scan"]):
        return out
    try:
        out["marks"] = mark_pending(history, feed or DataFeed(ctx.config),
                                    horizons=opts["horizons"],
                                    progress=progress)
    except Exception as exc:
        log.warning("could not mark archived setups: %s", exc)
        out["mark_error"] = str(exc)
    return out


def path_for(ctx: ProfileContext) -> Path:
    return ctx.history_path
