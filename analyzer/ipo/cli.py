"""IPO Tracker CLI commands, split out to keep cli.py readable."""

from __future__ import annotations

import json
from datetime import date

from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from ..core.cli_context import resolve as resolve_identity
from . import sources
from .facts import (EVENT_TYPES, FIELD_LABELS, FactsStore, NUDGE_FIELDS,
                    UnlockEvent, entry_form)
from .scanner import IPOScanner
from .store import ModuleStore

console = Console()

STATE_STYLE = {"TRACKING": "dim", "EARLY": "yellow", "MATURE": "green",
               "LATE": "cyan", "GRADUATED": "dim"}


def _ctx(args):
    return resolve_identity(args.config, args.user, args.profile).context


def _regime_panel(regime: dict, mode: str) -> Panel:
    open_ok = regime.get("allows_entries")
    body = Text()
    body.append("Entries permitted\n" if open_ok else "Module shut\n",
                style="bold green" if open_ok else "bold red")
    body.append(regime.get("reason", ""), style="")
    body.append(f"\n\nSize multiplier {regime.get('size_mult', 0):.2f}"
                f"  ·  mode ", style="dim")
    body.append(mode, style="bold yellow" if mode == "shadow" else "bold")
    for c in regime.get("checks", []):
        style = {"PASS": "green", "REJECT": "red", "REJECT_DATA": "red",
                 "FLAG": "yellow", "SKIPPED": "dim"}.get(c["state"], "")
        body.append(f"\n  {c['id']}  ", style="dim")
        body.append(f"{c['state']:<11}", style=style)
        body.append(f" {c['value']}", style="dim")
    return Panel(body, title="Module regime (R0xx)", border_style="blue")


def cmd_scan(args) -> int:
    """Run the daily sequence."""
    ctx = _ctx(args)
    cfg = ctx.config
    if getattr(args, "live", False):
        cfg["ipo"]["mode"] = "live"

    scanner = IPOScanner(cfg)
    with console.status("Scanning recent listings…") as status:
        def on_progress(stage, done=0, total=0, funnel=None):
            status.update(f"{stage}" + (f" {done}/{total}" if total else ""))
        result = scanner.scan(ctx=ctx, use_cache=not args.no_cache,
                              progress=on_progress)

    d = result.to_dict()
    if getattr(args, "json", False):
        console.print_json(json.dumps(d, default=str))
        return 0

    console.print()
    console.print(_regime_panel(d["regime"], d["mode"]))
    for w in d["warnings"][:5]:
        console.print(f"[yellow]⚠ {w}[/yellow]")

    f = d["funnel"]
    console.print()
    console.print(
        f"[bold]{d['scanned']} listings[/bold] · {d['duration_s']:.1f}s  →  "
        f"{f['state']} in an entry state · {f['gates']} past R1xx · "
        f"{f['base']} with a base · {f['trigger']} triggered · "
        f"[green]{f['sized']} sized[/green]")

    if d["signals"]:
        t = Table(title="Signals", header_style="bold")
        for col in ("Symbol", "State", "Age", "Tier", "Score", "Entry", "Stop",
                    "Qty", "Risk"):
            t.add_column(col)
        for c in d["signals"]:
            s = c["sizing"] or {}
            t.add_row(c["symbol"], c["state"]["label"],
                      str(c["state"]["session_age"]), s.get("tier", ""),
                      str((c["score"] or {}).get("total", "")),
                      f"₹{s.get('entry', 0):,.2f}", f"₹{s.get('stop', 0):,.2f}",
                      str(s.get("quantity", 0)), f"{s.get('risk_pct', 0):.2f}%")
        console.print(t)

    if d["watchlist"]:
        t = Table(title="Watchlist — how far each got", header_style="bold")
        for col in ("Symbol", "State", "Age", "Stopped at", "Why"):
            t.add_column(col)
        for c in d["watchlist"][:25]:
            t.add_row(c["symbol"],
                      Text(c["state"]["label"],
                           style=STATE_STYLE.get(c["state"]["state"], "")),
                      str(c["state"]["session_age"]), c["blocked_by"] or "",
                      c["reason"][:70])
        console.print(t)

    di = d["data_integrity"]
    if di["missing_counts"]:
        console.print()
        console.print("[bold]Data integrity (Section 8, step 14)[/bold]")
        for fieldname, n in sorted(di["missing_counts"].items(),
                                   key=lambda kv: -kv[1]):
            console.print(f"  [red]{n:>4}[/red] listings missing "
                          f"[bold]{fieldname}[/bold]")
        console.print(f"  [dim]{di['needs_manual_entry_total']} listings need "
                      f"manual entry — `analyzer ipo facts set SYMBOL` or the "
                      f"stock's card in the dashboard.[/dim]")
    if di["unverified_counts"]:
        for rule, n in sorted(di["unverified_counts"].items()):
            console.print(f"  [yellow]{n:>4}[/yellow] listings passed "
                          f"[bold]{rule}[/bold] unverified (policy 'flag')")

    for tier, ks in (d.get("kill_switches") or {}).items():
        style = "green" if ks["active"] else "bold red"
        console.print(f"[{style}]Tier {tier}: {ks['reason']}[/{style}]")
    return 0


