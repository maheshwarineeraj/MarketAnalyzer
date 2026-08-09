/* The chart lesson: prose, and the invented price series the figures draw.
 *
 * Data rather than JSX for the same reason as `curriculum.ts` — the numbers
 * are the argument. A figure that claims a bar engulfs the one before it has
 * to be drawn from four prices that actually do, or the diagram teaches the
 * shape wrong to everyone who reads it carefully.
 *
 * What each pattern MEANS is not here. That text comes from the engine over
 * /api/patterns, so the gallery cannot drift from what the scanner reports. */

import type { Bar, Guide } from "../components/Candles";

const b = (o: number, h: number, l: number, c: number, v?: number): Bar =>
  ({ o, h, l, c, v });

/** Trailing mean of the closes — the moving average figure, computed rather
 *  than hand-drawn so the line cannot disagree with the bars under it. */
export function sma(bars: Bar[], n: number): (number | null)[] {
  return bars.map((_, i) =>
    i < n - 1 ? null
      : bars.slice(i - n + 1, i + 1).reduce((t, x) => t + x.c, 0) / n);
}

/** Daily bars folded into weeks: first open, highest high, lowest low, last
 *  close, summed volume. The same rule the scanner resamples by. */
export function toWeekly(bars: Bar[], per = 5): Bar[] {
  const out: Bar[] = [];
  for (let i = 0; i < bars.length; i += per) {
    const w = bars.slice(i, i + per);
    out.push({
      o: w[0].o,
      h: Math.max(...w.map((x) => x.h)),
      l: Math.min(...w.map((x) => x.l)),
      c: w[w.length - 1].c,
      v: w.reduce((t, x) => t + (x.v ?? 0), 0),
    });
  }
  return out;
}

/* -------------------------------------------------------------------------
   The worked series — one fortnight of an ordinary stock, reused across the
   first three figures so the reader compares renderings, not datasets.
   ------------------------------------------------------------------------- */

export const FORTNIGHT: Bar[] = [
  b(50, 53, 49, 52, 90), b(52, 55, 51, 54, 105), b(54, 56, 52, 53, 80),
  b(53, 54, 49, 50, 130), b(50, 52, 48, 51, 95), b(51, 57, 51, 56, 160),
  b(56, 59, 55, 58, 120), b(58, 60, 56, 57, 85), b(57, 58, 53, 54, 140),
  b(54, 56, 53, 55, 70),
];

export const TREND: Bar[] = [
  b(40, 45, 39, 44), b(44, 48, 43, 47), b(47, 49, 43, 44), b(44, 46, 42, 45),
  b(45, 53, 44, 52), b(52, 56, 51, 55), b(55, 57, 50, 51), b(51, 54, 50, 53),
  b(53, 62, 52, 61), b(61, 65, 59, 64),
];

export const LEVEL: Bar[] = [
  b(50, 58, 49, 57), b(57, 60, 55, 56), b(56, 60, 52, 53), b(53, 56, 51, 55),
  b(55, 59, 54, 58), b(58, 60, 56, 57), b(57, 59, 53, 54), b(54, 58, 53, 57),
  b(57, 67, 56, 66), b(66, 70, 64, 69),
];

export const PULLBACK: Bar[] = [
  b(40, 43, 39, 42), b(42, 46, 41, 45), b(45, 49, 44, 48), b(48, 52, 47, 51),
  b(51, 55, 50, 54), b(54, 56, 51, 52), b(52, 54, 49, 50), b(50, 53, 49, 52),
  b(52, 57, 51, 56), b(56, 61, 55, 60),
];

export const VOLUME_BREAK: Bar[] = [
  b(50, 54, 49, 53, 80), b(53, 55, 51, 52, 70), b(52, 54, 50, 53, 65),
  b(53, 55, 51, 54, 60), b(54, 55, 52, 53, 55), b(53, 55, 52, 54, 50),
  b(54, 63, 53, 62, 210), b(62, 66, 60, 65, 175),
];

