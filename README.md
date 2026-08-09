# Market Analyzer

A modular market analysis toolkit for NSE equities.

**Swing Scanner** is the first module: it pulls live data when triggered, runs
every stock through the swing framework's five layers, ranks what survives, and
gives the reasoning behind every check.

**IPO Tracker** is the second: listings under 200 sessions old, where the swing
framework's moving averages do not exist yet, evaluated against the
Recently-Listed Breakout rules — lifecycle state, hard exclusions, the lock-in
calendar, base detection and a breakout trigger. It runs in **shadow mode**: it
records what its rules would have done and marks it forward, without touching
the journal or the open book. Its entry rules have never been validated on this
data, and on free data they cannot be, so the forward record is the only
evidence there is going to be.

Both modules' job is to say no most of the time. So is this tool's.

```bash
.venv/bin/analyzer scan --screen nifty500
.venv/bin/analyzer ipo scan
```

---

## ⚠️ Disclaimer

**This is an experimental personal project. It is not investment advice.**

- Nothing it produces is a buy or sell recommendation. It is a screening tool
  that applies a fixed set of rules and shows its reasoning — the decisions
  remain entirely yours.
- The author is **not** a licensed financial adviser, and this software has not
  been reviewed or endorsed by anyone who is.
- Market data comes from free public endpoints. It may be delayed, incomplete,
  adjusted differently than your broker, or simply wrong. Corporate actions,
  suspensions and index changes may not be reflected.
- The rules encode one particular reading of one trading framework, including
  several judgement calls documented below. Other readings are defensible.
- Past behaviour of any indicator says nothing about future results. **Trading
  carries real risk of loss, including your entire capital.**
- Provided as-is, with no warranty of any kind. You are solely responsible for
  anything you do with it. Verify independently before risking money.

---

## Setup

Two steps — a Python package and a frontend build.

```bash
uv venv --python 3.12 .venv && uv pip install --python .venv/bin/python -e ".[dev]"
npm --prefix frontend install && npm --prefix frontend run build
```

The frontend build writes into `analyzer/web/static/`, which the Python server
hosts directly — there is no second server to run. Skipping it leaves the API
working and the dashboard showing a "frontend not built" page. The CLI does not
need it at all.

Then start the dashboard and create your account:

```bash
.venv/bin/analyzer serve
```

The first account created becomes the administrator. Everything is stored under
`data/` on this machine.

