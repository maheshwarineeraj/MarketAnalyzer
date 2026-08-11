"""The menu bar app: preferences, the server state machine, the bundle.

None of this touches markets. What it protects is the ability to start and
stop the dashboard reliably, and most of the assertions here stand in for a
failure that would look like "the icon says running but nothing answers" —
silent, and only reproducible by clicking.

The supervisor tests substitute a one-line socket server for `analyzer serve`
so a start/stop cycle costs milliseconds instead of a pandas import.
"""

from __future__ import annotations

import json
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

pytestmark = pytest.mark.skipif(sys.platform != "darwin",
                                reason="the desktop app is macOS-only")

from analyzer.desktop import launchagent                        # noqa: E402
from analyzer.desktop import panel as panel_mod                 # noqa: E402
from Foundation import NSMakeRect                               # noqa: E402
from analyzer.desktop.settings import (CHILD, DEFAULT_PORT,      # noqa: E402
                                       LAUNCHD, DesktopSettings)
from analyzer.desktop.supervisor import (FAILED, RUNNING,        # noqa: E402
                                         STOPPED, ServerSupervisor,
                                         _is_server_process)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def settings(tmp_path):
    s = DesktopSettings(path=tmp_path / "desktop.json")
    s.port = free_port()
    return s


class FakeServer(ServerSupervisor):
    """A supervisor whose server is a socket and nothing else.

    It has to accept and close, not merely listen: the supervisor probes the
    port every tick, and a double that left them queued would fill its own
    backlog and start refusing the very probes that decide the state.
    """

    def command(self):
        # The "analyzer" in the comment is load-bearing: the pid-file guard
        # identifies its own processes by their command line, so a double that
        # did not mention it could never be adopted.
        return [sys.executable, "-c",
                "import socket  # analyzer test double\n"
                "s = socket.socket()\n"
                "s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)\n"
                f"s.bind(('127.0.0.1', {self.settings.port}))\n"
                "s.listen(64)\n"
                "while True:\n"
                "    s.accept()[0].close()\n"]


@pytest.fixture
def supervisor(settings, tmp_path):
    sup = FakeServer(settings, log_path=tmp_path / "server.log",
                     pid_path=tmp_path / "server.pid")
    yield sup
    sup.shutdown()


def settle(sup, until, limit=15.0):
    deadline = time.monotonic() + limit
    while time.monotonic() < deadline:
        if sup.tick() == until:
            return until
        time.sleep(0.05)
    return sup.state


# ---------------------------------------------------------------------------
# Preferences
# ---------------------------------------------------------------------------

def test_defaults_and_round_trip(tmp_path):
    path = tmp_path / "desktop.json"
    DesktopSettings(path=path).update(port=9001, mode=LAUNCHD)
    again = DesktopSettings.load(path)
    assert (again.port, again.mode) == (9001, LAUNCHD)
    assert again.host == "127.0.0.1" and again.autostart is True


def test_unreadable_settings_fall_back_to_defaults(tmp_path):
    """A truncated write must cost a preference, not the ability to launch."""
    path = tmp_path / "desktop.json"
    path.write_text('{"port": 90')
    s = DesktopSettings.load(path)
    assert s.port == DEFAULT_PORT and s.mode == CHILD


@pytest.mark.parametrize("bad", [0, 70000, "http", None, 3.5])
def test_impossible_ports_are_refused(tmp_path, bad):
    """An unbindable port would fail at start with no clue why."""
    s = DesktopSettings(path=tmp_path / "desktop.json").update(port=bad)
    assert s.port == DEFAULT_PORT


def test_unknown_keys_and_wrong_types_are_dropped(tmp_path):
    path = tmp_path / "desktop.json"
    path.write_text(json.dumps({"mode": "systemd", "autostart": "yes",
                                "nonsense": 1, "port": 9002}))
    s = DesktopSettings.load(path)
    assert s.mode == CHILD and s.autostart is True and s.port == 9002
    assert not hasattr(s, "nonsense")


def test_wildcard_host_is_opened_on_loopback(tmp_path):
    """0.0.0.0 is bindable but not addressable; opening it 404s the browser."""
    s = DesktopSettings(path=tmp_path / "desktop.json")
    s.host, s.port = "0.0.0.0", 8811
    assert s.url == "http://127.0.0.1:8811"


