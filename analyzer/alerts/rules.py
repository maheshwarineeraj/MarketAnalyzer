"""Which findings are worth an interruption.

The rules are deliberately conservative, and the reason is that the value of a
notification is set by how often it is wrong. A channel that fires daily gets
muted within a week, and once it is muted the stop-out it reports on Thursday
is worth exactly as much as no channel at all.

So the levels mean something specific:

    critical   money is at stake now — the framework says exit or the stop is
               already behind price. Always fires.
    warning    the framework says trim or tighten, or the regime turned.
    info       an opportunity appeared. Never urgent; a setup will still be a
               setup after lunch.

Everything here is pure: it takes a review or a comparison and returns alerts.
Nothing is read from disk, nothing is delivered, and no clock is consulted
beyond stamping the alert — which makes the whole set testable without a
network, a schedule, or a Mac.
"""

from __future__ import annotations

from typing import Any

from ..swing import exits
from .store import CRITICAL, INFO, WARNING, Alert

#: What the framework's action words are worth as an interruption.
ACTION_LEVEL = {
    exits.ACTION_EXIT: CRITICAL,
    exits.ACTION_TRIM: WARNING,
    exits.ACTION_TIGHTEN: WARNING,
}


def _money(n: float) -> str:
    return "₹" + f"{n:,.2f}"


def evaluate_book(review: Any) -> list[Alert]:
    """Alerts from the open book — the half where being late costs money.

    One alert per position rather than per trigger. A position whose stop was
    hit and whose EMA stack broke on the same day does not need telling twice,
    and the loudest trigger is the one that decides what to do.
    """
    out: list[Alert] = []
    for r in getattr(review, "reviews", []):
        fired = [t for t in r.triggers if t.get("fired")]
        if not fired:
            continue

        stop_hit = r.stop.hit_date is not None
        level = CRITICAL if stop_hit else ACTION_LEVEL.get(r.action, WARNING)

        # The fingerprint is what would make this genuinely new. For a live
        # stop that is the level it has trailed to, so a ratcheting stop
        # re-alerts as it moves; for a stop already behind price it is the
        # session it was hit on, which never changes again.
        if stop_hit:
            fingerprint = f"stop-hit:{r.stop.hit_date}"
        else:
            fingerprint = f"{r.action}:{'+'.join(sorted(t['id'] for t in fired))}" \
                          f":{r.stop.price:.2f}"

        names = ", ".join(t["name"] for t in fired)
        out.append(Alert(
            kind="position",
            level=level,
            symbol=r.symbol,
            title=(f"{r.symbol} — stop was hit on {r.stop.hit_date}" if stop_hit
                   else f"{r.symbol} — {r.action}"),
            body=f"{r.headline} Triggered: {names}.",
            action=r.action,
            fingerprint=fingerprint,
            data={
                "setup": r.setup,
                "quantity": r.quantity,
                "entry_price": r.entry_price,
                "last_close": r.last_close,
                "stop": r.stop.price,
                "stop_stage": r.stop.stage,
                "stop_hit_date": r.stop.hit_date,
                "open_r": r.open_r,
                "triggers": [{"id": t["id"], "name": t["name"],
                              "action": t.get("action")} for t in fired],
            },
        ))

    regime = getattr(review, "regime", None)
    if regime is not None and not getattr(regime, "allows_new_entries", True):
        out.append(Alert(
            kind="regime", level=WARNING, symbol=None,
            title=f"Regime is {getattr(regime, 'label', 'No New Longs')}",
            body=(f"{getattr(regime, 'reason', '')} Tighten stops on open "
                  f"positions and take no new entries."),
            # Keyed on the state, so it fires on the way into a regime and not
            # again every day the market stays there.
            fingerprint=str(getattr(regime, "regime", "")),
            data={"regime": getattr(regime, "regime", None)},
        ))
    return out


def evaluate_scan(diff: dict[str, Any] | None,
                  upgrades: dict[str, Any] | None,
                  regime: Any = None) -> list[Alert]:
    """Alerts from what a scan turned up that the previous one did not.

    All informational. A setup that appeared at the close is not more valuable
    for being read within the hour, and treating it as though it were is how a
    screening tool turns into something that makes you trade more.

    Nothing fires when the regime forbids new entries — the setups are still
    listed in the dashboard, but pushing them at someone who has been told not
    to open anything is noise by construction.
    """
    out: list[Alert] = []
    if regime is not None and not getattr(regime, "allows_new_entries", True):
        return out

    scan_date = ""
    if diff and diff.get("current"):
        scan_date = diff["current"].get("scan_date", "")
    elif upgrades and upgrades.get("current"):
        scan_date = upgrades["current"].get("scan_date", "")

    if diff and diff.get("previous"):
        fresh_a = [e for e in diff.get("new", []) if e.get("setup") == "A"]
        promoted = diff.get("upgraded", [])

        if fresh_a:
            names = ", ".join(e["symbol"] for e in fresh_a[:6])
            more = f" and {len(fresh_a) - 6} more" if len(fresh_a) > 6 else ""
            out.append(Alert(
                kind="new_a_setup", level=INFO, symbol=None,
                title=f"{len(fresh_a)} new A-setup{'s' if len(fresh_a) > 1 else ''}",
                body=f"{names}{more} cleared every layer in today's scan.",
                fingerprint=scan_date,
                data={"symbols": [e["symbol"] for e in fresh_a],
                      "scan_date": scan_date},
            ))

        if promoted:
            names = ", ".join(e["symbol"] for e in promoted[:6])
            out.append(Alert(
                kind="upgraded", level=INFO, symbol=None,
                title=f"{len(promoted)} setup{'s' if len(promoted) > 1 else ''} "
                      f"upgraded B → A",
                body=f"{names} cleared the last condition holding them at B.",
                fingerprint=scan_date,
                data={"symbols": [e["symbol"] for e in promoted],
                      "scan_date": scan_date},
            ))

    if upgrades and upgrades.get("upgraded"):
        rows = upgrades["upgraded"]
        names = ", ".join(e["symbol"] for e in rows[:6])
        out.append(Alert(
            kind="near_miss_upgrade", level=INFO, symbol=None,
            title=f"{len(rows)} watchlist name{'s' if len(rows) > 1 else ''} "
                  f"became a setup",
            body=(f"{names} — one check away in the previous scan, and that "
                  f"check has now cleared."),
            fingerprint=scan_date,
            data={"symbols": [e["symbol"] for e in rows],
                  "was_blocked_by": [e.get("was_blocked_by") for e in rows],
                  "scan_date": scan_date},
        ))
    return out


def summarise(alerts: list[Alert]) -> str:
    """One line for a notification body when several alerts fire together."""
    if not alerts:
        return ""
    if len(alerts) == 1:
        return alerts[0].title
    by_level: dict[str, int] = {}
    for a in alerts:
        by_level[a.level] = by_level.get(a.level, 0) + 1
    parts = [f"{n} {level}" for level, n in
             sorted(by_level.items(), key=lambda kv: kv[0])]
    return ", ".join(parts)
