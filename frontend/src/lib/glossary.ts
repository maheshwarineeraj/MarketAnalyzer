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
  sector: "NSE industry classification. Layer 5B caps you at 2 open positions per sector.",
  status: "Whether Layer 5 permits the trade right now. 'Blocked' names the specific constraint.",
  "eliminated by": "The single check that stopped this stock. The framework is a funnel: one failure ends it regardless of everything else.",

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

  // --- journal ---
  "1r": "One unit of risk — entry minus stop, times quantity. Every result is measured in multiples of this.",
  r: "R multiple — profit divided by initial risk. The only measure comparable across trades of different size: +2R means twice what you risked, whatever the position size.",
  "p&l": "Profit or loss in rupees.",
  days: "Calendar days held.",
  reason: "Which exit trigger fired.",
  qty: "Shares held.",
  exit: "Exit price. Blank while the trade is open.",
  "upgrade trigger": "For B-setups, the exact condition that must repair before adding the second half. Not 'price went up' — the specific signal that was failing.",

  // --- analytics ---
  n: "Closed trades in this group. Below 10 the figures are noise; below 20 treat any split as directional at best.",
  win: "Share closed at a profit. On its own it says little — 40% with large winners beats 70% with small ones.",
  "avg r": "Average R multiple. Positive means the group made money relative to risk taken.",
  "total r": "Summed R across the group.",
  pf: "Profit factor — gross profit ÷ gross loss. Above 1 is profitable; 2 means two rupees made per one lost.",
  "win rate": "Share of closed trades that made money.",
  "profit factor": "Gross profit divided by gross loss. Above 1 is profitable.",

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
  universe: "Every symbol in the selected screen before any filter runs.",
  liquidity: "Survivors of the market-cap and turnover gate, applied before any layer.",
};

export function lookup(label: string): string | undefined {
  return GLOSSARY[label.trim().toLowerCase()];
}
