"""Command line interface."""

from __future__ import annotations

import argparse
import copy
import json
import logging
import sys
import webbrowser
from pathlib import Path

from rich.console import Console
from rich.panel import Panel
from rich.progress import (BarColumn, Progress, SpinnerColumn, TextColumn,
                           TimeElapsedColumn)
from rich.table import Table
from rich.text import Text

from .swing import exits, ranking
from .swing import report as report_mod
from .core.cli_context import CliContextError, add_identity_args
from .core.cli_context import resolve as resolve_identity
from .core.config import load_config
from .core.context import load_profile_screens, resolve_screen
from .swing.evaluate import HARD_FAIL, PARTIAL, PASS, SETUP_A
from .swing.regime import FULL_RISK, HALF_RISK, NO_NEW_LONGS
from .swing.scanner import ScanResult, Scanner, open_book

console = Console()

REGIME_STYLE = {FULL_RISK: "bold green", HALF_RISK: "bold yellow", NO_NEW_LONGS: "bold red"}
STATE_STYLE = {PASS: "green", PARTIAL: "yellow", "FAIL": "red", HARD_FAIL: "bold red"}


def _regime_panel(r: ScanResult) -> Panel:
    g = r.regime
    style = REGIME_STYLE.get(g.regime, "white")
    t = Table.grid(padding=(0, 2))
    t.add_column(justify="left")
    t.add_row(Text(g.label, style=style))
    t.add_row(g.reason)
    t.add_row("")
    for c in g.checks:
        mark = Text("✓" if c["pass"] else "✗", style="green" if c["pass"] else "red")
        t.add_row(Text.assemble(mark, "  ", (f"{c['name']}: ", "bold"),
                                f"{c['value']} — {c['detail']}"))
    t.add_row("")
    h = r.health
    t.add_row(f"Caps: {g.max_positions} positions, {g.max_total_risk_pct}% total risk  |  "
              f"Open: {h['open_positions']}/{h['max_positions']} positions, "
              f"₹{h['total_risk']:,.0f} of ₹{h['max_total_risk']:,.0f} risk")
    return Panel(t, title="[bold]LAYER 0 — Market Regime[/bold]",
                 border_style=style.split()[-1])


def _summary_table(r: ScanResult, wide: bool | None = None) -> Table:
    """Ranked setup table, sized to the terminal.

    Squeezing every column into a narrow terminal turns the whole table into
    ellipses, so optional columns are added only when there is room for them.
    """
    width = console.width
    if wide is None:
        wide = width >= 150
    mid = wide or width >= 118

    t = Table(show_header=True, header_style="bold", box=None, pad_edge=False,
              expand=False)
    points_mode = r.ranking_mode == ranking.MODE_POINTS
    t.add_column("#", justify="right", no_wrap=True)
    t.add_column("Symbol", style="bold", no_wrap=True)
    t.add_column("Set", no_wrap=True)
    t.add_column("Points" if points_mode else "Rank", justify="right", no_wrap=True)
    if points_mode:
        t.add_column("Tier", no_wrap=True)
    t.add_column("Quality", justify="right", no_wrap=True)
    t.add_column("RS%", justify="right", no_wrap=True)
    t.add_column("Band%", justify="right", no_wrap=True)
    t.add_column("RSI", justify="right", no_wrap=True)
    t.add_column("ADX", justify="right", no_wrap=True)
    # How many conditions sit short of a full pass — distance from an A-setup.
    t.add_column("Soft", justify="right", no_wrap=True)
    if mid:
        t.add_column("Qty", justify="right", no_wrap=True)
        t.add_column("Entry", justify="right", no_wrap=True)
        t.add_column("Stop", justify="right", no_wrap=True)
    if wide:
        t.add_column("MACD", justify="right", no_wrap=True)
        t.add_column("Sector", no_wrap=True)
    t.add_column("Status", overflow="ellipsis")

    # Ordered by rank across both grades — the position cap applies to the book,
    # so listing A-setups first would put the table out of step with the rank
    # column. Grade still shows in Set and still drives position size.
    for e in sorted(r.a_setups + r.b_setups, key=ranking.sort_key):
        s = e.snapshot
        sz = e.risk.get("sizing", {})
        if e.risk.get("tradeable"):
            status, st = "tradeable", "green"
        else:
            blockers = e.risk.get("blockers") or ["—"]
            status, st = blockers[0], "red"
        setup = e.setup + ("*" if e.provisional_a else "")
        style = "bold green" if e.setup == SETUP_A else "bold yellow"

        row = [
            str(e.rank or "—"),
            e.symbol,
            Text(setup, style=style),
            f"{e.rank_value:.0f}",
        ]
        if points_mode:
            row.append(Text(e.tier, style={
                "Top tier": "bold green", "Strong": "green",
                "Acceptable": "yellow", "Skip today": "red"}.get(e.tier, "")))
        row += [
            f"{e.quality_score:.0f}",
            f"{e.rs:+.1f}" if e.rs is not None else "—",
            f"{s.ema_band_pct:+.2f}",
            f"{s.rsi:.0f}",
            f"{s.adx:.0f}",
            Text(str(e.soft_conditions),
                 style="green" if e.soft_conditions <= 1 else "yellow"),
        ]
        if mid:
            row += [str(sz.get("quantity", "—")),
                    f"₹{sz.get('entry', 0):,.0f}",
                    f"₹{sz.get('stop', 0):,.0f}"]
        if wide:
            row += [f"{s.macd_hist:+.2f}", e.sector[:22]]
        row.append(Text(status, style=st))
        t.add_row(*row)
    return t


