"""What changed between two scans, and what has held up across many.

A single scan says which names pass today. It cannot say which of them passed
yesterday too, and that difference carries information the framework has no
other way to express: a name in its fourth consecutive session as an A-setup
is a different proposition from one that qualified this morning, even when
every check and the quality score are identical.
"""

from __future__ import annotations

from typing import Any

from .store import NEAR_MISS, ScanHistory, SetupRecord


def _index(setups: list[SetupRecord]) -> dict[str, SetupRecord]:
    return {s.symbol: s for s in setups}


def _brief(s: SetupRecord) -> dict[str, Any]:
    return {"symbol": s.symbol, "name": s.name, "sector": s.sector,
            "setup": s.setup, "rank": s.rank, "quality_score": s.quality_score,
            "rs": s.rs, "tradeable": s.tradeable,
            "reference_price": s.reference_price}


def diff(history: ScanHistory, current: int, previous: int | None = None
         ) -> dict[str, Any]:
    """Compare one archived scan against the one before it on the same screen.

    Held names carry what moved — grade, rank and price — because a B-setup
    that became an A-setup is the single most actionable thing a comparison
    can surface, and it is invisible in either scan alone.
    """
    cur = history.scan(current)
    if cur is None:
        raise ValueError(f"No archived scan with id {current}")

    if previous is None:
        earlier = [s for s in history.scans(screen=cur.screen, limit=2)
                   if s.scan_date < cur.scan_date]
        prev = earlier[0] if earlier else None
    else:
        prev = history.scan(previous)

    now = _index(history.setups(scan_rowid=cur.id))
    then = _index(history.setups(scan_rowid=prev.id)) if prev else {}

    held = []
    for sym in sorted(now.keys() & then.keys()):
        a, b = then[sym], now[sym]
        entry = _brief(b)
        entry["was"] = {"setup": a.setup, "rank": a.rank,
                        "quality_score": a.quality_score,
                        "reference_price": a.reference_price}
        entry["upgraded"] = a.setup == "B" and b.setup == "A"
        entry["downgraded"] = a.setup == "A" and b.setup == "B"
        entry["rank_change"] = (
            None if a.rank is None or b.rank is None else a.rank - b.rank)
        if a.reference_price:
            entry["price_change_pct"] = round(
                (b.reference_price - a.reference_price) / a.reference_price * 100, 2)
        held.append(entry)

    return {
        "current": cur.to_dict(),
        "previous": prev.to_dict() if prev else None,
        "new": [_brief(now[s]) for s in sorted(now.keys() - then.keys())],
        "dropped": [_brief(then[s]) for s in sorted(then.keys() - now.keys())],
        "held": held,
        "upgraded": [h for h in held if h["upgraded"]],
        "downgraded": [h for h in held if h["downgraded"]],
    }


def near_miss_upgrades(history: ScanHistory, current: int,
                       previous: int | None = None) -> dict[str, Any]:
    """Names that were one check away last scan and are setups now.

    This is the payoff for keeping the near-miss list at all. A watchlist
    nobody rereads is a list; the thing worth being told is the moment an
    entry on it stops being one — and that is a fact about two scans, so no
    single scan can report it.

    Also reported: near misses that are still near misses but have moved
    closer, and ones that dropped off the list entirely.
    """
    cur = history.scan(current)
    if cur is None:
        raise ValueError(f"No archived scan with id {current}")

    if previous is None:
        earlier = [s for s in history.scans(screen=cur.screen, limit=2)
                   if s.scan_date < cur.scan_date]
        prev = earlier[0] if earlier else None
    else:
        prev = history.scan(previous)
    if prev is None:
        return {"current": cur.to_dict(), "previous": None,
                "upgraded": [], "closer": [], "still": [], "gone": []}

    was = _index(history.setups(scan_rowid=prev.id, kind=NEAR_MISS))
    now_setups = _index(history.setups(scan_rowid=cur.id))
    now_near = _index(history.setups(scan_rowid=cur.id, kind=NEAR_MISS))

    upgraded, closer, still, gone = [], [], [], []
    for sym, before in sorted(was.items()):
        blocker = {"was_blocked_by": before.blocking_name,
                   "was_needing": before.needs,
                   "was_distance": before.distance}
        if sym in now_setups:
            entry = _brief(now_setups[sym])
            entry.update(blocker)
            upgraded.append(entry)
        elif sym in now_near:
            after = now_near[sym]
            entry = _brief(after)
            entry.update(blocker, blocked_by=after.blocking_name,
                         needs=after.needs, distance=after.distance)
            moved = (before.distance is not None and after.distance is not None
                     and after.distance < before.distance)
            (closer if moved else still).append(entry)
        else:
            entry = _brief(before)
            entry.update(blocker)
            gone.append(entry)

    closer.sort(key=lambda e: e.get("distance") or 0.0)
    still.sort(key=lambda e: e.get("distance") or 0.0)
    return {"current": cur.to_dict(), "previous": prev.to_dict(),
            "upgraded": upgraded, "closer": closer, "still": still,
            "gone": gone}


