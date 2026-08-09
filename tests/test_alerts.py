"""Tests for the alert rules, the dedupe log, and notification delivery.

Almost everything here is about *not* alerting. The value of this channel is
set entirely by how often it is wrong: one that fires daily gets muted inside
a week, and after that the stop-out it reports is worth the same as no channel
at all. So the assertions that matter are the ones proving a second run says
nothing, that a regime alert does not repeat every day the market stays there,
and that opportunities never interrupt anyone who has been told not to trade.
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from analyzer.alerts import notify
from analyzer.alerts.rules import evaluate_book, evaluate_scan, summarise
from analyzer.alerts.store import (CRITICAL, INFO, WARNING, Alert, AlertStore)
from analyzer.swing import exits


# ---------------------------------------------------------------------------
# Doubles — the rules take a review, not a database
# ---------------------------------------------------------------------------

@dataclass
class FakeStop:
    price: float = 100.0
    stage: str = "initial"
    hit_date: str | None = None
    hit_price: float = 0.0
    moved: bool = False


@dataclass
class FakeReview:
    symbol: str = "TEST"
    setup: str = "A"
    quantity: int = 10
    entry_price: float = 110.0
    last_close: float = 105.0
    open_r: float = -0.5
    action: str = exits.ACTION_HOLD
    headline: str = "Holding."
    stop: FakeStop = field(default_factory=FakeStop)
    triggers: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class FakeRegime:
    regime: str = "full_risk"
    label: str = "Full Risk"
    reason: str = "Nifty above a rising 50 DMA."
    allows_new_entries: bool = True


@dataclass
class FakeBook:
    reviews: list = field(default_factory=list)
    regime: Any = field(default_factory=FakeRegime)


def trigger(tid="X4", name="EMA stack break", action=exits.ACTION_EXIT,
            fired=True):
    return {"id": tid, "name": name, "action": action, "fired": fired}


@pytest.fixture
def store(tmp_path):
    return AlertStore(tmp_path / "alerts.json")


# ---------------------------------------------------------------------------
# The log
# ---------------------------------------------------------------------------

def test_the_same_alert_twice_is_recorded_once(store):
    """The assertion the whole schedule rests on.

    An exit trigger does not un-fire. Without dedupe the scheduled job sends
    the same alert every day until the position is closed, and a channel that
    repeats daily stops being read.
    """
    a = Alert(kind="position", level=CRITICAL, symbol="ABC", title="t",
              body="b", fingerprint="exit:X4:100.00")
    b = Alert(kind="position", level=CRITICAL, symbol="ABC", title="t",
              body="b", fingerprint="exit:X4:100.00")
    assert len(store.add([a])) == 1
    assert store.add([b]) == []
    assert len(store.alerts) == 1


def test_a_changed_fingerprint_is_a_new_alert(store):
    """A stop that has ratcheted to a new level is worth saying again; the
    same stop on the same position is not."""
    store.add([Alert(kind="position", level=WARNING, symbol="ABC", title="t",
                     body="b", fingerprint="tighten:X2:600.00")])
    fresh = store.add([Alert(kind="position", level=WARNING, symbol="ABC",
                             title="t", body="b",
                             fingerprint="tighten:X2:640.00")])
    assert len(fresh) == 1


def test_the_same_fingerprint_on_another_symbol_is_a_new_alert(store):
    for sym in ("ABC", "XYZ"):
        store.add([Alert(kind="position", level=CRITICAL, symbol=sym,
                         title="t", body="b", fingerprint="exit:X4")])
    assert len(store.alerts) == 2


def test_alerts_survive_a_round_trip_through_the_file(store, tmp_path):
    """The menu bar app reads this file to draw its badge; a field lost on
    save is a badge that disagrees with the dashboard."""
    store.add([Alert(kind="position", level=CRITICAL, symbol="ABC",
                     title="Stop hit", body="b", fingerprint="f",
                     data={"stop": 610.5})])
    store.save()
    again = AlertStore(store.path)
    assert len(again.alerts) == 1
    assert again.alerts[0].data["stop"] == 610.5
    assert again.alerts[0].key == store.alerts[0].key


def test_a_corrupt_alert_file_costs_the_log_not_the_run(tmp_path):
    """A half-written file should not stop `analyzer watch` from working —
    the alerts it is about to compute matter more than the ones it lost."""
    path = tmp_path / "alerts.json"
    path.write_text("{ not json")
    s = AlertStore(path)
    assert s.alerts == []
    assert len(s.add([Alert(kind="k", level=INFO, symbol=None, title="t",
                            body="b")])) == 1


def test_the_file_is_replaced_atomically(store):
    """The menu bar app polls this on a timer. A partial write hands it a
    JSON error instead of a badge."""
    store.add([Alert(kind="k", level=INFO, symbol=None, title="t", body="b")])
    store.save()
    assert json.loads(store.path.read_text())["alerts"]
    assert not list(store.path.parent.glob("*.tmp"))


def test_unread_counts_drive_the_badge(store):
    store.add([Alert(kind="k", level=CRITICAL, symbol=None, title="a", body=""),
               Alert(kind="k", level=WARNING, symbol=None, title="b", body="",
                     fingerprint="2")])
    assert store.summary() == {**store.summary(), "unread": 2, "critical": 1}
    store.mark_all_read()
    assert store.summary()["unread"] == 0


# ---------------------------------------------------------------------------
# Position rules
# ---------------------------------------------------------------------------

def test_a_position_with_no_fired_trigger_raises_nothing(store):
    r = FakeReview(triggers=[trigger(fired=False)])
    assert evaluate_book(FakeBook([r])) == []


def test_an_exit_trigger_is_critical():
    r = FakeReview(action=exits.ACTION_EXIT, triggers=[trigger()])
    (a,) = evaluate_book(FakeBook([r]))
    assert a.level == CRITICAL
    assert a.symbol == "TEST"


def test_a_trim_is_a_warning_not_a_critical():
    """Reserving critical for "act now" is what keeps it meaning something."""
    r = FakeReview(action=exits.ACTION_TRIM,
                   triggers=[trigger("X1", "3x ATR target", exits.ACTION_TRIM)])
    (a,) = evaluate_book(FakeBook([r]))
    assert a.level == WARNING


def test_a_stop_already_hit_is_critical_whatever_the_action_says():
    r = FakeReview(action=exits.ACTION_HOLD,
                   stop=FakeStop(hit_date="2026-08-05", hit_price=98.0),
                   triggers=[trigger("X0", "Stop", exits.ACTION_EXIT)])
    (a,) = evaluate_book(FakeBook([r]))
    assert a.level == CRITICAL
    assert "2026-08-05" in a.title


def test_a_hit_stop_keeps_one_fingerprint_forever(store):
    """The session it was hit on never changes, so this must never re-fire —
    unlike a live stop, which should re-alert as it ratchets."""
    for close in (105.0, 101.0, 99.0):
        r = FakeReview(last_close=close, action=exits.ACTION_EXIT,
                       stop=FakeStop(hit_date="2026-08-05"),
                       triggers=[trigger("X0", "Stop", exits.ACTION_EXIT)])
        store.add(evaluate_book(FakeBook([r])))
    assert len(store.alerts) == 1


def test_one_alert_per_position_however_many_triggers_fired():
    """Two banners for one position is one too many; the loudest trigger is
    what decides the action anyway."""
    r = FakeReview(action=exits.ACTION_EXIT,
                   triggers=[trigger("X4"), trigger("X2", "RSI above 75",
                                                    exits.ACTION_TRIM)])
    found = evaluate_book(FakeBook([r]))
    assert len(found) == 1
    assert len(found[0].data["triggers"]) == 2


def test_a_no_new_longs_regime_raises_its_own_alert():
    book = FakeBook([], FakeRegime(regime="no_new_longs", label="No New Longs",
                                   allows_new_entries=False))
    (a,) = evaluate_book(book)
    assert a.kind == "regime"
    assert a.level == WARNING


def test_the_regime_alert_fires_on_the_change_not_every_day(store):
    """Keyed on the state, so staying in a regime is silent after the first
    run. A daily "still No New Longs" is exactly the noise that gets the
    channel muted before the next real alert arrives."""
    book = FakeBook([], FakeRegime(regime="no_new_longs",
                                   allows_new_entries=False))
    for _ in range(4):
        store.add(evaluate_book(book))
    assert len(store.alerts) == 1


# ---------------------------------------------------------------------------
# Scan rules
# ---------------------------------------------------------------------------

def diff(new=(), upgraded=(), previous=True, scan_date="2026-08-07"):
    return {
        "current": {"scan_date": scan_date},
        "previous": {"scan_date": "2026-08-06"} if previous else None,
        "new": [{"symbol": s, "setup": g} for s, g in new],
        "upgraded": [{"symbol": s} for s in upgraded],
        "dropped": [], "held": [], "downgraded": [],
    }


def test_a_new_a_setup_is_informational_only():
    """A setup is still a setup after lunch. Treating opportunity as urgent is
    how a screening tool turns into something that makes you trade more."""
    (a,) = evaluate_scan(diff(new=[("ABC", "A")]), None, FakeRegime())
    assert a.level == INFO
    assert a.kind == "new_a_setup"


def test_new_b_setups_alone_raise_nothing():
    """B-setups are the common case — a handful most sessions. Alerting on
    them would fire nearly every day."""
    assert evaluate_scan(diff(new=[("ABC", "B")]), None, FakeRegime()) == []


def test_the_first_ever_scan_raises_nothing():
    """With no previous scan every name is "new", so the first run would
    announce the entire result as a discovery."""
    assert evaluate_scan(diff(new=[("ABC", "A")], previous=False), None,
                         FakeRegime()) == []


def test_nothing_opportunistic_fires_when_the_regime_forbids_entries():
    """Pushing setups at someone the framework has told not to open anything
    is noise by construction."""
    stopped = FakeRegime(regime="no_new_longs", allows_new_entries=False)
    assert evaluate_scan(diff(new=[("ABC", "A")], upgraded=["XYZ"]),
                         {"upgraded": [{"symbol": "Q"}]}, stopped) == []


def test_a_watchlist_name_becoming_a_setup_raises_an_alert():
    """The payoff for keeping the near-miss list: the moment an entry stops
    being one. No single scan can report it."""
    upgrades = {"current": {"scan_date": "2026-08-07"},
                "upgraded": [{"symbol": "ABC", "was_blocked_by": "RSI(14)"}]}
    (a,) = evaluate_scan(None, upgrades, FakeRegime())
    assert a.kind == "near_miss_upgrade"
    assert "ABC" in a.body


def test_scan_alerts_are_keyed_on_the_scan_date(store):
    """Re-running a scan over the same close must not re-announce it — the
    archive treats those as one observation and so should this."""
    for _ in range(3):
        store.add(evaluate_scan(diff(new=[("ABC", "A")]), None, FakeRegime()))
    assert len(store.alerts) == 1


# ---------------------------------------------------------------------------
# Delivery
# ---------------------------------------------------------------------------

def test_quotes_in_an_alert_do_not_break_the_applescript():
    """An unescaped quote turns the command into a syntax error that osascript
    reports to a stderr nobody is reading — a silently lost notification."""
    assert notify._escape('BAJAJ "FIN" \\ ltd') == 'BAJAJ \\"FIN\\" \\\\ ltd'


def test_the_menu_bar_app_is_detected_by_a_live_pid(tmp_path):
    """A process-name scan would match a developer running `analyzer desktop
    run` in a terminal as readily as the real app."""
    pid_file = tmp_path / "menubar.pid"
    pid_file.write_text(str(os.getpid()))
    assert notify.menubar_running(pid_file) is True


def test_a_stale_pid_file_does_not_suppress_notifications(tmp_path):
    """If a crashed app left its pid file behind, the scheduled job must still
    notify — otherwise the alerts go nowhere and nothing says so."""
    pid_file = tmp_path / "menubar.pid"
    pid_file.write_text("999999")
    assert notify.menubar_running(pid_file) is False


def test_a_missing_pid_file_means_nobody_else_will_notify(tmp_path):
    assert notify.menubar_running(tmp_path / "nope.pid") is False


def test_a_batch_is_summarised_rather_than_listed():
    found = [Alert(kind="k", level=CRITICAL, symbol="A", title="a", body=""),
             Alert(kind="k", level=CRITICAL, symbol="B", title="b", body=""),
             Alert(kind="k", level=WARNING, symbol="C", title="c", body="")]
    assert summarise(found) == "2 critical, 1 warning"
    assert summarise(found[:1]) == "a"
