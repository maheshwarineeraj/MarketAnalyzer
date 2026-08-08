"""macOS desktop front end — a menu bar app that runs the dashboard server.

The web dashboard is the product; this is the switch that turns it on. It owns
nothing about markets or strategy, only the lifecycle of `analyzer serve`:

    settings.py     where the port, the process model and the log live
    supervisor.py   start / stop / restart, in either process model
    launchagent.py  the launchd plists behind background mode and login start
    menubar.py      the rumps status item
    icons.py        the app and menu bar artwork, drawn rather than shipped
    bundle.py       assembles a double-clickable Analyzer.app

Everything here is macOS-only and imports AppKit lazily, so the rest of the
package still imports cleanly on another platform.
"""

from __future__ import annotations

from .settings import CHILD, LAUNCHD, DesktopSettings
from .supervisor import (FAILED, RUNNING, STARTING, STOPPED, STOPPING,
                         ServerSupervisor)

__all__ = ["CHILD", "LAUNCHD", "DesktopSettings", "ServerSupervisor",
           "STOPPED", "STARTING", "RUNNING", "STOPPING", "FAILED"]