# ---------------------------------------------------------------------------
# The state machine
# ---------------------------------------------------------------------------

def test_start_reaches_running_and_stop_reaches_stopped(supervisor):
    assert supervisor.start()
    assert settle(supervisor, RUNNING) == RUNNING
    assert supervisor.managed and supervisor.pid_path.exists()

    supervisor.stop()
    assert settle(supervisor, STOPPED) == STOPPED
    assert not supervisor.listening()
    assert not supervisor.pid_path.exists(), "a stale pid file gets adopted next launch"


def test_running_means_the_port_answers_not_that_a_pid_exists(supervisor):
    """The window between fork and bind is where Open Dashboard fails."""
    supervisor.start()
    assert supervisor.state == "starting", "a live pid alone must not read as running"
    assert settle(supervisor, RUNNING) == RUNNING


def test_a_server_that_never_binds_fails_rather_than_hanging(supervisor):
    supervisor.command = lambda: [sys.executable, "-c", "raise SystemExit(1)"]
    supervisor.start()
    assert settle(supervisor, FAILED) == FAILED
    assert supervisor.error


def test_restart_waits_for_the_port_before_starting_again(supervisor):
    supervisor.start()
    settle(supervisor, RUNNING)
    first = supervisor._pid
    supervisor.restart()
    assert settle(supervisor, RUNNING) == RUNNING
    assert supervisor._pid != first, "restart must replace the process, not reuse it"


def test_a_server_from_a_previous_launch_is_adopted(supervisor, settings, tmp_path):
    """Otherwise a relaunch after a crash shows Running with a dead Stop."""
    supervisor.start()
    settle(supervisor, RUNNING)

    successor = FakeServer(settings, log_path=tmp_path / "server.log",
                           pid_path=tmp_path / "server.pid")
    assert successor.state == RUNNING
    assert successor._pid == supervisor._pid and successor.managed


def test_a_recycled_pid_is_not_adopted(settings, tmp_path):
    """Signalling a stranger's process is the worst outcome available here."""
    pid_path = tmp_path / "server.pid"
    pid_path.write_text(json.dumps({"pid": 1, "port": settings.port}))
    sup = FakeServer(settings, log_path=tmp_path / "server.log", pid_path=pid_path)
    assert sup._pid is None and not pid_path.exists()


def test_a_pid_file_for_a_different_port_is_ignored(supervisor, settings, tmp_path):
    supervisor.start()
    settle(supervisor, RUNNING)
    moved = DesktopSettings(path=tmp_path / "other.json")
    moved.port = free_port()
    other = FakeServer(moved, log_path=tmp_path / "server.log",
                       pid_path=tmp_path / "server.pid")
    assert other._pid is None and other.state == STOPPED


def test_the_pid_guard_reads_the_command_line(supervisor):
    """What keeps a recycled pid from being signalled is the command line, so
    adoption breaks the day `command()` stops mentioning the package."""
    supervisor.start()
    settle(supervisor, RUNNING)
    assert _is_server_process(supervisor._pid)
    assert not _is_server_process(1), "launchd is not one of ours"


def test_a_foreign_listener_is_not_reported_as_managed(supervisor):
    """Stop cannot reach a `analyzer serve` started from a terminal."""
    holder = socket.socket()
    holder.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    holder.bind(("127.0.0.1", supervisor.settings.port))
    holder.listen(1)
    try:
        assert supervisor.refresh() == RUNNING
        assert not supervisor.managed
    finally:
        holder.close()


# ---------------------------------------------------------------------------
# launchd
# ---------------------------------------------------------------------------

def test_keepalive_survives_a_crash_but_not_a_deliberate_stop(supervisor):
    """An unconditional KeepAlive would make the Stop menu item a no-op."""
    supervisor.settings.mode = LAUNCHD
    spec = launchagent.server_plist(supervisor.command(), Path("/tmp"),
                                    Path("/tmp/x.log"), run_at_load=True)
    assert spec["KeepAlive"] == {"SuccessfulExit": False}


