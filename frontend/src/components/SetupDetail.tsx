import { useState } from "react";
import { api, ApiError, type Pattern, type Setup } from "../lib/api";
import { Badge, Button, CapTier, Field, Modal, Note, Stat, Term } from "./ui";
import { Icon } from "./Icon";

const inr = (n: number | null | undefined) =>
  n == null ? "—" : "₹" + Math.round(n).toLocaleString("en-IN");
const inr2 = (n: number | null | undefined) =>
  n == null ? "—" : "₹" + n.toLocaleString("en-IN",
    { minimumFractionDigits: 2, maximumFractionDigits: 2 });

const POINTS_MAX: Record<string, number> = {
  rs: 5, location: 4, structure: 3, momentum: 5, volume: 3,
};

/** Where the current price sits inside the valid entry band. */
function EntryZoneBar({ zone, price }: {
  zone: NonNullable<Setup["risk"]["sizing"]>["entry_zone"]; price: number;
}) {
  const span = Math.max(zone.max - zone.floor, 0.01);
  const pct = (v: number) => Math.max(0, Math.min(100, (v - zone.floor) / span * 100));
  const inside = price >= zone.floor && price <= zone.max;
  return (
    <>
      <div className="zone">
        <div className="zone-ideal"
             style={{ left: 0, width: `${pct(zone.ideal_to)}%` }} />
        <div className={`zone-now ${inside ? "" : "out"}`}
             style={{ left: `${pct(price)}%` }} />
      </div>
      <div className="zone-scale">
        <span>{inr2(zone.floor)}<em>20 EMA</em></span>
        <span style={{ marginLeft: "auto", textAlign: "right" }}>
          {inr2(zone.max)}<em>max {zone.max_pct}%</em></span>
      </div>
      <div className="zone-legend">
        <span><i className="sw sw-ideal" /> ideal 0–{zone.ideal_pct}%
          (to {inr2(zone.ideal_to)})</span>
        <span><i className="sw sw-now" /> now {inr2(price)}</span>
      </div>
    </>
  );
}

/** When a pattern printed, in the units of its own timeframe. */
function when(p: Pattern) {
  const [unit, plural] = p.timeframe === "daily"
    ? ["session", "sessions"] : ["week", "weeks"];
  if (p.bars_ago === 0) return p.timeframe === "daily" ? "latest bar" : "this week";
  if (p.bars_ago === 1) return `1 ${unit} ago`;
  return `${p.bars_ago} ${plural} ago`;
}

/** What the chart looks like — reported, and deliberately not counted.
 *
 * Everything else in this modal is something the framework measured and acted
 * on. These are not: the shapes carry the conventional definitions rather than
 * thresholds calibrated against outcomes here, so the box says plainly that
 * nothing reads them. Without that line the position beside the checks would
 * imply the same standing. */
function Patterns({ patterns }: { patterns: Pattern[] }) {
  return (
    <div className="box">
      <h4>Chart patterns — context, not a signal</h4>
      {patterns.map((p) => (
        <div className="pat-row" key={`${p.timeframe}-${p.id}`}>
          <span className={`pat-tf pat-tf--${p.timeframe}`}>
            {p.timeframe === "daily" ? "D" : "W"}
          </span>
          <div>
            <div style={{ display: "flex", gap: 8, alignItems: "baseline",
                          flexWrap: "wrap" }}>
              <span className="check-name"><Term help={p.what}>{p.name}</Term></span>
              <Badge soft>{p.kind}</Badge>
              {!p.confirmed && <Badge tone="warn" soft>bar still open</Badge>}
              <span className="pat-when">{when(p)} · {p.date}</span>
            </div>
            <div className="check-detail">{p.detail}</div>
          </div>
        </div>
      ))}
      <div className="muted" style={{ fontSize: 12, marginTop: 10 }}>
        Nothing here reaches a check, the quality score, the ranking or the
        position size — this stock was graded exactly as it would have been
        with no pattern on the chart at all.
      </div>
    </div>
  );
}

