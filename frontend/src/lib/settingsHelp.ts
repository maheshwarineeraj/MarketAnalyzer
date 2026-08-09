/* Per-setting explanations, keyed by the full config path.
 *
 * Settings labels are config keys ("band_min", "adx_strong"), which carry no
 * meaning on their own. The generic glossary is keyed by display label and
 * cannot disambiguate these, so each setting gets its own entry: what it does,
 * and what happens if you move it. */

export const SETTINGS_HELP: Record<string, string> = {
  // --- account ---
  "account.size":
    "Your total swing-trading capital in rupees. Every position size is a percentage of this, so getting it wrong scales every trade you take.",
  "account.risk_per_trade_pct.A":
    "Percentage of the account risked on one A-setup. Risk means the distance from entry to stop, not the amount deployed. The framework suggests 1%.",
  "account.risk_per_trade_pct.B":
    "Percentage risked on one B-setup. Half the A figure, because a B-setup has a condition short of a full pass.",
  "account.smallcap_mcap_cr":
    "Market cap below which a stock is treated as small or mid cap and its position size is shaved. Framework default ₹10,000 Cr.",
  "account.smallcap_haircut_pct":
    "How much to shave off a small-cap position. Smaller companies gap harder on news, and a stop cannot protect you across a gap.",

  // --- regime ---
  "regime.nifty_slope_lookback":
    "How many sessions back to compare the 50 DMA against, to decide whether it is rising. Shorter reacts faster and whipsaws more.",
  "regime.vix_direction_lookback":
    "Sessions back to compare VIX against for the rising/falling call. The framework specifies 3.",
  "regime.vix_full_risk_below":
    "VIX below this is a calm market — full position sizes. Raising it means trading full size into more volatility.",
  "regime.vix_half_risk_below":
    "VIX below this but above the full-risk level means half size. Above it, no new buys unless fear is already falling.",
  "regime.half_risk_rejects_a_setups":
    "The framework labels Half Risk 'B-setups only'. Off (default) reads that as a sizing instruction and halves everything. On refuses A-setups outright on those days.",

  // --- relative strength ---
  "relative_strength.lookback_sessions":
    "Sessions used for the 3-month relative strength comparison. 63 ≈ 3 months. Shorter is noisier; longer buries a recent trend change.",
  "relative_strength.min_rs_pct":
    "Minimum outperformance versus Nifty to pass Layer 1. Zero means simply 'positive'. Raising it demands clearer leadership.",
  "relative_strength.spike_filter.action":
    "Extension, off by default. Detects a 3-month return carried by a single news week. 'flag' caps such a setup at B; 'eliminate' drops it; 'off' is pure framework behaviour.",

  // --- structure ---
  "structure.band_ideal_max":
    "Upper edge of the ideal entry zone above the 20 EMA. Inside this band you are buying a pullback rather than chasing.",
  "structure.band_acceptable_max":
    "Above this, the setup can no longer be an A. Still tradeable as a B, but the entry is getting extended.",
  "structure.band_borderline_max":
    "Hard ceiling. Further above the 20 EMA than this and the stock is eliminated for chasing — your stop would sit too far below.",
  "structure.band_min":
    "How far BELOW the 20 EMA is still acceptable. 0 means price must be at or above it. Negative values allow deeper pullbacks, capped at a B-setup.",

  // --- momentum ---
  "momentum.rsi_weak_below":
    "RSI under this counts as no momentum at all — the stock is falling, not resting.",
  "momentum.rsi_recovering_below":
    "Between the weak level and this, RSI is recovering. It only counts if ADX and MACD are both full passes.",
  "momentum.rsi_healthy_max":
    "Top of the healthy RSI zone. Above this, momentum is getting extended and the setup cannot be an A.",
  "momentum.rsi_borderline_max":
    "Above this RSI is overbought and the stock is eliminated. Buying here means buying from whoever is taking profits.",
  "momentum.adx_trend_exists":
    "ADX above this means a trend exists rather than noise. Below it, price is drifting and there is nothing to ride.",
  "momentum.adx_strong":
    "ADX above this is a strong trend and scores a full pass. Between the two ADX levels the setup is capped at B.",

  // --- classification ---
  "classification.max_soft_conditions_for_B":
    "How many checks may sit short of a full pass and still qualify as a B. 0 means no limit — the framework's literal checklist. Setting 1 applies its stricter 'one specific condition failing' wording.",

  // --- portfolio ---
  "portfolio.max_per_sector":
    "Most open positions allowed in one sector. Stops correlated names from becoming a single concentrated bet.",
  "portfolio.atr_stop_multiple":
    "Stop distance in ATRs below entry. Wider survives normal noise but risks more per share, so it buys fewer shares.",
  "portfolio.earnings_blackout_sessions":
    "Block entry if results are due within this many sessions. Results gap a stock either way and a stop cannot manage that.",

  // --- exits ---
  "exits.breakeven_at_atr":
    "Profit, in ATRs, that moves the stop up to your entry price. Past this point the trade can no longer lose money. Lower moves the stop sooner and gets you shaken out more often.",
  "exits.trail_after_atr":
    "Profit, in ATRs, at which the stop stops sitting at breakeven and starts following swing lows. The framework says 2.",
  "exits.trail_below_swing_low_atr":
    "How far below the swing low the trailing stop sits, in ATRs. The gap is what stops an ordinary retest of the low from closing the trade.",
  "exits.swing_pivot_bars":
    "Sessions either side of a low that must be higher for it to count as a swing low. Larger finds fewer, more significant lows and trails further behind the price.",
  "exits.target_atr":
    "Profit target in ATRs. Reaching it is the framework's cue to take half off and trail the rest, not to close the position.",
  "exits.rsi_exit_above":
    "RSI above this reads as overheated momentum and suggests trimming. Note it is well above the 70 that eliminates a stock at entry — you hold through more than you would buy into.",
  "exits.results_exit_sessions":
    "Fire the results trigger this many sessions ahead. The framework says exit before the close the day before, so 1 leaves exactly one session to act in.",
  "exits.milestone_basis":
    "What counts as the trade moving in your favour: the session high (literal — it did reach it) or the close (only finished sessions count, so a wick cannot move your stop).",
  "exits.atr_basis":
    "Whether milestones are measured in the ATR recorded at entry or today's. Entry keeps 1R fixed, so a milestone crossed today stays crossed; current tracks volatility but can un-cross itself.",
  "exits.stop_never_loosens":
    "On (default), the stop only ever ratchets up. Off follows the most recent swing low literally, which can widen your stop mid-trade when a pullback prints a lower low.",

  // --- liquidity ---
  "liquidity.min_mcap_cr":
    "Minimum market cap in ₹ crore. Applied before any layer runs, to keep tiny illiquid names out of the scan entirely.",
  "liquidity.min_turnover_cr":
    "Minimum median daily traded value in ₹ crore. Guards against names you can enter but not exit at a sane price.",

  // --- ranking ---
  "ranking.mode":
    "Which ranking decides the order when more setups qualify than you have slots. points = the 20-point scorecard; composite = continuous; quality = how cleanly it passes; rs = pure relative strength.",
  "ranking.a_setups_outrank_b":
    "On (default), every A-setup ranks above every B regardless of score, because Layer 4 is a hard gate. Off ranks purely on the score.",

  // --- patterns ---
  "patterns.enabled":
    "Show candle and range patterns — engulfings, hammers, inside bars, breakouts — on a stock's detail screen. Off removes the section. Either way nothing changes about which stocks pass, what they score or how they rank.",
};