def test_run_at_load_follows_the_autostart_preference(supervisor, tmp_path):
    supervisor.settings.mode = LAUNCHD
    for wanted in (False, True):
        supervisor.settings.autostart = wanted
        spec = launchagent.server_plist(
            supervisor.command(), tmp_path, tmp_path / "s.log",
            run_at_load=supervisor.settings.autostart)
        assert spec["RunAtLoad"] is wanted


def test_leaving_background_mode_removes_the_plist(supervisor, monkeypatch, tmp_path):
    """A left-behind agent would restart the server at every login."""
    monkeypatch.setattr(launchagent, "AGENT_DIR", tmp_path)
    supervisor.settings.mode = LAUNCHD
    supervisor.sync_mode()
    assert launchagent.is_installed(launchagent.SERVER_LABEL)

    supervisor.settings.mode = CHILD
    supervisor.sync_mode()
    assert not launchagent.is_installed(launchagent.SERVER_LABEL)


# ---------------------------------------------------------------------------
# The control panel
# ---------------------------------------------------------------------------

@pytest.fixture
def panelled(settings, tmp_path, monkeypatch):
    """A fully wired app whose server is the socket double.

    Building the window needs a shared NSApplication but not a run loop, so
    the controls can be driven directly — which is the only way to test the
    panel at all, short of clicking it.
    """
    import AppKit
    import rumps as rumps_mod
    AppKit.NSApplication.sharedApplication()
    # A failed start would otherwise put a modal alert in front of the suite.
    monkeypatch.setattr(rumps_mod, "alert", lambda *a, **k: None)

    from analyzer.desktop.menubar import AnalyzerMenuBar
    settings.open_browser = False
    supervisor = FakeServer(settings, log_path=tmp_path / "server.log",
                            pid_path=tmp_path / "server.pid")
    app = AnalyzerMenuBar(settings, supervisor=supervisor)
    yield app
    supervisor.shutdown()


def pump(app, until, limit=15.0):
    deadline = time.monotonic() + limit
    while time.monotonic() < deadline:
        app._on_tick(None)
        if app.supervisor.state == until:
            return until
        time.sleep(0.05)
    return app.supervisor.state


def test_the_panel_start_button_starts_the_server(panelled):
    panel = panelled.panel
    assert panel.power_button.title() == "Start Server"

    panel.delegate.power_(None)
    assert pump(panelled, RUNNING) == RUNNING
    assert panel.power_button.title() == "Stop Server"
    assert panel.state_label.stringValue() == "Running"
    assert panel.restart_button.isEnabled()

    panel.delegate.power_(None)
    assert pump(panelled, STOPPED) == STOPPED
    assert panel.power_button.title() == "Start Server"
    assert not panelled.supervisor.listening()


def test_the_panel_and_the_menu_never_disagree(panelled):
    """Two views of one state: the menu item and the button are set from the
    same `_sync`, so a change made in either has to show up in both."""
    panelled.on_toggle_open_browser(None)
    assert bool(panelled.open_browser_item.state) is panelled.settings.open_browser
    assert bool(panelled.panel.open_browser_box.state()) is panelled.settings.open_browser


def test_a_bad_port_typed_into_the_panel_is_rejected(panelled):
    before = panelled.settings.port
    panelled.panel.port_field.setStringValue_("not a port")
    panelled.panel.delegate.applyPort_(None)
    assert panelled.settings.port == before
    assert panelled.panel.port_field.stringValue() == str(before), \
        "the field must snap back, or it shows a port that is not in use"


def test_quitting_the_app_stops_the_child_server(panelled):
    """The path taken by logging out, and by Quit in the Dock menu.

    rumps emits `before_quit` with no arguments and `emit` swallows whatever
    the callback raises, so a handler that expects a sender fails invisibly
    and the server keeps the port after the app is gone.
    """
    import rumps as rumps_mod
    panelled.on_power(None)
    assert pump(panelled, RUNNING) == RUNNING

    panelled.wire_quit()
    try:
        rumps_mod.events.before_quit.emit()
    finally:
        rumps_mod.events.before_quit.unregister(panelled.on_before_quit)
    assert not panelled.supervisor.listening()


