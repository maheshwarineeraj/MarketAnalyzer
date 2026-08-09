import { useCallback, useEffect, useState } from "react";
import {
  api, ApiError, type BookReview, type ExitTrigger, type PositionReview,
} from "../lib/api";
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

const STAGE_TONE = { initial: "neutral", breakeven: "accent", trailing: "pass" } as const;
const ACTION_TONE = { exit: "fail", trim: "warn", tighten: "warn", hold: "neutral" } as const;

type Tone = "a" | "b" | "pass" | "warn" | "fail" | "accent" | "neutral";

export function Positions() {
  const [data, setData] = useState<BookReview | null>(null);
  const [detail, setDetail] = useState<PositionReview | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const load = useCallback(async (noCache = false) => {
    setLoading(true);
    setError("");
    try {
      setData(await api.positionsReview(noCache));
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not review the book");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { load(); }, [load]);

  const cols: Column<PositionReview>[] = [
    { key: "symbol", label: "Symbol", sort: (r) => r.symbol,
      render: (r) => <b>{r.symbol}</b> },
    { key: "setup", label: "Set", sort: (r) => r.setup,
      render: (r) => <Badge tone={r.setup === "A" ? "a" : "b"}>{r.setup}</Badge> },
    { key: "quantity", label: "Qty", num: true, sort: (r) => r.quantity,
      render: (r) => r.quantity },
    { key: "entry_price", label: "Entry", num: true, sort: (r) => r.entry_price,
      help: "Your fill. 1R and every stop milestone are measured from this.",
      render: (r) => inr2(r.entry_price) },
    { key: "last_close", label: "Last", num: true, sort: (r) => r.last_close,
      render: (r) => inr2(r.last_close) },
    { key: "open_pnl", label: "P&L", num: true, sort: (r) => r.open_pnl,
      render: (r) => <span className={r.open_pnl > 0 ? "pos" : r.open_pnl < 0 ? "neg" : ""}>
        {inr(r.open_pnl)}</span> },
    { key: "open_r", label: "R", num: true, sort: (r) => r.open_r,
      render: (r) => signed(r.open_r) },
    { key: "mfe", label: "MFE", num: true, sort: (r) => r.stop.mfe_atr,
      render: (r) => `${r.stop.mfe_atr.toFixed(1)}×` },
    { key: "stop", label: "Stop", num: true, sort: (r) => r.stop.price,
      render: (r) => inr2(r.stop.price) },
    { key: "stage", label: "Stop stage", sort: (r) => r.stop.stage,
      render: (r) => <Badge tone={STAGE_TONE[r.stop.stage]} soft>
        {r.stop.stage}</Badge> },
    { key: "action", label: "Do", sort: (r) => r.action,
      render: (r) => r.action === "hold"
        ? <span className="muted">hold</span>
        : <Badge tone={ACTION_TONE[r.action as keyof typeof ACTION_TONE] as Tone}>
            {r.action}</Badge> },
    { key: "fired", label: "Triggered",
      render: (r) => r.fired.length
        ? <span className="wrap">{r.fired.map((t) => t.name).join(", ")}</span>
        : <span className="muted">—</span> },
  ];

  const t = data?.totals;

  return (
    <>
      <div className="topbar">
        <div>
          <h1>Positions</h1>
          <div className="sub">
            Stops, trails and the five exit triggers, applied to the open book
          </div>
        </div>
        <div className="topbar-actions">
          <Button icon="refresh" onClick={() => load(true)} disabled={loading}>
            {loading ? "Pricing…" : "Refresh"}
          </Button>
        </div>
      </div>

      <div className="page">
        {error && <Note tone="fail">{error}</Note>}

        {loading && !data ? (
          <Card>
            <div className="row" style={{ alignItems: "center", gap: 10 }}>
              <Spinner />
              <span className="muted">
                Pricing every held symbol — the stop ladder is replayed from the
                bars since entry.
              </span>
            </div>
          </Card>
        ) : !data ? null : data.reviews.length === 0 ? (
          <Card>
            <Empty icon="layers" title="No open positions">
              Source: <b>{data.source}</b>. Log a trade in the Journal and it
              appears here with its stop ladder.
            </Empty>
          </Card>
        ) : (
          <>
            {data.reviews.filter((r) => r.action !== "hold").map((r) => (
              <Note key={r.symbol} tone={r.action === "exit" ? "fail" : "warn"}>
                <b>{r.symbol}</b> — {r.headline}
              </Note>
            ))}
            {data.warnings.map((w) => <Note key={w}>{w}</Note>)}

            {t && (
              <div className="grid" style={{ marginBottom: 16 }}>
                <Stat label="Open" value={t.positions} />
                <Stat label="Open P&L" value={inr(t.open_pnl)}
                      sub={`${t.open_r >= 0 ? "+" : ""}${t.open_r.toFixed(2)}R`}
                      tone={t.open_pnl > 0 ? "pass" : t.open_pnl < 0 ? "fail" : undefined} />
                <Stat label="Still at risk" value={inr(t.risk_at_managed_stops)}
                      sub={`of ${inr(t.risk_at_entry_stops)} put up at entry`} />
                <Stat label="Locked in" value={inr(t.locked_in)}
                      sub="stops above entry"
                      tone={t.locked_in > 0 ? "pass" : undefined} />
                <Stat label="Stops moved" value={`${t.stops_moved} / ${t.positions}`} />
              </div>
            )}

            <Card pad={false}>
              <DataTable rows={data.reviews} cols={cols}
                         rowKey={(r) => r.symbol} onRow={setDetail} />
            </Card>

            <Card>
              <div className="card-h"><h3>Sector concentration</h3>
                <span className="sub">Layer 5B caps you at 2 per sector</span></div>
              <div className="grid">
                {Object.entries(data.portfolio.sector_counts).map(([k, v]) => (
                  <Stat key={k} label={k} value={`${v} / 2`}
                        tone={v >= 2 ? "warn" : undefined} />
                ))}
              </div>
            </Card>
          </>
        )}
      </div>

      {detail && (
        <PositionDetail review={detail} onClose={() => setDetail(null)}
                        onClosed={() => { setDetail(null); load(true); }} />
      )}
    </>
  );
}

/** The stop ladder as the framework states it, with this trade's numbers in it.
 *
 * A single "stop: ₹940" hides which rule produced it. Showing all three rungs
 * and which have been reached is the difference between a number to obey and
 * one you can check. */
function StopLadder({ r }: { r: PositionReview }) {
  const s = r.stop;
  const rungs: [string, string, number | null, boolean][] = [
    ["Initial", "2× ATR below entry, placed on the fill", s.initial, true],
    ["Breakeven", "once the trade is 1× ATR in profit", s.breakeven,
      s.breakeven != null],
    ["Trailing", s.swing_low != null
      ? `1× ATR below the ${s.swing_low_date} swing low of ${inr2(s.swing_low)}`
      : "1× ATR below the most recent swing low — none has printed yet",
      s.trail, s.trail != null],
  ];
  return (
    <div className="tbl-wrap">
      <table className="tbl">
        <thead>
          <tr><th><Term>Rung</Term></th><th>Rule</th>
              <th className="num"><Term>Level</Term></th><th></th></tr>
        </thead>
        <tbody>
          {rungs.map(([name, rule, level, reached]) => (
            <tr key={name}>
              <td><b>{name}</b></td>
              <td className="wrap muted">{rule}</td>
              <td className="num">{level == null ? "—" : inr2(level)}</td>
              <td>{reached
                ? <Badge tone="pass" soft>reached</Badge>
                : <Badge tone="neutral">not yet</Badge>}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function TriggerList({ triggers }: { triggers: ExitTrigger[] }) {
  return (
    <div className="tbl-wrap">
      <table className="tbl">
        <thead>
          <tr><th></th>
              <th><Term help="One of the five conditions the framework exits on. All five are listed every time, fired or not, so a quiet one is visibly quiet rather than absent.">Trigger</Term></th>
              <th>Value</th><th>Reading</th></tr>
        </thead>
        <tbody>
          {triggers.map((t) => (
            <tr key={t.id}>
              <td>{t.fired
                ? <Badge tone="fail">{t.action}</Badge>
                : <span className="muted">·</span>}</td>
              <td><b>{t.name}</b></td>
              <td className="muted">{t.value}</td>
              <td className="wrap">{t.detail}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function PositionDetail({ review: r, onClose, onClosed }: {
  review: PositionReview; onClose: () => void; onClosed: () => void;
}) {
  const suggested = r.fired.find((t) => t.exit_reason)?.exit_reason ?? "manual";
  const [price, setPrice] = useState(String(r.last_close));
  const [reason, setReason] = useState(suggested);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function closeTrade() {
    if (r.trade_id == null) return;
    setBusy(true); setError("");
    try {
      await api.closeTrade(r.trade_id, {
        exit_price: Number(price), exit_reason: reason,
      });
      onClosed();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not close the trade");
      setBusy(false);
    }
  }

  return (
    <Modal wide onClose={onClose}
           title={<span style={{ display: "flex", gap: 10, alignItems: "center" }}>
             {r.symbol}
             <Badge tone={r.setup === "A" ? "a" : "b"}>{r.setup}</Badge>
             <Badge tone={STAGE_TONE[r.stop.stage]} soft>{r.stop.stage} stop</Badge>
           </span>}
           header={<div style={{ marginLeft: "auto", fontSize: 20, fontWeight: 700 }}>
             {signed(r.open_r)}R
           </div>}>

      {error && <Note tone="fail">{error}</Note>}
      {r.action !== "hold" && (
        <Note tone={r.action === "exit" ? "fail" : "warn"}>{r.headline}</Note>
      )}
      {r.warnings.map((w) => <Note key={w}>{w}</Note>)}

      <div className="grid">
        <Stat label="Entry" value={inr2(r.entry_price)} sub={r.entry_date}
              help="Your fill. 1R and every stop milestone are measured from this." />
        <Stat label="Last close" value={inr2(r.last_close)} sub={r.as_of} />
        <Stat label="Quantity" value={r.quantity} />
        <Stat label="Open P&L" value={inr(r.open_pnl)}
              sub={`${r.open_pnl_pct >= 0 ? "+" : ""}${r.open_pnl_pct.toFixed(1)}%`}
              tone={r.open_pnl > 0 ? "pass" : r.open_pnl < 0 ? "fail" : undefined} />
        <Stat label="Best excursion" value={`${r.stop.mfe_atr.toFixed(2)}× ATR`}
              sub={`${inr2(r.stop.peak)} on ${r.stop.peak_date}`} />
        <Stat label="Days held" value={r.days_held ?? "—"} />
        <Stat label="Still at risk" value={inr(r.risk_now)}
              sub={`of ${inr(r.initial_risk)} at entry`} />
        {r.locked_in > 0 && (
          <Stat label="Locked in" value={inr(r.locked_in)} tone="pass"
                sub="the stop sits above entry" />
        )}
      </div>

      <div className="box">
        <h4>Stop — ₹{r.stop.price.toLocaleString("en-IN",
          { minimumFractionDigits: 2, maximumFractionDigits: 2 })}</h4>
        <p style={{ fontSize: 12.5, marginBottom: 10 }}>{r.stop.basis}</p>
        <StopLadder r={r} />
        <p className="muted" style={{ fontSize: 12, marginTop: 8 }}>
          Milestones measured in an ATR of {inr2(r.atr)} ({r.atr_source}).
        </p>
      </div>

      <div className="box">
        <h4>Exit triggers</h4>
        <TriggerList triggers={r.triggers} />
      </div>

      {r.trade_id != null && (
        <div className="box">
          <h4>Close this trade</h4>
          <div className="row">
            <div style={{ width: 140 }}>
              <Field label="Exit price">
                <input type="number" step="0.05" value={price}
                       onChange={(e) => setPrice(e.target.value)} />
              </Field>
            </div>
            <div style={{ width: 240 }}>
              <Field label="Reason"
                     hint={r.fired.length ? "Prefilled from the trigger that fired."
                                          : undefined}>
                <input value={reason} onChange={(e) => setReason(e.target.value)} />
              </Field>
            </div>
            <Button variant="primary" onClick={closeTrade} disabled={busy}>
              {busy ? "Closing…" : "Close trade"}
            </Button>
          </div>
        </div>
      )}
    </Modal>
  );
}
