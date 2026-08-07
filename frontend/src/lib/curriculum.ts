/* The teaching content: what each layer does, and what every term means.
 *
 * Kept as data rather than JSX so the same material can drive the layer
 * walkthrough, the searchable glossary and the tooltips without being written
 * three times. */

export interface Rule {
  id: string;
  rule: string;
  outcome: "pass" | "cap" | "eliminate";
}

export interface Layer {
  id: string;
  n: string;
  title: string;
  question: string;
  idea: string;
  why: string;
  rules: Rule[];
  example?: string;
}

export const LAYERS: Layer[] = [
  {
    id: "l0",
    n: "0",
    title: "Market conditions",
    question: "Should I be buying anything at all today?",
    idea:
      "Before looking at a single stock, check whether the market itself is worth trading. A good setup in a falling market usually still loses.",
    why:
      "Most stocks move with the index. Fighting the market means needing to be right twice — about the stock and about the market — instead of once.",
    rules: [
      { id: "Nifty above its 50-day average", rule: "and that average is rising", outcome: "pass" },
      { id: "VIX below 15", rule: "calm market — full position sizes", outcome: "pass" },
      { id: "VIX 15–20", rule: "nervous — half position sizes", outcome: "cap" },
      { id: "VIX above 20 and rising", rule: "no new buys today", outcome: "eliminate" },
    ],
    example:
      "Nifty at 24,636 against a 50-day average of 23,970 that has risen 81 points in five sessions, with VIX at 12.2 — good conditions, trade at full size.",
  },
  {
    id: "l1",
    n: "1",
    title: "Relative strength",
    question: "Is this stock already beating the market?",
    idea:
      "Compare the stock's 3-month return to the Nifty's over the same period. If it has not outperformed, it is eliminated immediately.",
    why:
      "A stock that cannot lead while the market rises is unlikely to lead in the next leg either. This single check removes roughly 40% of the universe.",
    rules: [
      { id: "RS positive", rule: "stock's 3M return beats Nifty's", outcome: "pass" },
      { id: "RS zero or negative", rule: "eliminated, no further checks", outcome: "eliminate" },
    ],
    example:
      "Stock returned +15% over three months while Nifty returned +5%. RS = +10%. It passes.",
  },
  {
    id: "l2",
    n: "2",
    title: "Structure and location",
    question: "Is it in a healthy uptrend, and am I buying at a sane price?",
    idea:
      "Three checks: price above its 200-day average, price close to its 20-day average, and the three averages stacked in order.",
    why:
      "The 200 DMA says the long-term trend is up. Distance from the 20 EMA says whether you are buying a pullback or chasing a move that has already happened — which decides how far your stop has to sit.",
    rules: [
      { id: "2A · Above the 200 DMA", rule: "long-term trend is up", outcome: "pass" },
      { id: "2B · Within 0–3% of the 20 EMA", rule: "ideal entry zone", outcome: "pass" },
      { id: "2B · 6–8% above", rule: "extended — capped at a B-setup", outcome: "cap" },
      { id: "2B · More than 8% above", rule: "chasing — eliminated", outcome: "eliminate" },
      { id: "2C · 20 EMA > 50 SMA > 200 DMA", rule: "all timeframes aligned up", outcome: "pass" },
      { id: "2C · Any inversion", rule: "recovering, not confirmed — capped at B", outcome: "cap" },
    ],
    example:
      "Price ₹574, 20 EMA ₹558, 50 SMA ₹452, 200 DMA ₹441. Price is 2.8% above the 20 EMA — the ideal zone — and the stack is clean.",
  },
  {
    id: "l3",
    n: "3",
    title: "Momentum",
    question: "Is there actual buying pressure behind it?",
    idea:
      "Three independent momentum signals — RSI, ADX with the directional lines, and MACD. All three passing makes an A-setup; two makes a B; one or none eliminates.",
    why:
      "Price at the right level is not the same as demand showing up. These confirm that the move has participation, not just a convenient chart.",
    rules: [
      { id: "RSI 45–65", rule: "healthy momentum, not overheated", outcome: "pass" },
      { id: "RSI above 70", rule: "overbought — eliminated", outcome: "eliminate" },
      { id: "ADX above 25 with +DI leading −DI", rule: "a strong trend, pointing up", outcome: "pass" },
      { id: "−DI above +DI", rule: "sellers in control — fails", outcome: "eliminate" },
      { id: "MACD line and histogram both positive", rule: "momentum building", outcome: "pass" },
      { id: "Both negative", rule: "momentum falling — eliminated", outcome: "eliminate" },
    ],
    example:
      "RSI 59, ADX 38 with +DI 32 against −DI 24, MACD line positive but the histogram just turned negative. Two full passes and one partial — a B-setup.",
  },
  {
    id: "l4",
    n: "4",
    title: "Grading",
    question: "How good is what survived?",
    idea:
      "Everything still standing is graded A or B. An A needs every check at a full pass plus volume above its 20-day average. A B tolerates conditions that fall short.",
    why:
      "The grade decides position size: an A gets full size, a B gets half. A B also carries an upgrade trigger — the exact condition that must repair before you add the rest.",
    rules: [
      { id: "A-setup", rule: "every check passing, volume confirmed", outcome: "pass" },
      { id: "B-setup", rule: "two of three momentum signals, something short of full", outcome: "cap" },
      { id: "One or no momentum signals", rule: "eliminated", outcome: "eliminate" },
    ],
    example:
      "Mid-session a stock cannot be a confirmed A, because volume is only final at the close. Those show as 'A pending'.",
  },
  {
    id: "l5",
    n: "5",
    title: "Risk and portfolio",
    question: "Can I actually take this trade, and how much?",
    idea:
      "Position size comes from risk, not conviction: (account × risk%) ÷ (entry − stop). The stop sits 2× ATR below entry. Then portfolio limits apply.",
    why:
      "This is the part that decides whether a losing streak is survivable. Sizing by conviction is how accounts get destroyed by the trade you were most sure about.",
    rules: [
      { id: "5A · Position count", rule: "within the regime cap (5 or 3)", outcome: "pass" },
      { id: "5B · Sector limit", rule: "at most 2 open positions per sector", outcome: "eliminate" },
      { id: "5C · Results due", rule: "no entry within 2 sessions of earnings", outcome: "eliminate" },
      { id: "5D · Size", rule: "(account × risk%) ÷ (entry − stop)", outcome: "pass" },
      { id: "5E · Total open risk", rule: "within the regime ceiling (5% or 2.5%)", outcome: "eliminate" },
    ],
    example:
      "₹10 lakh account, 1% risk = ₹10,000. Entry ₹1,000, ATR ₹30, so stop ₹940. Risk per share ₹60. Size = 10,000 ÷ 60 = 166 shares.",
  },
];