def _detail(e) -> None:
    s = e.snapshot
    head = Text.assemble(
        (e.symbol, "bold"), "  ",
        (f"{e.setup}-setup", "bold green" if e.setup == SETUP_A else "bold yellow"),
        (" (A pending close)" if e.provisional_a else ""), "  ",
        (f"quality {e.quality_score:.0f}/100", "bold"), "\n",
        (f"{e.name} · {e.sector} · ₹{s.close:,.2f}", "dim"),
    )
    t = Table(show_header=True, header_style="bold dim", box=None, pad_edge=False)
    t.add_column("", width=3)
    t.add_column("ID", width=4)
    t.add_column("Check", width=32)
    t.add_column("Value", width=28)
    t.add_column("Reasoning", overflow="fold")
    for c in e.checks:
        t.add_row(Text(c.symbol_mark, style=STATE_STYLE.get(c.state, "white")),
                  c.id, c.name, c.value, c.detail)
    for c in e.risk.get("checks", []):
        t.add_row(Text("✓" if c["pass"] else "✗", style="green" if c["pass"] else "red"),
                  c["id"], c["name"], str(c["value"]), c["detail"])

    body = [head, "", t]
    sz = e.risk.get("sizing", {})
    if sz and "error" not in sz:
        body += ["", Text.assemble(
            ("PLAN  ", "bold"),
            f"{sz['quantity']} sh @ ₹{sz['entry']:,.2f}  |  stop ₹{sz['stop']:,.2f} "
            f"({sz['stop_multiple']}× ATR ₹{sz['atr']:,.2f})  |  "
            f"capital ₹{sz['capital_required']:,.0f}  |  at risk ₹{sz['capital_at_risk']:,.0f}  |  "
            f"BE ₹{sz['breakeven_trigger']:,.2f}  |  3R ₹{sz['target_3atr']:,.2f}")]
        if sz.get("cap_note"):
            body.append(Text(sz["cap_note"], style="dim"))
    if e.risk.get("blockers"):
        body += ["", Text("BLOCKED BY", style="bold red")]
        body += [Text(f"  • {b}", style="red") for b in e.risk["blockers"]]
    if e.upgrade_triggers:
        body += ["", Text("UPGRADE TRIGGER — watch for this exact condition", style="bold yellow")]
        body += [Text(f"  • {u}", style="yellow") for u in e.upgrade_triggers]
    for w in e.warnings:
        body += [Text(f"⚠ {w}", style="yellow")]

    grid = Table.grid()
    grid.add_column()
    for b in body:
        grid.add_row(b)
    console.print(Panel(grid, border_style="green" if e.setup == SETUP_A else "yellow"))


