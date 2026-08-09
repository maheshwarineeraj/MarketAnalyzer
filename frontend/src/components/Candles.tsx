/* Price figures for the Learn module — drawn, not charted.
 *
 * These are teaching diagrams: a dozen bars at most, no axes, no interaction.
 * Everything scales to the data it is given so a shape can be described by the
 * four prices that define it rather than by pixel coordinates, and every
 * colour is a theme token so the same figure reads in light and dark.
 *
 * Deliberately not a charting library. A real price chart of a real symbol is
 * a different feature with different demands; this draws twelve invented bars
 * to explain what a bar is. */

export interface Bar { o: number; h: number; l: number; c: number; v?: number }

export interface Guide {
  at: number;               // price level
  label?: string;
  tone?: "accent" | "ink" | "warn";
  dash?: boolean;
}

interface FigureProps {
  bars: Bar[];
  kind?: "candle" | "ohlc" | "line";
  height?: number;
  /** Indices drawn at full strength; everything else recedes. Empty = all. */
  highlight?: number[];
  guides?: Guide[];
  /** One value per bar, or null to break the line — a moving average. */
  overlay?: (number | null)[];
  overlayLabel?: string;
  volume?: boolean;
  /** Captions pinned under a bar, by index. */
  captions?: Record<number, string>;
  ariaLabel: string;
}

const W = 320;           // viewBox width; height comes from the prop
const PAD_X = 10;
const PAD_Y = 12;

/** Price scale for a set of bars, with room for the extremes to breathe. */
function scaler(bars: Bar[], height: number, volumeRows: boolean) {
  const hi = Math.max(...bars.map((b) => b.h));
  const lo = Math.min(...bars.map((b) => b.l));
  const span = Math.max(hi - lo, 1e-9);
  const priceH = (volumeRows ? height * 0.76 : height) - PAD_Y * 2;
  return {
    y: (p: number) => PAD_Y + (hi - p) / span * priceH,
    priceBottom: PAD_Y + priceH,
  };
}

export function Figure({
  bars, kind = "candle", height = 150, highlight = [], guides = [],
  overlay, overlayLabel, volume = false, captions = {}, ariaLabel,
}: FigureProps) {
  const s = scaler(bars, height, volume);
  // Bars keep the same spacing whether there are three of them or twelve, and
  // a short series is centred rather than stretched across the frame. Two
  // weekly bars beside ten daily ones have to be comparable as pictures.
  const slot = Math.min((W - PAD_X * 2) / bars.length, 44);
  const originX = (W - slot * bars.length) / 2;
  const cx = (i: number) => originX + slot * (i + 0.5);
  const bodyW = Math.min(slot * 0.56, 22);
  const lit = (i: number) => highlight.length === 0 || highlight.includes(i);

  const maxVol = volume ? Math.max(...bars.map((b) => b.v ?? 0), 1) : 1;
  const volTop = s.priceBottom + 10;
  const volH = height - volTop - 2;

  return (
    <svg className="fig" viewBox={`0 0 ${W} ${height}`} role="img"
         aria-label={ariaLabel} preserveAspectRatio="xMidYMid meet">
      {guides.map((g, i) => (
        <g key={i} className={`fig-guide fig-guide--${g.tone ?? "ink"}`}>
          <line x1={PAD_X - 4} x2={W - PAD_X + 4} y1={s.y(g.at)} y2={s.y(g.at)}
                strokeDasharray={g.dash === false ? undefined : "4 3"} />
          {g.label && (
            // Left of the bars: the interesting candle is almost always the
            // last one, and a caption sitting on top of it is the one place a
            // label must not be.
            <text x={PAD_X - 2} y={s.y(g.at) - 3} className="fig-guide-l">
              {g.label}
            </text>
          )}
        </g>
      ))}

      {kind === "line" ? (
        <polyline className="fig-line"
                  points={bars.map((b, i) => `${cx(i)},${s.y(b.c)}`).join(" ")} />
      ) : (
        bars.map((b, i) => {
          const up = b.c >= b.o;
          const cls = `fig-bar ${up ? "up" : "down"} ${lit(i) ? "" : "dim"}`;
          const top = s.y(Math.max(b.o, b.c));
          const bottom = s.y(Math.min(b.o, b.c));
          return (
            <g key={i} className={cls}>
              <line className="fig-wick" x1={cx(i)} x2={cx(i)}
                    y1={s.y(b.h)} y2={s.y(b.l)} />
              {kind === "candle" ? (
                <rect className="fig-body" x={cx(i) - bodyW / 2} y={top}
                      width={bodyW} height={Math.max(bottom - top, 1.4)} rx={1} />
              ) : (
                <>
                  <line className="fig-tick" x1={cx(i) - bodyW / 2} x2={cx(i)}
                        y1={s.y(b.o)} y2={s.y(b.o)} />
                  <line className="fig-tick" x1={cx(i)} x2={cx(i) + bodyW / 2}
                        y1={s.y(b.c)} y2={s.y(b.c)} />
                </>
              )}
            </g>
          );
        })
      )}

      {overlay && (
        <polyline className="fig-ma" points={overlay.reduce<string[]>(
          (acc, v, i) => (v == null ? acc : [...acc, `${cx(i)},${s.y(v)}`]), [])
          .join(" ")} />
      )}
      {overlay && overlayLabel && (
        <text className="fig-ma-l" x={PAD_X}
              y={s.y(overlay.find((v) => v != null) as number) - 5}>
          {overlayLabel}
        </text>
      )}

      {volume && bars.map((b, i) => {
        const h = ((b.v ?? 0) / maxVol) * volH;
        return (
          <rect key={i} className={`fig-vol ${b.c >= b.o ? "up" : "down"} `
                                 + `${lit(i) ? "" : "dim"}`}
                x={cx(i) - bodyW / 2} y={volTop + (volH - h)}
                width={bodyW} height={Math.max(h, 0.8)} rx={1} />
        );
      })}

      {Object.entries(captions).map(([i, text]) => (
        <text key={i} className="fig-cap" x={cx(Number(i))} y={height - 2}
              textAnchor="middle">{text}</text>
      ))}
    </svg>
  );
}

