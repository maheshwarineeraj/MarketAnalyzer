import { useCallback, useEffect, useState } from "react";
import { api, ApiError, type Analysis, type Stats, type Trade } from "../lib/api";
import {
  Badge, Button, Card, DataTable, Empty, Field, Modal, Note, Spinner, Stat,
  Term, type Column,
} from "../components/ui";

const inr = (n: number | null | undefined) =>
  n == null ? "—" : "₹" + Math.round(n).toLocaleString("en-IN");
const inr2 = (n: number | null | undefined) =>
  n == null ? "—" : "₹" + n.toLocaleString("en-IN",
    { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const signed = (n: number | null | undefined, digits = 2) =>
  n == null ? <span className="muted">—</span>
    : <span className={n > 0 ? "pos" : n < 0 ? "neg" : ""}>
        {n > 0 ? "+" : ""}{n.toFixed(digits)}</span>;

export function Journal() {
  const [tab, setTab] = useState<"trades" | "analysis">("trades");
  const [trades, setTrades] = useState<Trade[] | null>(null);
  const [totals, setTotals] = useState({ open: 0, closed: 0, total_r: 0 });
  const [reasons, setReasons] = useState<string[]>([]);
  const [analysis, setAnalysis] = useState<Analysis | null>(null);
  const [detail, setDetail] = useState<Trade | null>(null);
  const [adding, setAdding] = useState(false);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    try {
      const d = await api.trades();
      setTrades(d.trades); setTotals(d.totals); setReasons(d.exit_reasons);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not load the journal");
    }
  }, []);

  useEffect(() => { load(); }, [load]);
  useEffect(() => {
    if (tab === "analysis") api.journalStats().then(setAnalysis).catch(() => {});
  }, [tab]);

  const cols: Column<Trade>[] = [
    { key: "id", label: "#", num: true, width: 52, sort: (r) => r.id,
      render: (r) => r.id },
    { key: "symbol", label: "Symbol", sort: (r) => r.symbol,
      render: (r) => <b>{r.symbol}</b> },
    { key: "setup", label: "Set", sort: (r) => r.setup,
      render: (r) => <Badge tone={r.setup === "A" ? "a" : "b"}>{r.setup}</Badge> },
    { key: "entry_date", label: "Entry date", sort: (r) => r.entry_date,
      render: (r) => r.entry_date },
    { key: "entry_price", label: "Entry price", num: true,
      sort: (r) => r.entry_price, render: (r) => inr2(r.entry_price) },
    { key: "stop_price", label: "Stop", num: true, sort: (r) => r.stop_price,
      render: (r) => inr2(r.stop_price) },
    { key: "quantity", label: "Qty", num: true, sort: (r) => r.quantity,
      render: (r) => r.quantity },
    { key: "initial_risk", label: "1R", num: true, sort: (r) => r.initial_risk,
      render: (r) => inr(r.initial_risk) },
    { key: "exit_price", label: "Exit", num: true, sort: (r) => r.exit_price,
      render: (r) => r.exit_price ? inr2(r.exit_price)
        : <Badge tone="neutral">open</Badge> },
    { key: "pnl", label: "P&L", num: true, sort: (r) => r.pnl,
      render: (r) => r.pnl == null ? <span className="muted">—</span>
        : <span className={r.pnl > 0 ? "pos" : "neg"}>{inr(r.pnl)}</span> },
    { key: "r_multiple", label: "R", num: true, sort: (r) => r.r_multiple,
      render: (r) => signed(r.r_multiple) },
    { key: "days_held", label: "Days", num: true, sort: (r) => r.days_held,
      render: (r) => r.days_held ?? "—" },
    { key: "exit_reason", label: "Reason", sort: (r) => r.exit_reason,
      render: (r) => <span className="muted">{r.exit_reason ?? ""}</span> },
  ];

  return (
    <>
      <div className="topbar">
        <div>
          <h1>Journal</h1>
          <div className="sub">Record every trade, then change rules from evidence</div>
        </div>
        <div className="topbar-actions">
          <Button variant="primary" icon="plus" onClick={() => setAdding(true)}>
            Log a trade
          </Button>
        </div>
      </div>

      <div className="page">
        {error && <Note tone="fail">{error}</Note>}

        <div className="tabs">
          <button className={`tab ${tab === "trades" ? "on" : ""}`}
                  onClick={() => setTab("trades")}>Trades</button>
          <button className={`tab ${tab === "analysis" ? "on" : ""}`}
                  onClick={() => setTab("analysis")}>Analysis</button>
        </div>

        {tab === "trades" && (
          trades === null ? <Card><Spinner /></Card>
          : trades.length === 0 ? (
            <Card>
              <Empty icon="book" title="No trades recorded yet">
                Open any setup in the Scanner and hit <b>Log this trade</b> — that
                captures all 23 entry fields automatically. The framework asks for
                10+ closed trades before the analysis means anything, and 20+
                before changing any rule.
              </Empty>
            </Card>
          ) : (
            <>
              <div className="grid" style={{ marginBottom: 16 }}>
                <Stat label="Open" value={totals.open} />
                <Stat label="Closed" value={totals.closed} />
                <Stat label="Total R" value={signed(totals.total_r, 2)} />
              </div>
              <Card pad={false}>
                <DataTable rows={trades} cols={cols} rowKey={(r) => r.id}
                           initialSort={{ key: "id", asc: false }}
                           onRow={setDetail} />
              </Card>
            </>
          )
        )}

        {tab === "analysis" && <AnalysisView a={analysis} />}
      </div>

      {detail && (
        <TradeDetail trade={detail} reasons={reasons}
                     onClose={() => setDetail(null)}
                     onChanged={() => { setDetail(null); load(); }} />
      )}
      {adding && (
        <AddTrade onClose={() => setAdding(false)}
                  onSaved={() => { setAdding(false); load(); }} />
      )}
    </>
  );
}

