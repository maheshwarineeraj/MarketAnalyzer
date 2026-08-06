"""Journal CLI commands, split out to keep cli.py readable."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from ..core.cli_context import resolve as resolve_identity
from ..core.context import resolve_screen
from . import EXIT_REASONS, MIN_SAMPLE, Journal, JournalError, Trade
from . import analyse, from_scan

console = Console()


def _ctx(args):
    return resolve_identity(args.config, args.user, args.profile).context


def _journal(ctx) -> Journal:
    return Journal(ctx.journal_path)


def _r_style(r: float | None) -> str:
    if r is None:
        return "dim"
    return "green" if r > 0 else "red" if r < 0 else "yellow"


def cmd_add(args) -> int:
    """Record an entry — from the latest scan, or fully by hand."""
    ctx = _ctx(args)
    jr = _journal(ctx)

    if args.from_scan:
        from ..core.datafeed import DataFeed
        from ..swing.scanner import Scanner
        from ..core.universe import Universe
        screen = resolve_screen(ctx, args.screen)
        cfg = ctx.config
        console.print(f"[dim]Scanning {screen.label} to capture entry conditions…[/dim]")
        result = Scanner(cfg, DataFeed(cfg), Universe(cfg)).scan(screen, ctx=ctx)
        data = result.to_dict(include="none")
        row = next((e for e in data["a_setups"] + data["b_setups"]
                    if e["symbol"] == args.symbol.upper()), None)
        if row is None:
            console.print(
                f"[red]{args.symbol.upper()} is not a current setup in "
                f"{screen.label}.[/red] Record it manually with explicit values, "
                f"or check that it passed today's scan.")
            return 1
        trade = from_scan(row, data["regime"], entry_price=args.price,
                          quantity=args.quantity, entry_date=args.date)
    else:
        missing = [f for f in ("price", "stop", "quantity")
                   if getattr(args, f, None) in (None, 0)]
        if missing:
            console.print(f"[red]Without --from-scan you must give: "
                          f"{', '.join('--' + m for m in missing)}[/red]")
            return 1
        trade = Trade(
            symbol=args.symbol.upper(), setup=(args.setup or "A").upper(),
            entry_date=args.date or date.today().isoformat(),
            entry_price=args.price, stop_price=args.stop, quantity=args.quantity,
            notes=args.notes,
        )

    if args.notes:
        trade.notes = args.notes

    try:
        tid = jr.add(trade)
    except JournalError as exc:
        console.print(f"[red]Error:[/red] {exc}")
        return 1

    t = jr.get(tid)
    console.print(Panel(
        f"[bold]#{tid}  {t.symbol}[/bold]  {t.setup}-setup\n"
        f"{t.quantity} shares @ ₹{t.entry_price:,.2f}   stop ₹{t.stop_price:,.2f}\n"
        f"1R = ₹{t.initial_risk:,.2f}   capital ₹{t.entry_price * t.quantity:,.0f}\n\n"
        f"[dim]RS {t.rs_at_entry}  RSI {t.rsi_at_entry}  ADX {t.adx_at_entry}  "
        f"MACD hist {t.macd_hist_at_entry}  stack {t.ema_stack}\n"
        f"VIX {t.vix_at_entry}  regime {t.regime_at_entry}  "
        f"rank {t.rank_at_entry} ({t.rank_mode})[/dim]"
        + (f"\n\n[yellow]Upgrade trigger: {t.upgrade_trigger}[/yellow]"
           if t.upgrade_trigger else ""),
        title="[green]Trade recorded[/green]", border_style="green"))
    return 0


def cmd_close(args) -> int:
    jr = _journal(_ctx(args))
    try:
        t = jr.close(args.id, exit_price=args.price, exit_date=args.date,
                     exit_reason=args.reason, notes=args.notes)
    except JournalError as exc:
        console.print(f"[red]Error:[/red] {exc}")
        return 1

    style = _r_style(t.r_multiple)
    console.print(Panel(
        f"[bold]#{t.id}  {t.symbol}[/bold]  {t.setup}-setup\n"
        f"₹{t.entry_price:,.2f} → ₹{t.exit_price:,.2f}   held {t.days_held} days\n\n"
        + Text(f"P&L ₹{t.pnl:,.2f}  ({t.pnl_pct:+.2f}%)   {t.r_multiple:+.2f}R",
               style=style).markup
        + f"\n\n[dim]Exit reason: {t.exit_reason}[/dim]",
        title="[bold]Trade closed[/bold]", border_style=style))

    n = len(jr.list(status="closed"))
    if n >= MIN_SAMPLE:
        console.print(f"\n[dim]{n} closed trades — run "
                      f"[bold]analyzer journal stats[/bold] for the analysis.[/dim]")
    else:
        console.print(f"\n[dim]{n} of {MIN_SAMPLE} closed trades before the "
                      f"analysis means anything.[/dim]")
    return 0


def cmd_list(args) -> int:
    trades = _journal(_ctx(args)).list(status=args.status, symbol=args.symbol, limit=args.limit)
    if not trades:
        console.print("[dim]No trades recorded yet. "
                      "Add one with: analyzer journal add SYMBOL --from-scan[/dim]")
        return 0

    t = Table(show_header=True, header_style="bold", box=None, pad_edge=False)
    for c, j in (("#", "right"), ("Symbol", "left"), ("Set", "left"),
                 ("Entry", "right"), ("Stop", "right"), ("Qty", "right"),
                 ("1R", "right"), ("Exit", "right"), ("P&L", "right"),
                 ("R", "right"), ("Days", "right"), ("Reason", "left")):
        t.add_column(c, justify=j, no_wrap=True)

    for x in trades:
        t.add_row(
            str(x.id), x.symbol,
            Text(x.setup, style="green" if x.setup == "A" else "yellow"),
            f"₹{x.entry_price:,.0f}", f"₹{x.stop_price:,.0f}", str(x.quantity),
            f"₹{x.initial_risk:,.0f}",
            f"₹{x.exit_price:,.0f}" if x.exit_price else "[dim]open[/dim]",
            f"₹{x.pnl:,.0f}" if x.pnl is not None else "—",
            Text(f"{x.r_multiple:+.2f}", style=_r_style(x.r_multiple))
            if x.r_multiple is not None else "—",
            str(x.days_held) if x.days_held is not None else "—",
            (x.exit_reason or "")[:22],
        )
    console.print(t)

    closed = [x for x in trades if not x.is_open]
    if closed:
        total_r = sum(x.r_multiple for x in closed if x.r_multiple is not None)
        console.print(f"\n[dim]{len(closed)} closed · total "
                      f"{total_r:+.2f}R · {len(trades) - len(closed)} open[/dim]")
    return 0


def _stat_row(t: Table, label: str, s: dict) -> None:
    if not s.get("n"):
        t.add_row(label, "[dim]—[/dim]", "", "", "", "")
        return
    t.add_row(
        label, str(s["n"]), f"{s['win_rate']:.0f}%",
        Text(f"{s['avg_r']:+.2f}R", style=_r_style(s["avg_r"])),
        Text(f"{s['total_r']:+.1f}R", style=_r_style(s["total_r"])),
        str(s.get("profit_factor") or "—"),
    )


def cmd_stats(args) -> int:
    jr = _journal(_ctx(args))
    a = analyse(jr)

    if args.json:
        Path(args.json).write_text(json.dumps(a, indent=2, default=str))
        console.print(f"[dim]Written to {args.json}[/dim]")
        return 0

    console.print()
    console.print(Panel(
        f"[bold]{a['closed_count']}[/bold] closed · [bold]{a['open_count']}[/bold] open",
        title="[bold]Journal[/bold]",
        border_style="green" if a["ready"] else "yellow"))

    for n in a["notes"]:
        console.print(f"[yellow]{n}[/yellow]\n")
    if not a["closed_count"]:
        return 0

    def table(title: str) -> Table:
        t = Table(title=title, title_justify="left", show_header=True,
                  header_style="bold dim", box=None, pad_edge=False)
        for c, j in (("", "left"), ("N", "right"), ("Win", "right"),
                     ("Avg R", "right"), ("Total R", "right"), ("PF", "right")):
            t.add_column(c, justify=j)
        return t

    t = table("Overall")
    _stat_row(t, "All trades", a["overall"])
    console.print(t); console.print()

    t = table("By setup grade — does the B-setup carry its weight?")
    for k in ("A", "B"):
        _stat_row(t, f"{k}-setup", a["by_setup"][k])
    console.print(t); console.print()

    t = table("By Layer 3 signal — which one actually predicts, in YOUR trades")
    for name, sp in a["by_signal"].items():
        mark = "" if sp.get("reliable") else " [dim](low sample)[/dim]"
        _stat_row(t, f"{name} ✓{mark}", sp["yes"])
        _stat_row(t, "  ↳ without", sp["no"])
    console.print(t); console.print()

    t = table("By regime at entry — is the VIX filter helping or costing?")
    for k, s in a.get("by_regime", {}).items():
        _stat_row(t, k, s)
    for k, s in a.get("by_vix_band", {}).items():
        _stat_row(t, f"  {k}", s)
    console.print(t); console.print()

    t = table("By entry location — does buying near the 20 EMA pay?")
    for k, s in a.get("by_entry_location", {}).items():
        _stat_row(t, k, s)
    console.print(t); console.print()

    if a.get("by_rank"):
        t = table("By rank at entry — which ranking mode predicted?")
        for mode, buckets in a["by_rank"].items():
            for bucket, s in buckets.items():
                _stat_row(t, f"{mode}: {bucket.replace('_', '-')}", s)
        console.print(t); console.print()

    if a.get("by_exit_reason"):
        t = table("By exit reason — where the money is made and lost")
        for k, s in a["by_exit_reason"].items():
            _stat_row(t, k, s)
        console.print(t); console.print()

    if a.get("holding_days"):
        h = a["holding_days"]
        console.print(f"[dim]Holding period: median {h['median']}d, "
                      f"avg {h['avg']}d, range {h['min']}-{h['max']}d[/dim]")
    return 0


def register(sub, common) -> None:
    """Attach the journal subcommands to the main parser."""
    j = sub.add_parser("journal", help="record trades and analyse them")
    js = j.add_subparsers(dest="jcmd", required=True)

    a = js.add_parser("add", help="record an entry")
    a.add_argument("symbol")
    a.add_argument("--from-scan", action="store_true",
                   help="capture all entry conditions from today's scan")
    a.add_argument("--screen", default="nifty500")
    a.add_argument("--setup", choices=["A", "B", "a", "b"])
    a.add_argument("--price", type=float, help="actual fill price")
    a.add_argument("--stop", type=float)
    a.add_argument("--quantity", type=int)
    a.add_argument("--date", help="entry date, YYYY-MM-DD (default today)")
    a.add_argument("--notes")
    a.set_defaults(func=cmd_add)

    c = js.add_parser("close", help="record an exit")
    c.add_argument("id", type=int)
    c.add_argument("--price", type=float, required=True)
    c.add_argument("--date")
    c.add_argument("--reason", default="manual",
                   help=f"one of: {', '.join(EXIT_REASONS)}")
    c.add_argument("--notes")
    c.set_defaults(func=cmd_close)

    ls = js.add_parser("list", help="list trades")
    ls.add_argument("--status", choices=["all", "open", "closed"], default="all")
    ls.add_argument("--symbol")
    ls.add_argument("--limit", type=int)
    ls.set_defaults(func=cmd_list)

    st = js.add_parser("stats", help="the analysis the framework prescribes")
    st.add_argument("--json", help="write the raw analysis to this path")
    st.set_defaults(func=cmd_stats)
