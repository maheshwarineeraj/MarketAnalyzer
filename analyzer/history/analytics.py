"""What the scanner's picks did next, in aggregate.

This is `journal.analytics` asked of every setup the scanner named rather than
only the ones that were traded, and it exists because the journal cannot reach
a useful sample size in a useful amount of time. Ten setups a session against a
few trades a month is two orders of magnitude, and the questions the framework
leaves open — does the A/B gate predict, does the quality score, which ranking
mode should pick the slots — are all answerable from an unbiased sample and
badly answerable from a small one.

What this is *not*: a backtest. A shadow setup has no entry zone, no sizing, no
managed stop and no discretion. It is measured from the scan bar's close with
the initial stop the scan proposed, held for a fixed number of sessions. That
makes it a clean comparison *between* setups, which is the question here, and a
poor estimate of what the strategy returns, which is not.

The output mirrors `journal.analytics.analyse` section for section, so the two
can be read side by side — the journal is the ground truth on a small sample,
this is the large sample on a proxy, and agreement between them is worth more
than either alone.
"""

from __future__ import annotations

from statistics import median
from typing import Any, Callable

from .store import ScanHistory, SetupRecord

#: A split below this is not worth reading. Shadow samples reach it quickly,
#: which is the entire point, but early on they will not have.
MIN_SAMPLE = 30
RELIABLE_SAMPLE = 100


def _stats(rows: list[tuple[SetupRecord, dict[str, Any]]]) -> dict[str, Any]:
    """Summarise marked setups.

    Both measures are reported because they answer different questions: the
    return is about the *names* the scanner chose, the R multiple is about the
    *trades* they imply. A screen can be good at one and bad at the other —
    picking stocks that rise while placing stops they clip on the way.
    """
    if not rows:
        return {"n": 0}
    rets = [m["ret_pct"] for _, m in rows]
    rs = [m["r_multiple"] for _, m in rows if m.get("r_multiple") is not None]
    stopped = [m["stopped"] for _, m in rows if m.get("stopped") is not None]
    mfes = [m["mfe_pct"] for _, m in rows if m.get("mfe_pct") is not None]
    maes = [m["mae_pct"] for _, m in rows if m.get("mae_pct") is not None]

    out: dict[str, Any] = {
        "n": len(rows),
        "win_rate": round(sum(1 for r in rets if r > 0) / len(rets) * 100, 1),
        "avg_ret_pct": round(sum(rets) / len(rets), 2),
        "median_ret_pct": round(median(rets), 2),
        "best_ret_pct": round(max(rets), 2),
        "worst_ret_pct": round(min(rets), 2),
    }
    if rs:
        wins = [r for r in rs if r > 0]
        losses = [r for r in rs if r <= 0]
        gross_loss = abs(sum(losses))
        out.update(
            avg_r=round(sum(rs) / len(rs), 3),
            total_r=round(sum(rs), 2),
            expectancy_r=round(sum(rs) / len(rs), 3),
            profit_factor=(round(sum(wins) / gross_loss, 2)
                           if gross_loss > 0 else None),
            n_with_stop=len(rs))
    if stopped:
        out["stopped_pct"] = round(sum(stopped) / len(stopped) * 100, 1)
    if mfes:
        out["avg_mfe_pct"] = round(sum(mfes) / len(mfes), 2)
    if maes:
        out["avg_mae_pct"] = round(sum(maes) / len(maes), 2)
    return out


def _split(rows, predicate: Callable[[SetupRecord, dict], bool],
           labels: tuple[str, str] = ("yes", "no")) -> dict[str, Any]:
    a = [r for r in rows if predicate(*r)]
    b = [r for r in rows if not predicate(*r)]
    out = {labels[0]: _stats(a), labels[1]: _stats(b)}
    sa, sb = out[labels[0]], out[labels[1]]
    if sa.get("n") and sb.get("n"):
        out["edge_ret_pct"] = round(sa["avg_ret_pct"] - sb["avg_ret_pct"], 2)
        out["edge_r"] = (round(sa["avg_r"] - sb["avg_r"], 3)
                         if "avg_r" in sa and "avg_r" in sb else None)
        out["reliable"] = min(sa["n"], sb["n"]) >= MIN_SAMPLE
    else:
        out["edge_ret_pct"] = out["edge_r"] = None
        out["reliable"] = False
    return out