/* -------------------------------------------------------------------------
   One figure per pattern the engine can report, keyed by its id.
   ------------------------------------------------------------------------- */

export interface Shape {
  bars: Bar[];
  highlight: number[];
  guides?: Guide[];
}

/** A straight run of closes, `n` bars long, ending at `to`. */
const ramp = (from: number, to: number, n: number): number[] =>
  Array.from({ length: n }, (_, i) => from + (to - from) * (i + 1) / n);

/** Bars along a path of closes, each opening where the last one closed.
 *
 * The base structures are shapes made of twenty bars. Hand-writing eighty
 * numbers would make them shapes made of typos, and a diagram whose bars do
 * not trace the structure teaches it wrong to whoever reads it carefully. */
function wave(closes: number[]): Bar[] {
  // The first entry is where the path starts, not a bar of its own. Emitting
  // it would draw a candle that opened and closed at the same price — a cross
  // at the left edge of every base diagram, which reads as part of the shape.
  let prev = closes[0];
  return closes.slice(1).map((c) => {
    const o = prev;
    prev = c;
    return b(o, Math.max(o, c) + 1.2, Math.min(o, c) - 1.2, c);
  });
}

/** A structure with its confirming bar lit and the level it crossed drawn. */
function base(closes: number[], guides: Guide[]): Shape {
  const bars = wave(closes);
  return { bars, highlight: [bars.length - 1], guides };
}

export const PATTERN_SHAPES: Record<string, Shape> = {
  double_bottom: base(
    [80, ...ramp(80, 52, 4), ...ramp(52, 67, 4), ...ramp(67, 53, 4),
     ...ramp(53, 72, 4)],
    [{ at: 67, label: "neckline", tone: "accent" }]),
  triple_bottom: base(
    [80, ...ramp(80, 52, 3), ...ramp(52, 65, 3), ...ramp(65, 53, 3),
     ...ramp(53, 65, 3), ...ramp(65, 52.5, 3), ...ramp(52.5, 71, 4)],
    [{ at: 65, label: "the ceiling", tone: "accent" }]),
  inverse_head_shoulders: base(
    [82, ...ramp(82, 62, 3), ...ramp(62, 73, 3), ...ramp(73, 50, 3),
     ...ramp(50, 74, 3), ...ramp(74, 61, 3), ...ramp(61, 80, 4)],
    [{ at: 74, label: "neckline", tone: "accent" }]),
  cup_and_handle: base(
    [80, ...ramp(80, 68, 3), ...ramp(68, 58, 4), ...ramp(58, 68, 4),
     ...ramp(68, 79, 3), ...ramp(79, 73, 2), ...ramp(73, 86, 3)],
    [{ at: 80, label: "the rim", tone: "accent" }]),
  bullish_engulfing: {
    bars: [b(74, 75, 70, 71), b(71, 72, 65, 66), b(66, 67, 59, 60),
           b(59, 71, 58, 70)],
    highlight: [2, 3],
  },
  hammer: {
    bars: [b(70, 71, 66, 67), b(67, 68, 62, 63), b(63, 64, 58, 59),
           b(56, 60, 46, 59)],
    highlight: [3],
  },
  piercing_line: {
    bars: [b(76, 77, 71, 72), b(72, 73, 60, 61), b(59, 68, 58, 67)],
    highlight: [1, 2],
    guides: [{ at: 66.5, label: "midpoint", tone: "ink" }],
  },
  morning_star: {
    bars: [b(78, 79, 73, 74), b(74, 75, 62, 63), b(62, 63, 59, 61),
           b(62, 72, 61, 71)],
    highlight: [1, 2, 3],
    guides: [{ at: 68.5, label: "midpoint of the fall", tone: "ink" }],
  },
  three_white_soldiers: {
    bars: [b(48, 50, 46, 49), b(50, 57, 49, 56), b(56, 63, 55, 62),
           b(62, 69, 61, 68)],
    highlight: [1, 2, 3],
  },
  bullish_harami: {
    bars: [b(76, 77, 71, 72), b(72, 73, 59, 60), b(63, 70, 62, 69)],
    highlight: [1, 2],
  },
  inside_bar: {
    bars: [b(52, 58, 50, 56), b(56, 72, 55, 70), b(62, 68, 57, 60)],
    highlight: [1, 2],
    guides: [{ at: 72, label: "breaks out above", tone: "accent" },
             { at: 55, label: "breaks down below", tone: "warn" }],
  },
  inside_bar_breakout: {
    bars: [b(52, 58, 50, 56), b(56, 70, 55, 68), b(64, 67, 60, 62),
           b(63, 77, 62, 76)],
    highlight: [1, 2, 3],
    guides: [{ at: 70, label: "the high that contained it", tone: "accent" }],
  },
  narrow_range: {
    bars: [b(58, 68, 52, 62), b(62, 71, 56, 58), b(58, 66, 53, 64),
           b(64, 69, 57, 60), b(60, 63, 58, 62)],
    highlight: [4],
  },
  range_breakout: {
    bars: [b(56, 66, 54, 60, 80), b(60, 65, 56, 64, 70), b(64, 66, 58, 59, 75),
           b(59, 65, 57, 63, 60), b(63, 66, 61, 64, 65), b(64, 74, 63, 73, 190)],
    highlight: [5],
    guides: [{ at: 66, label: "the range's ceiling", tone: "accent" }],
  },
  new_high: {
    bars: [b(60, 70, 58, 64, 70), b(64, 68, 55, 57, 85), b(57, 66, 54, 63, 60),
           b(63, 69, 61, 66, 65), b(66, 70, 63, 68, 75), b(68, 79, 67, 78, 200)],
    highlight: [5],
    guides: [{ at: 70, label: "the past year's high", tone: "accent" }],
  },
};