/** Full per-check reasoning for one stock, plus the position plan. */
export function SetupDetail({ setup: s, scanId, onClose }: {
  setup: Setup; scanId: string | null; onClose: () => void;
}) {
  const [logging, setLogging] = useState(false);
  const sizing = s.risk?.sizing;

  return (
    <Modal wide onClose={onClose}
           title={<span style={{ display: "flex", alignItems: "center", gap: 10 }}>
             {s.symbol}
             <Badge tone={s.setup === "A" ? "a" : s.setup === "B" ? "b" : "fail"}>
               {s.setup}
             </Badge>
             {s.provisional_a && <Badge tone="accent" soft>A pending close</Badge>}
             {s.risk?.tradeable && <Badge tone="pass" soft>tradeable</Badge>}
           </span>}
           header={<div style={{ marginLeft: "auto", textAlign: "right" }}>
             <div style={{ fontSize: 20, fontWeight: 700 }}>
               {s.quality_score.toFixed(0)}
               <span className="muted" style={{ fontSize: 12 }}>/100</span>
             </div>
             <div className="muted" style={{ fontSize: 11 }}>quality</div>
           </div>}>

      <div style={{ display: "flex", alignItems: "center", gap: 8,
                    flexWrap: "wrap", fontSize: 12.5 }}>
        <span className="muted">{s.name} · {s.sector}</span>
        <CapTier tier={s.cap_tier} mcapCr={s.market_cap_cr} />
        <span className="muted">
          {s.market_cap_cr ? `${inr(s.market_cap_cr)} Cr · ` : ""}
          {inr2(s.close)} · turnover ₹{s.turnover_cr} Cr
        </span>
      </div>

      {s.eliminated_by && <Note tone="fail">Eliminated — {s.eliminated_by}</Note>}
      {s.warnings.map((w) => <Note key={w}>{w}</Note>)}

      {/* --- points breakdown --- */}
      {Object.keys(s.points_breakdown ?? {}).length > 0 && (
        <div className="box">
          <h4>Points — {s.ranks?.points ?? "—"} / 20 · {s.tier}</h4>
          <div className="grid">
            {Object.entries(POINTS_MAX).map(([k, max]) => (
              <Stat key={k} label={k}
                    value={<>{s.points_breakdown[k] ?? 0}
                      <span className="muted" style={{ fontSize: 12 }}>/{max}</span></>} />
            ))}
          </div>
          <div className="muted" style={{ fontSize: 12, marginTop: 8 }}>
            {s.tier_note}
          </div>
        </div>
      )}

      {/* --- checks --- */}
      <div className="box">
        <h4>Framework checks</h4>
        {s.checks.map((c) => (
          <div className="check-row" key={c.id}>
            <span className={`check-mark s-${c.state}`}>{c.mark}</span>
            <span className="check-id">{c.id}</span>
            <div>
              <div style={{ display: "flex", gap: 8, alignItems: "baseline",
                            flexWrap: "wrap" }}>
                <span className="check-name">{c.name}</span>
                <span className="check-val">{c.value}</span>
                {c.fragile && <Badge tone="warn" soft>narrow</Badge>}
              </div>
              <div className="check-detail">{c.detail}</div>
            </div>
          </div>
        ))}
      </div>

      {/* --- chart patterns --- */}
      {(s.patterns ?? []).length > 0 && <Patterns patterns={s.patterns!} />}

      {/* --- layer 5 --- */}
      {(s.risk?.checks ?? []).length > 0 && (
        <div className="box">
          <h4>Layer 5 · Risk</h4>
          {s.risk!.checks!.map((c) => (
            <div className="check-row" key={c.id}>
              <span className={`check-mark ${c.pass ? "s-PASS" : "s-FAIL"}`}>
                <Icon name={c.pass ? "check" : "x"} size={13} />
              </span>
              <span className="check-id">{c.id}</span>
              <div>
                <div style={{ display: "flex", gap: 8, alignItems: "baseline" }}>
                  <span className="check-name">{c.name}</span>
                  <span className="check-val">{c.value}</span>
                </div>
                <div className="check-detail">{c.detail}</div>
              </div>
            </div>
          ))}
        </div>
      )}

      {/* --- ranking --- */}
      <div className="box">
        <h4>Ranking — #{s.rank} by {s.rank_mode}</h4>
        <div className="grid">
          {Object.entries(s.rank_positions ?? {}).map(([k, v]) => (
            <Stat key={k} label={`rank by ${k}`} value={`#${v}`}
                  help={`Where this setup places under the ${k} mode. All four `
                      + "rank the same pool, so a name that only leads under one "
                      + "of them is worth a second look."} />
          ))}
        </div>
      </div>

      {/* --- entry zone --- */}
      {sizing?.entry_zone && (
        <div className="box">
          <h4>Entry zone — where this is still a valid buy</h4>
          <EntryZoneBar zone={sizing.entry_zone} price={s.close} />
          <div className="muted" style={{ fontSize: 12, marginTop: 10 }}>
            Anchored to the 20 EMA at {inr2(sizing.entry_zone.anchor)}. Inside
            the ideal band you are buying a pullback; nearer the ceiling the
            stop sits further away, so the same risk buys fewer shares.
          </div>
        </div>
      )}

      {/* --- top-up --- */}
      {sizing?.is_topup && (
        <div className="box">
          <h4>You already hold this</h4>
          <div className="grid">
            <Stat label="Held" value={`${sizing.held_qty} sh`}
                  help="Shares already open in this name, and the risk they commit."
                  sub={`${inr(sizing.held_risk)} risk committed`} />
            <Stat label="Full size" value={`${sizing.quantity} sh`}
                  help="What a fresh position would be at today's price and stop."
                  sub={`at ${sizing.risk_pct}% of account`} />
            <Stat label="Room to add"
                  help="Full size minus what you hold. The risk budget is per name, so a partial position leaves headroom rather than closing the door."
                  value={<span className={sizing.remaining_qty > 0 ? "pos" : ""}>
                    {sizing.remaining_qty} sh</span>}
                  sub={inr(sizing.remaining_capital) + " more capital"} />
            <Stat label="Budget free" value={inr(sizing.remaining_budget)}
                  help="Rupees of risk this name may still take on, out of its whole budget."
                  sub={`of ${inr(sizing.risk_budget)}`} />
          </div>
          <div className="meter" style={{ marginTop: 10 }}>
            <i style={{ width: `${Math.min(
              sizing.held_risk / Math.max(sizing.risk_budget, 1) * 100, 100)}%` }} />
          </div>
          <div className="muted" style={{ fontSize: 12, marginTop: 8 }}>
            The risk budget is per name, not per order — a partial position
            leaves headroom rather than closing the door.
          </div>
        </div>
      )}

      {/* --- exits --- */}
      {sizing && !sizing.error && sizing.exits?.length > 0 && (
        <div className="box">
          <h4>Exit ladder — reward against the same 1R</h4>
          <div className="tbl-wrap">
            <table className="tbl exit-tbl">
              <thead><tr>
                <th><Term help="A milestone measured in ATRs from your entry, so it scales with how much this stock actually moves.">Level</Term></th>
                <th className="num"><Term help="Where that milestone sits in rupees.">Price</Term></th>
                <th className="num"><Term help="Move from entry to that level, in percent.">Gain</Term></th>
                <th className="num"><Term help="Reward against the same 1R the stop defines. The stop is 2× ATR away, so 2× ATR above entry is exactly 1:1.">R:R</Term></th>
                <th>What to do</th>
              </tr></thead>
              <tbody>
                <tr className="exit-stop">
                  <td><b>Stop</b></td>
                  <td className="num">{inr2(sizing.stop)}</td>
                  <td className="num neg">
                    −{(sizing.risk_per_share / sizing.entry * 100).toFixed(2)}%</td>
                  <td className="num neg">−1.00R</td>
                  <td className="muted">
                    {sizing.stop_multiple}× ATR below entry — placed on fill</td>
                </tr>
                {sizing.exits.map((e) => (
                  <tr key={e.atr_multiple}>
                    <td>{e.atr_multiple}× ATR</td>
                    <td className="num">{inr2(e.price)}</td>
                    <td className="num pos">+{e.gain_pct.toFixed(2)}%</td>
                    <td className="num"><b>{e.r_multiple.toFixed(2)}R</b></td>
                    <td>
                      <span style={{ fontWeight: 550 }}>{e.label}</span>
                      <span className="muted"> — {e.note}</span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="muted" style={{ fontSize: 12, marginTop: 8 }}>
            1R is the stop distance ({inr2(sizing.risk_per_share)} per share), so
            an exit at {sizing.stop_multiple}× ATR above entry is exactly 1:1.
            The framework takes half off at 3× ATR and trails the rest.
          </div>
        </div>
      )}

      {/* --- plan --- */}
      {sizing && !sizing.error && (
        <div className="box">
          <h4>Position plan</h4>
          <div className="grid">
            <Stat label="Entry" value={inr2(sizing.entry)} />
            <Stat label="Stop" value={inr2(sizing.stop)}
                  sub={`${sizing.stop_multiple}× ATR ${inr2(sizing.atr)}`} />
            <Stat label="Quantity" value={sizing.quantity} />
            <Stat label="Capital" value={inr(sizing.capital_required)} />
            <Stat label="At risk" value={inr(sizing.capital_at_risk)}
                  sub={sizing.regime_multiplier !== 1
                    ? `${sizing.base_risk_pct}% × ${sizing.regime_multiplier}`
                    : `${sizing.risk_pct}% of account`} />
            <Stat label="Breakeven" value={inr2(sizing.breakeven_trigger)} />
            <Stat label="3× ATR target" value={inr2(sizing.target_3atr)} />
          </div>
          {sizing.cap_note && (
            <div className="muted" style={{ fontSize: 12, marginTop: 8 }}>
              {sizing.cap_note}
            </div>
          )}
          {s.risk?.tradeable && (
            <div style={{ marginTop: 14 }}>
              <Button variant="primary" icon="book"
                      onClick={() => setLogging(true)}>Log this trade</Button>
            </div>
          )}
        </div>
      )}

      {(s.risk?.blockers ?? []).length > 0 && (
        <div className="box">
          <h4>Blocked by</h4>
          <ul style={{ margin: 0, paddingLeft: 18, fontSize: 12.5 }}>
            {s.risk!.blockers!.map((b) => <li key={b} className="t-fail">{b}</li>)}
          </ul>
        </div>
      )}

      {s.upgrade_triggers.length > 0 && (
        <div className="box">
          <h4>Upgrade trigger — watch for this exact condition</h4>
          <ul style={{ margin: 0, paddingLeft: 18, fontSize: 12.5 }}>
            {s.upgrade_triggers.map((u) => <li key={u} className="t-warn">{u}</li>)}
          </ul>
        </div>
      )}

      {logging && (
        <LogTrade setup={s} scanId={scanId} onClose={() => setLogging(false)}
                  onSaved={() => { setLogging(false); onClose(); }} />
      )}
    </Modal>
  );
}

function LogTrade({ setup: s, scanId, onClose, onSaved }: {
  setup: Setup; scanId: string | null; onClose: () => void; onSaved: () => void;
}) {
  const z = s.risk?.sizing;
  const [price, setPrice] = useState(String(z?.entry ?? s.close));
  const [stop, setStop] = useState(String(z?.stop ?? ""));
  const [qty, setQty] = useState(String(z?.quantity ?? ""));
  const [notes, setNotes] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function save() {
    setBusy(true); setError("");
    try {
      await api.addTrade({
        symbol: s.symbol, setup: s.setup,
        entry_price: Number(price), stop_price: Number(stop),
        quantity: Number(qty), notes: notes || null, scan_id: scanId,
      });
      onSaved();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not save");
      setBusy(false);
    }
  }

  return (
    <Modal title={`Log trade — ${s.symbol}`} onClose={onClose}>
      {error && <Note tone="fail">{error}</Note>}
      <div className="grid" style={{ gridTemplateColumns: "repeat(3, 1fr)" }}>
        <Field label="Entry price">
          <input type="number" step="0.05" value={price}
                 onChange={(e) => setPrice(e.target.value)} />
        </Field>
        <Field label="Stop price">
          <input type="number" step="0.05" value={stop}
                 onChange={(e) => setStop(e.target.value)} />
        </Field>
        <Field label="Quantity">
          <input type="number" value={qty}
                 onChange={(e) => setQty(e.target.value)} />
        </Field>
      </div>
      <div style={{ marginTop: 14 }}>
        <Field label="Notes" hint="Why you took it.">
          <input value={notes} onChange={(e) => setNotes(e.target.value)} />
        </Field>
      </div>
      <Note tone="info">
        Every entry condition — RS, RSI, ADX, ±DI, MACD, stack, volume, VIX,
        regime and the rank each mode gave it — is captured automatically from
        this scan. Override price and quantity with your actual fill.
      </Note>
      <div style={{ marginTop: 14, display: "flex", gap: 8 }}>
        <Button variant="primary" onClick={save} disabled={busy}>
          {busy ? "Saving…" : "Save trade"}
        </Button>
        <Button onClick={onClose}>Cancel</Button>
      </div>
    </Modal>
  );
}