def cmd_facts_show(args) -> int:
    ctx = _ctx(args)
    store = FactsStore(ctx.ipo_facts_path)
    sym = args.symbol.upper()
    data = store.load([sym])[sym]

    t = Table(title=f"{sym} — IPO facts", header_style="bold")
    for col in ("Field", "Value", "Provenance", "As of", "Stale"):
        t.add_column(col)
    for name in NUDGE_FIELDS + ("gmp",):
        f = data.facts.get(name)
        if f is None:
            t.add_row(FIELD_LABELS.get(name, name), Text("—", style="red"),
                      "", "", "")
        else:
            t.add_row(FIELD_LABELS.get(name, name),
                      "" if f.value is None else f"{f.value:,.4g}",
                      f.provenance, f.as_of,
                      Text("yes", style="yellow") if f.is_stale() else "no")
    console.print(t)

    if data.unlocks:
        u = Table(title="Unlock calendar", header_style="bold")
        for col in ("Type", "Date", "% of equity", "Holders", "Source"):
            u.add_column(col)
        for ev in data.unlocks:
            u.add_row(ev.event_type, ev.unlock_date.isoformat(),
                      "—" if ev.pct_of_equity is None else f"{ev.pct_of_equity:.2f}",
                      "—" if ev.holder_count is None else str(ev.holder_count),
                      Text(ev.source, style="dim" if ev.computed else ""))
        console.print(u)
    else:
        console.print("[dim]No unlock calendar yet — it is built on the next "
                      "scan.[/dim]")

    if data.missing():
        console.print(f"\n[yellow]Missing:[/yellow] {', '.join(data.missing())}")
    return 0


def cmd_facts_set(args) -> int:
    ctx = _ctx(args)
    store = FactsStore(ctx.ipo_facts_path)
    values = {
        "issue_price": args.issue_price,
        "price_band_pct": args.price_band,
        "free_float_shares": args.free_float,
        "total_equity_shares": args.total_shares,
        "promoter_pledge_pct": args.pledge,
        "gmp": args.gmp,
    }
    written = sources.record_manual(store, args.symbol.upper(), values,
                                    as_of=args.as_of)
    if not written:
        console.print("[yellow]Nothing to write — pass at least one value.[/yellow]")
        for f in entry_form():
            console.print(f"  [bold]{f['field']}[/bold] — {f['help']}")
        return 1
    console.print(f"[green]Stored[/green] {', '.join(written)} for "
                  f"{args.symbol.upper()}")
    return 0


def cmd_facts_fetch(args) -> int:
    """Pull what the public IPO sites state, without overwriting manual entry."""
    ctx = _ctx(args)
    store = FactsStore(ctx.ipo_facts_path)
    scanner = IPOScanner(ctx.config)
    listings = {l.symbol: l for l in scanner.archive.listings()}

    targets = ([args.symbol.upper()] if args.symbol
               else [l.symbol for l in scanner._cohort(date.today())])
    console.print(f"Fetching facts for {len(targets)} listing(s)…")
    found = failed = 0
    for sym in targets:
        listing = listings.get(sym)
        res = sources.refresh(store, sym, listing.name if listing else sym,
                              ctx.config)
        if res.found:
            found += 1
            console.print(f"  [green]{sym}[/green] {res.found}")
        else:
            failed += 1
            if args.symbol:
                for e in res.errors:
                    console.print(f"  [yellow]{sym}[/yellow] {e}")
    console.print(f"\n[green]{found}[/green] found · [dim]{failed} not "
                  f"available — enter those by hand.[/dim]")
    return 0