def test_closing_the_panel_hides_it_rather_than_destroying_it(panelled):
    panel = panelled.panel
    panel.window.orderFront_(None)
    assert panel.delegate.windowShouldClose_(panel.window) is False
    assert not panel.visible
    panel.sync()  # the timer keeps writing to it; the controls must still exist
    assert panel.power_button.title() in ("Start Server", "Stop Server")


# ---------------------------------------------------------------------------
# The bundle
# ---------------------------------------------------------------------------

def test_bundle_declares_its_architecture(tmp_path):
    """Without these keys Launch Services runs the app under Rosetta, and the
    x86_64 child then dies importing an arm64 numpy."""
    from analyzer.desktop import bundle
    import platform
    spec = bundle.info_plist()
    assert spec["LSRequiresNativeExecution"] is True
    assert spec["LSArchitecturePriority"] == [platform.machine()]
    assert "LSUIElement" not in spec, \
        "LSUIElement suppresses the Dock icon the control panel needs"


def test_build_produces_a_launchable_bundle(tmp_path):
    from analyzer.desktop import bundle
    settings = DesktopSettings(path=tmp_path / "desktop.json")
    app = bundle.build(tmp_path, settings=settings)

    launcher = app / "Contents" / "MacOS" / bundle.EXECUTABLE_NAME
    assert launcher.stat().st_mode & 0o111, "an unexecutable launcher fails silently"
    assert (app / "Contents" / "Resources" / "AppIcon.icns").exists()
    assert (app / "Contents" / "Resources" / "menubar.png").exists()
    assert settings.app_path == str(app)


def test_launcher_quotes_the_working_directory(tmp_path):
    """`~/My Apps/…` in an unquoted cd silently runs from the wrong place."""
    from analyzer.desktop import bundle
    spacey = tmp_path / "a folder with spaces"
    spacey.mkdir()
    app = bundle.build(tmp_path, project_root=spacey,
                       settings=DesktopSettings(path=tmp_path / "desktop.json"))
    script = (app / "Contents" / "MacOS" / bundle.EXECUTABLE_NAME).read_text()
    assert f'cd "{spacey}"' in script
    assert "-m analyzer.desktop" in script


def test_the_interpreter_lives_inside_the_bundle(tmp_path):
    """The launcher must exec the copy, not the virtualenv's python.

    Exec anything outside `Contents/MacOS` and NSBundle.mainBundle() becomes
    that binary's bundle instead of this one — which is how the app ends up
    calling itself Python in the Dock and the app switcher.
    """
    from analyzer.desktop import bundle
    if bundle.framework_interpreter() is None:
        pytest.skip("no framework Python.app to copy from")
    app = bundle.build(tmp_path,
                       settings=DesktopSettings(path=tmp_path / "desktop.json"))
    macos = app / "Contents" / "MacOS"
    script = (macos / bundle.EXECUTABLE_NAME).read_text()

    assert (macos / bundle.INTERPRETER_NAME).exists()
    assert f'"$(dirname "$0")/{bundle.INTERPRETER_NAME}"' in script
    assert str(Path(sys.prefix) / "bin") not in script


def test_the_bundled_interpreter_finds_the_virtualenv(tmp_path):
    """`pyvenv.cfg` beside the copy puts sys.prefix at Contents/, so the lib
    symlink one level up is what makes site-packages resolve."""
    from analyzer.desktop import bundle
    if bundle.framework_interpreter() is None:
        pytest.skip("no framework Python.app to copy from")
    app = bundle.build(tmp_path,
                       settings=DesktopSettings(path=tmp_path / "desktop.json"))

    cfg = (app / "Contents" / "MacOS" / "pyvenv.cfg").read_text()
    assert f"home = {Path(sys.base_prefix) / 'bin'}" in cfg
    lib = app / "Contents" / "lib"
    assert lib.is_symlink() and lib.resolve() == (Path(sys.prefix) / "lib").resolve()


