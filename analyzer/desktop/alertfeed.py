"""The menu bar app's view of the alert log.

Kept apart from `menubar` because the app has no business knowing how an
account resolves to a profile directory, and apart from `alerts` because the
alert log has no business knowing a menu bar exists.

Everything here degrades to "no alerts" rather than raising. The app's job is
to run the server; a machine with two accounts, or none, or a half-written
alert file, must still get a working menu — an unreadable badge is a
disappointment, a menu bar item that will not draw is a broken app.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

#: Reading the file on every two-second tick would be wasteful and pointless —
#: alerts arrive when a scheduled check runs, which is twice a day.
REFRESH_SECONDS = 30.0


class AlertFeed:
    """Polls one profile's alert log and answers what the menu should show."""

    def __init__(self, path: Path | None = None):
        self._path = path
        self._resolved = path is not None
        self._checked = 0.0
        self._mtime = 0.0
        self.alerts: list[Any] = []
        self.summary: dict[str, Any] = {"total": 0, "unread": 0, "critical": 0,
                                        "warning": 0, "latest": None}

    # -- resolution --------------------------------------------------------

    @property
    def path(self) -> Path | None:
        """Where the default profile keeps its alerts, if that is knowable.

        With several accounts there is no default and the CLI requires
        `--user`. The app has no way to ask, so it shows no alerts rather than
        guessing at whose they are.
        """
        if self._resolved:
            return self._path
        self._resolved = True
        try:
            from ..core.cli_context import resolve
            self._path = resolve().context.alerts_path
        except Exception as exc:
            log.debug("no default profile for alerts: %s", exc)
            self._path = None
        return self._path

    # -- polling -----------------------------------------------------------

    def refresh(self, now: float, force: bool = False) -> bool:
        """Re-read if it is time to. Returns whether anything changed."""
        if not force and now - self._checked < REFRESH_SECONDS:
            return False
        self._checked = now
        path = self.path
        if path is None:
            return False
        try:
            mtime = path.stat().st_mtime
        except OSError:
            # No file yet is the normal state until the first check runs.
            return False
        if not force and mtime == self._mtime:
            return False
        self._mtime = mtime
        return self._load(path)

    def _load(self, path: Path) -> bool:
        try:
            from ..alerts.store import AlertStore
            store = AlertStore(path)
        except Exception as exc:
            log.debug("could not read alerts: %s", exc)
            return False
        self.alerts = store.recent(limit=8)
        self.summary = store.summary()
        return True

    def pending_notification(self) -> list[Any]:
        path = self.path
        if path is None:
            return []
        try:
            from ..alerts.store import AlertStore
            return AlertStore(path).pending_notification()
        except Exception:
            return []

    def mark_notified(self, alerts: list[Any]) -> None:
        """Flag delivery on the file itself, not on the copy held here.

        The scheduled job may have appended to it since this feed last read,
        and writing back a stale in-memory list would drop those alerts.
        """
        path = self.path
        if path is None or not alerts:
            return
        try:
            from ..alerts.store import AlertStore
            store = AlertStore(path)
            keys = {a.key for a in alerts}
            store.mark_notified([a for a in store.alerts if a.key in keys])
            store.save()
        except Exception as exc:
            log.debug("could not flag alerts as notified: %s", exc)

    def mark_all_read(self) -> None:
        path = self.path
        if path is None:
            return
        try:
            from ..alerts.store import AlertStore
            store = AlertStore(path)
            store.mark_all_read()
            store.save()
            self.refresh(0.0, force=True)
        except Exception as exc:
            log.debug("could not mark alerts read: %s", exc)

    # -- what the menu renders --------------------------------------------

    @property
    def unread(self) -> int:
        return int(self.summary.get("unread") or 0)

    @property
    def badge(self) -> str:
        """The count shown beside the icon; empty when there is nothing.

        Only unread criticals and warnings count. A badge that includes
        informational alerts would sit at a non-zero number permanently, which
        is the same as no badge at all.
        """
        urgent = (int(self.summary.get("critical") or 0)
                  + int(self.summary.get("warning") or 0))
        return str(urgent) if urgent else ""
