"""Preferences for the desktop app.

Deliberately not in `data/`. These describe this Mac — which port, which
process model, whether to start at login — not a trading profile, and they
have to be readable before any account has been resolved. Keeping them in
Application Support also means a wiped `data/` directory does not take the
port setting with it.

Unknown keys are dropped and bad values fall back to the default rather than
raising: a hand-edited or half-written JSON file should cost a preference, not
the ability to launch.
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from .. import __app_name__

SUPPORT_DIR = Path.home() / "Library" / "Application Support" / __app_name__
LOG_DIR = Path.home() / "Library" / "Logs" / __app_name__
SETTINGS_PATH = SUPPORT_DIR / "desktop.json"
SERVER_LOG = LOG_DIR / "server.log"
WATCH_LOG = LOG_DIR / "watch.log"
PID_PATH = SUPPORT_DIR / "server.pid"
#: Held while the menu bar app is running, so the scheduled job knows not to
#: post a notification the app is about to post better. See `alerts.notify`.
APP_PID_PATH = SUPPORT_DIR / "menubar.pid"

#: Default schedule: shortly after the NSE close at 15:30 IST, and once in the
#: morning before the open. Stored as local times — a Mac that travels keeps
#: firing on the clock in front of the user, which is the one they think in.
DEFAULT_SCHEDULE = ["16:00", "09:00"]

#: The server is a child of the menu bar app; quitting the app stops it.
CHILD = "child"
#: The server is a launchd job; it outlives the app and restarts on crash.
LAUNCHD = "launchd"
MODES = (CHILD, LAUNCHD)

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8811


def _port(value: object, fallback: int) -> int:
    # Only whole numbers and their string spelling. Passing a float through
    # int() would quietly truncate 8811.5 to 8811 and 3.5 to 3 — a port the
    # user never asked for, failing to bind with no hint as to why.
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        return fallback
    try:
        port = int(value)
    except ValueError:
        return fallback
    return port if 1 <= port <= 65535 else fallback


def _host(value: object, fallback: str) -> str:
    host = str(value).strip() if value is not None else ""
    return host or fallback


def _mode(value: object, fallback: str) -> str:
    return value if value in MODES else fallback


def _flag(value: object, fallback: bool) -> bool:
    return value if isinstance(value, bool) else fallback


def _text(value: object, fallback: str) -> str:
    return value if isinstance(value, str) else fallback


def parse_time(value: str) -> tuple[int, int] | None:
    """"HH:MM" to a launchd hour and minute, or None if it is not one.

    A bad entry drops that time rather than the whole schedule: a typo in one
    row should not silently cancel the others.
    """
    try:
        hour, _, minute = str(value).partition(":")
        h, m = int(hour), int(minute)
    except (ValueError, AttributeError):
        return None
    return (h, m) if 0 <= h <= 23 and 0 <= m <= 59 else None


def _schedule(value: object, fallback: list) -> list:
    if not isinstance(value, list):
        return fallback
    kept = [str(v) for v in value if parse_time(v) is not None]
    return kept


_COERCE = {"host": _host, "port": _port, "mode": _mode, "app_path": _text,
           "schedule": _schedule}


@dataclass
class DesktopSettings:
    """What the menu bar app remembers between launches."""

    host: str = DEFAULT_HOST
    port: int = DEFAULT_PORT
    mode: str = CHILD
    #: Start the server as soon as the app launches.
    autostart: bool = True
    #: Open the dashboard in a browser once the port answers.
    open_browser: bool = True
    #: Launch the menu bar app itself at login.
    open_at_login: bool = False
    #: Bring up the control panel on launch. Worth turning off once the app
    #: opens at login, where a window every morning is just in the way.
    show_panel: bool = True
    #: Run `analyzer watch` on a launchd calendar — the only thing in this app
    #: that happens without being asked.
    scheduled_checks: bool = False
    #: Local times, "HH:MM". Empty falls back to DEFAULT_SCHEDULE rather than
    #: installing a job that never fires.
    schedule: list = field(default_factory=lambda: list(DEFAULT_SCHEDULE))
    #: Where `analyzer desktop install` put the bundle, so the login item can
    #: find it even when it was built somewhere other than ~/Applications.
    app_path: str = ""
    path: Path = field(default=SETTINGS_PATH, compare=False, repr=False)

    @classmethod
    def load(cls, path: Path | None = None) -> "DesktopSettings":
        path = Path(path) if path else SETTINGS_PATH
        try:
            raw = json.loads(path.read_text())
        except (OSError, json.JSONDecodeError):
            raw = {}
        if not isinstance(raw, dict):
            raw = {}
        s = cls(path=path)
        for f in fields(cls):
            if f.name == "path" or f.name not in raw:
                continue
            coerce = _COERCE.get(f.name, _flag)
            setattr(s, f.name, coerce(raw[f.name], getattr(s, f.name)))
        return s

    def save(self) -> None:
        data = {k: v for k, v in asdict(self).items() if k != "path"}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, indent=2) + "\n")
        os.replace(tmp, self.path)

    def update(self, **changes: object) -> "DesktopSettings":
        """Apply validated changes and persist them."""
        for name, value in changes.items():
            current = getattr(self, name)
            coerce = _COERCE.get(name, _flag)
            setattr(self, name, coerce(value, current))
        self.save()
        return self

    @property
    def url(self) -> str:
        """The address to point a browser at.

        A server bound to 0.0.0.0 is reachable on every interface but is not
        addressable *as* 0.0.0.0, so the loopback name is the one to open.
        """
        host = "127.0.0.1" if self.host in ("0.0.0.0", "::", "") else self.host
        if ":" in host and not host.startswith("["):
            host = f"[{host}]"
        return f"http://{host}:{self.port}"
