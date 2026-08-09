import { useEffect, useMemo, useState, type ReactNode } from "react";
import { api, type PatternSpec, type Setup } from "../lib/api";
import { LAYERS, TERMS, type Layer } from "../lib/curriculum";
import {
  FORTNIGHT, KIND_NOTE, LEVEL, PATTERN_COUNTERS, PATTERN_SHAPES, PULLBACK,
  READINGS, TREND, VOLUME_BREAK, sma, toWeekly,
} from "../lib/charts";
import {
  Badge, Button, Card, Empty, Modal, Note, Spinner, Stat,
} from "../components/ui";
import { CandleAnatomy, Figure } from "../components/Candles";
import { Icon } from "../components/Icon";

/* Three ways in: read how it works, try it on made-up numbers, or look a term
 * up. The playground calls the real engine, so what it teaches is exactly what
 * the scanner does. */

export function Learn() {
  const [tab, setTab] = useState<"how" | "charts" | "try" | "terms">("how");

  return (
    <>
      <div className="topbar">
        <div>
          <h1>Learn</h1>
          <div className="sub">
            What every term means, and how the rules fit together
          </div>
        </div>
      </div>

      <div className="page">
        <div className="tabs">
          {([["how", "How it works"], ["charts", "Reading a chart"],
             ["try", "Try it"], ["terms", "Glossary"]] as const).map(([k, l]) => (
            <button key={k} className={`tab ${tab === k ? "on" : ""}`}
                    onClick={() => setTab(k)}>{l}</button>
          ))}
        </div>

        {tab === "how" && <HowItWorks />}
        {tab === "charts" && <Charts />}
        {tab === "try" && <Playground />}
        {tab === "terms" && <Glossary />}
      </div>
    </>
  );
}

/* ========================================================================== */

function HowItWorks() {
  const [open, setOpen] = useState<string | null>("l0");

  return (
    <>
      <Card>
        <h3 style={{ fontSize: 15, marginBottom: 8 }}>
          The framework is a funnel, not a predictor
        </h3>
        <p style={{ margin: 0, fontSize: 13.5, maxWidth: "72ch",
                    color: "var(--ink-2)" }}>
          Six stages run in order. A stock has to clear every one — a single
          failure ends it, no matter how good the rest looks. Roughly 500
          symbols go in and a handful come out, and on many days none do.
          That is the system working, not failing.
        </p>
        <Note tone="info">
          The job is to say no most of the time. The mistake this is designed to
          prevent is lowering your standards on a quiet day because you feel
          like trading.
        </Note>
      </Card>

      <div className="layer-list">
        {LAYERS.map((l) => (
          <LayerCard key={l.id} layer={l} open={open === l.id}
                     onToggle={() => setOpen(open === l.id ? null : l.id)} />
        ))}
      </div>
    </>
  );
}

