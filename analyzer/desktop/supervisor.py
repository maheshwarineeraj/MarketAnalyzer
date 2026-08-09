"""Lifecycle of the dashboard server, in either process model.

Two models, one interface:

    CHILD     `analyzer serve` runs as a subprocess of the menu bar app in its
              own session. Quitting the app stops it. This is the default —
              nothing is left behind and nothing needs installing.
    LAUNCHD   the same command runs as a launchd agent. It outlives the app,
              comes back after a crash, and starts at login.

Neither model is trusted to report its own health: the authority on "is the
server up" is a TCP connect to the port. A live pid proves a process exists,
not that uvicorn ever finished binding, and the gap between the two is exactly
the window where a user clicks Open Dashboard and gets a connection refused.

State advances only in `refresh`, which the UI polls. That keeps every
transition — the start timeout, the escalation from SIGTERM to SIGKILL —
on the timer rather than in a menu callback that would block the event loop
while it slept.
"""

from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

from ..core.config import PROJECT_ROOT
from . import launchagent
from .settings import (DEFAULT_SCHEDULE, LAUNCHD, PID_PATH, SERVER_LOG,
                       WATCH_LOG, DesktopSettings, parse_time)

STOPPED = "stopped"
STARTING = "starting"
RUNNING = "running"
STOPPING = "stopping"
FAILED = "failed"

#: A cold start imports pandas before it binds the port; be generous.
START_TIMEOUT = 30.0
#: How long SIGTERM gets before SIGKILL.
STOP_GRACE = 8.0
KILL_GRACE = 3.0
PROBE_TIMEOUT = 0.4
MAX_LOG_BYTES = 1 << 20


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _is_server_process(pid: int) -> bool:
    """Guard against a recycled pid.

    The pid file outlives a hard crash of the app, and by the time it is read
    the number may belong to something else entirely. Signalling that would be
    the worst kind of bug, so the command line has to look like ours first.
    """
    proc = subprocess.run(["/bin/ps", "-p", str(pid), "-o", "command="],
                          capture_output=True, text=True)
    return proc.returncode == 0 and "analyzer" in proc.stdout