/* ========================================================================== */

/** The four prices in one bar, labelled — the figure everything else assumes.
 *
 * Bespoke rather than a Figure with annotations: leader lines that have to
 * miss the candle are geometry, and generalising them would cost more than
 * drawing the one diagram that needs them. */
export function CandleAnatomy() {
  const H = 190;
  const rows = { h: 22, o: 62, c: 128, l: 168 };   // up candle, in viewBox units
  const dn = { h: 22, o: 60, c: 130, l: 168 };
  const x1 = 74, x2 = 214;
  const bw = 34;

  const label = (x: number, y: number, text: string,
                 anchor: "start" | "end" = "start") => (
    <text className="anat-l" x={x} y={y} textAnchor={anchor}>{text}</text>
  );
  const leader = (x: number, y: number, to: number) => (
    <line className="anat-lead" x1={x} x2={to} y1={y} y2={y} />
  );

  return (
    <svg className="fig anat" viewBox={`0 0 320 ${H}`} role="img"
         aria-label="The four prices that make one bar: open, high, low and close"
         preserveAspectRatio="xMidYMid meet">
      {/* rising bar */}
      <g className="fig-bar up">
        <line className="fig-wick" x1={x1} x2={x1} y1={rows.h} y2={rows.l} />
        <rect className="fig-body" x={x1 - bw / 2} y={rows.o} width={bw}
              height={rows.c - rows.o} rx={2} />
      </g>
      {leader(x1 + 20, rows.h, 40)}
      {label(38, rows.h + 3, "high", "end")}
      {leader(x1 + 20, rows.l, 40)}
      {label(38, rows.l + 3, "low", "end")}
      {leader(x1 - 20, rows.c, 40)}
      {label(38, rows.c + 3, "open", "end")}
      {leader(x1 - 20, rows.o, 40)}
      {label(38, rows.o + 3, "close", "end")}
      <text className="anat-cap" x={x1} y={H - 4} textAnchor="middle">
        closed up
      </text>

      {/* falling bar */}
      <g className="fig-bar down">
        <line className="fig-wick" x1={x2} x2={x2} y1={dn.h} y2={dn.l} />
        <rect className="fig-body" x={x2 - bw / 2} y={dn.o} width={bw}
              height={dn.c - dn.o} rx={2} />
      </g>
      {leader(x2 + 20, dn.o, 280)}
      {label(284, dn.o + 3, "open")}
      {leader(x2 + 20, dn.c, 280)}
      {label(284, dn.c + 3, "close")}
      <text className="anat-cap" x={x2} y={H - 4} textAnchor="middle">
        closed down
      </text>

      <g className="anat-brace">
        <line x1={x1 + bw / 2 + 6} x2={x1 + bw / 2 + 6} y1={rows.o} y2={rows.c} />
        <text className="anat-l" x={x1 + bw / 2 + 11} y={(rows.o + rows.c) / 2 + 3}>
          body
        </text>
        <line x1={x2 - bw / 2 - 6} x2={x2 - bw / 2 - 6} y1={dn.h} y2={dn.o} />
        <text className="anat-l" x={x2 - bw / 2 - 11} y={(dn.h + dn.o) / 2 + 3}
              textAnchor="end">wick</text>
      </g>
    </svg>
  );
}