def cmd_scan(args) -> int:
    who = resolve_identity(args.config, args.user, args.profile)
    ctx = who.context
    cfg = ctx.config
    if args.account:
        cfg["account"]["size"] = args.account
    screen = resolve_screen(ctx, args.screen)
    scanner = Scanner(cfg)

    with Progress(SpinnerColumn(), TextColumn("[progress.description]{task.description}"),
                  BarColumn(), TextColumn("{task.completed}/{task.total}"),
                  TimeElapsedColumn(), console=console, transient=True) as prog:
        task = prog.add_task("Starting", total=1)

        def on_progress(stage: str, done: int, total: int) -> None:
            prog.update(task, description=stage,
                        completed=done or 0, total=total or 1)

        result = scanner.scan(screen, use_cache=not args.no_cache,
                              progress=on_progress, ctx=ctx)

    console.print()
    console.print(_regime_panel(result))
    for w in result.warnings:
        console.print(f"[yellow]⚠ {w}[/yellow]")

    console.print()
    console.print(
        f"[bold]{result.screen_label}[/bold] · {result.scanned} symbols · "
        f"{result.duration_s:.1f}s · ranked by [bold]{result.ranking_mode}[/bold]  →  "
        f"[green]{len(result.a_setups)} A[/green] · "
        f"[yellow]{len(result.b_setups)} B[/yellow] · "
        f"{len(result.eliminated)} eliminated · {len(result.skipped)} not evaluated"
    )
    console.print()

    shown = result
    total = len(result.a_setups) + len(result.b_setups)
    if args.top and total > args.top:
        # Trim for display only; the report and JSON keep the full result.
        # Take the globally top-ranked N rather than the top N of each grade.
        keep = {id(e) for e in
                sorted(result.a_setups + result.b_setups,
                       key=ranking.sort_key)[:args.top]}
        shown = copy.copy(result)
        shown.a_setups = [e for e in result.a_setups if id(e) in keep]
        shown.b_setups = [e for e in result.b_setups if id(e) in keep]
        console.print(f"[dim]Showing top {args.top} of {total} setups by "
                      f"{result.ranking_mode} rank "
                      f"(full list is in the report).[/dim]\n")

    if not shown.a_setups and not shown.b_setups:
        console.print(Panel(
            "No setups today.\n\n"
            "The framework's job is to say no most of the time. A day with zero "
            "setups is the filter working correctly, not failing.",
            border_style="dim"))
    else:
        console.print(_summary_table(shown, wide=args.wide or None))
        if any(e.provisional_a for e in shown.b_setups):
            console.print("\n[dim]* B-setup only because the session has not closed; "
                          "every other A condition is met.[/dim]")

    if args.detail:
        console.print()
        for e in shown.a_setups + shown.b_setups:
            _detail(e)

    if args.json:
        Path(args.json).write_text(
            json.dumps(result.to_dict(include=cfg["output"]["include_in_report"]),
                       indent=2, default=str))
        console.print(f"\n[dim]JSON written to {args.json}[/dim]")

    if not args.no_report:
        path = report_mod.write(result, ctx.reports_dir,
                                cfg["output"]["include_in_report"])
        console.print(f"\n[bold]Report:[/bold] {path}")
        if args.open:
            webbrowser.open(path.as_uri())

    console.print(
        "\n[dim]Experimental project — screening output, not buy/sell "
        "recommendations or investment advice. Verify independently.[/dim]")
    return 0


def cmd_regime(args) -> int:
    who = resolve_identity(args.config, args.user, args.profile)
    scanner = Scanner(who.context.config)
    g = scanner.regime(use_cache=not args.no_cache)
    style = REGIME_STYLE.get(g.regime, "white")
    console.print()
    console.print(Panel(
        Text.assemble((g.label + "\n", style), g.reason),
        title="[bold]LAYER 0 — Market Regime[/bold]",
        border_style=style.split()[-1]))
    t = Table(show_header=True, header_style="bold", box=None)
    t.add_column("", width=2)
    t.add_column("Check", width=24)
    t.add_column("Value", width=32)
    t.add_column("Reading")
    for c in g.checks:
        t.add_row(Text("✓" if c["pass"] else "✗", style="green" if c["pass"] else "red"),
                  c["name"], c["value"], c["detail"])
    console.print(t)
    console.print(f"\nMax positions: [bold]{g.max_positions}[/bold]   "
                  f"Max total risk: [bold]{g.max_total_risk_pct}%[/bold]")
    for w in g.warnings:
        console.print(f"[yellow]⚠ {w}[/yellow]")
    return 0


ACTION_STYLE = {exits.ACTION_EXIT: "bold red", exits.ACTION_TRIM: "yellow",
                exits.ACTION_TIGHTEN: "yellow", exits.ACTION_HOLD: "dim"}
STAGE_STYLE = {exits.STAGE_INITIAL: "dim", exits.STAGE_BREAKEVEN: "cyan",
               exits.STAGE_TRAILING: "green"}