def _buckets(rows, key: Callable[[SetupRecord, dict], Any]) -> dict[str, Any]:
    groups: dict[Any, list] = {}
    for r in rows:
        k = key(*r)
        if k is not None:
            groups.setdefault(k, []).append(r)
    return {str(k): _stats(v) for k, v in sorted(groups.items(), key=lambda kv: str(kv[0]))}


def _marked(history: ScanHistory, horizon: int, screen: str | None,
            since: str | None) -> list[tuple[SetupRecord, dict[str, Any]]]:
    """The marked setups one screen named, at one horizon.

    One screen, because the screens overlap: every Nifty 50 constituent is
    also in Nifty 500, so a day both were scanned contributes the same setup
    twice — the same symbol, the same bar, the same forward return — and the
    duplicates land in whichever splits that name belongs to. The sample
    grows without the evidence growing, which is the one failure this module
    cannot afford. Falls back to the newest screen archived.
    """
    setups = history.setups(screen=screen or history.default_screen(),
                            since=since, with_marks=True, limit=100000)
    return [(s, s.marks[horizon]) for s in setups if horizon in s.marks]


def analyse(history: ScanHistory, horizon: int = 20, screen: str | None = None,
            since: str | None = None) -> dict[str, Any]:
    """Every split the open questions in the framework need to be settled."""
    screen = screen or history.default_screen()
    rows = _marked(history, horizon, screen, since)
    result: dict[str, Any] = {
        "horizon": horizon,
        "screen": screen,
        "since": since,
        "n": len(rows),
        "overall": _stats(rows),
        "ready": len(rows) >= MIN_SAMPLE,
        "reliable": len(rows) >= RELIABLE_SAMPLE,
        "min_sample": MIN_SAMPLE,
        "notes": [],
    }
    if not rows:
        result["notes"].append(
            "No setups have been marked at this horizon yet. Setups are marked "
            f"once {horizon} sessions have printed since the scan that named "
            "them, so the first results appear about a month after the archive "
            "starts filling.")
        return result

    if len(rows) < MIN_SAMPLE:
        result["notes"].append(
            f"Only {len(rows)} marked setups. Every split below is noise at this "
            f"size — {MIN_SAMPLE} is the floor for a first look and "
            f"{RELIABLE_SAMPLE} before changing anything.")

    dates = sorted({s.scan_date for s, _ in rows})
    result["coverage"] = {"scans": len(dates), "from": dates[0], "to": dates[-1],
                          "symbols": len({s.symbol for s, _ in rows})}

    # 1. Does the A/B gate predict? Layer 4 is a hard gate ahead of the score,
    #    so if B-setups match A-setups here that ordering is doing no work.
    result["by_setup"] = {
        "A": _stats([r for r in rows if r[0].setup == "A"]),
        "B": _stats([r for r in rows if r[0].setup == "B"]),
    }

    # 2. Which ranking mode picked winners. The reason this module exists:
    #    every mode's position was stored at scan time, so all four are
    #    judged on the same setups over the same window.
    result["by_rank"] = {}
    modes = sorted({m for s, _ in rows for m in (s.ranks or {})})
    for mode in modes:
        ranked = [(s, m, (s.ranks or {}).get(mode)) for s, m in rows]
        ranked = [(s, m, r) for s, m, r in ranked if r is not None]
        if not ranked:
            continue
        result["by_rank"][mode] = {
            "top_5": _stats([(s, m) for s, m, r in ranked if r <= 5]),
            "top_10": _stats([(s, m) for s, m, r in ranked if r <= 10]),
            "11_30": _stats([(s, m) for s, m, r in ranked if 10 < r <= 30]),
            "beyond_30": _stats([(s, m) for s, m, r in ranked if r > 30]),
        }
    if result["by_rank"]:
        result["ranking_verdict"] = _ranking_verdict(result["by_rank"])
        if result["ranking_verdict"].get("leader"):
            result["notes"].append(result["ranking_verdict"]["summary"])

    # 3. Does the quality score separate? It saturates at 15% RS by
    #    construction, so the top band may not outperform the one below it.
    result["by_score_band"] = _buckets(rows, lambda s, m: (
        None if s.quality_score is None else
        "80+" if s.quality_score >= 80 else
        "70-79" if s.quality_score >= 70 else
        "60-69" if s.quality_score >= 60 else "below 60"))

    # 4. Relative strength, in bands that straddle the saturation point.
    result["by_rs_band"] = _buckets(rows, lambda s, m: (
        None if s.rs is None else
        "30%+" if s.rs >= 30 else
        "15-30%" if s.rs >= 15 else
        "5-15%" if s.rs >= 5 else "below 5%"))

    # 5. Did Layer 0 earn its veto?
    result["by_regime"] = _buckets(rows, lambda s, m: s.regime_state)

    # 6. Layer 5 clears a setup to actually be taken; the ones it blocks are
    #    the control group that no journal can ever contain.
    result["by_tradeable"] = _split(
        rows, lambda s, m: s.tradeable, ("tradeable", "blocked"))

    result["by_cap_tier"] = _buckets(rows, lambda s, m: s.cap_tier)
    result["by_soft_conditions"] = _buckets(rows, lambda s, m: s.soft_conditions)

    a, b = result["by_setup"]["A"], result["by_setup"]["B"]
    if a.get("n", 0) >= MIN_SAMPLE and b.get("n", 0) >= MIN_SAMPLE:
        gap = round(a["avg_ret_pct"] - b["avg_ret_pct"], 2)
        if gap <= 0:
            result["notes"].append(
                f"B-setups averaged {b['avg_ret_pct']}% against {a['avg_ret_pct']}% "
                f"for A-setups over {b['n']} and {a['n']} marked setups. The A/B "
                f"gate ranks A above B unconditionally; on this sample it is not "
                f"earning that.")
        else:
            result["notes"].append(
                f"A-setups led B-setups by {gap} percentage points over "
                f"{a['n']} and {b['n']} marked setups, which is the ordering "
                f"the framework assumes.")
    return result


