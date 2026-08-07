import { useEffect, useMemo, useState } from "react";
import { api, type Setup } from "../lib/api";
import { LAYERS, TERMS, type Layer } from "../lib/curriculum";
import { Badge, Button, Card, Empty, Note, Spinner, Stat } from "../components/ui";
import { Icon } from "../components/Icon";

/* Three ways in: read how it works, try it on made-up numbers, or look a term
 * up. The playground calls the real engine, so what it teaches is exactly what
 * the scanner does. */

export function Learn() {
  const [tab, setTab] = useState<"how" | "try" | "terms">("how");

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
          {([["how", "How it works"], ["try", "Try it"],
             ["terms", "Glossary"]] as const).map(([k, l]) => (
            <button key={k} className={`tab ${tab === k ? "on" : ""}`}
                    onClick={() => setTab(k)}>{l}</button>
          ))}
        </div>

        {tab === "how" && <HowItWorks />}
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
