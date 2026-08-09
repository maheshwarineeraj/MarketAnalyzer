"""launchd plists for background mode and start-at-login.

Two separate agents, because they answer different questions:

    SERVER_LABEL   keeps the dashboard server alive independently of the
                   menu bar app — the "run in background" process model
    APP_LABEL      launches the menu bar app itself at login

`launchctl load/unload` is the syntax most recipes still use and it has been
deprecated since macOS 10.11; `bootstrap`/`bootout` are the supported
spelling. Their exit codes are measured, not guessed: `bootout` on a job that
is not loaded already returns 0, but `bootstrap` on one that is returns 5 and
prints "Input/output error", which means nothing except "already there" — and
that is the state the caller wanted.
"""

from __future__ import annotations

import os
import plistlib
import subprocess
from pathlib import Path

AGENT_DIR = Path.home() / "Library" / "LaunchAgents"
SERVER_LABEL = "com.marketanalyzer.server"
APP_LABEL = "com.marketanalyzer.menubar"
SCHEDULE_LABEL = "com.marketanalyzer.watch"

#: `bootstrap` reports an already-bootstrapped job as 5.
_ALREADY_LOADED = 5


def domain() -> str:
    return f"gui/{os.getuid()}"


def plist_path(label: str) -> Path:
    return AGENT_DIR / f"{label}.plist"


def _launchctl(*args: str) -> tuple[int, str]:
    proc = subprocess.run(["/bin/launchctl", *args], capture_output=True, text=True)
    return proc.returncode, (proc.stderr or proc.stdout).strip()


def server_plist(program: list[str], workdir: Path, log: Path,
                 run_at_load: bool) -> dict:
    """The job description for the dashboard server.

    KeepAlive is conditional on an unclean exit: a crash should bring the
    server back, but a deliberate stop should stay stopped. An unconditional
    KeepAlive would make the Stop menu item a no-op that relaunches itself.
    """
    return {
        "Label": SERVER_LABEL,
        "ProgramArguments": program,
        "WorkingDirectory": str(workdir),
        "RunAtLoad": run_at_load,
        "KeepAlive": {"SuccessfulExit": False},
        "StandardOutPath": str(log),
        "StandardErrorPath": str(log),
        "ProcessType": "Interactive",
        "EnvironmentVariables": {"PYTHONUNBUFFERED": "1"},
    }


def schedule_plist(program: list[str], workdir: Path, log: Path,
                   times: list[tuple[int, int]]) -> dict:
    """The job that runs `analyzer watch` on a calendar.

    No KeepAlive: unlike the server this is a task that finishes, and telling
    launchd to keep it alive would restart the scan the moment it completed,
    forever.

    `StartCalendarInterval` fires late rather than never — a Mac asleep at the
    scheduled minute runs the job when it wakes, which is exactly the wanted
    behaviour for an end-of-session check and the reason this is a calendar
    job and not a timer.
    """
    return {
        "Label": SCHEDULE_LABEL,
        "ProgramArguments": program,
        "WorkingDirectory": str(workdir),
        "RunAtLoad": False,
        "StartCalendarInterval": [{"Hour": h, "Minute": m} for h, m in times],
        "StandardOutPath": str(log),
        "StandardErrorPath": str(log),
        # Background rather than Interactive: it should yield to whatever the
        # user is actually doing, and a few extra minutes costs nothing.
        "ProcessType": "Background",
        "EnvironmentVariables": {"PYTHONUNBUFFERED": "1"},
    }


def app_plist(app_path: Path) -> dict:
    """The job that opens the menu bar app at login."""
    return {
        "Label": APP_LABEL,
        "ProgramArguments": ["/usr/bin/open", str(app_path)],
        "RunAtLoad": True,
        "KeepAlive": False,
    }


def write(spec: dict) -> Path:
    path = plist_path(spec["Label"])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(plistlib.dumps(spec))
    return path


def is_installed(label: str) -> bool:
    return plist_path(label).exists()


def is_loaded(label: str) -> bool:
    code, _ = _launchctl("print", f"{domain()}/{label}")
    return code == 0


def pid(label: str) -> int | None:
    """The running pid of a loaded job, or None if it is loaded but idle."""
    code, out = _launchctl("print", f"{domain()}/{label}")
    if code != 0:
        return None
    for line in out.splitlines():
        key, _, value = line.strip().partition("=")
        if key.strip() == "pid":
            try:
                return int(value.strip())
            except ValueError:
                return None
    return None


def bootstrap(label: str) -> tuple[bool, str]:
    path = plist_path(label)
    if not path.exists():
        return False, f"{path.name} is not installed"
    code, err = _launchctl("bootstrap", domain(), str(path))
    if code in (0, _ALREADY_LOADED):
        return True, ""
    return False, err or f"launchctl bootstrap exited {code}"


def bootout(label: str) -> tuple[bool, str]:
    code, err = _launchctl("bootout", f"{domain()}/{label}")
    if code == 0:
        return True, ""
    return False, err or f"launchctl bootout exited {code}"


def kickstart(label: str, restart: bool = False) -> tuple[bool, str]:
    args = ["kickstart"]
    if restart:
        args.append("-k")
    code, err = _launchctl(*args, f"{domain()}/{label}")
    if code == 0:
        return True, ""
    return False, err or f"launchctl kickstart exited {code}"


def uninstall(label: str) -> None:
    """Stop the job and forget it. Safe to call when nothing is installed."""
    bootout(label)
    plist_path(label).unlink(missing_ok=True)
