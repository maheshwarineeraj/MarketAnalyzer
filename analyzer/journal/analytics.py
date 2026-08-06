"""Performance analytics over the trade journal.

The framework's own guidance is to change rules from evidence rather than
opinion. These functions produce that evidence: win rate and R multiple by
setup grade, which entry signal actually predicted, whether the regime filter
helped, and which ranking mode picked winners.

Every figure is reported with its sample size. With fewer than ~20 closed
trades a win rate is noise, and presenting it without that context is the main
way a journal misleads the person keeping it.
"""

from __future__ import annotations

from typing import Any

from .store import Journal, Trade


MIN_SAMPLE = 10          # below this the document itself says not to conclude
RELIABLE_SAMPLE = 20     # below this treat any split as directional at best


def _stats(trades: list[Trade]) -> dict[str, Any]:
    rs = [t.r_multiple for t in trades if t.r_multiple is not None]
    if not rs:
        return {"n": 0}
    wins = [r for r in rs if r > 0]
    losses = [r for r in rs if r <= 0]
    gross_win = sum(wins)
    gross_loss = abs(sum(losses))
    return {
        "n": len(rs),
        "win_rate": round(len(wins) / len(rs) * 100, 1),
        "avg_r": round(sum(rs) / len(rs), 3),
        "total_r": round(sum(rs), 2),
        "avg_win_r": round(gross_win / len(wins), 3) if wins else None,
        "avg_loss_r": round(-gross_loss / len(losses), 3) if losses else None,
        "best_r": round(max(rs), 2),
        "worst_r": round(min(rs), 2),
        "profit_factor": (round(gross_win / gross_loss, 2)
                          if gross_loss > 0 else None),
        "expectancy_r": round(sum(rs) / len(rs), 3),
    }


def _split(trades: list[Trade], predicate, labels=("yes", "no")) -> dict[str, Any]:
    a = [t for t in trades if predicate(t)]
    b = [t for t in trades if not predicate(t)]
    out = {labels[0]: _stats(a), labels[1]: _stats(b)}
    sa, sb = out[labels[0]], out[labels[1]]
    if sa.get("n") and sb.get("n"):
        out["edge_r"] = round(sa["avg_r"] - sb["avg_r"], 3)
        out["reliable"] = min(sa["n"], sb["n"]) >= MIN_SAMPLE
    else:
        out["edge_r"] = None
        out["reliable"] = False
    return out