def _position_detail(r: exits.PositionReview) -> None:
    st = r.stop
    head = Text.assemble(
        (r.symbol, "bold"), "  ",
        (f"{r.setup}-setup", "bold green" if r.setup == SETUP_A else "bold yellow"),
        f"  {r.quantity} sh from {r.entry_date}", "\n",
        (f"₹{r.entry_price:,.2f} → ₹{r.last_close:,.2f}  ", "dim"),
        (f"{r.open_r:+.2f}R", "green" if r.open_r > 0 else "red"),
        (f"  (₹{r.open_pnl:,.0f}, {r.open_pnl_pct:+.1f}%)", "dim"),
    )

    t = Table(show_header=True, header_style="bold dim", box=None, pad_edge=False)
    t.add_column("", width=3)
    t.add_column("ID", width=4)
    t.add_column("Trigger", width=26)
    t.add_column("Value", width=26)
    t.add_column("Reading", overflow="fold")
    for x in r.triggers:
        mark = "!" if x["fired"] else "·"
        t.add_row(Text(mark, style="bold red" if x["fired"] else "dim"),
                  x["id"], x["name"], x["value"], x["detail"])

    body = [head, "", Text.assemble(
        ("STOP  ", "bold"),
        (f"₹{st.price:,.2f}  ", "bold"),
        (st.stage, STAGE_STYLE.get(st.stage, "")),
        (f"   was ₹{st.initial:,.2f}" if st.moved else "   unmoved"),
        (f"   peak ₹{st.peak:,.2f} ({st.mfe_atr:.2f}× ATR) on {st.peak_date}", "dim")),
        Text(st.basis, style="dim"), "", t]

    if r.risk_now:
        body += ["", Text(f"Still at risk ₹{r.risk_now:,.0f} of the ₹"
                          f"{r.initial_risk:,.0f} put up at entry", style="dim")]
    elif r.locked_in:
        body += ["", Text(f"₹{r.locked_in:,.0f} locked in — the stop is above "
                          f"entry, so this trade can no longer lose", style="green")]
    for w in r.warnings:
        body += [Text(f"⚠ {w}", style="yellow")]

    grid = Table.grid()
    grid.add_column()
    for b in body:
        grid.add_row(b)
    console.print(Panel(grid, border_style=ACTION_STYLE.get(r.action, "dim")
                        .split()[-1]))


def cmd_positions(args) -> int:
    """The framework's STOPS AND EXITS section, applied to the open book."""
    who = resolve_identity(args.config, args.user, args.profile)
    ctx = who.context
    cfg = ctx.config
    scanner = Scanner(cfg)

    regime = scanner.regime(use_cache=not args.no_cache)
    book = open_book(cfg, scanner.universe.sector_map(), ctx)
    if not book.positions:
        console.print("\n[dim]No open positions. Record an entry with:  "
                      "analyzer journal add SYMBOL --from-scan[/dim]")
        return 0

    with console.status(f"Pricing {len(book.positions)} open position(s)…"):
        review = exits.review_book(book, regime, cfg, scanner.feed,
                                   use_cache=not args.no_cache)

    console.print()
    console.print(Text.assemble(
        (regime.label, REGIME_STYLE.get(regime.regime, "white")),
        f" · {len(review.reviews)} open position(s)"))

    t = Table(show_header=True, header_style="bold", box=None, pad_edge=False)
    for c, j in (("Symbol", "left"), ("Set", "left"), ("Qty", "right"),
                 ("Entry", "right"), ("Last", "right"), ("P&L", "right"),
                 ("R", "right"), ("MFE", "right"), ("Stop", "right"),
                 ("Stage", "left"), ("Do", "left"), ("Why", "left")):
        t.add_column(c, justify=j, no_wrap=(c != "Why"), overflow="ellipsis")

    for r in review.reviews:
        st = r.stop
        t.add_row(
            Text(r.symbol, style="bold"),
            Text(r.setup, style="green" if r.setup == SETUP_A else "yellow"),
            str(r.quantity),
            f"₹{r.entry_price:,.0f}", f"₹{r.last_close:,.0f}",
            Text(f"₹{r.open_pnl:,.0f}", style="green" if r.open_pnl > 0 else "red"),
            Text(f"{r.open_r:+.2f}", style="green" if r.open_r > 0 else "red"),
            f"{st.mfe_atr:.1f}×",
            f"₹{st.price:,.0f}",
            Text(st.stage, style=STAGE_STYLE.get(st.stage, "")),
            Text(r.action, style=ACTION_STYLE.get(r.action, "")),
            Text(", ".join(x["name"] for x in r.fired) or "—",
                 style="red" if r.fired else "dim"),
        )
    console.print(t)

    tot = review.totals()
    console.print(
        f"\n[dim]Open P&L[/dim] ₹{tot['open_pnl']:,.0f} ({tot['open_r']:+.2f}R)   "
        f"[dim]at risk[/dim] ₹{tot['risk_at_managed_stops']:,.0f} of the "
        f"₹{tot['risk_at_entry_stops']:,.0f} put up at entry   "
        f"[dim]stops moved[/dim] {tot['stops_moved']}/{tot['positions']}"
        + (f"   [green]locked in ₹{tot['locked_in']:,.0f}[/green]"
           if tot["locked_in"] else ""))

    for w in review.warnings:
        console.print(f"[yellow]⚠ {w}[/yellow]")

    if review.needs_action:
        console.print()
        for r in review.needs_action:
            console.print(Text.assemble(
                (f"{r.symbol}  ", "bold"),
                (r.action.upper() + "  ", ACTION_STYLE.get(r.action, "")),
                r.headline))

    if args.detail:
        console.print()
        for r in review.reviews:
            _position_detail(r)

    if args.json:
        Path(args.json).write_text(json.dumps(review.to_dict(), indent=2,
                                              default=str))
        console.print(f"\n[dim]JSON written to {args.json}[/dim]")

    console.print("\n[dim]Stop levels are computed from the framework's rules, "
                  "not read from your broker. Place and amend the actual orders "
                  "yourself.[/dim]")
    return 0