def watchlist(history: ScanHistory, screen: str | None = None
              ) -> list[dict[str, Any]]:
    """The newest scan's near misses, nearest first."""
    latest = history.latest(screen=screen)
    if latest is None:
        return []
    rows = history.setups(scan_rowid=latest.id, kind=NEAR_MISS)
    out = []
    for s in sorted(rows, key=lambda r: (r.distance is None, r.distance or 0.0)):
        entry = _brief(s)
        entry.update(blocked_by=s.blocking_name, needs=s.needs,
                     distance=s.distance, scan_date=s.scan_date)
        out.append(entry)
    return out


def streaks(history: ScanHistory, screen: str | None = None,
            lookback: int = 20) -> list[dict[str, Any]]:
    """How many consecutive recent scans each symbol has appeared in.

    Counted over scan *dates*, not rows, so a symbol that is absent because
    the market was shut does not break its run. A gap in the archive — no scan
    was run that day — cannot be distinguished from a name that dropped out,
    so the streak is over the scans that exist and is reported alongside how
    many that was.

    One screen only, the newest archived when the caller names none. Pooling
    them counts a session twice for a name both screens hold, and reads a
    Nifty 500 name as having dropped out on a day only Nifty 50 was run —
    two ways of reporting staying power a name does not have.
    """
    screen = screen or history.default_screen()
    scans = history.scans(screen=screen, limit=lookback)
    if not scans:
        return []
    dates = [s.scan_date for s in scans]          # newest first
    by_date: dict[str, dict[str, SetupRecord]] = {}
    for s in scans:
        by_date[s.scan_date] = _index(history.setups(scan_rowid=s.id))

    out = []
    for sym in {sym for day in by_date.values() for sym in day}:
        run = 0
        for d in dates:
            if sym not in by_date[d]:
                break
            run += 1
        if not run:
            continue
        latest = by_date[dates[0]][sym]
        appearances = sum(1 for d in dates if sym in by_date[d])
        entry = _brief(latest)
        entry.update(streak=run, appearances=appearances, of_scans=len(dates),
                     first_seen=next(d for d in reversed(dates)
                                     if sym in by_date[d]),
                     grades="".join(by_date[d][sym].setup
                                    for d in reversed(dates) if sym in by_date[d]))
        out.append(entry)

    out.sort(key=lambda e: (-e["streak"], e["setup"], e["rank"] or 999))
    return out


def regime_series(history: ScanHistory, limit: int = 120,
                  screen: str | None = None) -> list[dict[str, Any]]:
    """Layer 0 over time, one point per scanned session.

    Layer 0 gates everything below it, so a run of scans returning nothing is
    usually the regime and not a fault. That is only visible as a series.

    The regime is the same for every screen, so pooling them is right for the
    regime itself — but the setup counts carried alongside it are not, and
    without a screen each date's come from whichever of its scans was
    archived first. Name one whenever those counts are being read.
    """
    seen: dict[str, dict[str, Any]] = {}
    for s in history.scans(screen=screen, limit=limit * 2):
        # One screen's scan is enough per date; Layer 0 does not vary by screen.
        if s.scan_date in seen:
            continue
        r = s.regime or {}
        seen[s.scan_date] = {
            "date": s.scan_date,
            "regime": s.regime_state,
            "label": r.get("label") or s.regime_state,
            "vix": r.get("vix"),
            "nifty_close": r.get("nifty_close"),
            "nifty_above_ma": r.get("nifty_above_ma"),
            "max_positions": r.get("max_positions"),
            "size_multiplier": r.get("size_multiplier"),
            "a_count": s.a_count,
            "b_count": s.b_count,
            "scanned": s.scanned,
        }
    return sorted(seen.values(), key=lambda d: d["date"])[-limit:]
