"""The app itself: a status item, a Dock icon, and the control panel window.

Menu and button callbacks do no waiting. Start and stop hand the request to
the supervisor and return immediately; a two second timer is what advances the
state and redraws both surfaces. A callback that blocked on "is it up yet"
would freeze the whole menu bar, not just this icon, because rumps runs on the
main Cocoa run loop.

The menu and the panel are two views of one state. Neither holds any of its
own: every action goes through the handlers here, and `_sync` redraws both
from the supervisor afterwards.
"""

from __future__ import annotations

import subprocess
import webbrowser
from pathlib import Path

import AppKit
import objc
import rumps

from .. import __app_name__
from ..alerts import notify as alert_notify
from ..core.cli_context import data_root
from . import icons, launchagent
from .alertfeed import AlertFeed
from .panel import ControlPanel, main_menu
from .settings import (APP_PID_PATH, CHILD, LAUNCHD, SERVER_LOG, SUPPORT_DIR,
                       WATCH_LOG, DesktopSettings)
from .supervisor import (FAILED, RUNNING, STARTING, STOPPED, STOPPING,
                         ServerSupervisor)

POLL_SECONDS = 2.0

STATUS_TEXT = {
    STOPPED: "Stopped",
    STARTING: "Starting…",
    RUNNING: "Running",
    STOPPING: "Stopping…",
    FAILED: "Failed to start",
}


def _reveal(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["/usr/bin/open", str(path)])