export interface GlossaryEntry {
  term: string;
  short: string;
  full: string;
  example?: string;
  usedIn?: string;
  tags: string[];
}

export const TERMS: GlossaryEntry[] = [
  {
    term: "ATR (Average True Range)",
    short: "How much a stock typically moves in a day, in rupees.",
    full: "The average daily range over 14 sessions, using Wilder's smoothing. It measures volatility in the stock's own currency rather than as a percentage, which is what makes it usable for setting stops.",
    example: "A stock with ATR ₹30 routinely swings ₹30 a day. A stop 2× ATR below entry sits ₹60 away — far enough that ordinary noise will not hit it.",
    usedIn: "Layer 5D — stop placement and position size.",
    tags: ["volatility", "risk", "indicator"],
  },
  {
    term: "ADX (Average Directional Index)",
    short: "How strong a trend is — not which way it points.",
    full: "A 14-period Wilder-smoothed measure of trend strength on a 0–100 scale. Above 20 means a trend exists; above 25 it is strong. ADX says nothing about direction: that comes from comparing +DI and −DI.",
    example: "ADX 38 with +DI above −DI is a strong uptrend. ADX 38 with −DI above +DI is an equally strong downtrend.",
    usedIn: "Layer 3B — momentum confirmation.",
    tags: ["trend", "indicator", "momentum"],
  },
  {
    term: "+DI and −DI",
    short: "Which side is winning — buyers or sellers.",
    full: "The directional indicators that accompany ADX. +DI measures upward pressure, −DI downward. Their order matters more than their level: +DI above −DI means buying pressure dominates.",
    example: "+DI 32 against −DI 24 means buyers lead by 8 points. If they cross, the trend has changed hands.",
    usedIn: "Layer 3B — a setup fails if −DI leads.",
    tags: ["trend", "indicator", "direction"],
  },
  {
    term: "RSI (Relative Strength Index)",
    short: "Whether a stock is overbought, oversold, or in between.",
    full: "A 14-period momentum oscillator on a 0–100 scale. The framework wants 45–65: strong enough to show demand, not so strong that you are buying from people taking profits.",
    example: "RSI 59 sits in the healthy zone. RSI 75 means the move is stretched and the framework eliminates it.",
    usedIn: "Layer 3A.",
    tags: ["momentum", "indicator", "oscillator"],
  },
  {
    term: "MACD",
    short: "Whether momentum is building or fading.",
    full: "The gap between two moving averages (12 and 26 period), plus a 9-period signal line. The histogram is the distance between the MACD line and its signal — it turns negative before the line does, so it fades first.",
    example: "A positive MACD line with a negative histogram means the trend is still up but losing steam — the framework caps that at a B-setup.",
    usedIn: "Layer 3C.",
    tags: ["momentum", "indicator"],
  },
  {
    term: "20 EMA",
    short: "The short-term trend line price pulls back to.",
    full: "A 20-day exponential moving average, weighted toward recent prices so it reacts quickly. After a healthy pullback price returns to it; after a sharp rally price runs far above it.",
    example: "Price 2.8% above the 20 EMA is a normal pullback entry. 12% above means the move already happened without you.",
    usedIn: "Layer 2B — entry location.",
    tags: ["trend", "moving average", "entry"],
  },
  {
    term: "200 DMA",
    short: "The line that separates long-term uptrends from downtrends.",
    full: "A 200-day moving average — roughly a year of trading. Price above it means the dominant trend is up. The framework refuses to buy below it under any circumstances.",
    example: "Price ₹574 against a 200 DMA of ₹441 is 30% above — a firmly established uptrend.",
    usedIn: "Layer 2A — hard elimination if below.",
    tags: ["trend", "moving average"],
  },
  {
    term: "EMA stack",
    short: "All three trend timeframes pointing the same way.",
    full: "When the 20 EMA sits above the 50 SMA, which sits above the 200 DMA, short, medium and long-term trends agree. A wide gap between them means the trend has been building for a while.",
    example: "20 EMA ₹558 > 50 SMA ₹452 > 200 DMA ₹441 is a clean stack. If the 20 dips below the 50, the structure is recovering rather than confirmed.",
    usedIn: "Layer 2C.",
    tags: ["trend", "structure"],
  },
  {
    term: "Relative strength (RS)",
    short: "How far the stock is beating the index.",
    full: "The stock's 3-month return minus the Nifty's over the same window. Positive means outperformance. This is the framework's core thesis — trade what is already leading.",
    example: "Stock +15%, Nifty +5% → RS +10%. A stock at +4% while Nifty did +5% has RS −1% and is eliminated.",
    usedIn: "Layer 1 — hard elimination if not positive.",
    tags: ["relative strength", "leadership"],
  },
  {
    term: "India VIX",
    short: "How much volatility traders expect over the next month.",
    full: "Often called the fear index. Low VIX means calm — trends tend to follow through. High VIX means wide random swings that hit stops on setups that were otherwise fine.",
    example: "VIX 12 is calm, so full position sizes. VIX 18 is nervous, so half. Above 20 and rising, the framework stops taking new positions.",
    usedIn: "Layer 0 — sets the day's risk budget.",
    tags: ["volatility", "regime", "market"],
  },
  {
    term: "1R",
    short: "One unit of risk — what you lose if the stop is hit.",
    full: "Entry minus stop, times quantity. Every result is measured in multiples of it, which is the only way to compare trades of different sizes.",
    example: "Buy at ₹1,000 with a stop at ₹940, 166 shares → 1R = ₹9,960. Exiting at ₹1,180 is +3R, whether the position was ₹1 lakh or ₹10 lakh.",
    usedIn: "Layer 5D, and every figure in the journal analysis.",
    tags: ["risk", "position sizing", "journal"],
  },
  {
    term: "R multiple",
    short: "Profit expressed in units of what you risked.",
    full: "P&L divided by 1R. Rupee profits cannot be compared across trades of different size; R multiples can. A positive average R is what makes a system worth running, even at a low win rate.",
    example: "40% winners at +3R against 60% losers at −1R still returns +0.6R per trade on average.",
    usedIn: "Journal analysis.",
    tags: ["risk", "journal", "performance"],
  },
  {
    term: "A-setup and B-setup",
    short: "The grade, which decides position size.",
    full: "An A passes every check with volume confirmed and takes full size. A B has something short of a full pass and takes half, plus an upgrade trigger naming the exact condition to watch.",
    example: "A B-setup whose only flaw is a negative MACD histogram gets half a position. Add the rest when the histogram turns — not because the price moved.",
    usedIn: "Layer 4.",
    tags: ["classification", "position sizing"],
  },
  {
    term: "Upgrade trigger",
    short: "The specific condition a B-setup needs to repair.",
    full: "Recorded when the setup is graded, so the reason to add is decided in advance rather than in the moment. It is never 'the price went up'.",
    example: "\"+DI must cross above −DI\" or \"MACD histogram must turn positive\".",
    usedIn: "Layer 4, carried into the journal.",
    tags: ["classification", "discipline"],
  },
  {
    term: "Position sizing",
    short: "Deciding how many shares from risk, not from confidence.",
    full: "(account × risk%) ÷ (entry − stop). A wider stop automatically buys fewer shares, so every trade risks the same amount no matter how volatile the stock is.",
    example: "₹10 lakh account, 1% risk, ₹60 stop distance → 166 shares. Same account, ₹120 stop distance → 83 shares. Both risk ₹10,000.",
    usedIn: "Layer 5D.",
    tags: ["risk", "position sizing"],
  },
  {
    term: "Points scorecard",
    short: "The 0–20 score that ranks qualifying setups.",
    full: "Relative strength 5 + entry location 4 + trend structure 3 + momentum 5 + volume 3. It ranks setups against each other and never overrides a pass or fail. Ties break on RS, then entry location, then ADX, then market cap.",
    example: "A typical Nifty 500 scan leaves ~140 qualifying setups for 5 slots, so the ranking, not the filtering, decides what you actually own.",
    usedIn: "After Layer 5, across all survivors.",
    tags: ["ranking", "scoring"],
  },
  {
    term: "Liquidity gate",
    short: "Skipping names too small or thin to trade properly.",
    full: "A market-cap and turnover floor applied before any layer runs. It keeps stocks you could enter but not exit at a sane price out of the scan entirely.",
    example: "A ₹5,000 Cr market cap and ₹10 Cr daily turnover floor typically removes 30–40 names from the Nifty 500.",
    usedIn: "Before Layer 1.",
    tags: ["liquidity", "filter"],
  },
  {
    term: "Market regime",
    short: "Whether today is a good day to be buying at all.",
    full: "A daily read of the index trend and volatility that sets how many positions you may hold and how large they may be. It is checked before any individual stock.",
    example: "Good conditions allow 5 positions and 5% total risk. Mixed conditions halve both.",
    usedIn: "Layer 0.",
    tags: ["regime", "market", "risk"],
  },
];
