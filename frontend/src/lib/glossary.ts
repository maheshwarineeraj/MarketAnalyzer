/* Every term the interface shows, in one place.
 *
 * Most of these are framework terms with a precise meaning that a column
 * header alone ("Soft", "1R", "Band %") cannot carry. Keys are matched
 * case-insensitively. */

export const GLOSSARY: Record<string, string> = {
  // --- scanner ---
  "#": "Rank across all surviving setups under the active ranking mode. Blocked setups sort last.",
  symbol: "NSE ticker.",
  set: "Setup grade from Layer 4. A = every check at a full pass; B = at least two of three momentum signals with something short of a full pass. A takes full position size, B half.",
  points: "The 20-point ranking scorecard: relative strength 5 + entry location 4 + trend structure 3 + momentum 5 + volume 3. Ranks setups against each other; it never overrides a framework pass or fail.",
  rank: "The active ranking mode's value. Higher is better.",
  tier: "Points band. 16–20 top tier, 12–15 strong, 8–11 acceptable, below 8 weak across too many dimensions.",
  "rs %": "Relative strength (Layer 1): the stock's 3-month return minus Nifty 50's over the same window. Must be positive or the stock is eliminated — the framework's core thesis is to trade only what is already outperforming.",
  "band %": "Distance of price above the 20 EMA (Layer 2B). 0–3% is the ideal entry zone, 3–6% acceptable, 6–8% caps the setup at B, above 8% is chasing and eliminates.",
  rsi: "Relative Strength Index, 14-period Wilder (Layer 3A). 45–65 is the healthy zone; above 70 is overbought and eliminates; below 40 means no momentum.",
  adx: "Average Directional Index, 14-period Wilder (Layer 3B). Measures trend STRENGTH, not direction — direction comes from +DI versus −DI. Above 20 means a trend exists, above 25 is strong.",
  "macd h": "MACD histogram (12,26,9) — the gap between the MACD line and its signal. Positive and expanding means momentum is building; negative means it is fading even if the line is still positive.",
  soft: "How many checks sit short of a full pass — the distance from an A-setup. 0 means everything is clean.",
  quality: "0–100 measure of how cleanly a setup passes. Deliberately NOT the ranking: it saturates at 15% RS, so it cannot separate a +15% name from a +100% one.",
  price: "Last traded price. Mid-session this is a live, unconfirmed bar.",
  cap: "Market-cap tier. India classifies by RANK — top 100 large, 101-250 mid, beyond 250 small — so a large-sounding company can still be a small cap. Below ₹10,000 Cr the position size is shaved for gap risk.",
  sector: "NSE industry classification. Layer 5B caps you at 2 open positions per sector.",
  status: "Whether Layer 5 permits the trade right now. 'Blocked' names the specific constraint.",
  "eliminated by": "The single check that stopped this stock. The framework is a funnel: one failure ends it regardless of everything else.",
  stage: "How far the symbol got before it dropped out — a data problem (fetch, history, indicators) or the liquidity gate. Nothing here reached a layer.",

  // --- scan counts ---
  "a-setups": "Setups where every check is a full pass. These take full position size.",
  "b-setups": "Setups carrying at least one condition short of a full pass. Half position size, and each names the exact condition to watch.",
  tradeable: "Setups Layer 5 permits you to enter right now. The rest are real setups blocked by a portfolio constraint, not by the stock.",
  "one check away": "Eliminated names where exactly one failing check stands between them and a B-setup. Not tradeable — a watchlist.",
  eliminated: "Stocks that failed at least one check. Most of the universe lands here on any given day; that is the funnel working.",
  "not evaluated": "Stocks no layer ever saw — no price history, a bad indicator run, or the liquidity gate.",

  // --- near misses ---
  "blocking check": "The one check standing between this name and a B-setup.",
  now: "What the blocking check reads today.",
  gap: "Distance from the threshold, in units of one ordinary session's move for that check — 0.30 is roughly a third of a normal session away.",
  "what would clear it": "The exact reading that would turn this into a setup. Not 'price went up' — the specific level.",

  // --- regime ---
  "max positions": "Most open positions the current regime allows. Full Risk 5, Half Risk 3, No New Longs 0.",
  "max total risk": "Ceiling on summed risk across open positions, as a % of account (Layer 5E).",
  "size multiplier": "Scales per-trade risk by regime. ×1 in Full Risk, ×0.5 in Half Risk — the framework calls for half position sizes when VIX is elevated, which an aggregate cap alone would not deliver.",
  open: "Open positions right now, against the regime cap.",
  "open risk": "Summed rupee risk across open positions, against the regime ceiling.",

  // --- sizing ---
  entry: "Proposed entry — the last close. Replace with your actual fill when logging.",
  stop: "2× ATR below entry. Placed immediately on fill, no exceptions.",
  quantity: "Position size from (account × risk%) ÷ (entry − stop). Sized by risk, never conviction.",
  capital: "Rupees deployed — entry × quantity. Not the same as what you are risking.",
  "at risk": "Rupees actually at risk if the stop is hit. This is the 1R unit for the trade.",
  breakeven: "Price at which the trade is up 1× ATR; the framework moves the stop to entry here.",
  "3× atr target": "First profit target. The framework takes half off and trails the rest.",

  // --- open positions ---
  last: "Most recent close for the symbol.",
  "last close": "Most recent completed session's close. Mid-session it is still yesterday's number.",
  mfe: "Maximum favourable excursion — the furthest the trade has gone in your favour, in ATRs. This is what moves the stop up the ladder.",
  mae: "Maximum adverse excursion — the furthest the trade went against you before recovering.",
  "best excursion": "The highest the position has reached since entry, in ATRs from your fill. The stop ladder is driven by this, not by the current price.",
  "stop stage": "Which rung of the ladder the stop is on: initial (2× ATR below entry), breakeven, or trailing below swing lows.",
  do: "What the exit rules say to do today — hold, tighten, trim or exit.",
  triggered: "Which of the five exit triggers fired on the last close. Blank means none did.",
  "open p&l": "Unrealised profit or loss on the open book, at the last close.",
  "still at risk": "Rupees you would lose from here if every open stop were hit. Falls below what you put up at entry as stops ratchet.",
  "locked in": "Rupees the stops now guarantee, from positions whose stop sits above entry. This can no longer be given back.",
  "stops moved": "Open positions whose stop has climbed off its initial level.",
  "days held": "Calendar days since entry.",
  rung: "One step of the stop ladder. All three are shown so the level you are given can be checked rather than just obeyed.",
  level: "Where this rung puts the stop. Blank means the trade has not reached it yet.",

  // --- journal ---
  "1r": "One unit of risk — entry minus stop, times quantity. Every result is measured in multiples of this.",
  r: "R multiple — profit divided by initial risk. The only measure comparable across trades of different size: +2R means twice what you risked, whatever the position size.",
  "p&l": "Profit or loss in rupees.",
  days: "Calendar days held.",
  reason: "Which exit trigger fired.",
  qty: "Shares held.",
  exit: "Exit price. Blank while the trade is open.",
  "upgrade trigger": "For B-setups, the exact condition that must repair before adding the second half. Not 'price went up' — the specific signal that was failing.",
  setup: "Grade from Layer 4 — A or B. A takes full position size, B half.",
  "entry date": "Session the position was opened. The entry bar itself contributes no favourable excursion, so milestones are measured from the day after.",
  "entry price": "Your actual fill. Everything downstream — 1R, the stop ladder, every R multiple — is measured from this, so correct it if the fill differed.",
  "stop price": "Where the position is closed if it goes wrong. Must sit below entry; the distance from entry is 1R.",
  "exit price": "Price the position was closed at.",
  "exit date": "Session the position was closed. Defaults to the last completed session.",
  notes: "Why you took it. Free text — the one field the analysis cannot reconstruct later.",
  closed: "Trades with an exit recorded. The framework asks for 10+ before reading the analysis and 20+ before changing a rule.",
  "best / worst": "Largest winning and losing R multiple closed so far. If one trade carries the average, this is where it shows.",

  // --- conditions captured at entry ---
  "rs at entry": "Relative strength against Nifty on the day you entered. Kept so closed trades can settle whether stronger names actually did better.",
  "ema band": "How far above the 20 EMA you bought, as a percentage. The entry-location question the framework keeps asking.",
  "+di": "Positive Directional Indicator — the share of directional movement that was upward. Above −DI means buyers are in control.",
  "−di": "Negative Directional Indicator. ADX gives trend strength; the +DI/−DI ordering is what gives it direction.",
  "macd line": "The 12/26 EMA difference. Positive means the shorter average is above the longer one.",
  "macd hist": "MACD line minus its 9-period signal. Positive and expanding is momentum building.",
  "volume vs avg": "Entry-day volume against its 20-session average. 2× or more is conviction behind the move.",
  "ema stack": "Whether 20 > 50 > 200 held at entry, and how widely. A wide stack means the trend has been building longer.",
  vix: "India VIX at entry — expected volatility. Layer 0 sizes the whole book off this.",
  regime: "The Layer 0 state at the time: Full Risk, Half Risk or No New Longs.",

  // --- analytics ---
  n: "Closed trades in this group. Below 10 the figures are noise; below 20 treat any split as directional at best.",
  win: "Share closed at a profit. On its own it says little — 40% with large winners beats 70% with small ones.",
  "avg r": "Average R multiple. Positive means the group made money relative to risk taken.",
  "total r": "Summed R across the group.",
  pf: "Profit factor — gross profit ÷ gross loss. Above 1 is profitable; 2 means two rupees made per one lost.",
  "win rate": "Share of closed trades that made money.",
  "profit factor": "Gross profit divided by gross loss. Above 1 is profitable.",

  // --- history + shadow tracking ---
  "bar date": "The session the scan evaluated, not the clock time it ran. Scanning one close three times is one row, not three.",
  screen: "Which named universe was scanned.",
  a: "A-setups the scan named.",
  b: "B-setups the scan named.",
  scanned: "Symbols the scan actually evaluated, after the liquidity gate.",
  "ranked by": "Which ranking mode ordered that scan's setups.",
  "scans archived": "Completed scans on record. Every scan archives itself.",
  "setups tracked": "A and B setups the archive is marking forward, traded or not.",
  "forward marks": "Setup-and-horizon pairs measured so far. One setup contributes several as its horizons print.",
  "awaiting sessions": "Setups too recent to measure — marked once enough sessions have printed.",
  close: "The scan bar's close, which is what forward returns are measured from.",
  moved: "Places gained or lost in the ranking since the previous scan.",
  run: "Consecutive scans this name has qualified in, counting back from the newest.",
  seen: "Scans it appeared in, out of scans archived. A gap means it dropped out and came back.",
  grades: "Its grade in each appearance, oldest to newest. B→A is a name repairing itself.",
  since: "First scan that named it.",
  "setups marked": "Setups with a forward return at this horizon.",
  "went up": "Share that finished the horizon above the scan bar's close.",
  "average return": "Mean percentage move over the horizon.",
  median: "Middle result. Far from the average means a few outliers are carrying it.",
  "average r": "Mean result in units of the stop that scan proposed.",
  "stopped out": "Share whose stop was touched inside the horizon. Those settle at −1R.",
  up: "Share that finished the horizon higher.",
  avg: "Mean percentage move over the horizon.",
  stopped: "Share whose stop was touched inside the horizon.",
  mode: "The ranking mode being judged. All four rank the same pool, so only the spread within each is comparable.",
  "top 10": "Average return of the setups this mode ranked 1-10.",
  "beyond 30": "Average return of the setups this mode ranked past 30.",
  spread: "Top 10 minus beyond 30. A mode that predicts puts its best names first, so a bigger spread is the whole claim.",
  "scan date": "The bar date of the scan that named this setup.",
  return: "Percentage move over the horizon, from the scan bar's close.",

  // --- ranking components ---
  "relative strength": "RS on a log curve, so +10% to +30% counts for more than +80% to +100%.",
  "entry location": "How close price sits to the 20 EMA. Closer means a tighter stop relative to the move, so better reward-to-risk.",
  confirmation: "Momentum agreement — ADX level and direction, the +DI/−DI spread, MACD state and RSI zone.",
  location: "Entry location points: 0–3% above the 20 EMA scores 4, falling to 1 at 6–8%.",
  structure: "EMA stack points. A wide 20 > 50 > 200 stack scores 3, thin 2, recovering 1 — width means the trend has been building longer.",
  momentum: "RSI (2) + ADX (2) + MACD (1) points.",
  volume: "Volume against the 20-session average. 2× or more scores 3, below average scores 0.",
  rs: "Relative strength points, 5 above +15% down to 1 at 0–2%.",
  macd: "MACD point — awarded only when the line is positive AND the histogram is positive and expanding.",

  // --- funnel ---
  // Keyed on the stage labels the server sends, which are the framework's own
  // layer names and change only if the framework does.
  universe: "Every symbol in the selected screen before any filter runs.",
  liquidity: "Survivors of the market-cap and turnover gate, applied before any layer.",
  "layer 1 · relative strength": "Survivors of the 3-month comparison against Nifty 50. Everything that is not already outperforming ends here.",
  "layer 2 · structure": "Survivors of the chart checks: above the 200 DMA, within the band above the 20 EMA, and the 20/50/200 stack aligned.",
  "layer 3 · momentum": "Survivors of RSI, ADX and MACD. Two of the three must agree, which is where most of the remaining names go.",
  "layer 4 · classification": "Everything graded A or B. What survives to here is a setup.",
  "layer 5 · risk": "Setups the portfolio can actually take, after the position, sector and total-risk caps.",

  // --- screens ---
  name: "Internal id used on the command line and in filenames. Lowercase, no spaces.",
  label: "Display name shown in the screen picker.",
  source: "Where the symbols come from: an NSE index that refreshes with the constituent list, or a fixed list you maintain.",
  description: "Free text, shown in this list. Worth recording why the screen exists.",
  index: "Which NSE index supplies the constituents.",
  symbols: "The tickers to scan, comma or newline separated.",

  // --- alerts ---
  unread: "Alerts you have not marked read. Nothing fires twice, so this only grows on something new.",
  critical: "Exits and hit stops — the only two things judged worth interrupting for.",
  warning: "Trims, tightened stops and regime changes.",
  "last check": "When `analyzer watch` last ran. Stale means the schedule is off, not that nothing happened.",
};

export function lookup(label: string): string | undefined {
  return GLOSSARY[label.trim().toLowerCase()];
}