def cmd_screens(args) -> int:
    # Built-ins plus anything this profile has defined of its own.
    who = resolve_identity(args.config, args.user, args.profile)
    screens = load_profile_screens(who.context)
    if not screens:
        console.print("[red]No screens found in screens/[/red]")
        return 1
    t = Table(show_header=True, header_style="bold")
    t.add_column("Name", style="bold")
    t.add_column("Label")
    t.add_column("Source")
    t.add_column("Size", justify="right")
    t.add_column("Description", overflow="fold")
    for s in screens:
        size = str(len(s.symbols)) if s.source == "symbols" else s.index or "—"
        t.add_row(s.name, s.label, s.source, size, " ".join(s.description.split()))
    console.print(t)
    console.print("\n[dim]Run a screen with:  analyzer scan --screen <name>[/dim]")
    console.print("[dim]Add your own by dropping a YAML file into screens/ "
                  "(copy my-watchlist.yaml).[/dim]")
    return 0


def _auth_store():
    from .auth import AuthStore
    from .core.cli_context import data_root
    return AuthStore(data_root())


def cmd_users_list(args) -> int:
    store = _auth_store()
    users = store.list_users()
    if not users:
        console.print("[dim]No accounts yet. Create one with:  "
                      "analyzer users add <name>[/dim]")
        return 0
    t = Table(show_header=True, header_style="bold", box=None)
    for c in ("Account", "Display name", "Admin", "Profiles", "Last login"):
        t.add_column(c)
    for u in users:
        profiles = ", ".join(p.slug for p in store.list_profiles(u.id))
        t.add_row(u.username, u.display_name or "",
                  "yes" if u.is_admin else "", profiles,
                  (u.last_login_at or "never")[:16])
    console.print(t)
    return 0


def cmd_users_add(args) -> int:
    import getpass
    from .auth import AuthError
    store = _auth_store()
    pw = getpass.getpass("Password: ")
    if pw != getpass.getpass("Confirm: "):
        console.print("[red]Passwords do not match[/red]")
        return 1
    try:
        u = store.create_user(args.username, pw, args.display_name,
                              is_admin=args.admin or None)
    except AuthError as exc:
        console.print(f"[red]{exc}[/red]")
        return 1
    console.print(f"[green]Created[/green] {u.username}"
                  f"{' (admin)' if u.is_admin else ''} with a 'default' profile.")
    return 0