/* -------------------------------------------------------------------------
   Near misses — the bars that look like the pattern and are not it.

   Only for the shapes where the boundary is where people actually get it
   wrong. A definition is easiest to see against the case that fails it by a
   hair, which is also how the detector's tests are written.
   ------------------------------------------------------------------------- */

export interface CounterExample extends Shape {
  why: string;
}

export const PATTERN_COUNTERS: Record<string, CounterExample> = {
  double_bottom: {
    ...base([80, ...ramp(80, 52, 4), ...ramp(52, 67, 4), ...ramp(67, 53, 4),
             ...ramp(53, 64, 4)],
            [{ at: 67, label: "neckline — not cleared", tone: "warn" }]),
    highlight: [],
    why: "Two lows at the same level, a recovery between them, and a rally "
       + "that stalls under the peak. Every chart has this somewhere. The "
       + "close through the neckline is what turns two lows into a pattern, "
       + "and until it happens there is nothing to report.",
  },
  cup_and_handle: {
    ...base([80, ...ramp(80, 56, 2), ...ramp(56, 72, 8), ...ramp(72, 79, 3),
             ...ramp(79, 74, 2), ...ramp(74, 86, 3)],
            [{ at: 80, label: "the rim", tone: "accent" }]),
    highlight: [],
    why: "A collapse and a long grind back to the same level. The endpoints "
       + "match a cup exactly; what is missing is the middle — the low sits "
       + "at one end rather than near the centre, so none of the months of "
       + "quiet accumulation the shape claims actually happened.",
  },
  bullish_engulfing: {
    bars: [b(74, 75, 70, 71), b(71, 72, 65, 66), b(66, 67, 59, 60),
           b(60, 65, 59, 64)],
    highlight: [2, 3],
    why: "A strong up bar, but it closes at 64 — short of the 66 the previous "
       + "down bar opened at. Most of the body is not the body, and 'most' "
       + "would make every good day after a bad one an engulfing.",
  },
  hammer: {
    bars: [b(56, 58, 54, 55), b(55, 57, 50, 51), b(51, 56, 50, 55),
           b(58, 60, 52, 59)],
    highlight: [3],
    why: "The right shape — long lower shadow, close near the high — but the "
       + "low at 52 is nowhere near the lowest of the recent bars. There was "
       + "no low here to reject, so this is an ordinary wide bar.",
  },
  morning_star: {
    bars: [b(78, 79, 73, 74), b(74, 75, 62, 63), b(68, 69, 66, 67),
           b(67, 74, 66, 73)],
    highlight: [1, 2, 3],
    why: "The middle bar pauses at 67, well up off the 63 the fall ended at — "
       + "so the sellers were not exhausted there, they had already been "
       + "beaten back. Allowing this made the pattern fire on one name in six.",
  },
  inside_bar: {
    bars: [b(52, 58, 50, 56), b(56, 70, 55, 68), b(56, 70, 55, 68)],
    highlight: [1, 2],
    why: "The second bar sits inside the first — every price is equal to it. "
       + "Containment is satisfied and nothing has contracted, which is the "
       + "whole of what an inside bar claims.",
  },
};