def _ranking_verdict(by_rank: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Which mode's top ten actually outperformed its own tail.

    Judged on each mode's internal spread rather than on the raw return of its
    top ten, because the modes rank the same pool: a mode whose top ten look
    good only because everything looked good that month has demonstrated
    nothing. The spread is what says the ordering carried information.
    """
    scored = []
    for mode, bands in by_rank.items():
        top, tail = bands.get("top_10", {}), bands.get("beyond_30", {})
        if not top.get("n") or not tail.get("n"):
            continue
        scored.append({
            "mode": mode,
            "top_10_ret": top["avg_ret_pct"],
            "beyond_30_ret": tail["avg_ret_pct"],
            "spread": round(top["avg_ret_pct"] - tail["avg_ret_pct"], 2),
            "n": min(top["n"], tail["n"]),
            "reliable": min(top["n"], tail["n"]) >= MIN_SAMPLE,
        })
    if not scored:
        return {"leader": None,
                "summary": "Not enough marked setups to compare ranking modes."}

    scored.sort(key=lambda d: -d["spread"])
    best = scored[0]
    if not best["reliable"]:
        return {"leader": None, "modes": scored,
                "summary": (f"{best['mode']} leads on spread so far, but the "
                            f"smaller band holds only {best['n']} setups — "
                            f"{MIN_SAMPLE} is the floor for reading this.")}
    return {
        "leader": best["mode"], "modes": scored,
        "summary": (f"Ranked by {best['mode']}, the top ten averaged "
                    f"{best['top_10_ret']}% against {best['beyond_30_ret']}% "
                    f"beyond rank 30 — a {best['spread']} point spread, the "
                    f"widest of the {len(scored)} modes."),
    }


def leaderboard(history: ScanHistory, horizon: int = 20,
                screen: str | None = None, since: str | None = None,
                limit: int = 20, worst: bool = False) -> list[dict[str, Any]]:
    """The individual setups that worked out best or worst.

    Aggregates hide the shape of the distribution. If the average is carried by
    two names, that is worth seeing before concluding anything from it.
    """
    rows = _marked(history, horizon, screen, since)
    rows.sort(key=lambda r: r[1]["ret_pct"], reverse=not worst)
    return [{"symbol": s.symbol, "name": s.name, "sector": s.sector,
             "setup": s.setup, "scan_date": s.scan_date, "rank": s.rank,
             "quality_score": s.quality_score, "rs": s.rs,
             "reference_price": s.reference_price, **m}
            for s, m in rows[:limit]]