class AnalyzerMenuBar(rumps.App):
    def __init__(self, settings: DesktopSettings | None = None,
                 supervisor: ServerSupervisor | None = None):
        self.settings = settings or DesktopSettings.load()
        self.supervisor = supervisor or ServerSupervisor(self.settings)
        self.icons = icons.write_menubar_icons(SUPPORT_DIR / "icons")
        super().__init__(__app_name__, icon=str(self.icons["menubar-idle"]),
                         template=True, quit_button=None)
        self._reported = ""
        self._open_when_up = False
        #: A check is running in its own process; both surfaces grey out
        #: their button while it is, so a slow scan cannot be started twice.
        self.checking = False
        self.feed = AlertFeed()
        self._ticks = 0.0
        self.panel = ControlPanel(self)
        self._build_menu()
        self.timer = rumps.Timer(self._on_tick, POLL_SECONDS)

    # -- construction -----------------------------------------------------

    def _build_menu(self) -> None:
        self.status_item = rumps.MenuItem("Stopped")
        self.status_item.set_callback(None)
        self.power_item = rumps.MenuItem("Start Server", self.on_power)
        self.restart_item = rumps.MenuItem("Restart Server", self.on_restart)
        self.port_item = rumps.MenuItem("Port…", self.on_port)
        self.background_item = rumps.MenuItem(
            "Run in Background", self.on_toggle_background)
        self.autostart_item = rumps.MenuItem(
            "Start Server on Launch", self.on_toggle_autostart)
        self.open_browser_item = rumps.MenuItem(
            "Open Dashboard on Start", self.on_toggle_open_browser)
        self.login_item = rumps.MenuItem("Open at Login", self.on_toggle_login)
        self.schedule_item = rumps.MenuItem(
            "Scheduled Checks", self.on_toggle_schedule)

        self.alerts_item = rumps.MenuItem("No alerts")
        self.alerts_item.set_callback(None)
        self.check_now_item = rumps.MenuItem("Check Now", self.on_check_now)
        self.mark_read_item = rumps.MenuItem("Mark Alerts Read",
                                             self.on_mark_read)
        # Rebuilt in place on every sync. rumps has no "replace this submenu",
        # so the items are cleared and re-added rather than swapped.
        self.alert_list_item = rumps.MenuItem("Recent Alerts")

        self.menu = [
            self.status_item,
            None,
            rumps.MenuItem("Control Panel…", self.on_panel, key=","),
            rumps.MenuItem("Open Dashboard", self.on_open, key="o"),
            None,
            self.alerts_item,
            self.alert_list_item,
            self.check_now_item,
            self.mark_read_item,
            None,
            self.power_item,
            self.restart_item,
            None,
            self.port_item,
            self.schedule_item,
            ("Settings", [self.background_item, self.autostart_item,
                          self.open_browser_item]),
            self.login_item,
            None,
            rumps.MenuItem("View Server Log", self.on_log),
            rumps.MenuItem("View Check Log", self.on_watch_log),
            rumps.MenuItem("Reveal Data Folder", self.on_reveal),
            None,
            rumps.MenuItem(f"Quit {__app_name__}", self.on_quit, key="q"),
        ]

    def on_before_quit(self) -> None:
        """Stop the child server as the app goes down.

        Takes no arguments, and that is the whole contract: rumps emits
        `before_quit` with none, and `EventEmitter.emit` catches whatever the
        callback raises and prints it. A handler with a parameter therefore
        fails with a TypeError that never reaches a log, and the only symptom
        is a server still holding the port after the app has gone.
        """
        self.supervisor.shutdown()
        # Releasing this hands notification duty back to the scheduled job.
        # Leaving a stale pid file behind would silence it for as long as some
        # other process happened to hold the same pid.
        alert_notify.release_pid_file(APP_PID_PATH)

    def wire_quit(self) -> None:
        """Logging out or restarting the Mac quits the app through Cocoa, not
        through our menu item, and a Python SIGTERM handler would never run
        while the Cocoa loop has the thread. This hook is the only thing
        covering that path."""
        rumps.events.before_quit.register(self.on_before_quit)

    def run(self, **options):
        self.wire_quit()
        alert_notify.claim_pid_file(APP_PID_PATH)
        self.supervisor.sync_schedule()
        self.timer.start()
        if self.settings.autostart:
            self._open_when_up = self.settings.open_browser
            self.supervisor.start()
        self._sync()
        if self.settings.show_panel:
            self.panel.show()
        super().run(**options)

    # -- the poll ---------------------------------------------------------

    def _on_tick(self, _sender) -> None:
        before = self.supervisor.state
        after = self.supervisor.tick()
        if after == RUNNING and before != RUNNING and self._open_when_up:
            self._open_when_up = False
            webbrowser.open(self.supervisor.url)
        self._ticks += POLL_SECONDS
        self._poll_alerts()
        self._sync()
        if after == FAILED and self.supervisor.error != self._reported:
            self._reported = self.supervisor.error
            rumps.alert(f"{__app_name__} could not start the server",
                        self.supervisor.error)

    def _poll_alerts(self) -> None:
        """Pick up anything a scheduled check wrote, and notify for it.

        This app is the preferred notifier while it is running — a
        notification is attributed to the bundle that posts it, and only this
        process has the app's identity. `alerts.service` checks for the pid
        file and stands down, which is what stops both of them posting the
        same thing.
        """
        if not self.feed.refresh(self._ticks):
            return
        pending = [a for a in self.feed.pending_notification()
                   if a.level in ("critical", "warning")]
        if not pending:
            return
        if len(pending) == 1:
            rumps.notification(__app_name__, pending[0].title,
                               pending[0].body)
        else:
            rumps.notification(__app_name__, f"{len(pending)} new alerts",
                               "; ".join(a.title for a in pending[:4]))
        self.feed.mark_notified(pending)

    def _sync_alerts(self) -> None:
        unread = self.feed.unread
        badge = self.feed.badge
        self.title = f" {badge}" if badge else ""
        self.alerts_item.title = (
            f"{unread} unread alert{'s' if unread != 1 else ''}" if unread
            else "No unread alerts")

        # `MenuItem.clear()` goes straight to `self._menu.removeAllItems()`,
        # and a MenuItem starts with `_menu = None` — the NSMenu is created
        # lazily on the first add. Clearing a submenu nothing was ever added
        # to therefore raises, which on the very first sync is every time.
        # MenuItem is a dict subclass, so len() is safe before that point.
        if len(self.alert_list_item):
            self.alert_list_item.clear()
        for a in self.feed.alerts:
            mark = {"critical": "●", "warning": "▲"}.get(a.level, "·")
            item = rumps.MenuItem(f"{mark}  {a.title}", self.on_open_alerts)
            self.alert_list_item.add(item)
        if not self.feed.alerts:
            empty = rumps.MenuItem("Nothing yet")
            empty.set_callback(None)
            self.alert_list_item.add(empty)

        self._enable(self.mark_read_item, unread > 0, self.on_mark_read)
        self.schedule_item.state = self.settings.scheduled_checks

    def _sync(self) -> None:
        """Redraw every item from the current state. Cheap and idempotent."""
        state = self.supervisor.state
        running = state in (RUNNING, STOPPING)
        self.icon = str(self.icons["menubar" if state == RUNNING
                                   else "menubar-idle"])

        # Something is answering on the port that this app did not start —
        # a terminal `analyzer serve`, or an unrelated process. Saying
        # "Running" and offering a Stop that cannot reach it would be a lie.
        adopted = state == RUNNING and not self.supervisor.managed
        where = f"{self.settings.host}:{self.settings.port}"
        label = "Running (started elsewhere)" if adopted else STATUS_TEXT[state]
        self.status_item.title = f"{label} — {where}"
        self.power_item.title = "Stop Server" if running else "Start Server"
        self.port_item.title = f"Port: {self.settings.port}…"

        self.background_item.state = self.settings.mode == LAUNCHD
        self.autostart_item.state = self.settings.autostart
        self.open_browser_item.state = self.settings.open_browser
        self.login_item.state = self.settings.open_at_login

        # Greying out during a transition is the only thing stopping a
        # double-click from firing a second start into a half-bound port.
        self._enable(self.power_item,
                     not self.supervisor.busy and not adopted, self.on_power)
        self._enable(self.restart_item,
                     state == RUNNING and not adopted, self.on_restart)
        self._enable(self.port_item, not self.supervisor.busy, self.on_port)

        self._sync_alerts()
        self.panel.sync()

    @staticmethod
    def _enable(item: rumps.MenuItem, on: bool, callback) -> None:
        item.set_callback(callback if on else None)

    # -- server actions ---------------------------------------------------

    def on_power(self, _sender) -> None:
        if self.supervisor.state in (RUNNING, STOPPING):
            self.supervisor.stop()
        else:
            self._reported = ""
            self._open_when_up = self.settings.open_browser
            self.supervisor.start()
        self._sync()

    def on_restart(self, _sender) -> None:
        self._reported = ""
        self.supervisor.restart()
        self._sync()

    def on_open(self, _sender) -> None:
        if self.supervisor.state != RUNNING:
            self._open_when_up = True
            self.supervisor.start()
            self._sync()
            return
        webbrowser.open(self.supervisor.url)

    # -- settings ---------------------------------------------------------

    def on_port(self, _sender) -> None:
        window = rumps.Window(
            "Which port should the dashboard listen on?",
            f"{__app_name__} — Port", str(self.settings.port),
            ok="Save", cancel="Cancel", dimensions=(120, 22))
        response = window.run()
        if response.clicked:
            self.set_port(response.text)

    def set_port(self, text: str) -> None:
        """Shared by the menu's dialog and the panel's field."""
        try:
            port = int(str(text).strip())
        except ValueError:
            rumps.alert("Not a port", f"{text!r} is not a number.")
            self._sync()
            return
        if port == self.settings.port:
            return
        if not 1 <= port <= 65535:
            rumps.alert("Not a port", "Pick a number between 1 and 65535.")
            self._sync()
            return
        self._restart_into(port=port)

    def on_toggle_background(self, _sender) -> None:
        self._restart_into(
            mode=CHILD if self.settings.mode == LAUNCHD else LAUNCHD)

    def on_toggle_autostart(self, _sender) -> None:
        self.settings.update(autostart=not self.settings.autostart)
        if self.settings.mode == LAUNCHD:
            self.supervisor.install_agent()  # RunAtLoad follows this setting
        self._sync()

    def on_toggle_open_browser(self, _sender) -> None:
        self.settings.update(open_browser=not self.settings.open_browser)
        self._sync()

    def on_toggle_show_panel(self, _sender) -> None:
        self.settings.update(show_panel=not self.settings.show_panel)
        self._sync()

    def on_toggle_schedule(self, _sender) -> None:
        self.settings.update(scheduled_checks=not self.settings.scheduled_checks)
        self.supervisor.sync_schedule()
        self._sync()

    def set_schedule(self, text: str) -> None:
        """Apply times typed as "16:00, 09:00".

        Anything unparseable is dropped by the settings coercion rather than
        rejected wholesale, and an entry that leaves nothing valid falls back
        to the default — a typo should cost a time, never the schedule.
        """
        wanted = [t.strip() for t in str(text).replace(";", ",").split(",")
                  if t.strip()]
        self.settings.update(schedule=wanted)
        self.supervisor.sync_schedule()
        self._sync()

    def checks_summary(self) -> str:
        """One line on the state of the unprompted check, for both surfaces."""
        if self.checking:
            return "Checking…"
        unread = self.feed.unread
        latest = (self.feed.summary.get("latest") or "").replace("T", " ")[:16]
        if not latest:
            return "Never run" if not self.settings.scheduled_checks else \
                   "Scheduled — not run yet"
        if unread:
            return f"{unread} unread · last check {latest}"
        return f"No unread alerts · last check {latest}"

    def on_check_now(self, _sender) -> None:
        """Run `analyzer watch` without blocking the Cocoa loop.

        A scan takes minutes. Waiting on it here would freeze the whole menu
        bar, so this is fire-and-forget: the run writes to the alert file and
        the next poll picks it up, exactly as a scheduled run does.
        """
        self.checking = True
        self.check_now_item.title = "Checking…"
        self._enable(self.check_now_item, False, self.on_check_now)
        subprocess.Popen(self.supervisor.watch_command(),
                         cwd=str(self.supervisor.project_root),
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)
        rumps.Timer(self._check_finished, 5.0).start()

    def _check_finished(self, sender) -> None:
        sender.stop()
        self.checking = False
        self.check_now_item.title = "Check Now"
        self._enable(self.check_now_item, True, self.on_check_now)
        self.feed.refresh(self._ticks, force=True)
        self._sync()

    def on_mark_read(self, _sender) -> None:
        self.feed.mark_all_read()
        self._sync()

    def on_open_alerts(self, _sender) -> None:
        self.on_open(_sender)

    def on_watch_log(self, _sender) -> None:
        WATCH_LOG.parent.mkdir(parents=True, exist_ok=True)
        WATCH_LOG.touch(exist_ok=True)
        subprocess.run(["/usr/bin/open", "-a", "Console", str(WATCH_LOG)])

    def on_toggle_login(self, _sender) -> None:
        wanted = not self.settings.open_at_login
        if wanted:
            app = _installed_app_path()
            if app is None:
                rumps.alert(
                    "Not installed as an app",
                    f"Opening {__app_name__} at login needs the bundled app. "
                    "Build it with:\n\n    analyzer desktop install")
                return
            launchagent.write(launchagent.app_plist(app))
            ok, err = launchagent.bootstrap(launchagent.APP_LABEL)
            if not ok:
                rumps.alert("Could not set up login start", err)
                return
        else:
            launchagent.uninstall(launchagent.APP_LABEL)
        self.settings.update(open_at_login=wanted)
        self._sync()

    def _restart_into(self, **changes) -> None:
        """Apply settings that the running server was started with."""
        was_running = self.supervisor.state in (RUNNING, STARTING)
        if was_running:
            self.supervisor.stop()
        self.settings.update(**changes)
        self.supervisor.sync_mode()
        if was_running:
            self.supervisor.restart()
        self._sync()

    # -- odds and ends ----------------------------------------------------

    def on_panel(self, _sender) -> None:
        self.panel.show()

    def on_log(self, _sender) -> None:
        SERVER_LOG.parent.mkdir(parents=True, exist_ok=True)
        SERVER_LOG.touch(exist_ok=True)
        subprocess.run(["/usr/bin/open", "-a", "Console", str(SERVER_LOG)])

    def on_reveal(self, _sender) -> None:
        _reveal(data_root())

    def on_quit(self, _sender) -> None:
        self.timer.stop()
        rumps.quit_application()  # before_quit stops the server on the way out