def cmd_unlock_add(args) -> int:
    ctx = _ctx(args)
    store = FactsStore(ctx.ipo_facts_path)
    store.put_unlock(UnlockEvent(
        symbol=args.symbol.upper(), event_type=args.type,
        unlock_date=date.fromisoformat(args.date),
        released_shares=args.shares, pct_of_equity=args.pct,
        holder_count=args.holders, source=args.source, computed=False))
    console.print(f"[green]Recorded[/green] {args.type} for "
                  f"{args.symbol.upper()} on {args.date}")
    return 0


def cmd_trades(args) -> int:
    ctx = _ctx(args)
    store = ModuleStore(ctx.ipo_trades_path)
    mode = args.mode
    summary = store.summary(mode)

    console.print(Panel(
        f"[bold]{summary['signals']}[/bold] signals · "
        f"{summary['pending']} pending · {summary['open']} open · "
        f"{summary['closed']} closed\n"
        f"Win rate {summary['win_rate_pct'] or '—'}%  ·  "
        f"cumulative {summary['cumulative_r'] or '—'}R  ·  "
        f"mean {summary['mean_r'] or '—'}R",
        title=f"IPO module — {mode} record", border_style="blue"))
    console.print(
        "[dim]Shadow rows are marked forward on the module's own rules with no "
        "discretion. Read as 'which signals beat which', not as what the "
        "strategy returns.[/dim]")

    rows = store.all_trades(args.limit)
    if not rows:
        return 0
    t = Table(header_style="bold")
    for col in ("ID", "Symbol", "Tier", "Signalled", "Entry", "Exit", "Rule", "R"):
        t.add_column(col)
    for r in rows:
        t.add_row(str(r.id), r.symbol, r.tier, r.signal_date,
                  "—" if not r.entry_price else f"₹{r.entry_price:,.2f}",
                  "—" if not r.exit_price else f"₹{r.exit_price:,.2f}",
                  r.exit_rule_id or "",
                  "—" if r.r_multiple is None else
                  Text(f"{r.r_multiple:+.2f}",
                       style="green" if r.r_multiple > 0 else "red"))
    console.print(t)
    return 0


def register(sub, common) -> None:
    """Attach the IPO subcommands to the main parser."""
    i = sub.add_parser("ipo", help="the Recently-Listed Breakout module")
    isub = i.add_subparsers(dest="ipocmd", required=True)

    s = isub.add_parser("scan", help="run the daily sequence over recent listings")
    s.add_argument("--no-cache", action="store_true")
    s.add_argument("--json", action="store_true")
    s.add_argument("--live", action="store_true",
                   help="override mode: size signals for entry rather than "
                        "recording them as shadow")
    s.set_defaults(func=cmd_scan)

    f = isub.add_parser("facts", help="the IPO facts no price feed supplies")
    fs = f.add_subparsers(dest="factscmd", required=True)

    fsh = fs.add_parser("show", help="what is on file for one listing")
    fsh.add_argument("symbol")
    fsh.set_defaults(func=cmd_facts_show)

    fst = fs.add_parser("set", help="record facts by hand")
    fst.add_argument("symbol")
    fst.add_argument("--issue-price", type=float)
    fst.add_argument("--price-band", type=float, help="2, 5, 10 or 20")
    fst.add_argument("--free-float", type=float, help="free-float shares")
    fst.add_argument("--total-shares", type=float, help="total equity shares")
    fst.add_argument("--pledge", type=float, help="promoter pledge %%")
    fst.add_argument("--gmp", type=float, help="grey-market premium (display only)")
    fst.add_argument("--as-of", help="date the figures were true, YYYY-MM-DD")
    fst.set_defaults(func=cmd_facts_set)

    ffe = fs.add_parser("fetch", help="pull what the public IPO sites state")
    ffe.add_argument("symbol", nargs="?",
                     help="one symbol, or omit for the whole cohort")
    ffe.set_defaults(func=cmd_facts_fetch)

    u = isub.add_parser("unlock", help="record a disclosed lock-in expiry")
    u.add_argument("symbol")
    u.add_argument("--type", required=True, choices=list(EVENT_TYPES))
    u.add_argument("--date", required=True, help="YYYY-MM-DD")
    u.add_argument("--shares", type=float)
    u.add_argument("--pct", type=float, help="percent of total equity")
    u.add_argument("--holders", type=int)
    u.add_argument("--source", default="RHP")
    u.set_defaults(func=cmd_unlock_add)

    t = isub.add_parser("trades", help="the module's own signal record")
    t.add_argument("--mode", default="shadow", choices=["shadow", "live"])
    t.add_argument("--limit", type=int, default=30)
    t.set_defaults(func=cmd_trades)