def analyse(journal: Journal) -> dict[str, Any]:
    """Everything the framework's JOURNAL section says it will compute."""
    closed = [t for t in journal.list(status="closed") if t.r_multiple is not None]
    open_trades = journal.list(status="open")

    result: dict[str, Any] = {
        "closed_count": len(closed),
        "open_count": len(open_trades),
        "overall": _stats(closed),
        "ready": len(closed) >= MIN_SAMPLE,
        "reliable": len(closed) >= RELIABLE_SAMPLE,
        "min_sample": MIN_SAMPLE,
        "notes": [],
    }

    if not closed:
        result["notes"].append(
            "No closed trades yet. The framework suggests reviewing once you have "
            f"{MIN_SAMPLE} or more, and treating {RELIABLE_SAMPLE}+ as the point "
            "where splits start to mean something.")
        return result

    if len(closed) < MIN_SAMPLE:
        result["notes"].append(
            f"Only {len(closed)} closed trades. Every number below is noise at this "
            f"sample size — the framework says {MIN_SAMPLE}+ before drawing "
            f"conclusions, and it is right.")
    elif len(closed) < RELIABLE_SAMPLE:
        result["notes"].append(
            f"{len(closed)} closed trades — enough for a first look, not enough to "
            f"change the framework on. Treat splits as directional.")

    # 1. Win rate and R by setup type
    result["by_setup"] = {
        "A": _stats([t for t in closed if t.setup == "A"]),
        "B": _stats([t for t in closed if t.setup == "B"]),
    }

    # 2. Which Layer 3 signal actually predicted, in YOUR trades
    result["by_signal"] = {
        "ADX above 25": _split(closed, lambda t: (t.adx_at_entry or 0) >= 25),
        "+DI leads -DI by 10+": _split(
            closed, lambda t: (t.plus_di_at_entry or 0) - (t.minus_di_at_entry or 0) >= 10),
        "MACD histogram positive": _split(closed, lambda t: (t.macd_hist_at_entry or 0) > 0),
        "MACD line positive": _split(closed, lambda t: (t.macd_line_at_entry or 0) > 0),
        "RSI 50-65": _split(closed, lambda t: 50 <= (t.rsi_at_entry or 0) <= 65),
        "Clean EMA stack": _split(closed, lambda t: t.ema_stack == "clean"),
        "Volume above average": _split(closed, lambda t: (t.volume_ratio or 0) > 1),
    }

    # 3. Is the VIX regime filter helping or costing?
    result["by_regime"] = {
        r: _stats([t for t in closed if (t.regime_at_entry or "") == r])
        for r in sorted({t.regime_at_entry for t in closed if t.regime_at_entry})
    }
    result["by_vix_band"] = {
        "VIX below 15": _stats([t for t in closed if (t.vix_at_entry or 99) < 15]),
        "VIX 15-20": _stats([t for t in closed if 15 <= (t.vix_at_entry or 99) <= 20]),
        "VIX above 20": _stats([t for t in closed if (t.vix_at_entry or 0) > 20]),
    }

    # 4. Entry location — does buying nearer the 20 EMA actually pay?
    result["by_entry_location"] = {
        "0-3% above 20 EMA": _stats([t for t in closed
                                     if 0 <= (t.ema_band_at_entry or -99) <= 3]),
        "3-6%": _stats([t for t in closed if 3 < (t.ema_band_at_entry or -99) <= 6]),
        "6-8%": _stats([t for t in closed if 6 < (t.ema_band_at_entry or -99) <= 8]),
    }

    # 5. Did the ranking predict? This is what settles the ranking question.
    result["by_rank"] = {}
    modes = sorted({m for t in closed for m in (t.ranks or {})})
    for mode in modes:
        ranked = [(t, (t.ranks or {}).get(mode)) for t in closed]
        ranked = [(t, r) for t, r in ranked if r is not None]
        if not ranked:
            continue
        result["by_rank"][mode] = {
            "top_10": _stats([t for t, r in ranked if r <= 10]),
            "11_30": _stats([t for t, r in ranked if 10 < r <= 30]),
            "beyond_30": _stats([t for t, r in ranked if r > 30]),
        }
    if result["by_rank"]:
        result["notes"].append(
            "by_rank compares how trades performed against the rank each mode "
            "gave them at entry. Once the samples are large enough, the mode "
            "whose top-ranked trades outperform is the one to keep.")

    # 6. Exit reasons — where the money is actually made and lost
    result["by_exit_reason"] = {
        r: _stats([t for t in closed if t.exit_reason == r])
        for r in sorted({t.exit_reason for t in closed if t.exit_reason})
    }

    # 7. Holding period
    held = [t.days_held for t in closed if t.days_held is not None]
    if held:
        held_sorted = sorted(held)
        result["holding_days"] = {
            "median": held_sorted[len(held_sorted) // 2],
            "min": min(held), "max": max(held),
            "avg": round(sum(held) / len(held), 1),
        }

    # Does the B-setup carry its weight?
    a, b = result["by_setup"]["A"], result["by_setup"]["B"]
    if a.get("n", 0) >= MIN_SAMPLE and b.get("n", 0) >= MIN_SAMPLE:
        if b["avg_r"] < 0 <= a["avg_r"]:
            result["notes"].append(
                f"B-setups average {b['avg_r']}R against {a['avg_r']}R for A-setups "
                f"over {b['n']} and {a['n']} trades. On this evidence B-setups are "
                f"costing you; consider taking A-setups only.")
        elif b["avg_r"] > a["avg_r"]:
            result["notes"].append(
                f"B-setups average {b['avg_r']}R versus {a['avg_r']}R for A-setups. "
                f"Worth checking whether the A criteria are too strict.")
    return result