/* -------------------------------------------------------------------------
   The reading lesson — four things a chart shows that a table of numbers does
   not, each with the figure that makes it obvious.
   ------------------------------------------------------------------------- */

export interface Reading {
  id: string;
  title: string;
  body: string;
  usedFor: string;      // where this shows up in the app, so it is not abstract
}

export const READINGS: Reading[] = [
  {
    id: "trend",
    title: "Trend — are the highs and lows both climbing?",
    body:
      "An uptrend is not 'the line goes up'. It is each pullback stopping above the last one and each rally carrying past the last high. When a pullback undercuts the previous low, the pattern of the last few months has changed, whatever the longer trend still looks like.",
    usedFor:
      "Layer 2 tests this with moving averages instead of eyeballed pivots — price above the 200 DMA, and the 20 EMA above the 50 SMA above the 200 DMA.",
  },
  {
    id: "level",
    title: "Levels — the prices a stock keeps turning at",
    body:
      "A price that repeatedly stopped a rally is where the sellers are. Each time it holds it becomes better known; when a close finally clears it, the people who sold there are the ones who now have to buy back. That is why a breakout is worth more than the same move in open space.",
    usedFor:
      "The range-breakout and 52-week-high patterns on a stock's detail screen are this idea, measured rather than drawn by hand.",
  },
  {
    id: "ma",
    title: "Moving averages — the trend with the noise removed",
    body:
      "An average of the last N closes, redrawn every session. It lags by design: that is what makes it a trend line rather than a price. In a healthy uptrend price pulls back to it and resumes; the further above it price sits, the more of the move has already happened.",
    usedFor:
      "Layer 2B is exactly this distance. Within 3% of the 20 EMA is the ideal entry, 6–8% caps the setup at a B, and beyond 8% the framework calls it chasing and eliminates it.",
  },
  {
    id: "volume",
    title: "Volume — how many people agreed",
    body:
      "The bars underneath price: shares traded that session. A move on heavy volume had participation behind it; the same move on thin volume was a few orders in a quiet book, and it tends not to hold. Volume is the one thing on a chart that is not derived from price.",
    usedFor:
      "The volume check requires the breakout session to trade above its 20-day average, confirmed at the close — which is why no stock can be a confirmed A-setup mid-session.",
  },
];

export const KIND_NOTE: Record<string, string> = {
  reversal: "Argues the recent fall has stopped. Says nothing about what follows.",
  continuation: "Argues a pause inside a move has resolved the way the move was going.",
  breakout: "Price has left a range it had been contained by.",
  coil: "Range contracting. A level to watch, not a direction.",
};