def test_the_bundled_interpreter_runs_and_claims_the_bundle(tmp_path):
    """The end-to-end check the other two stand in for.

    An unsigned copy of the framework stub is killed on sight — SIGKILL, no
    message, no traceback — so this asserts on a real run rather than on the
    files being in place.
    """
    from analyzer.desktop import bundle
    if bundle.framework_interpreter() is None:
        pytest.skip("no framework Python.app to copy from")
    app = bundle.build(tmp_path,
                       settings=DesktopSettings(path=tmp_path / "desktop.json"))

    probe = subprocess.run(
        [str(app / "Contents" / "MacOS" / bundle.INTERPRETER_NAME), "-c",
         "import rumps, AppKit;"
         "print(AppKit.NSBundle.mainBundle().bundleIdentifier())"],
        capture_output=True, text=True)
    assert probe.returncode == 0, \
        f"the copied interpreter did not run: {probe.returncode} {probe.stderr}"
    assert probe.stdout.strip() == bundle.BUNDLE_ID


# ---------------------------------------------------------------------------
# The scheduled check
# ---------------------------------------------------------------------------

def test_a_schedule_of_nothing_valid_falls_back_to_the_default(supervisor):
    """A calendar job with an empty interval list is a job that never fires,
    and launchd gives no way to tell that from one that does. A typo must not
    silently turn the schedule off."""
    supervisor.settings.schedule = ["nope", "25:00", ""]
    assert supervisor.schedule_times() == [(16, 0), (9, 0)]


def test_one_bad_time_does_not_take_the_others_with_it(tmp_path):
    s = DesktopSettings(path=tmp_path / "d.json")
    s.update(schedule=["16:00", "banana", "09:30"])
    assert s.schedule == ["16:00", "09:30"]


def test_the_schedule_job_never_keeps_itself_alive(supervisor):
    """Unlike the server this is a task that finishes. KeepAlive would restart
    the scan the moment it completed, forever."""
    spec = launchagent.schedule_plist(
        supervisor.watch_command(), tmp_root := Path("/tmp"),
        tmp_root / "w.log", [(16, 0)])
    assert "KeepAlive" not in spec
    assert spec["RunAtLoad"] is False
    assert spec["StartCalendarInterval"] == [{"Hour": 16, "Minute": 0}]


def test_the_scheduled_job_runs_watch_not_serve(supervisor):
    assert supervisor.watch_command()[-2:] == ["watch", "--quiet"]


def test_turning_scheduled_checks_off_removes_the_agent(supervisor, monkeypatch):
    removed = []
    monkeypatch.setattr(launchagent, "uninstall", removed.append)
    supervisor.settings.scheduled_checks = False
    supervisor.sync_schedule()
    assert removed == [launchagent.SCHEDULE_LABEL]


# ---------------------------------------------------------------------------
# The alert feed behind the badge
# ---------------------------------------------------------------------------

def test_the_badge_ignores_informational_alerts(tmp_path):
    """A badge that counts every alert sits at a non-zero number permanently,
    which is the same as having no badge."""
    from analyzer.alerts.store import AlertStore, Alert
    from analyzer.desktop.alertfeed import AlertFeed

    path = tmp_path / "alerts.json"
    store = AlertStore(path)
    store.add([Alert(kind="k", level="info", symbol=None, title="a", body=""),
               Alert(kind="k", level="critical", symbol=None, title="b",
                     body="", fingerprint="2")])
    store.save()

    feed = AlertFeed(path)
    assert feed.refresh(now=0.0, force=True) is True
    assert feed.badge == "1"


def test_no_resolvable_profile_costs_the_badge_not_the_menu(tmp_path):
    """With several accounts there is no default profile and the app cannot
    ask. It must still draw a working menu."""
    from analyzer.desktop.alertfeed import AlertFeed
    feed = AlertFeed(tmp_path / "missing.json")
    assert feed.refresh(now=0.0, force=True) is False
    assert feed.badge == ""
    assert feed.unread == 0