def cmd_users_passwd(args) -> int:
    import getpass
    from .auth import AuthError
    store = _auth_store()
    u = store.get_user_by_name(args.username)
    if u is None:
        console.print(f"[red]No account called '{args.username}'[/red]")
        return 1
    pw = getpass.getpass(f"New password for {u.username}: ")
    if pw != getpass.getpass("Confirm: "):
        console.print("[red]Passwords do not match[/red]")
        return 1
    try:
        store.set_password(u.id, pw)
    except AuthError as exc:
        console.print(f"[red]{exc}[/red]")
        return 1
    console.print(f"[green]Password updated[/green] for {u.username}. "
                  f"Existing sessions stay valid — sign out elsewhere if that "
                  f"matters.")
    return 0


def cmd_serve(args) -> int:
    import uvicorn
    console.print(f"[bold]Dashboard:[/bold] http://{args.host}:{args.port}")
    uvicorn.run("analyzer.web.app:app", host=args.host, port=args.port,
                reload=args.reload, log_level="warning")
    return 0


def cmd_clear_cache(args) -> int:
    cfg = load_config(args.config)
    root = Path(cfg["_project_root"]) / cfg["data"]["cache_dir"]
    n = 0
    for p in root.rglob("*.pkl"):
        p.unlink(missing_ok=True)
        n += 1
    console.print(f"Cleared {n} cached price/quote files from {root}")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        prog="analyzer",
        description="Market Analyzer — modular market analysis for NSE equities")
    p.add_argument("--config", help="path to config.yaml")
    add_identity_args(p)
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("scan", help="run a full scan")
    s.add_argument("--screen", default="nifty500", help="screen name (default: nifty500)")
    s.add_argument("--detail", action="store_true",
                   help="print the full layer-by-layer reasoning per stock")
    s.add_argument("--wide", action="store_true",
                   help="force all summary columns regardless of terminal width")
    s.add_argument("--top", type=int, default=0,
                   help="show only the top N setups by score")
    s.add_argument("--no-cache", action="store_true", help="bypass the price cache")
    s.add_argument("--no-report", action="store_true", help="skip the HTML report")
    s.add_argument("--open", action="store_true", help="open the report in a browser")
    s.add_argument("--json", help="also write the raw result to this JSON path")
    s.add_argument("--account", type=float, help="override account size for sizing")
    s.set_defaults(func=cmd_scan)

    r = sub.add_parser("regime", help="Layer 0 only — the morning market check")
    r.add_argument("--no-cache", action="store_true")
    r.set_defaults(func=cmd_regime)

    ps = sub.add_parser("positions",
                        help="manage the open book — stops, trails and exit triggers")
    ps.add_argument("--detail", action="store_true",
                    help="print the full trigger checklist per position")
    ps.add_argument("--no-cache", action="store_true")
    ps.add_argument("--json", help="write the raw review to this JSON path")
    ps.set_defaults(func=cmd_positions)

    sc = sub.add_parser("screens", help="list available screens")
    sc.set_defaults(func=cmd_screens)

    sv = sub.add_parser("serve", help="run the local web dashboard")
    sv.add_argument("--host", default="127.0.0.1")
    sv.add_argument("--port", type=int, default=8000)
    sv.add_argument("--reload", action="store_true")
    sv.set_defaults(func=cmd_serve)

    cc = sub.add_parser("clear-cache", help="delete cached price and quote data")
    cc.set_defaults(func=cmd_clear_cache)

    u = sub.add_parser("users", help="manage accounts")
    us = u.add_subparsers(dest="ucmd", required=True)
    ul = us.add_parser("list", help="list accounts and their profiles")
    ul.set_defaults(func=cmd_users_list)
    ua = us.add_parser("add", help="create an account")
    ua.add_argument("username")
    ua.add_argument("--display-name")
    ua.add_argument("--admin", action="store_true")
    ua.set_defaults(func=cmd_users_add)
    up = us.add_parser("passwd", help="set an account password")
    up.add_argument("username")
    up.set_defaults(func=cmd_users_passwd)

    from .journal import cli as journal_cli
    journal_cli.register(sub, p)

    args = p.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.WARNING,
        format="%(levelname)s %(name)s: %(message)s")

    try:
        return args.func(args)
    except CliContextError as exc:
        console.print(f"[red]{exc}[/red]")
        return 1
    except KeyboardInterrupt:
        console.print("\n[yellow]Interrupted.[/yellow]")
        return 130
    except (FileNotFoundError, ValueError, RuntimeError) as exc:
        console.print(f"[bold red]Error:[/bold red] {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