def _installed_app_path() -> Path | None:
    from .bundle import installed_app
    return installed_app()


class _Reopener(AppKit.NSObject):
    """Brings the control panel back when the app is activated.

    Clicking the Dock icon of an app with no open windows is the obvious way
    to ask for its window back, and the delegate method that handles it —
    `applicationShouldHandleReopen:` — belongs to rumps' own NSApp delegate,
    which is not ours to extend. Watching for activation instead reaches the
    same place through a notification, and covers ⌘-tab as well.
    """

    def initWithPanel_(self, panel):
        self = objc.super(_Reopener, self).init()
        if self is None:
            return None
        self._panel = panel
        return self

    def activated_(self, _notification):
        if not self._panel.visible:
            self._panel.show()


def main() -> int:
    nsapp = AppKit.NSApplication.sharedApplication()
    # Regular, not Accessory: the app wants a Dock icon and a control panel.
    # The bundle's Info.plist cannot say so, because the framework python
    # re-execs through its own Python.app and takes that bundle's identity —
    # which is also why the icon and the name are set by hand here.
    nsapp.setActivationPolicy_(AppKit.NSApplicationActivationPolicyRegular)
    nsapp.setApplicationIconImage_(icons.dock_image())
    nsapp.setMainMenu_(main_menu())
    AppKit.NSProcessInfo.processInfo().setProcessName_(__app_name__)

    app = AnalyzerMenuBar()
    reopener = _Reopener.alloc().initWithPanel_(app.panel)
    AppKit.NSNotificationCenter.defaultCenter().\
        addObserver_selector_name_object_(
            reopener, "activated:",
            AppKit.NSApplicationDidBecomeActiveNotification, None)
    app._reopener = reopener  # the notification centre does not retain it
    app.run()
    return 0