def test_the_restart_button_actually_restarts(panelled):
    """Restart through the UI, driven only by the timer the app really uses.

    Restart is asynchronous — the click stops the server and the *next* tick
    is what starts it again. A test that drives `tick()` in a tight loop of
    its own proves the supervisor works and says nothing about whether the
    app's own poll ever gets there, which is the half a user actually sees.
    """
    app = panelled
    app.supervisor.start()
    for _ in range(200):
        if app.supervisor.tick() == RUNNING:
            break
        time.sleep(0.05)
    assert app.supervisor.state == RUNNING
    first = app.supervisor._pid

    app.panel.delegate.restart_(None)   # the button, not the supervisor

    for _ in range(400):
        app._on_tick(None)            # the two-second timer, sped up
        if app.supervisor.state == RUNNING and app.supervisor._pid != first:
            break
        time.sleep(0.05)

    assert app.supervisor.state == RUNNING, \
        f"never came back up: {app.supervisor.state} {app.supervisor.error}"
    assert app.supervisor._pid != first, "restart left the original process"


def test_the_panel_carries_the_schedule_controls(panelled):
    """The switch for the whole feature has to be in the window the user
    keeps open, not only in a menu bar submenu they never found."""
    panel = panelled.panel
    assert panel.schedule_box is not None
    assert panel.schedule_field is not None
    assert panel.check_button is not None


def test_the_panel_schedule_switch_installs_and_removes_the_agent(
        panelled, monkeypatch):
    calls = []
    monkeypatch.setattr(panelled.supervisor, "install_schedule",
                        lambda: calls.append("install"))
    monkeypatch.setattr(launchagent, "uninstall", lambda label: calls.append(label))

    panelled.panel.delegate.toggleSchedule_(None)
    assert panelled.settings.scheduled_checks is True
    assert calls == ["install"]

    panelled.panel.delegate.toggleSchedule_(None)
    assert panelled.settings.scheduled_checks is False
    assert calls[-1] == launchagent.SCHEDULE_LABEL


def test_times_typed_into_the_panel_are_parsed_and_persisted(panelled, monkeypatch):
    monkeypatch.setattr(panelled.supervisor, "sync_schedule", lambda: None)
    panelled.panel.schedule_field.setStringValue_("16:05, 09:15")
    panelled.panel.delegate.applySchedule_(None)
    assert panelled.settings.schedule == ["16:05", "09:15"]

    reloaded = DesktopSettings.load(panelled.settings.path)
    assert reloaded.schedule == ["16:05", "09:15"]


def test_a_typo_in_the_times_costs_that_time_and_not_the_schedule(
        panelled, monkeypatch):
    monkeypatch.setattr(panelled.supervisor, "sync_schedule", lambda: None)
    panelled.panel.schedule_field.setStringValue_("16:05, banana, 09:15")
    panelled.panel.delegate.applySchedule_(None)
    assert panelled.settings.schedule == ["16:05", "09:15"]


def test_check_now_does_not_block_the_cocoa_loop(panelled, monkeypatch):
    """A scan takes minutes. Waiting on it in the callback would freeze the
    whole menu bar, not just this app."""
    launched = []
    monkeypatch.setattr("analyzer.desktop.menubar.subprocess.Popen",
                        lambda *a, **k: launched.append(a) or None)
    panelled.panel.delegate.checkNow_(None)
    assert launched, "Check Now never launched anything"
    assert panelled.checking is True
    assert "watch" in launched[0][0]


def test_every_control_stays_inside_the_window_at_its_smallest(panelled):
    """The layout is absolute from the top of a HEIGHT-tall window, so a
    smaller restored frame must resize rather than clip.

    Setting the autosave name before the controls are added shrinks the window
    first and puts the whole status block — the state dot, the address, Start,
    Stop and Restart — above the content view's top edge, where it never
    draws. The symptom is a panel that begins at Open Dashboard, with no error
    anywhere.
    """
    panel = panelled.panel
    panel.window.setFrame_display_(
        NSMakeRect(0, 0, panel_mod.WIDTH, panel_mod.MIN_HEIGHT), False)
    content = panel.window.contentView()
    height = content.frame().size.height

    for name in ("dot", "state_label", "url_button", "power_button",
                 "restart_button", "open_button", "port_field",
                 "schedule_box", "schedule_field", "check_button"):
        frame = getattr(panel, name).frame()
        top = frame.origin.y + frame.size.height
        assert frame.origin.y >= 0, f"{name} sits below the window"
        assert top <= height, (
            f"{name} is clipped: its top is {top:.0f} in a {height:.0f}pt "
            f"content view")