function StatTable({ title, rows }: {
  title: string; rows: [string, Stats | undefined][];
}) {
  const any = rows.some(([, s]) => s?.n);
  if (!any) return null;
  return (
    <Card>
      <div className="card-h"><h3>{title}</h3></div>
      <div className="tbl-wrap">
        <table className="tbl">
          <thead>
            <tr>
              <th></th>
              <th className="num"><Term>N</Term></th>
              <th className="num"><Term>Win</Term></th>
              <th className="num"><Term>Avg R</Term></th>
              <th className="num"><Term>Total R</Term></th>
              <th className="num"><Term>PF</Term></th>
            </tr>
          </thead>
          <tbody>
            {rows.map(([label, s]) => (
              <tr key={label}>
                <td>{label}</td>
                {s?.n ? (
                  <>
                    <td className="num">{s.n}</td>
                    <td className="num">{s.win_rate}%</td>
                    <td className="num">{signed(s.avg_r)}R</td>
                    <td className="num">{signed(s.total_r, 1)}R</td>
                    <td className="num">{s.profit_factor ?? "—"}</td>
                  </>
                ) : <td className="num muted" colSpan={5}>—</td>}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Card>
  );
}

function AnalysisView({ a }: { a: Analysis | null }) {
  if (!a) return <Card><Spinner /></Card>;
  if (!a.closed_count) {
    return (
      <Card>
        <Empty icon="clock" title="No closed trades yet">
          {a.notes.join(" ")}
        </Empty>
      </Card>
    );
  }
  const o = a.overall;
  return (
    <>
      {a.notes.map((n) => <Note key={n}>{n}</Note>)}
      <Card>
        <div className="grid">
          <Stat label="Closed" value={a.closed_count} />
          <Stat label="Win rate" value={`${o.win_rate}%`} />
          <Stat label="Avg R" value={signed(o.avg_r)} />
          <Stat label="Total R" value={signed(o.total_r, 1)} />
          <Stat label="Profit factor" value={o.profit_factor ?? "—"} />
          <Stat label="Best / worst" value={`${o.best_r} / ${o.worst_r}`} />
        </div>
      </Card>

      <StatTable title="By setup grade — does the B-setup carry its weight?"
                 rows={Object.entries(a.by_setup ?? {})
                   .map(([k, v]) => [`${k}-setup`, v])} />
      <StatTable title="By Layer 3 signal — which one predicts in YOUR trades"
                 rows={Object.entries(a.by_signal ?? {}).flatMap(([k, v]) =>
                   [[k, v.yes] as [string, Stats],
                    [`  ↳ without`, v.no] as [string, Stats]])} />
      <StatTable title="By regime — is the VIX filter helping or costing?"
                 rows={[...Object.entries(a.by_regime ?? {}),
                        ...Object.entries(a.by_vix_band ?? {})]} />
      <StatTable title="By entry location — does buying near the 20 EMA pay?"
                 rows={Object.entries(a.by_entry_location ?? {})} />
      {Object.entries(a.by_rank ?? {}).map(([mode, buckets]) => (
        <StatTable key={mode} title={`By rank at entry — ${mode}`}
                   rows={Object.entries(buckets)
                     .map(([k, v]) => [k.replace(/_/g, "–"), v])} />
      ))}
      <StatTable title="By exit reason"
                 rows={Object.entries(a.by_exit_reason ?? {})} />
    </>
  );
}

function TradeDetail({ trade: t, reasons, onClose, onChanged }: {
  trade: Trade; reasons: string[]; onClose: () => void; onChanged: () => void;
}) {
  const [price, setPrice] = useState("");
  const [when, setWhen] = useState("");
  const [reason, setReason] = useState(reasons[0] ?? "manual");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const entry: [string, unknown][] = [
    ["RS at entry", t.rs_at_entry], ["EMA band", t.ema_band_at_entry],
    ["RSI", t.rsi_at_entry], ["ADX", t.adx_at_entry],
    ["+DI", t.plus_di_at_entry], ["−DI", t.minus_di_at_entry],
    ["MACD line", t.macd_line_at_entry], ["MACD hist", t.macd_hist_at_entry],
    ["Volume vs avg", t.volume_ratio], ["EMA stack", t.ema_stack],
    ["VIX", t.vix_at_entry], ["Regime", t.regime_at_entry],
    ["Quality", t.quality_score],
    ["Rank", t.rank_at_entry ? `#${t.rank_at_entry} (${t.rank_mode})` : null],
  ];

  async function close() {
    if (!price) { setError("Exit price is required"); return; }
    setBusy(true); setError("");
    try {
      await api.closeTrade(t.id, { exit_price: Number(price),
        exit_date: when || null, exit_reason: reason });
      onChanged();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not close");
      setBusy(false);
    }
  }

  async function remove() {
    if (!confirm(`Delete trade #${t.id} (${t.symbol})? This cannot be undone.`)) return;
    await api.deleteTrade(t.id);
    onChanged();
  }

  return (
    <Modal wide onClose={onClose}
           title={<span style={{ display: "flex", gap: 10, alignItems: "center" }}>
             #{t.id} {t.symbol}
             <Badge tone={t.setup === "A" ? "a" : "b"}>{t.setup}</Badge>
             <Badge tone={t.is_open ? "neutral" : "pass"} soft={!t.is_open}>
               {t.is_open ? "open" : "closed"}</Badge>
           </span>}
           header={t.r_multiple != null ? (
             <div style={{ marginLeft: "auto", fontSize: 20, fontWeight: 700 }}>
               {signed(t.r_multiple)}R
             </div>) : undefined}>

      {error && <Note tone="fail">{error}</Note>}

      <div className="grid">
        <Stat label="Entry price" value={inr2(t.entry_price)} />
        <Stat label="Stop price" value={inr2(t.stop_price)} />
        <Stat label="Quantity" value={t.quantity} />
        <Stat label="1R" value={inr(t.initial_risk)} />
        {t.exit_price != null && <Stat label="Exit" value={inr2(t.exit_price)} />}
        {t.pnl != null && <Stat label="P&L" value={inr(t.pnl)}
                                tone={t.pnl > 0 ? "pass" : "fail"} />}
        {t.days_held != null && <Stat label="Days" value={t.days_held} />}
      </div>

      <div className="box">
        <h4>Conditions at entry</h4>
        <div className="grid">
          {entry.map(([k, v]) => (
            <Stat key={k} label={k} value={v == null ? "—" : String(v)} />
          ))}
        </div>
      </div>

      {t.upgrade_trigger && (
        <div className="box"><h4>Upgrade trigger</h4>
          <span style={{ fontSize: 12.5 }}>{t.upgrade_trigger}</span></div>
      )}
      {t.notes && (
        <div className="box"><h4>Notes</h4>
          <span style={{ fontSize: 12.5 }}>{t.notes}</span></div>
      )}

      {t.is_open && (
        <div className="box">
          <h4>Close this trade</h4>
          <div className="row">
            <div style={{ width: 140 }}>
              <Field label="Exit price">
                <input type="number" step="0.05" value={price}
                       onChange={(e) => setPrice(e.target.value)} />
              </Field>
            </div>
            <div style={{ width: 160 }}>
              <Field label="Exit date">
                <input type="date" value={when}
                       onChange={(e) => setWhen(e.target.value)} />
              </Field>
            </div>
            <div style={{ width: 200 }}>
              <Field label="Reason">
                <select value={reason} onChange={(e) => setReason(e.target.value)}>
                  {reasons.map((r) => <option key={r}>{r}</option>)}
                </select>
              </Field>
            </div>
            <Button variant="primary" onClick={close} disabled={busy}>
              {busy ? "Closing…" : "Close trade"}
            </Button>
          </div>
        </div>
      )}

      <div style={{ marginTop: 16 }}>
        <Button variant="danger" size="sm" icon="trash" onClick={remove}>
          Delete trade
        </Button>
      </div>
    </Modal>
  );
}


/** Log a trade by hand.
 *
 * Logging from a scan row captures all 23 entry fields; this does not, so the
 * trade cannot contribute to the signal analysis. The form says so rather than
 * letting you discover it later when the numbers look thin. */
function AddTrade({ onClose, onSaved }: {
  onClose: () => void; onSaved: () => void;
}) {
  const [symbol, setSymbol] = useState("");
  const [setup, setSetup] = useState("A");
  const [price, setPrice] = useState("");
  const [stop, setStop] = useState("");
  const [qty, setQty] = useState("");
  const [when, setWhen] = useState("");
  const [notes, setNotes] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const entry = Number(price), stopN = Number(stop), qtyN = Number(qty);
  const oneR = entry && stopN && qtyN ? (entry - stopN) * qtyN : null;

  async function save() {
    if (!symbol || !entry || !stopN || !qtyN) {
      setError("Symbol, entry, stop and quantity are all required");
      return;
    }
    setBusy(true); setError("");
    try {
      await api.addTrade({
        symbol: symbol.trim().toUpperCase(), setup,
        entry_price: entry, stop_price: stopN, quantity: qtyN,
        entry_date: when || null, notes: notes || null,
      });
      onSaved();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not save");
      setBusy(false);
    }
  }

  return (
    <Modal title="Log a trade" onClose={onClose}>
      {error && <Note tone="fail">{error}</Note>}
      <div className="grid" style={{ gridTemplateColumns: "repeat(3, 1fr)" }}>
        <Field label="Symbol">
          <input value={symbol} autoFocus placeholder="AUROPHARMA"
                 onChange={(e) => setSymbol(e.target.value)} />
        </Field>
        <Field label="Setup">
          <select value={setup} onChange={(e) => setSetup(e.target.value)}>
            <option value="A">A</option><option value="B">B</option>
          </select>
        </Field>
        <Field label="Entry date" hint="Defaults to today.">
          <input type="date" value={when} onChange={(e) => setWhen(e.target.value)} />
        </Field>
        <Field label="Entry price">
          <input type="number" step="0.05" value={price}
                 onChange={(e) => setPrice(e.target.value)} />
        </Field>
        <Field label="Stop price" hint="Must be below entry.">
          <input type="number" step="0.05" value={stop}
                 onChange={(e) => setStop(e.target.value)} />
        </Field>
        <Field label="Quantity">
          <input type="number" value={qty}
                 onChange={(e) => setQty(e.target.value)} />
        </Field>
      </div>

      {oneR != null && oneR > 0 && (
        <div className="grid" style={{ marginTop: 14 }}>
          <Stat label="1R" value={inr(oneR)} sub="risked if the stop is hit" />
          <Stat label="Capital" value={inr(entry * qtyN)} sub="deployed" />
        </div>
      )}

      <div style={{ marginTop: 14 }}>
        <Field label="Notes" hint="Why you took it.">
          <input value={notes} onChange={(e) => setNotes(e.target.value)} />
        </Field>
      </div>

      <Note tone="info">
        Logged by hand, so the entry-condition fields stay empty and this trade
        cannot feed the signal analysis. To capture all 23 fields, open the
        setup in the Scanner and use <b>Log this trade</b> there instead.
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