function LayerCard({ layer: l, open, onToggle }: {
  layer: Layer; open: boolean; onToggle: () => void;
}) {
  return (
    <div className={`layer ${open ? "open" : ""}`}>
      <button className="layer-head" onClick={onToggle} aria-expanded={open}>
        <span className="layer-n">{l.n}</span>
        <span style={{ minWidth: 0, flex: 1 }}>
          <span className="layer-title">{l.title}</span>
          <span className="layer-q">{l.question}</span>
        </span>
        <span className={`layer-chev ${open ? "open" : ""}`}>
          <Icon name="chevron" size={16} />
        </span>
      </button>

      {open && (
        <div className="layer-body">
          <p className="layer-idea">{l.idea}</p>
          <div className="layer-why">
            <b>Why:</b> {l.why}
          </div>

          <div className="rule-list">
            {l.rules.map((r) => (
              <div className="rule" key={r.id}>
                <span className={`rule-dot rule-${r.outcome}`}>
                  <Icon name={r.outcome === "eliminate" ? "x"
                    : r.outcome === "cap" ? "alert" : "check"} size={12} />
                </span>
                <span className="rule-id">{r.id}</span>
                <span className="rule-txt">{r.rule}</span>
              </div>
            ))}
          </div>

          {l.example && (
            <div className="layer-eg">
              <b>Example</b>
              <div>{l.example}</div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

/* ========================================================================== */

/** A figure with its caption, sized so two sit side by side on a wide screen. */
function Plate({ title, note, children }: {
  title: string; note?: string; children: React.ReactNode;
}) {
  return (
    <div className="plate">
      <div className="plate-t">{title}</div>
      {children}
      {note && <div className="plate-n">{note}</div>}
    </div>
  );
}

/** A lesson section: the words, and the picture beside them once both fit.
 *
 * The column split is `auto-fit`, not a breakpoint, because what decides it is
 * the width of the card — which the window, the sidebar and the zoom level all
 * move independently of each other. Prose keeps a measure of its own either
 * way: width a wide window offers is better spent putting the figure next to
 * the sentence than on 160-character lines, which are harder to read than the
 * wrapping the extra width was meant to cure. */
function Lesson({ title, children, figure, after }: {
  title: string; children: ReactNode; figure: ReactNode; after?: ReactNode;
}) {
  return (
    <Card>
      <div className="lesson">
        <div className="lesson-txt">
          <h3 style={{ fontSize: 15, marginBottom: 8 }}>{title}</h3>
          {children}
        </div>
        <div className="lesson-fig">{figure}</div>
      </div>
      {after}
    </Card>
  );
}

/** One pattern in full — the rule with this profile's numbers in it, the near
 *  miss that fails it, and what it does not establish.
 *
 * The tile is a summary and reads as one; everything that makes a definition
 * usable — the actual test, where the boundary sits, what it is silent about —
 * needs room, and putting it in the tile would give eleven of them equal
 * weight on one screen. */
function PatternDetail({ spec, lookback, onClose }: {
  spec: PatternSpec; lookback: Record<string, number>; onClose: () => void;
}) {
  const shape = PATTERN_SHAPES[spec.id];
  const counter = PATTERN_COUNTERS[spec.id];

  return (
    <Modal wide onClose={onClose}
           title={<span style={{ display: "flex", alignItems: "center", gap: 10 }}>
             {spec.name}<Badge soft>{spec.kind}</Badge>
           </span>}>
      <div className="pat-detail">
        <div>
          {shape && (
            <Figure bars={shape.bars} height={180} highlight={shape.highlight}
                    guides={shape.guides} ariaLabel={`${spec.name} — ${spec.what}`} />
          )}
          <div className="plate-n" style={{ textAlign: "center" }}>
            {KIND_NOTE[spec.kind]}
          </div>
        </div>

        <div>
          <h4>What it is</h4>
          <p className="plate-b" style={{ marginTop: 4 }}>{spec.what}</p>

          <h4 style={{ marginTop: 16 }}>How this app decides</h4>
          <p className="plate-b" style={{ marginTop: 4 }}>{spec.rule}</p>

          <h4 style={{ marginTop: 16 }}>What it does not tell you</h4>
          <p className="plate-b" style={{ marginTop: 4 }}>{spec.caveat}</p>
        </div>
      </div>

      {counter && (
        <div className="box">
          <h4>Not this — and why</h4>
          <div className="pat-detail">
            <Figure bars={counter.bars} height={170} highlight={counter.highlight}
                    guides={counter.guides}
                    ariaLabel={`Bars that resemble a ${spec.name} without being one`} />
            <p className="plate-b" style={{ marginTop: 0 }}>{counter.why}</p>
          </div>
        </div>
      )}

      <div className="box">
        <h4>Where you will see it</h4>
        <p className="plate-b" style={{ marginTop: 4 }}>
          On a stock's detail screen, checked on the daily bars for the last{" "}
          {lookback.daily ?? 5} sessions and on the weekly bars for the last{" "}
          {lookback.weekly ?? 3} weeks, with the bar it printed on. A shape on a
          bar that is still trading — today mid-session, or the current week
          before Friday closes — is marked <b>bar still open</b>, because a
          candle is only the shape it will end up being once it closes. Each
          pattern is reported once, on its most recent bar: a breakout that
          holds prints again the next session, and that is one story, not two.
        </p>
        <Note tone="info">
          It changes nothing. No check, no quality score, no ranking and no
          position size reads this — the stock is graded exactly as it would be
          with a blank chart.
        </Note>
      </div>
    </Modal>
  );
}

function Charts() {
  const [cat, setCat] = useState<{
    specs: PatternSpec[]; lookback: Record<string, number>;
  } | null>(null);
  const [open, setOpen] = useState<PatternSpec | null>(null);
  const [error, setError] = useState("");
  const specs = cat?.specs ?? null;

  useEffect(() => {
    api.patternCatalogue()
      .then((c) => setCat({ specs: c.patterns, lookback: c.lookback ?? {} }))
      .catch(() => setError("Could not load the pattern list from the engine."));
  }, []);

  const weekly = useMemo(() => toWeekly(FORTNIGHT), []);

  return (
    <>
      <Lesson title="A chart is a price history you can take in at a glance"
              figure={<>
                <Figure bars={FORTNIGHT} kind="line" height={130}
                        ariaLabel="Ten closing prices drawn as a line" />
                <div className="plate-n">
                  Ten sessions of closing prices. Readable in a second — and
                  already throwing away three quarters of what was recorded.
                </div>
              </>}>
        <p className="lede">
          Every number this app computes — the 20 EMA, RSI, the relative
          strength against Nifty — is derived from one table: what a stock
          opened at, how high and low it traded, and where it closed, for every
          session it has existed. A chart is that table drawn to scale. Nothing
          on it is extra information; it is the same numbers arranged so your
          eye can do the comparing.
        </p>
      </Lesson>

      <Lesson title="One bar is four prices"
              figure={<>
                <CandleAnatomy />
                <div className="plate-n">
                  The wicks are where the argument happened. A long lower wick
                  means sellers pushed price down and were beaten back before
                  the bell — the same close, arrived at very differently.
                </div>
              </>}>
        <p className="lede">
          A session has an <b>open</b> and a <b>close</b>, and between them it
          traded as far as its <b>high</b> and its <b>low</b>. The body spans
          open to close; the thin wicks reach out to the extremes. Colour is
          just the sign of the body: a close above the open is drawn light, a
          close below it dark.
        </p>
      </Lesson>

      <Card>
        <h3 style={{ fontSize: 15, marginBottom: 8 }}>
          The same fortnight, three ways
        </h3>
        <p className="lede">
          Identical data in all three. The difference is how much of each
          session survives the drawing.
        </p>
        <div className="plate-row">
          <Plate title="Line — closes only"
                 note="Cleanest for the shape of a trend. A day that crashed and recovered looks like a day where nothing happened.">
            <Figure bars={FORTNIGHT} kind="line" height={120}
                    ariaLabel="The fortnight as a line of closing prices" />
          </Plate>
          <Plate title="OHLC bars — all four prices"
                 note="Open is the tick on the left, close the tick on the right. Everything is there; it takes longer to read.">
            <Figure bars={FORTNIGHT} kind="ohlc" height={120}
                    ariaLabel="The fortnight as open-high-low-close bars" />
          </Plate>
          <Plate title="Candles — the same, filled in"
                 note="The body makes the open-to-close move a block you see rather than measure. This is what the app's pattern detection reads.">
            <Figure bars={FORTNIGHT} kind="candle" height={120}
                    ariaLabel="The fortnight as candlesticks" />
          </Plate>
        </div>
      </Card>

      <Lesson title="A bar can be any length of time"
              figure={<div className="plate-row">
                <Plate title="Ten daily bars">
                  <Figure bars={FORTNIGHT} height={130}
                          ariaLabel="Ten daily candles" />
                </Plate>
                <Plate title="The same ten, as two weeks">
                  <Figure bars={weekly} height={130}
                          ariaLabel="The same ten sessions folded into two weekly candles" />
                </Plate>
              </div>}
              after={<Note tone="info">
                This is why a stock's detail screen reports patterns on both.
                The app builds its weekly bars from the daily ones by exactly
                the rule above — and a week is only finished once Friday
                closes, which is why a shape on the current week is marked{" "}
                <b>bar still open</b>.
              </Note>}>
        <p className="lede">
          Nothing about a bar requires it to be a day. Fold five sessions
          together — take the first open, the highest high, the lowest low, the
          last close — and you have one weekly bar. The stock did not change;
          the resolution did. Noise that dominated the daily chart disappears,
          and what is left is the part of the move that lasted more than an
          afternoon.
        </p>
      </Lesson>

      <Card>
        <h3 style={{ fontSize: 15, marginBottom: 8 }}>What to look for</h3>
        <div className="plate-row">
          {READINGS.map((r) => (
            <div className="plate plate--wide" key={r.id}>
              <div className="plate-t">{r.title}</div>
              {r.id === "trend" && (
                <Figure bars={TREND} height={140}
                        captions={{ 2: "low", 6: "higher low" }}
                        ariaLabel="An uptrend making higher highs and higher lows" />
              )}
              {r.id === "level" && (
                <Figure bars={LEVEL} height={140} highlight={[8, 9]}
                        guides={[{ at: 60, label: "tested three times", tone: "accent" }]}
                        ariaLabel="A level tested three times, then broken" />
              )}
              {r.id === "ma" && (
                <Figure bars={PULLBACK} height={140} overlay={sma(PULLBACK, 4)}
                        overlayLabel="moving average"
                        ariaLabel="Price pulling back to a rising moving average" />
              )}
              {r.id === "volume" && (
                <Figure bars={VOLUME_BREAK} height={160} volume
                        highlight={[6, 7]}
                        ariaLabel="A breakout on volume well above the recent average" />
              )}
              <p className="plate-b">{r.body}</p>
              <div className="plate-use"><b>In this app:</b> {r.usedFor}</div>
            </div>
          ))}
        </div>
      </Card>

      <Card>
        <div className="card-h">
          <h3>The patterns this app reports</h3>
          <span className="sub">
            Drawn here, detected on your stocks' daily and weekly bars, and
            listed on each detail screen.
          </span>
          {!specs && !error && <Spinner />}
        </div>
        {error && <Note tone="fail">{error}</Note>}

        <Note tone="info">
          These describe; they do not decide. No check, no quality score, no
          ranking and no position size reads a pattern — a stock is graded
          exactly as it would be with a blank chart. A shape is a shorthand for
          what the last few bars did, and worth no more than the trend it sits
          inside.
        </Note>

        <div className="pat-gallery">
          {(specs ?? []).map((s) => {
            const shape = PATTERN_SHAPES[s.id];
            return (
              <button className="pat-card" key={s.id} onClick={() => setOpen(s)}
                      aria-label={`${s.name} — read the full definition`}>
                <div className="pat-card-h">
                  <span className="pat-card-n">{s.name}</span>
                  <Badge soft>{s.kind}</Badge>
                  <span className="pat-card-more">
                    <Icon name="chevron" size={14} />
                  </span>
                </div>
                {shape ? (
                  <Figure bars={shape.bars} height={130}
                          highlight={shape.highlight} guides={shape.guides}
                          ariaLabel={`${s.name} — ${s.what}`} />
                ) : (
                  <div className="plate-n">No diagram for this one yet.</div>
                )}
                <p className="pat-card-w">{s.what}</p>
                <span className="pat-card-cta">
                  {PATTERN_COUNTERS[s.id]
                    ? "The rule, a near miss, and what it does not say"
                    : "The rule, and what it does not say"}
                </span>
              </button>
            );
          })}
        </div>
      </Card>

      {open && cat && (
        <PatternDetail spec={open} lookback={cat.lookback}
                       onClose={() => setOpen(null)} />
      )}

      <Card>
        <h3 style={{ fontSize: 15, marginBottom: 8 }}>
          What a chart cannot tell you
        </h3>
        <p className="lede">
          Every shape above is a description of what already happened, and each
          one has printed thousands of times before moves that went nowhere. A
          chart shows you where price has been and how it got there; it holds no
          information about earnings, a sector rerating or an order that has not
          been placed yet. That is the reason the framework grades a stock on
          measured checks with thresholds, and leaves the pattern gallery as
          context beside the verdict rather than part of it.
        </p>
      </Card>
    </>
  );
}

/* ========================================================================== */

interface Knob {
  key: string; label: string; min: number; max: number; step: number;
  hint: string;
}

const KNOBS: Knob[] = [
  { key: "stock_return_3m", label: "Stock 3-month return %", min: -30, max: 80,
    step: 1, hint: "What the stock did over three months" },
  { key: "nifty_return_3m", label: "Nifty 3-month return %", min: -20, max: 30,
    step: 1, hint: "What the index did — the bar to beat" },
  { key: "band", label: "% above the 20 EMA", min: -6, max: 14, step: 0.5,
    hint: "Entry location. 0–3% is ideal, above 8% is chasing" },
  { key: "rsi", label: "RSI", min: 20, max: 90, step: 1,
    hint: "45–65 is healthy, above 70 eliminates" },
  { key: "adx", label: "ADX", min: 5, max: 60, step: 1,
    hint: "Above 25 is a strong trend" },
  { key: "plus_di", label: "+DI", min: 5, max: 45, step: 1,
    hint: "Upward pressure" },
  { key: "minus_di", label: "−DI", min: 5, max: 45, step: 1,
    hint: "Downward pressure — must stay below +DI" },
  { key: "macd_hist", label: "MACD histogram", min: -4, max: 4, step: 0.1,
    hint: "Positive and rising means momentum is building" },
  { key: "vol_ratio", label: "Volume vs 20-day average", min: 0.2, max: 3,
    step: 0.1, hint: "Above 1× is required for an A-setup" },
];

const DEFAULTS: Record<string, number> = {
  stock_return_3m: 20, nifty_return_3m: 2, band: 2, rsi: 55, adx: 30,
  plus_di: 30, minus_di: 15, macd_hist: 0.5, vol_ratio: 2,
};

function Playground() {
  const [v, setV] = useState<Record<string, number>>(DEFAULTS);
  const [result, setResult] = useState<Setup | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    let cancelled = false;
    const id = setTimeout(async () => {
      setBusy(true);
      try {
        // Derive prices from the band so the engine sees a coherent stock.
        const ema20 = 100;
        const close = ema20 * (1 + v.band / 100);
        const r = await api.simulate({
          close, ema20, sma50: 94, sma200: 88,
          rsi: v.rsi, rsi_prev: v.rsi - 1,
          adx: v.adx, adx_prev: v.adx - 2,
          plus_di: v.plus_di, minus_di: v.minus_di,
          macd_line: 2, macd_hist: v.macd_hist,
          macd_hist_prev: v.macd_hist - 0.2,
          atr: 3, volume: 1e6 * v.vol_ratio, avg_volume: 1e6,
          stock_return_3m: v.stock_return_3m,
          nifty_return_3m: v.nifty_return_3m,
        });
        if (!cancelled) { setResult(r); setError(""); }
      } catch {
        if (!cancelled) setError("Could not evaluate — is the server running?");
      } finally {
        if (!cancelled) setBusy(false);
      }
    }, 220);
    return () => { cancelled = true; clearTimeout(id); };
  }, [v]);

  const grade = result?.setup ?? "";
  const tone = grade === "A" ? "a" : grade === "B" ? "b" : "fail";

  return (
    <>
      <Card>
        <div className="card-h">
          <h3>Try it on a made-up stock</h3>
          <span className="sub">
            Move a slider and watch which checks flip. This runs the real engine
            against your own thresholds — not a simplified copy.
          </span>
          {busy && <Spinner />}
        </div>
        {error && <Note tone="fail">{error}</Note>}

        <div className="knobs">
          {KNOBS.map((k) => (
            <div className="knob" key={k.key}>
              <div className="knob-top">
                <span className="knob-l">{k.label}</span>
                <span className="knob-v">{v[k.key]}</span>
              </div>
              <input type="range" min={k.min} max={k.max} step={k.step}
                     value={v[k.key]}
                     onChange={(e) => setV({ ...v, [k.key]: Number(e.target.value) })} />
              <div className="knob-h">{k.hint}</div>
            </div>
          ))}
        </div>

        <div style={{ marginTop: 14, display: "flex", gap: 8 }}>
          <Button icon="refresh" onClick={() => setV(DEFAULTS)}>Reset</Button>
          <Button onClick={() => setV({ ...v, rsi: 75 })}>Make it overbought</Button>
          <Button onClick={() => setV({ ...v, minus_di: 35 })}>Flip the DI lines</Button>
          <Button onClick={() => setV({ ...v, band: 11 })}>Chase the move</Button>
        </div>
      </Card>

      {result && (
        <Card className={`verdict verdict--${tone}`}>
          <div style={{ display: "flex", alignItems: "center", gap: 12,
                        flexWrap: "wrap" }}>
            <Badge tone={tone}>
              {grade === "ELIMINATED" ? "Eliminated" : `${grade}-setup`}
            </Badge>
            {result.setup !== "ELIMINATED" && (
              <>
                <Stat label="Points" value={`${result.ranks?.points ?? "—"} / 20`} />
                <Stat label="Tier" value={result.tier} />
                <Stat label="Quality" value={`${result.quality_score.toFixed(0)}/100`} />
              </>
            )}
          </div>

          {result.eliminated_by && (
            <Note tone="fail">{result.eliminated_by}</Note>
          )}

          <div className="check-grid">
            {result.checks.map((c) => (
              <div className={`chk chk--${c.state}`} key={c.id}>
                <span className="chk-mark">{c.mark}</span>
                <div style={{ minWidth: 0 }}>
                  <div className="chk-name">{c.id} · {c.name}</div>
                  <div className="chk-detail">{c.detail}</div>
                </div>
              </div>
            ))}
          </div>
        </Card>
      )}
    </>
  );
}

/* ========================================================================== */

function Glossary() {
  const [q, setQ] = useState("");
  const [tag, setTag] = useState<string | null>(null);

  const tags = useMemo(
    () => [...new Set(TERMS.flatMap((t) => t.tags))].sort(), []);

  const shown = useMemo(() => {
    const needle = q.trim().toLowerCase();
    return TERMS.filter((t) => {
      if (tag && !t.tags.includes(tag)) return false;
      if (!needle) return true;
      return (t.term + t.short + t.full + (t.example ?? ""))
        .toLowerCase().includes(needle);
    });
  }, [q, tag]);

  return (
    <>
      <Card>
        <div className="row" style={{ alignItems: "center" }}>
          <div style={{ flex: 1, minWidth: 220 }}>
            <input value={q} onChange={(e) => setQ(e.target.value)}
                   placeholder="Search terms, definitions and examples…" />
          </div>
          <span className="muted" style={{ fontSize: 12 }}>
            {shown.length} of {TERMS.length}
          </span>
        </div>
        <div className="tagrow">
          <button className={`chip ${!tag ? "on" : ""}`}
                  onClick={() => setTag(null)}>all</button>
          {tags.map((tg) => (
            <button key={tg} className={`chip ${tag === tg ? "on" : ""}`}
                    onClick={() => setTag(tag === tg ? null : tg)}>{tg}</button>
          ))}
        </div>
      </Card>

      {shown.length === 0 ? (
        <Card><Empty title="Nothing matches that">
          Try a shorter search, or clear the filter.
        </Empty></Card>
      ) : (
        <div className="term-list">
          {shown.map((t) => (
            <Card key={t.term} className="term-card">
              <div className="term-h">{t.term}</div>
              <div className="term-short">{t.short}</div>
              <p className="term-full">{t.full}</p>
              {t.example && (
                <div className="term-eg"><b>For example</b><div>{t.example}</div></div>
              )}
              <div className="term-foot">
                {t.usedIn && <span className="muted">{t.usedIn}</span>}
                <span className="tagrow" style={{ marginLeft: "auto" }}>
                  {t.tags.map((g) => <span className="chip chip--static"
                                           key={g}>{g}</span>)}
                </span>
              </div>
            </Card>
          ))}
        </div>
      )}
    </>
  );
}