class ServerSupervisor:
    """Starts, stops and reports on one dashboard server."""

    def __init__(self, settings: DesktopSettings | None = None,
                 python: str | None = None, project_root: Path | None = None,
                 log_path: Path | None = None, pid_path: Path | None = None):
        self.settings = settings or DesktopSettings.load()
        self.python = python or sys.executable
        self.project_root = Path(project_root or PROJECT_ROOT)
        self.log_path = Path(log_path or SERVER_LOG)
        self.pid_path = Path(pid_path or PID_PATH)
        self._proc: subprocess.Popen | None = None
        self._pid: int | None = None
        self._phase = STOPPED
        self._deadline = 0.0
        self._killed = False
        self._restart_pending = False
        self.error = ""
        self.adopt()

    # -- state ------------------------------------------------------------

    @property
    def url(self) -> str:
        return self.settings.url

    @property
    def state(self) -> str:
        return self._phase

    @property
    def busy(self) -> bool:
        return self._phase in (STARTING, STOPPING)

    @property
    def managed(self) -> bool:
        """Whether a stop request would actually reach the running server."""
        if self.settings.mode == LAUNCHD:
            return launchagent.is_loaded(launchagent.SERVER_LABEL)
        return self._pid is not None

    def listening(self) -> bool:
        host = self.settings.host
        if host in ("0.0.0.0", "::", ""):
            host = "127.0.0.1"
        try:
            with socket.create_connection((host, self.settings.port), PROBE_TIMEOUT):
                return True
        except OSError:
            return False

    def refresh(self) -> str:
        """Advance the state machine. Call from a timer, not from a click."""
        listening = self.listening()
        now = time.monotonic()

        if self._phase == STARTING:
            if listening:
                self._settle(RUNNING)
            elif self._died_starting():
                self._fail("The server exited during startup.")
            elif now > self._deadline:
                self._fail(f"The server did not answer on port "
                           f"{self.settings.port} within "
                           f"{int(START_TIMEOUT)}s.")
        elif self._phase == STOPPING:
            if not listening and not self._process_alive():
                self._settle(STOPPED)
            elif now > self._deadline:
                if self._killed:
                    self._settle(RUNNING if listening else STOPPED)
                else:
                    self._force_kill()
        elif listening:
            self._settle(RUNNING)
        elif self._phase != FAILED:
            self._settle(STOPPED)
        return self._phase

    def _settle(self, phase: str) -> None:
        if phase == RUNNING:
            self.error = ""
        if phase in (STOPPED, FAILED):
            self._forget()
        self._phase = phase
        self._killed = False

    def _fail(self, message: str) -> None:
        """Abandon a start that never bound the port.

        No graceful stop here: a server that never finished starting has no
        connections to drain, and a SIGTERM it is too wedged to handle would
        leave the port held with the UI reporting failure.
        """
        tail = self.tail(12)
        self.error = f"{message}\n\n{tail}" if tail else message
        if self.settings.mode == LAUNCHD:
            launchagent.bootout(launchagent.SERVER_LABEL)
        else:
            self._signal(signal.SIGKILL)
        self._forget()
        self._phase = FAILED

    def _process_alive(self) -> bool:
        """Is a server process of ours still around, listening or not?"""
        if self.settings.mode == LAUNCHD:
            return launchagent.is_loaded(launchagent.SERVER_LABEL)
        if self._proc is not None:
            return self._proc.poll() is None
        if self._pid is not None:
            return _alive(self._pid)
        return False

    def _died_starting(self) -> bool:
        """Proof that a start has already failed, short of the timeout.

        Only the child model can prove it. A launchd job that is not listening
        yet may be between a crash and the KeepAlive relaunch, so an absent pid
        there means "not yet", not "never" — the timeout decides that one.
        """
        if self.settings.mode == LAUNCHD:
            return False
        return (self._proc is not None or self._pid is not None) \
            and not self._process_alive()

    # -- ownership --------------------------------------------------------

    def adopt(self) -> None:
        """Reclaim a server left running by a previous launch of the app.

        Without this, relaunching the app after a crash leaves an orphan
        holding the port: the UI would show it running and Stop would have
        nothing to signal.
        """
        if self.settings.mode == LAUNCHD:
            self._phase = RUNNING if self.listening() else STOPPED
            return
        try:
            saved = json.loads(self.pid_path.read_text())
            pid, port = int(saved["pid"]), int(saved["port"])
        except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
            return
        if port != self.settings.port or not _alive(pid) or not _is_server_process(pid):
            self.pid_path.unlink(missing_ok=True)
            return
        self._pid = pid
        self._phase = RUNNING if self.listening() else STARTING
        self._deadline = time.monotonic() + START_TIMEOUT

    def _remember(self, pid: int) -> None:
        self.pid_path.parent.mkdir(parents=True, exist_ok=True)
        self.pid_path.write_text(json.dumps(
            {"pid": pid, "port": self.settings.port, "started": time.time()}))

    def _forget(self) -> None:
        if self._proc is None and self._pid is None:
            return
        self._proc = self._pid = None
        self.pid_path.unlink(missing_ok=True)

    # -- commands ---------------------------------------------------------

    def command(self) -> list[str]:
        return [self.python, "-m", "analyzer", "serve",
                "--host", self.settings.host, "--port", str(self.settings.port)]

    def start(self) -> bool:
        if self._phase in (RUNNING, STARTING):
            return True
        if self.listening():
            self._settle(RUNNING)
            return True
        self.error = ""
        self._rotate_log()
        ok = (self._start_launchd() if self.settings.mode == LAUNCHD
              else self._start_child())
        if ok:
            self._phase = STARTING
            self._deadline = time.monotonic() + START_TIMEOUT
        else:
            self._phase = FAILED
        return ok

    def _start_child(self) -> bool:
        env = dict(os.environ, PYTHONUNBUFFERED="1")
        try:
            with open(self.log_path, "a") as log:
                log.write(f"\n--- {time.strftime('%Y-%m-%d %H:%M:%S')} "
                          f"starting {' '.join(self.command())}\n")
                log.flush()
                # Its own session, so a signal aimed at the whole process
                # group on stop cannot come back at the menu bar app.
                proc = subprocess.Popen(
                    self.command(), cwd=self.project_root, env=env,
                    stdout=log, stderr=subprocess.STDOUT,
                    stdin=subprocess.DEVNULL, start_new_session=True)
        except OSError as exc:
            self.error = f"Could not launch the server: {exc}"
            return False
        self._proc, self._pid = proc, proc.pid
        self._remember(proc.pid)
        return True

    def _start_launchd(self) -> bool:
        self.install_agent()
        launchagent.bootout(launchagent.SERVER_LABEL)
        ok, err = launchagent.bootstrap(launchagent.SERVER_LABEL)
        if not ok:
            self.error = f"launchd refused the job: {err}"
        return ok

    def stop(self, quiet: bool = False) -> bool:
        if self.settings.mode == LAUNCHD:
            ok, err = launchagent.bootout(launchagent.SERVER_LABEL)
            if not ok and not quiet:
                self.error = f"launchd refused to stop the job: {err}"
            self._phase = STOPPING
            self._deadline = time.monotonic() + STOP_GRACE
            return ok
        if self._pid is None:
            self._settle(STOPPED if not self.listening() else RUNNING)
            return not self.listening()
        self._signal(signal.SIGTERM)
        self._phase = STOPPING
        self._killed = False
        self._deadline = time.monotonic() + STOP_GRACE
        return True

    def restart(self) -> bool:
        self.stop()
        # The stop is asynchronous; the timer picks the start back up once the
        # port is actually free, so a restart never races a half-closed socket.
        self._restart_pending = True
        return True

    def tick(self) -> str:
        """One poll: advance state, then honour a pending restart."""
        phase = self.refresh()
        if self._restart_pending and phase in (STOPPED, FAILED):
            self._restart_pending = False
            self.start()
            phase = self._phase
        return phase

    def _signal(self, sig: int) -> None:
        if self._pid is None:
            return
        try:
            os.killpg(os.getpgid(self._pid), sig)
        except (ProcessLookupError, PermissionError):
            try:
                os.kill(self._pid, sig)
            except OSError:
                pass
        except OSError:
            pass

    def _force_kill(self) -> None:
        self._signal(signal.SIGKILL)
        self._killed = True
        self._deadline = time.monotonic() + KILL_GRACE

    def shutdown(self) -> None:
        """Called as the app quits. Only the child model dies with us.

        This is the one place that blocks, because the app is on its way out
        and an unreaped server would keep the port. `_process_alive` rather
        than a bare `os.kill(pid, 0)`: a dead child stays a signalable zombie
        until something reaps it, and polling for that would wait out the full
        grace period on every single quit.
        """
        if self.settings.mode == LAUNCHD or self._pid is None:
            return
        self._signal(signal.SIGTERM)
        deadline = time.monotonic() + STOP_GRACE
        while time.monotonic() < deadline and self._process_alive():
            time.sleep(0.05)
        if self._process_alive():
            self._signal(signal.SIGKILL)
        self._forget()

    # -- launchd agent ----------------------------------------------------

    def install_agent(self) -> Path:
        spec = launchagent.server_plist(
            self.command(), self.project_root, self.log_path,
            run_at_load=self.settings.autostart)
        return launchagent.write(spec)

    def sync_mode(self) -> None:
        """Bring the installed agents in line with the current mode."""
        if self.settings.mode == LAUNCHD:
            self.install_agent()
        else:
            launchagent.uninstall(launchagent.SERVER_LABEL)

    # -- the scheduled check ----------------------------------------------

    def watch_command(self) -> list[str]:
        return [self.python, "-m", "analyzer", "watch", "--quiet"]

    def schedule_times(self) -> list[tuple[int, int]]:
        """The configured times, or the default when none survive validation.

        Installing a calendar job with an empty interval list gives launchd a
        job that never fires and no way to tell that from one that does.
        """
        parsed = [t for t in (parse_time(v) for v in self.settings.schedule)
                  if t is not None]
        return parsed or [t for t in (parse_time(v) for v in DEFAULT_SCHEDULE)
                          if t is not None]

    def install_schedule(self) -> Path:
        spec = launchagent.schedule_plist(
            self.watch_command(), self.project_root, WATCH_LOG,
            self.schedule_times())
        path = launchagent.write(spec)
        # Rewriting the plist under a loaded job changes nothing until it is
        # reloaded, so a changed time would take effect at the next login.
        launchagent.bootout(launchagent.SCHEDULE_LABEL)
        launchagent.bootstrap(launchagent.SCHEDULE_LABEL)
        return path

    def sync_schedule(self) -> None:
        if self.settings.scheduled_checks:
            self.install_schedule()
        else:
            launchagent.uninstall(launchagent.SCHEDULE_LABEL)

    @property
    def schedule_installed(self) -> bool:
        return launchagent.is_loaded(launchagent.SCHEDULE_LABEL)

    # -- logs -------------------------------------------------------------

    def _rotate_log(self) -> None:
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            if self.log_path.stat().st_size > MAX_LOG_BYTES:
                self.log_path.replace(self.log_path.with_suffix(".log.1"))
        except OSError:
            pass

    def tail(self, lines: int = 40) -> str:
        try:
            with open(self.log_path, errors="replace") as fh:
                return "".join(fh.readlines()[-lines:]).strip()
        except OSError:
            return ""