On macOS, add `.[desktop]` to the install to get the menu bar app that starts
and stops that server for you — see [Desktop app](#desktop-app-macos).

## Accounts and profiles

Each account has its own journal, positions, screens and settings. Within an
account, **profiles** let you keep separate configurations — a conservative one
and an aggressive one, say — each with its own data.

Passwords are scrypt-hashed; sessions are server-side and revocable. Manage
accounts from the CLI when you need to:

```bash
analyzer users list
analyzer users add <name>
analyzer users passwd <name>
```

The CLI resolves an account without a password: anyone who can run it already
has read access to `data/`, so a prompt would add friction to scheduled scans
without adding a boundary. Filesystem permissions are the control.

```bash
analyzer --user neeraj --profile aggressive scan --screen nifty500
```

With one account and one profile both flags can be omitted. With several
accounts, `--user` is required and the error lists them.

Settings are editable from the UI per profile. Only an allowlisted set of paths
can be changed, and every change is validated the same way `config.yaml` is —
an override that breaks an invariant is rejected rather than silently skewing
scans.

## Interfaces

**CLI** — a ranked table plus a self-contained HTML report:

```bash
.venv/bin/analyzer scan --screen nifty500 --top 20 --open
```

**Dashboard** — a React app with sidebar navigation across the installed
modules, light and dark themes, an animated funnel showing the universe
narrowing layer by layer, sortable tables, and per-stock drilldown with the full
reasoning behind every check:

```bash
.venv/bin/analyzer serve
```

**Learn** — four tabs inside the dashboard. *How it works* walks the funnel
layer by layer; *Reading a chart* teaches what a bar is, what the three chart
types throw away, how daily bars fold into weekly ones, and what trend, levels,
moving averages and volume look like, ending in a drawn gallery of every
pattern the detector reports — each tile opens the exact test applied, with
your own thresholds substituted, a near miss that fails it, and what the shape
does not establish; *Try it* runs the real evaluator against sliders so you can
watch checks flip; *Glossary* defines every term the interface uses. The
playground calls the engine and the pattern gallery takes its definitions from
`/api/patterns`, so neither can teach what the code used to do.

**Desktop app** (macOS) — a control panel and a menu bar item that start and
stop that server, so the dashboard is a double-click rather than a terminal you
have to leave open. See [Desktop app](#desktop-app-macos).

Other commands:

| Command | What it does |
| --- | --- |
| `analyzer regime` | Layer 0 only — the morning market check, in about a second |
| `analyzer scan --detail` | Full layer-by-layer reasoning printed per stock |
| `analyzer positions` | Where every stop should be today, and which exit triggers have fired |
| `analyzer screens` | List available screens |
| `analyzer journal add SYM --from-scan` | Record an entry, capturing all 23 fields |
| `analyzer journal close ID --price X` | Record an exit |
| `analyzer journal list` | Every trade, open and closed |
| `analyzer journal stats` | The analysis the framework prescribes |
| `analyzer users list/add/passwd` | Manage accounts |
| `analyzer watch` | The unprompted check — stops, exit triggers, and what a fresh scan turned up |
| `analyzer alerts` | What those checks found |
| `analyzer history diff` | What changed since the previous scan |
| `analyzer history performance` | What the scanner's picks did next |
| `analyzer clear-cache` | Drop cached prices and force a fresh pull |

Global flags: `--user` and `--profile` select whose data to act on.

Useful flags: `--no-cache` (bypass the 15-minute price cache), `--json out.json`
(raw result), `--account 2500000` (override sizing capital for one run).

## Desktop app (macOS)

The dashboard needs a server running, and remembering to start one in a
terminal is friction on the way to a five-minute morning check. The desktop app
removes it: a menu bar item that owns the server's lifecycle.

```bash
.venv/bin/analyzer desktop install
```

That builds `~/Applications/Market Analyzer.app`. Double-click it — it takes a
Dock icon, opens its control panel, starts the server and opens the dashboard,
so the one click is the whole interaction.

Two surfaces onto the same state:

**The control panel** — a status light and address at the top, then Start /
Stop / Restart and Open Dashboard, the port, the launch settings, and a live
tail of the server log. Closing it hides it; the app keeps running. Reopen from
the Dock icon, from the menu bar item, or with ⌘, — and if a window every
morning is not wanted once *Open at Login* is on, untick **Show this window at
launch**.

**The menu bar item** — the same actions without leaving what you are doing.
Solid while the server is up, dimmed while it is not.

| Control | |
| --- | --- |
| **Open Dashboard** (⌘O) | Opens the browser; starts the server first if it is down |
| **Start / Stop / Restart Server** | Greyed out while a transition is in flight |
| **Port** | Change it; a running server is restarted onto the new one |
| **Run in Background** | Switch process model — see below |
| **Start the server when this app opens** | On by default |
| **Open the dashboard once the server is up** | On by default |
| **Open at Login** | Launches the app itself at login |
| **Scheduled Checks** | Run `analyzer watch` on a launchd calendar — see [Alerts](#alerts-and-the-check-that-runs-on-its-own) |
| **Check Now** | Run it immediately; the badge updates when it finishes |
| **Recent Alerts** | The last few, with a count beside the icon |
| **Server log** | Tailed in the panel; **Open in Console** for the whole file |
| **Check log** | Output from the scheduled runs |
| **Reveal Data Folder** | Opens `data/` in Finder |

**Two process models.** By default the server is a child of the menu bar app:
quitting the app stops it, and nothing is installed on the machine. Turning on
*Run in Background* moves it to a launchd agent instead, which outlives the app,
restarts itself if it crashes, and comes back after a reboot. The setting is a
toggle either way — switching back removes the agent.

If the app is force-quit or the Mac loses power, the server can be left running.
The next launch finds it through its pid file and adopts it, so Stop still works
rather than leaving an orphan holding the port. A server started some other way
— `analyzer serve` in a terminal — is reported as *Running (started elsewhere)*
with Stop disabled, because a stop request could not reach it.

The bundle is a thin one: an icon, a launcher, and a copy of the framework
interpreter with `Contents/lib` symlinked at the virtualenv. Nothing of the
environment is duplicated, so editing source needs no rebuild — but **moving
the checkout or recreating the virtualenv does**. Rerun
`analyzer desktop install`.

```bash
.venv/bin/analyzer desktop status      # state, URL, process model, log path
.venv/bin/analyzer desktop run         # run the menu bar app without installing
.venv/bin/analyzer desktop uninstall   # remove the bundle and both launch agents
```

Preferences live in `~/Library/Application Support/Market Analyzer/`, logs in
`~/Library/Logs/Market Analyzer/`. Neither is touched by `uninstall`.

## Screens

A screen is a named universe. Four ship with the tool; add your own by dropping
a YAML file into `screens/` or using the dashboard's screen editor.

| Screen | Universe | Liquidity gate |
| --- | --- | --- |
| `nifty500` (default) | Nifty 500 | mcap > ₹5,000 Cr, turnover > ₹10 Cr |
| `nifty200` | Nifty 200 | mcap > ₹5,000 Cr, turnover > ₹5 Cr |
| `nifty50` | Nifty 50 | none |
| `my-watchlist` | Hand-picked symbols | none |

A custom screen looks like this — copy `screens/my-watchlist.yaml`:

```yaml
name: my-momentum
label: My Momentum List
source: symbols          # or "index"
symbols: [MARUTI, TITAN, POLYCAB, VOLTAMP]
overrides:               # any config.yaml subtree can be overridden per screen
  liquidity:
    min_mcap_cr: 0
    min_turnover_cr: 0
```

Symbols are plain NSE tickers. They do not have to be in any index — sector
lookup falls back to NSE's 750-name total-market list.

## Ranking — which setups get the slots

The framework defines what qualifies and says nothing about how to choose among
survivors. A Nifty 500 scan typically leaves ~140 qualifying setups for 5
positions, so this rule drives most of the outcome.

Four modes, set by `ranking.mode`:

| Mode | What it orders by |
| --- | --- |
| `points` (default) | The 20-point scorecard below |
| `composite` | 45% relative strength, 30% entry location, 25% confirmation, continuous 0–100 |
| `quality` | The framework-quality score — how cleanly a setup passes |
| `rs` | Pure relative strength |

### The points scorecard — 20 points across five components

| Component | Max | What earns more |
| --- | --- | --- |
| RS | 5 | Higher RS vs Nifty 3M (>15% → 5, down to 0–2% → 1) |
| Location | 4 | Closer to the 20 EMA (0–3% → 4, down to 6–8% → 1) |
| Structure | 3 | Wide clean stack → 3, thin stack → 2, recovering → 1 |
| Momentum | 5 | RSI 2 (50–60 ideal) + ADX 2 (>25 with DI gap >5) + MACD 1 |
| Volume | 3 | 2×+ average → 3, down to below average → 0 |

Tiers: **16–20 top tier · 12–15 strong · 8–11 acceptable · below 8 skip.**

Two rules sit above the score:

- **A-setups outrank B-setups regardless of score.** Layer 4 classification is a
  hard gate — an A scoring 12 ranks above a B scoring 15, because the score
  ranks *within* a tier, not across it. Disable with
  `ranking.a_setups_outrank_b: false`.
- **Tiebreakers**, in order: higher RS → lower EMA band → higher ADX → larger
  market cap.

The bands are deliberately coarse so a score can be reproduced by hand from a
journal row, which is what makes it auditable.

### Three things to know about it

Measured on a live Nifty 500 scan of 138 setups:

- **RS saturates.** 50 setups scored the full 5/5, spanning +15.3% to +103.7%
  actual RS. Tiebreaker #1 is "higher RS wins", so this largely self-corrects —
  but only inside a tie group.
- **Volume is the noisiest input.** Scored one session earlier, the volume
  component would differ for **49%** of setups, averaging 0.84 of its 3 points.
  It carries 15% of the score, so day-to-day ordering moves more than the
  underlying setups do.
- **Resolution is coarse**: 13 distinct scores across 138 setups, with 22
  sharing the most common value. Below the top tier the tiebreakers, not the
  score, do most of the ordering.

None of that makes it wrong — the tiebreakers are part of the system and they
resolve it. But `composite` is continuous and does not saturate, which is why
both ship.

**Every mode is recorded on every setup and written to the journal at entry**,
so once you have closed trades, `journal stats` reports how each mode's
top-ranked trades actually performed. That is what settles the question — not
this README.

## Journal

The framework's own answer to most open questions: record every trade, then
change rules from evidence. SQLite, one row per trade.

```bash
analyzer journal add SAREGAMA --from-scan     # captures all 23 fields
analyzer journal close 1 --price 612 --reason "3x ATR target"
analyzer journal stats
```

Logging from a scan captures every field the document lists — RS, EMA band,
RSI, ADX, ±DI, MACD line and histogram, volume ratio, EMA stack, VIX and regime
at entry — plus the rank each mode gave it. Logging manually leaves those empty,
and such a trade cannot contribute to the signal analysis.

`journal stats` reports win rate and average R by setup grade, which Layer 3
signal actually predicted in *your* trades, whether the VIX filter helped or
cost, whether entry location paid, which ranking mode predicted, and results by
exit reason. Every number carries its sample size, and the analysis says plainly
when there is too little data to conclude anything — under 10 closed trades it
is noise, and under 20 any split is directional at best.

With `journal.use_as_positions: true` (the default) open trades feed Layers 5A,
5B and 5E directly and `positions.json` is ignored.

## One check away

The funnel is pass/fail, so a stock that missed on relative strength by 0.3
points and one that missed by 30 are both simply eliminated. The first belongs
on a watchlist; the second does not.

A **near miss** is a name where exactly one failing check stands between it and
a B-setup — verified by re-running the classification with that check treated
as passing, not by counting failures, because the Layer 3 two-of-three rule and
the soft-condition limit interact. Every scan lists them nearest first, with
the reading now and what would clear it:

```
POWERINDIA  Relative strength   -0.59%   0.30   Stock must outperform Nifty over 63 sessions
ALKEM       EMA band            -0.15%   0.31   Price must recover to the 20 EMA at ₹5,628.65
HCLTECH     Price above 200 DMA  ₹1,356  0.57   Price must reclaim the 200 DMA at ₹1,372.19
```

The gap is the shortfall in units of **one ordinary session's move for that
check**, which is the only way a gap in RS points and a gap in ADX points can
be ordered against each other. A name at 0.30 is about a third of a normal
session from clearing. MACD deliberately has no gap: its histogram is in price
units, so the distance to zero scales with the share price and would sort the
list by price rather than by closeness.

Being one check away is common — roughly a third of the eliminated pile — so
`near_miss.max_distance` cuts it to the genuinely close. **It relaxes nothing:**
these stay eliminated, Layer 5 never sees them, and none is ever sized or
ranked beside a real setup.

Near misses are archived with each scan, which is what lets the next one say
*this name was one check away and that check has now cleared*.

## Alerts, and the check that runs on its own

Everything else here answers a question when asked. That leaves one gap: a stop
hit on Tuesday is seen on Thursday if Thursday is when you next look, and of
everything this tool computes, that is the only one where being late costs
money rather than opportunity.

```bash
analyzer watch          # review the book, scan, report what changed
analyzer alerts         # what the last checks found
```

`watch` reviews every open position against the stop ladder and the five exit
triggers, runs a scan, archives it, and compares it with the previous one. On
macOS the desktop app can run it on a launchd calendar — **Scheduled Checks**
in the menu, twice a day by default. Alerts show up in the menu bar with a
badge, in the Watchlist view, and in Notification Centre.

The level bar is deliberately high, because a channel's value is set by how
often it is wrong — one that fires daily is muted within a week, and after that
a real alert arrives looking exactly like the noise it is buried in.

| Level | What earns it |
| --- | --- |
| **critical** | The framework says exit, or the stop is already behind price |
| **warning** | Trim, tighten, or the regime turned |
| **info** | A setup appeared, or a watchlist name upgraded — off by default |

Nothing fires twice. An exit trigger does not un-fire, so an alert is keyed on
what would have to change for it to be genuinely new: a stop that has ratcheted
to a new level says so again, the same stop on the same position does not, and
a stop already hit keeps one alert forever. New B-setups never alert at all —
there are a handful most sessions. Nothing opportunistic fires while the regime
forbids new entries.

## Scan history

Every completed scan is archived, and every A and B setup it named is measured
forward at 5, 10 and 20 sessions — whether or not it was traded.

```bash
analyzer history list                  # archived scans, newest first
analyzer history diff                  # new, dropped, held, upgraded B → A
analyzer history streaks               # names that keep qualifying
analyzer history regime                # Layer 0 over time
analyzer history performance           # what the picks did next
analyzer history mark                  # fill in returns that are now due
```

Scans are keyed on the **bar date** they evaluated, not the clock, so running
the scanner three times over one close is one observation rather than three.

Three things fall out of keeping them. **Diffs**: a name in its fourth
consecutive session as an A-setup is a different proposition from one that
qualified this morning, and no single scan can say which it is. **A regime
timeline**: Layer 0 gates everything below it, so a run of empty scans is
usually the regime and not a fault — but only a series shows that.

And **shadow performance**, which is the reason the rest exists. `journal
stats` answers the same questions from real trades, but a few trades a month
will not reach a readable sample for years. The scanner names a handful of
setups every session and each one already carries its position under *all four*
ranking modes, so marking them forward settles which ranking predicts — and
whether the A/B gate and the quality score predict — in months rather than
decades. It also measures the setups Layer 5 *blocked*, which is a control
group no trade journal can ever contain.

It is not a backtest. A shadow setup is measured from the scan bar's close with
the stop that scan proposed and held for a fixed number of sessions: no entry
zone, no trailing stop, no discretion. That makes it a fair comparison
**between** setups and a poor estimate of what the strategy returns. Both the
raw return and the R multiple are reported, because they answer different
questions — the return is about the names chosen, the R multiple is about the
trades they imply, and a stop touched inside the horizon settles at −1R however
the price ended up.

Set `history.enabled: false` to switch the whole thing off, or pass
`--no-history` to a single scan.

## Positions

If you prefer not to use the journal, set `journal.use_as_positions: false` and
keep `positions.json` current instead:

```json
{"positions": [
  {"symbol": "POLYCAB", "setup": "A", "entry_date": "2026-07-28",
   "entry_price": 6800, "stop_price": 6450, "quantity": 28}
]}
```

Sector is filled in automatically. With this in place the scanner enforces
5A (position count vs the regime cap), 5B (max 2 per sector), and 5E (total open
risk), and marks a setup **blocked** rather than tradeable when one fails.

## Stops and exits

Layers 0–5 decide what to buy. The framework's STOPS AND EXITS section covers
everything after the fill, and `analyzer positions` — or the Positions view —
applies it to the open book:

```
Symbol      Set  Qty   Entry    Last  P&L      R   MFE    Stop  Stage      Do
AUROPHARMA  A      1  ₹1,589  ₹1,658  ₹69  +0.88  1.8×  ₹1,589  breakeven  hold
```

**The stop ladder.** Three rungs, each with the rule that produced it:

| Rung | When | Level |
| --- | --- | --- |
| Initial | on the fill | entry − 2× ATR |
| Breakeven | 1× ATR of profit | the entry price |
| Trailing | 2× ATR of profit | 1× ATR below the most recent swing low |

**The five triggers**, each reported whether or not it fired — a checklist that
lists only what fired cannot tell you what was checked. 3× ATR target (take
half off), RSI above 75 (trim), results while you hold (exit before the prior
close), 20 EMA crossing below the 50 SMA (exit in full), and the regime turning
to No New Longs (tighten everything, add nothing). Each carries the matching
`exit_reason`, so closing from the review feeds the journal's exit analysis
with the trigger that actually fired.

**Nothing is stored.** Every level is replayed from the bars since entry each
time it is asked for. A saved stop would be a second copy of something the
price history already determines, and the two would disagree the first time an
entry price or date was corrected. Replaying also puts the ratchet on the path
the trade actually took, and dates a stop-out to the session whose low reached
it rather than to the day someone happened to look.

Open risk is then reported twice: at the entry stops, and at the managed ones.
The difference is the part of the Layer 5E budget the trades have handed back.

## How it reads the framework

Every threshold lives in `config.yaml` — nothing that affects a pass/fail
decision is hard-coded. Ten places needed a judgement call, and each is
configurable rather than silently decided:

**1. Nifty above a flat or falling 50 DMA with calm VIX.** The regime table
specifies Full Risk for "above a *rising* 50 DMA + VIX below 15" but does not
cover a flat or falling MA with a calm VIX. Step 1 of the document resolves it
— "50 DMA slope is flat/falling → market structure is weak, reduce risk" — so
that case maps to **Half Risk**. The regime reasoning always names the rule that
fired.

**2. Price below the 20 EMA.** Check 2B's table only scores price *above* the
20 EMA, and only hard-eliminates above 8%. A stock that has pulled back below
its 20 EMA isn't addressed either way. Default is the strict reading —
`structure.band_min: 0.0`, so price under the 20 EMA is a hard eliminate: the
short-term trend anchor is gone and the entry location the framework wants no
longer exists. Set it negative (e.g. `-4.0`) to allow pullbacks that far below,
capped at B and flagged.

**3. How many conditions a B-setup may have soft.** The B-setup checklist is
satisfied by "two of three Layer 3 signals" plus an "intact OR recovering"
stack — but the closing bullet describes a B as "**one** specific condition is
failing but everything else is aligned". Those readings disagree. Default is the
literal checklist (`classification.max_soft_conditions_for_B: 0`, no limit);
set it to `1` for the strict reading. Either way each stock reports how many
conditions sit short of a full pass, in the `Soft` column.

**4. Regime sizing.** The VIX table calls Half Risk *"B-setups only, half
position sizes"*. `regime.caps.*.size_multiplier` delivers the sizing half —
an A-setup on a Half Risk day is sized at 1.0% × 0.5 = 0.5%, exactly a Full
Risk B-setup. Capping only the aggregate would let a lone A-setup still take
full size. The literal "B-setups only" reading — refusing the stronger setup
while accepting the weaker one — is available via
`regime.half_risk_rejects_a_setups`, default `false`, since it reads as a
sizing instruction rather than a screening one.

**5. RSI 40–45.** The framework marks this band *"✓ — only if other signals
strong"*. That depends on ADX and MACD, which the RSI check cannot see in
isolation, so it is settled after all three run. "Strong" is read as both at a
full pass. On a live Nifty 500 scan, of 53 stocks in the band, 47 had ADX
failing anyway — the strict-versus-loose reading separates only 3 names.

**6. Holding a name already.** The framework never says what to do when a
setup you already own qualifies again. Treating it as a hard block is the
obvious reading and the wrong one: the risk budget is per *name*, so a partial
position leaves headroom. Layer 5F now reports how much of that name's budget
is committed and how many more shares fit inside the same allocation. It only
blocks once the budget is spent.

**7. Entry as a zone, not a price.** A single entry price is just the last
close — a snapshot, not a rule. Check 2B already defines a band above the 20
EMA, so that band *is* the tradeable range: from the 20 EMA up to 6% for an
A-setup, 8% for a B. Where you buy inside it sets your reward:risk, which the
exit ladder then makes explicit.

**8. What counts as "moving in your favour".** The stop moves to breakeven once
the trade is 1× ATR up, but with daily bars that is either the session high or
the close. Default `exits.milestone_basis: high` — the literal reading, since
the trade did reach it and you could have acted. `close` only counts finished
sessions, so the stop stays put through a wick.

The entry bar is excluded from this either way, and that is not a preference.
A scan is end-of-day, so most of the entry day's range printed *before* the
fill; counting it moved a live position to a breakeven stop on day one and then
reported a stop-out on the next day's wick, while the stock closed 4% up. The
same bar is already exempt from the stop-hit test for the same reason — a fill
price says nothing about where in that day's range you got in.

**9. Which ATR the milestones are measured in.** The document says "1× ATR"
without saying whether that is the ATR the stop was set from or today's.
Default `exits.atr_basis: entry`: the stop sits 2× that ATR below entry, so 1R
is fixed and a milestone crossed today stays crossed. Measuring in a moving ATR
lets the same unchanged price cross a milestone one day and fall back the next,
which makes "shift the stop to breakeven" a reversible instruction. Trades
logged by hand carry no ATR at entry, so those fall back to today's and say so.

**10. A trail that would loosen the stop.** The trail follows the *most recent*
swing low, and in a pullback that can print below where the stop already sits.
The document only ever describes the stop moving up. Default
`exits.stop_never_loosens: true` — the stop is the running maximum of the rule.
A trailing stop that can widen is not a stop.

### Extensions beyond the document

Three checks the framework does not specify. Each is configurable, and the
first can be switched off entirely for pure framework behaviour.

**1Q — RS quality (`relative_strength.spike_filter`).** Layer 1 compares two
endpoints and cannot tell a steady climb from twelve flat weeks plus one news
gap. This removes the best 5-session block and re-checks whether the stock
would still pass Layer 1 without it.

It requires **two** conditions. Returns are lumpy by nature — dropping the best
5 of 63 sessions drags most stocks negative, so on a live Nifty 500 scan the
return test alone flagged 62% of setups. Requiring the block to also trade on
≥2× average volume separates a news event from an ordinary good week, and
brings that to 30%.

**This is off by default (`action: off`) — shipped behaviour is pure
framework.** Every other
check in the framework tests *current state*; this one tests *provenance*, and
provenance should not override clean current state. Measured on a live scan,
`eliminate` removed 40 names that passed every framework check — but 38 already
carried a soft condition the framework had flagged on its own, so the rule was
mostly redundant, and the other 2 were clean setups with +DI leading strongly
and a positive MACD histogram. A gap on real news followed by constructive
holding is a textbook swing setup, not a reason to eliminate.

`flag` caps the setup at B and states the reason, which is the framework's own
idiom for "something is off here"; `eliminate` treats it as a Layer 1 failure.
Both are available, but neither is on unless you turn it on.

**Fragile checks.** The framework's tables are pass/fail, so RSI 45.03 and RSI
58 both read as a clean tick. They are not the same bet. Any check clearing its
threshold by less than a small tolerance (2 points for RSI and ADX, 0.5% for
the EMA band) records the margin, says so in its reasoning, and raises a
"passing narrowly" warning.

**ADX trajectory.** The framework tests the ADX *level* only. A high ADX that
is rolling over is a trend running out. The ADX check now reports whether it is
rising or falling and from what. This is context — it does not change pass/fail.

### Chart patterns

A stock's detail screen lists the shapes on its recent daily and weekly bars.
Two kinds, and the difference matters:

**Candle and range shapes**, read from a handful of bars — bullish engulfing,
hammer, piercing line, morning star, three white soldiers, harami, inside bar
and its breakout, narrow range, a 20-session range breakout and a new 52-week
high.

**Base structures**, spanning weeks or months and built from turning points
rather than from one bar's four prices — double bottom, triple bottom, inverse
head and shoulders, cup and handle. None of these exists until a specific level
is cleared, so each is reported on the bar whose close *crosses* that level and
not on the ones that follow: a structure is one event, and a base that broke
out a month ago is history. On a live Nifty 200 they run from 7% of names (cup
and handle) down to 1% (inverse head and shoulders).

Weekly bars are resampled from the daily series rather than fetched, and a
shape on a bar that is still trading — today mid-session, or any week before
Friday closes — is marked unconfirmed.

**None of it is an input.** No check reads a pattern, none of it reaches the
quality score, the ranking, Layer 5 or a position size; the section exists
because a chart is easier to read described than reconstructed from twelve
numbers. These are the conventional definitions, not thresholds measured
against outcomes the way the framework's have been, and an uncalibrated signal
that quietly nudged a grade is precisely what a one-failure-eliminates funnel
exists to keep out. Everything is configurable under `patterns:`, and
`patterns.enabled: false` removes the section without changing a single scan
result.

Only bullish shapes are detected. A bearish pattern on a name that has already
cleared six layers of trend and momentum checks is a contradiction this screen
has no honest way to resolve.

### Check states

| State | Meaning |
| --- | --- |
| `✓` PASS | Full tick — counts toward an A-setup |
| `~` PARTIAL | The framework's "✓ but caps at B" cases |
| `✗` FAIL | Not met, but not disqualifying on its own |
| `✗✗` HARD_FAIL | The framework's "hard eliminated" cases — stops immediately |

### The quality score

A 0–100 weighted composite measuring **how cleanly a setup passes** — not which
one to take. It never overrides a framework pass/fail. Weights live in
`config.yaml` under `scoring.weights` and must sum to 100.

Three different numbers get called "score" in a tool like this, so they are
named apart:

| Name | What it is |
| --- | --- |
| `quality_score` | 0–100, how cleanly a setup passes the framework |
| `rank_value` | the active ranking mode's value (0–20 for `points`) |
| `Check.score` | one check's contribution to the quality score |

### Mid-session scans

The framework requires volume "confirmed at end of session", so during market
hours no stock can be a confirmed A-setup. Rather than silently downgrading
them, a stock meeting every other A condition is marked **`B*` / "A pending
close"** and sorted to the top. Re-run after 15:30 IST to confirm.

## Data

| What | Source |
| --- | --- |
| OHLCV, Nifty 50 (`^NSEI`), India VIX (`^INDIAVIX`) | Yahoo Finance chart API |
| Market cap, next earnings date | Yahoo Finance quote API |
| Index constituents, sector classification | NSE published CSVs |
| Listing dates, settlement series | NSE `EQUITY_L.csv` register |
| Delivery %, traded value | NSE `sec_bhavdata_full` daily files |
| IPO issue price | Chittorgarh, or entered by hand |

No API keys. Yahoo blocks Python's default TLS fingerprint, so requests go
through `curl_cffi` with a browser impersonation profile.

Prices are back-adjusted for splits and dividends before any indicator runs —
an unadjusted split gap would corrupt every moving average and the ATR.

Two degradations are handled explicitly rather than silently: if the Yahoo quote
endpoint refuses the request, market cap falls back to index-membership cap
tiers and the scan warns that Layer 5C is unverified; if NSE is unreachable, a
cached constituent list is used and flagged as stale.

**Earnings dates are best-effort.** Yahoo's dates are not always accurate for
NSE names. Layer 5C is a safety net — confirm on the exchange site before
entering.

**Five of the IPO module's inputs have no free source.** Issue price, price
band, free float, promoter pledge and the share count attached to each lock-in
expiry come from the RHP and quarterly filings. The module treats a missing
input as a rejection rather than a pass — so out of the box most of the cohort
is blocked, and the scan says exactly which field blocked what. Supply them per
symbol (`analyzer ipo facts set`, or the stock's card in the dashboard) and
each one unblocks the rules that need it. Every value records where it came
from, and hand-entered figures are never overwritten by a scrape.

Daily NSE files never change once published, so they are cached permanently. A
first IPO scan fetches about seventy of them; after that the daily cost is one.

## Tests

```bash
.venv/bin/python -m pytest tests/ -q
```

352 tests cover all eleven branches of the regime table, every layer check
boundary, all five Layer 5 constraints, and the framework's own worked sizing
example (₹10L account, 1% risk, ₹1,000 entry, ₹30 ATR → 166 shares). Indicators
are validated against the `ta` package and an independent textbook Wilder loop.
The extensions, the ranking engine and the journal analytics have their own
tests, including the lumpiness control and a check that the ranking separates
two names the quality score cannot. Auth has its own suite covering password
hashing, session expiry, cross-account profile isolation, path traversal in
profile names, and the settings allowlist. The IPO module has its own suite
covering every lifecycle boundary, the three behaviours of the missing-data
policy, the corrections to the specification's defects — including the one that
would otherwise make a signal impossible — the exit hierarchy's ordering, and
the kill switches.

## Layout

The split is deliberate: **`core/` knows nothing about swing trading.** Anything
a second analysis module would also need lives there, so adding one does not
mean forking the data layer.

```
config.yaml            every threshold, per-layer
positions.json         open positions — feeds 5A, 5B, 5E
screens/               one YAML per screen
analyzer/
  cli.py               command line
  auth/                accounts, profiles, sessions (stdlib scrypt)
  core/                shared infrastructure — no strategy logic
    config.py          config + screen loading
    context.py         per-profile settings and data paths
    cli_context.py     resolving --user/--profile for command-line runs
    datafeed.py        Yahoo client, caching, split adjustment
    universe.py        NSE constituent lists, sectors, cap tiers
    indicators.py      EMA/SMA/RSI/ADX/DI/MACD/ATR (Wilder smoothing)
    patterns.py        candle and range shapes, daily and weekly — description
                       only, never an input to a decision
  swing/               the swing trading module
    regime.py          Layer 0
    evaluate.py        Layers 1-4 + the quality score
    ranking.py         which setups get the slots
    risk.py            Layer 5
    exits.py           stops, trails and the five exit triggers
    scanner.py         orchestration
    report.py          self-contained HTML
  alerts/              what is worth interrupting for — not swing-specific
    rules.py           turns a review and a scan diff into alerts
    store.py           the alert log, and the dedupe behind it
    notify.py          macOS notification delivery
  journal/             trade log — not swing-specific
    store.py           SQLite storage
    analytics.py       the analysis the framework prescribes
    cli.py             journal subcommands
  history/             the scan archive — also not swing-specific
    store.py           SQLite storage for scans, setups and forward marks
    track.py           marking setups forward once the sessions print
    compare.py         diffs between scans, streaks, the regime timeline
    analytics.py       what the picks did next, in aggregate
  web/                 API + built frontend; a module registry drives the nav
  desktop/             macOS menu bar app — the server's lifecycle, nothing else
    settings.py        port, process model, launch behaviour
    supervisor.py      start/stop/restart as a child process or a launchd job
    launchagent.py     the plists behind background mode and start-at-login
    menubar.py         the status item, and the state both surfaces read
    panel.py           the control panel window
    icons.py           the artwork, drawn from the same mark as the favicon
    bundle.py          assembles Analyzer.app
frontend/              React + Vite source for the dashboard
data/                  accounts, and one directory per profile (gitignored)
reports/               generated HTML reports
```

## Adding another module

Three things, and none of them touch the shell:

1. **Logic** — a new package under `analyzer/`, using `core/` for data,
   indicators and universe.
2. **Navigation** — one entry in the registry in `web/app.py`:

   ```python
   MODULES = [{"id": "scan", "label": "Swing Scanner", "icon": "◎",
               "group": "Trade", "description": "..."}]
   ```

3. **View** — one component under `frontend/src/views/`, rendered from the
   switch in `App.tsx`, plus its own API routes.

Routing, navigation and the shared table/modal/tooltip helpers need no changes.
`PLANNED_MODULES` renders greyed-out "soon" entries for work that is announced
but not built; it is empty now that IPO Tracker has shipped.

IPO Tracker is the worked example. It added `core/nsedata.py` — shared, because
listing dates and delivery data are not swing-specific — and everything else
under `analyzer/ipo/`. It reuses the data feed, indicators, universe, auth,
profile context and the whole UI kit unchanged.

The journal is module-agnostic on purpose: any module that produces entries can
record them and be measured by the same R-multiple analytics.

## Scope

Screening, ranking, sizing, position management and journalling. It does not
place orders, and it does not watch the market: stop levels and exit triggers
are computed when you ask for them, from end-of-day bars. Where the stop should
be is the tool's answer; putting that order in with your broker, and amending it
as the trail moves, is yours.
