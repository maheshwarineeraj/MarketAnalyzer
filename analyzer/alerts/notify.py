"""Getting an alert in front of you when nothing of ours is on screen.

Three delivery paths, and which one is available depends on what is running
rather than on a preference:

    rumps            in-process, from the menu bar app. The only path that
                     carries the app's own name and icon, because a
                     notification is attributed to the bundle that posts it.
    terminal-notifier  a separate binary, if the user happens to have it.
    osascript        always present. The notification is attributed to Script
                     Editor, which is ugly but honest — and it is the only
                     thing that works from a launchd job.

**Only one process may notify.** The scheduled `analyzer watch` job and the
menu bar app both see the same alert file, so both would post the same alert.
The menu bar app wins when it is running, because its notifications look
right; `watch` checks for it and stands down. That check is a pid file the app
maintains — not a process-name scan, which would match the developer running
`analyzer desktop run` in a terminal as readily as the real thing.

Nothing here raises. A notification that cannot be delivered leaves the alert
unflagged so the next run tries again, and the alert is in the log either way
— losing the delivery must never cost the record.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
from pathlib import Path

log = logging.getLogger(__name__)

#: Written by the menu bar app while it is running. Kept beside the desktop
#: app's other state rather than in `data/`, for the same reason as the rest
#: of it — this describes the Mac, not a trading profile.
APP_PID_PATH = (Path.home() / "Library" / "Application Support"
                / "Market Analyzer" / "menubar.pid")


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        # Someone else's process. Not ours, so not the menu bar app.
        return False
    return True


def menubar_running(pid_path: Path | None = None) -> bool:
    """Is the menu bar app up and therefore the one that should notify?"""
    path = pid_path or APP_PID_PATH
    try:
        pid = int(path.read_text().strip())
    except (OSError, ValueError):
        return False
    return _alive(pid)


def claim_pid_file(pid_path: Path | None = None) -> Path:
    """Called by the menu bar app as it starts."""
    path = pid_path or APP_PID_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(str(os.getpid()))
    return path


def release_pid_file(pid_path: Path | None = None) -> None:
    (pid_path or APP_PID_PATH).unlink(missing_ok=True)


def _escape(text: str) -> str:
    """AppleScript string literals take backslash escapes and nothing else.

    An unescaped quote in a symbol or a headline turns the command into a
    syntax error, which osascript reports on stderr and nowhere the user will
    ever see.
    """
    return text.replace("\\", "\\\\").replace('"', '\\"')


def _via_osascript(title: str, subtitle: str, body: str) -> bool:
    script = (f'display notification "{_escape(body)}" '
              f'with title "{_escape(title)}"')
    if subtitle:
        script += f' subtitle "{_escape(subtitle)}"'
    try:
        proc = subprocess.run(["/usr/bin/osascript", "-e", script],
                              capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError) as exc:
        log.debug("osascript notification failed: %s", exc)
        return False
    if proc.returncode != 0:
        log.debug("osascript notification failed: %s", proc.stderr.strip())
        return False
    return True


def _via_terminal_notifier(title: str, subtitle: str, body: str) -> bool:
    binary = shutil.which("terminal-notifier")
    if not binary:
        return False
    args = [binary, "-title", title, "-message", body, "-group", "market-analyzer"]
    if subtitle:
        args += ["-subtitle", subtitle]
    try:
        return subprocess.run(args, capture_output=True,
                              timeout=10).returncode == 0
    except (OSError, subprocess.SubprocessError) as exc:
        log.debug("terminal-notifier failed: %s", exc)
        return False


def _via_rumps(title: str, subtitle: str, body: str) -> bool:
    """Only meaningful inside the menu bar app's own process."""
    if "rumps" not in sys.modules:
        return False
    try:
        sys.modules["rumps"].notification(title, subtitle, body)
        return True
    except Exception as exc:
        log.debug("rumps notification failed: %s", exc)
        return False


def available() -> bool:
    return sys.platform == "darwin"


def post(title: str, subtitle: str = "", body: str = "") -> bool:
    """Deliver one notification. Returns whether anything accepted it."""
    if not available():
        return False
    for backend in (_via_rumps, _via_terminal_notifier, _via_osascript):
        if backend(title, subtitle, body):
            return True
    return False