/* The form groups by the config's top-level key, which names a layer of the
 * framework rather than anything visible in the interface. Saying which layer,
 * and what moving anything inside it changes, is what makes the group legible. */
export const GROUP_HELP: Record<string, string> = {
  account:
    "Your capital and how much of it one trade may risk. Everything sized anywhere in the app comes from these five numbers.",
  regime:
    "Layer 0 — the market check that runs before any stock is looked at. It decides how many positions you may hold and at what size, so these move every scan at once.",
  relative_strength:
    "Layer 1 — the comparison against Nifty 50. The framework's core thesis is to trade only what is already outperforming, and this is where that bar is set.",
  structure:
    "Layer 2 — where price sits on the chart: above the 200 DMA, and how far above the 20 EMA is still a pullback rather than a chase.",
  momentum:
    "Layer 3 — RSI, ADX and MACD. Two of the three must agree, so these thresholds decide most of what survives a scan.",
  classification:
    "Layer 4 — how a survivor is graded A or B, and how much may fall short of a full pass before it is neither.",
  portfolio:
    "Layer 5 — the caps that stop a book from becoming one concentrated bet, plus the stop distance every position starts with.",
  exits:
    "What happens after the fill: when the stop moves up, how it trails, and which conditions call for trimming or exiting.",
  liquidity:
    "The gate applied before any layer runs. Names too small or too thinly traded never enter the scan, so this also decides how long a scan takes.",
  ranking:
    "Which setups get the slots when more qualify than you can hold. Ranking never overrides a framework pass or fail — it only orders what already passed.",
  patterns:
    "Candle and range shapes on the daily and weekly bars, shown as context on a stock's detail screen. Unlike everything above, this changes nothing about a scan's outcome — no check, score, rank or position size reads a pattern.",
};

export function settingHelp(path: string[]): string | undefined {
  return SETTINGS_HELP[path.join(".")];
}

export function groupHelp(group: string): string | undefined {
  return GROUP_HELP[group];
}
