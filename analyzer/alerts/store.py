"""The alert log, and the memory that stops one firing twice.

Deduplication is the whole reason this is stored rather than computed. An exit
trigger does not un-fire: once the 20 EMA has crossed below the 50 SMA it
stays crossed, so a scheduled job that notified on every run would send the
same alert every day until the position was closed — and a notification that
repeats daily is one that stops being read.

The key is `(kind, symbol, fingerprint)`, where the fingerprint is whatever
would have to change for the alert to be genuinely new. A stop that moves from
₹610 to ₹640 is worth saying again; the same stop on the same position is not.

Stored as JSON rather than SQLite: the file is small, bounded by pruning, and
read by the menu bar app, which should not need a database driver or a lock to
show a badge.
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

#: Severity, in the order the UI should sort them.
CRITICAL = "critical"
WARNING = "warning"
INFO = "info"
LEVELS = (CRITICAL, WARNING, INFO)
LEVEL_RANK = {level: i for i, level in enumerate(LEVELS)}

#: Alerts older than this are dropped on save. Long enough to still be there
#: after a holiday, short enough that the file stays small.
KEEP_DAYS = 45
MAX_ALERTS = 500


@dataclass
class Alert:
    kind: str
    level: str
    symbol: str | None
    title: str
    body: str
    #: What would have to change for this to count as a new alert. Two alerts
    #: with the same (kind, symbol, fingerprint) are the same alert.
    fingerprint: str = ""
    action: str | None = None
    data: dict[str, Any] = field(default_factory=dict)
    created_at: str = ""
    #: Set once a notification has actually been delivered, so a run that
    #: cannot reach Notification Centre retries on the next one instead of
    #: silently marking it done.
    notified_at: str | None = None
    read: bool = False

    @property
    def key(self) -> tuple[str, str, str]:
        return (self.kind, self.symbol or "", self.fingerprint)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["key"] = "|".join(self.key)
        return d


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


class AlertStore:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.alerts: list[Alert] = []
        self._load()

    def _load(self) -> None:
        try:
            raw = json.loads(self.path.read_text())
        except (OSError, json.JSONDecodeError):
            return
        if not isinstance(raw, dict):
            return
        for item in raw.get("alerts") or []:
            if not isinstance(item, dict):
                continue
            known = {f for f in Alert.__dataclass_fields__}
            self.alerts.append(Alert(**{k: v for k, v in item.items()
                                        if k in known}))

    def save(self) -> None:
        self._prune()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"updated_at": _now(),
                   "alerts": [a.to_dict() for a in self.alerts]}
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, indent=2, default=str) + "\n")
        # The menu bar app reads this file on a timer; a partial write would
        # give it a JSON error instead of a badge.
        os.replace(tmp, self.path)

    def _prune(self) -> None:
        if len(self.alerts) > MAX_ALERTS:
            self.alerts = self.alerts[-MAX_ALERTS:]
        cutoff = (datetime.now().timestamp() - KEEP_DAYS * 86400)
        kept = []
        for a in self.alerts:
            try:
                ts = datetime.fromisoformat(a.created_at).timestamp()
            except (ValueError, TypeError):
                kept.append(a)
                continue
            if ts >= cutoff:
                kept.append(a)
        self.alerts = kept

    # -- writes ------------------------------------------------------------

    def add(self, found: Iterable[Alert]) -> list[Alert]:
        """Record alerts that are not already known. Returns the new ones.

        Idempotent by design: running `analyzer watch` twice in a row must
        produce nothing the second time, or the schedule becomes a source of
        noise rather than a way of not missing things.
        """
        seen = {a.key for a in self.alerts}
        fresh = []
        for a in found:
            if a.key in seen:
                continue
            a.created_at = a.created_at or _now()
            seen.add(a.key)
            self.alerts.append(a)
            fresh.append(a)
        return fresh

    def mark_notified(self, alerts: Iterable[Alert]) -> None:
        now = _now()
        for a in alerts:
            a.notified_at = now

    def mark_all_read(self) -> int:
        n = sum(1 for a in self.alerts if not a.read)
        for a in self.alerts:
            a.read = True
        return n

    # -- reads -------------------------------------------------------------

    def pending_notification(self) -> list[Alert]:
        return [a for a in self.alerts if a.notified_at is None]

    def unread(self) -> list[Alert]:
        return [a for a in self.alerts if not a.read]

    def recent(self, limit: int = 50) -> list[Alert]:
        return sorted(self.alerts,
                      key=lambda a: (a.created_at, -LEVEL_RANK.get(a.level, 9)),
                      reverse=True)[:limit]

    def summary(self) -> dict[str, Any]:
        unread = self.unread()
        return {
            "total": len(self.alerts),
            "unread": len(unread),
            "critical": sum(1 for a in unread if a.level == CRITICAL),
            "warning": sum(1 for a in unread if a.level == WARNING),
            "latest": max((a.created_at for a in self.alerts), default=None),
        }
