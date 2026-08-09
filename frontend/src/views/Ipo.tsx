/* IPO Tracker — the Recently-Listed Breakout module.
 *
 * The view is built around one idea: a listing's position in its lifecycle
 * explains more about it than any single reading does. So the board is grouped
 * by state rather than by score, and every card says which rule stopped it
 * rather than only that it stopped.
 *
 * Two things are shown that the swing views have no equivalent for:
 *
 *   - the data-integrity panel, because four of this module's gates read
 *     fields no feed supplies, and a verdict resting on absent data has to
 *     look different from one that does not;
 *   - the shadow banner, because in shadow mode a signal is a record, not an
 *     instruction, and nothing on screen should read as the latter. */

import { useCallback, useEffect, useMemo, useState } from "react";
import {
  api, ApiError,
  type IpoCandidate, type IpoCheck, type IpoFactsPayload,
  type IpoScoreComponent,
  type IpoScanResult, type IpoTrade, type IpoUnlock,
} from "../lib/api";
import {
  Badge, Button, Card, DataTable, Empty, Field, Modal, Note, Spinner, Stat,
  type Column,
} from "../components/ui";
import { Icon } from "../components/Icon";

type Tone = "a" | "b" | "pass" | "warn" | "fail" | "accent" | "neutral";

const STATE_TONE: Record<string, Tone> = {
  TRACKING: "neutral", EARLY: "warn", MATURE: "pass",
  LATE: "accent", GRADUATED: "neutral",
};

const CHECK_TONE: Record<string, Tone> = {
  PASS: "pass", REJECT: "fail", REJECT_DATA: "fail",
  UNVERIFIED: "warn", FLAG: "warn", SKIPPED: "neutral",
};

const money = (n: number | null | undefined) =>
  n == null ? "—" : `₹${n.toLocaleString("en-IN", { maximumFractionDigits: 2 })}`;

function CheckRow({ c }: { c: IpoCheck }) {
  return (
    <div className="ipo-check">
      <span className="ipo-check-id">{c.id}</span>
      <Badge tone={CHECK_TONE[c.state] ?? "neutral"} soft>{c.state}</Badge>
      <div className="ipo-check-body">
        <div className="ipo-check-name">
          {c.name}
          {c.value ? <span className="muted"> · {c.value}</span> : null}
        </div>
        <div className="ipo-check-detail">{c.detail}</div>
      </div>
    </div>
  );
}

/* ---------------- facts editor ---------------- */

function FactsModal({ symbol, onClose }: { symbol: string; onClose: () => void }) {
  const [data, setData] = useState<IpoFactsPayload | null>(null);
  const [values, setValues] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [unlock, setUnlock] = useState({
    event_type: "anchor_t1", unlock_date: "", pct_of_equity: "",
    holder_count: "", source: "RHP",
  });

  /* Merge rather than replace. `form` and `event_types` describe the editor
   * itself, not the symbol, so a response that omits them must never be able
   * to blank the inputs — which is exactly what a save or a fetch used to do,
   * leaving a modal with no fields and an empty event dropdown. */
  const absorb = useCallback((d: IpoFactsPayload) => {
    setData((prev) => ({
      ...d,
      form: d.form ?? prev?.form,
      event_types: d.event_types ?? prev?.event_types,
    }));
    setValues((prev) => {
      const next = { ...prev };
      for (const [k, v] of Object.entries(d.facts))
        if (v.value != null) next[k] = String(v.value);
      return next;
    });
  }, []);

  const load = useCallback(async () => {
    try {
      const d = await api.ipoFacts(symbol);
      const seeded: Record<string, string> = {};
      for (const [k, v] of Object.entries(d.facts))
        seeded[k] = v.value == null ? "" : String(v.value);
      setValues(seeded);
      setData(d);
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : String(e));
    }
  }, [symbol]);

  useEffect(() => { void load(); }, [load]);

  async function save() {
    setBusy(true); setErr(null); setMsg(null);
    try {
      const payload: Record<string, number | null> = {};
      for (const [k, v] of Object.entries(values))
        if (v.trim() !== "") payload[k] = Number(v);
      const d = await api.saveIpoFacts(symbol, payload);
      absorb(d);
      setMsg(d.written.length ? `Saved ${d.written.join(", ")}` : "Nothing to save");
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : String(e));
    } finally { setBusy(false); }
  }

  async function fetchFromSites() {
    setBusy(true); setErr(null); setMsg(null);
    try {
      const d = await api.fetchIpoFacts(symbol);
      absorb(d);
      setMsg(d.found && Object.keys(d.found).length
        ? `Found ${Object.keys(d.found).join(", ")}`
        : (d.errors?.[0] ?? "Nothing found — enter it by hand."));
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : String(e));
    } finally { setBusy(false); }
  }

  async function addUnlock() {
    if (!unlock.unlock_date) { setErr("An unlock needs a date."); return; }
    setBusy(true); setErr(null);
    try {
      const d = await api.addIpoUnlock(symbol, {
        event_type: unlock.event_type,
        unlock_date: unlock.unlock_date,
        pct_of_equity: unlock.pct_of_equity ? Number(unlock.pct_of_equity) : null,
        holder_count: unlock.holder_count ? Number(unlock.holder_count) : null,
        source: unlock.source,
      });
      absorb(d);
      setUnlock({ ...unlock, unlock_date: "", pct_of_equity: "", holder_count: "" });
      setMsg("Unlock recorded — it replaces the computed one at that date.");
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : String(e));
    } finally { setBusy(false); }
  }

  return (
    <Modal title={`${symbol} — IPO facts`} onClose={onClose} wide>
      {!data ? <Spinner /> : (
        <div className="ipo-facts">
          <Note tone="info">
            These are the fields no price feed carries. Anything you type here
            outranks a scraped or computed value and is never overwritten by
            one.
          </Note>

          <div className="ipo-facts-grid">
            {(data.form ?? []).map((f) => {
              const cur = data.facts[f.field];
              return (
                <Field key={f.field} label={f.label} hint={f.help}>
                  <input
                    type="number" step="any" value={values[f.field] ?? ""}
                    onChange={(e) =>
                      setValues({ ...values, [f.field]: e.target.value })}
                  />
                  <div className="ipo-facts-meta">
                    {cur ? (
                      <>
                        <Badge tone={cur.provenance === "manual" ? "pass" : "neutral"} soft>
                          {cur.provenance}
                        </Badge>
                        <span className="muted"> as of {cur.as_of}</span>
                        {cur.stale ? <Badge tone="warn" soft>stale</Badge> : null}
                      </>
                    ) : <span className="muted">not on file</span>}
                    {f.required_for.length ? (
                      <span className="muted"> · needed by {f.required_for.join(", ")}</span>
                    ) : null}
                  </div>
                </Field>
              );
            })}
          </div>

          <div className="row">
            <Button variant="primary" onClick={() => void save()} disabled={busy}>
              Save
            </Button>
            <Button icon="refresh" onClick={() => void fetchFromSites()} disabled={busy}>
              Fetch from IPO sites
            </Button>
            {busy ? <Spinner /> : null}
          </div>
          {msg ? <Note tone="info">{msg}</Note> : null}
          {err ? <Note tone="warn">{err}</Note> : null}

          <h4>Unlock calendar</h4>
          <p className="muted">
            Dates marked <em>computed</em> come from the standard lock-in
            timings, not from a disclosure. Recording a disclosed date replaces
            the computed one.
          </p>
          {data.unlocks.length ? (
            <table className="tbl">
              <thead>
                <tr><th>Event</th><th>Date</th><th>% equity</th>
                  <th>Holders</th><th>Source</th><th /></tr>
              </thead>
              <tbody>
                {data.unlocks.map((u) => (
                  <tr key={`${u.event_type}-${u.unlock_date}`}>
                    <td>{u.label}</td>
                    <td>{u.unlock_date}</td>
                    <td>{u.pct_of_equity == null ? "—" : `${u.pct_of_equity}%`}</td>
                    <td>{u.holder_count ?? "—"}</td>
                    <td>
                      <Badge tone={u.computed ? "neutral" : "pass"} soft>
                        {u.computed ? "computed" : u.source}
                      </Badge>
                    </td>
                    <td>
                      {u.id != null ? (
                        <Button size="sm" variant="subtle" icon="trash"
                                onClick={() => {
                                  void api.deleteIpoUnlock(u.id!).then(load);
                                }}>
                          Remove
                        </Button>
                      ) : null}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : <p className="muted">No calendar yet — one is built on the next scan.</p>}

          <div className="ipo-unlock-form">
            <Field label="Event">
              <select value={unlock.event_type}
                      onChange={(e) => setUnlock({ ...unlock, event_type: e.target.value })}>
                {(data.event_types ?? []).map((t) => (
                  <option key={t.value} value={t.value}>{t.label}</option>
                ))}
              </select>
            </Field>
            <Field label="Unlock date">
              <input type="date" value={unlock.unlock_date}
                     onChange={(e) => setUnlock({ ...unlock, unlock_date: e.target.value })} />
            </Field>
            <Field label="% of equity" hint="Drives the R201 materiality test">
              <input type="number" step="any" value={unlock.pct_of_equity}
                     onChange={(e) => setUnlock({ ...unlock, pct_of_equity: e.target.value })} />
            </Field>
            <Field label="Holders" hint="Under 10 tightens the bar to 1.5% (R204)">
              <input type="number" value={unlock.holder_count}
                     onChange={(e) => setUnlock({ ...unlock, holder_count: e.target.value })} />
            </Field>
          </div>
          <div className="row">
            <Button variant="primary" onClick={() => void addUnlock()}
                    disabled={busy}>
              Add unlock
            </Button>
          </div>
        </div>
      )}
    </Modal>
  );
}

/* ---------------- candidate detail ---------------- */

function CandidateDetail({ c, onClose, onEditFacts }: {
  c: IpoCandidate; onClose: () => void; onEditFacts: () => void;
}) {
  const gateChecks = c.gates.checks ?? [];
  return (
    <Modal title={`${c.symbol} — ${c.name}`} onClose={onClose} wide
           header={
             <div className="row">
               <Badge tone={STATE_TONE[c.state.state] ?? "neutral"}>
                 {c.state.label} · session {c.state.session_age}
               </Badge>
               {c.state.tier ? <Badge soft>Tier {c.state.tier}</Badge> : null}
               {c.unverified.length ? (
                 <Badge tone="warn">unverified: {c.unverified.join(", ")}</Badge>
               ) : null}
             </div>
           }>
      <div className="ipo-detail">
        <p className="ipo-state-meaning">{c.state.meaning}</p>
        {c.state.sessions_to_next != null && c.state.next_state ? (
          <p className="muted">
            {c.state.sessions_to_next} sessions to {c.state.next_state}.
          </p>
        ) : null}

        {c.blocked_by ? (
          <Note tone="warn">
            <b>{c.blocked_by}</b> — {c.reason}
          </Note>
        ) : null}

        {c.missing_facts.length ? (
          <Note tone="warn">
            Missing: {c.missing_facts.join(", ")}.{" "}
            <Button size="sm" onClick={onEditFacts}>Enter them</Button>
          </Note>
        ) : null}

        <div className="grid">
          <Stat label="Last close" value={money(c.last_close)} />
          <Stat label="Median turnover"
                value={c.median_turnover_cr == null ? "—"
                  : `₹${c.median_turnover_cr} Cr`} />
          <Stat label="Series" value={c.series ?? "—"} />
          <Stat label="Sector" value={c.sector ?? "unclassified"} />
        </div>

        <h4>R1xx — hard exclusions</h4>
        {gateChecks.map((k: IpoCheck) => <CheckRow key={k.id} c={k} />)}

        {c.base_checks.length ? (
          <>
            <h4>R3xx — base detection</h4>
            {c.base_checks.map((k: IpoCheck) => <CheckRow key={k.id} c={k} />)}
          </>
        ) : null}

        {c.score ? (
          <>
            <h4>
              Confidence score — {c.score.total}
              <span className="muted"> (range {c.score.range.join(" to ")})</span>
            </h4>
            <p className="muted">
              Sets position size only. It cannot admit a stock the gates
              rejected.
            </p>
            <table className="tbl">
              <tbody>
                {c.score.components.map((s: IpoScoreComponent) => (
                  <tr key={s.key} className={s.available ? "" : "dim"}>
                    <td className="ipo-score-points">
                      {s.points > 0 ? `+${s.points}` : s.points}
                    </td>
                    <td>{s.label}</td>
                    <td>{s.value}</td>
                    <td className="ipo-score-detail">{s.detail}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </>
        ) : null}

        {c.trigger_checks.length ? (
          <>
            <h4>R4xx — trigger</h4>
            {c.trigger_checks.map((k: IpoCheck) => <CheckRow key={k.id} c={k} />)}
          </>
        ) : null}

        {c.sizing ? (
          <>
            <h4>R5xx — sizing</h4>
            {((c.sizing.checks as IpoCheck[]) ?? []).map((k) => (
              <CheckRow key={k.id} c={k} />
            ))}
          </>
        ) : null}

        {c.unlocks.length ? (
          <>
            <h4>Unlock calendar</h4>
            <table className="tbl">
              <thead>
                <tr><th>Event</th><th>Date</th><th>Away</th>
                  <th>Material</th><th>Source</th></tr>
              </thead>
              <tbody>
                {c.unlocks.map((u: IpoUnlock) => (
                  <tr key={`${u.event_type}-${u.unlock_date}`}
                      className={u.in_blackout ? "ipo-blackout" : ""}>
                    <td>{u.label}</td>
                    <td>{u.unlock_date}</td>
                    <td>{u.days_away} d</td>
                    <td>
                      {u.material
                        ? <Badge tone="fail" soft>{u.in_blackout ? "blackout" : "material"}</Badge>
                        : <span className="muted">no</span>}
                      <div className="ipo-check-detail">{u.basis}</div>
                    </td>
                    <td>
                      <Badge tone={u.computed ? "neutral" : "pass"} soft>
                        {u.computed ? "computed" : u.source}
                      </Badge>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </>
        ) : null}

        <div className="row">
          <Button icon="sliders" onClick={onEditFacts}>Edit IPO facts</Button>
        </div>
      </div>
    </Modal>
  );
}

/* ---------------- main view ---------------- */

export function Ipo() {
  const [result, setResult] = useState<IpoScanResult | null>(null);
  const [running, setRunning] = useState(false);
  const [stage, setStage] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<IpoCandidate | null>(null);
  const [factsFor, setFactsFor] = useState<string | null>(null);
  const [tab, setTab] = useState<"board" | "record" | "data">("board");
  const [trades, setTrades] = useState<IpoTrade[] | null>(null);

  async function runScan() {
    setRunning(true); setError(null); setStage("Starting");
    try {
      const { scan_id } = await api.startIpoScan(false);
      for (;;) {
        await new Promise((r) => setTimeout(r, 700));
        const s = await api.ipoScanStatus(scan_id);
        setStage(s.total ? `${s.stage} ${s.done}/${s.total}` : s.stage);
        if (s.status === "done") {
          setResult(await api.ipoScanResult(scan_id));
          break;
        }
        if (s.status === "error") { setError(s.error ?? "Scan failed"); break; }
      }
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e));
    } finally { setRunning(false); }
  }

  useEffect(() => {
    if (tab === "record" && trades == null)
      void api.ipoTrades().then((d) => setTrades(d.trades)).catch(() => setTrades([]));
  }, [tab, trades]);

  const cols: Column<IpoCandidate>[] = useMemo(() => [
    { key: "symbol", label: "Symbol", sort: (c) => c.symbol,
      render: (c) => <span className="mono">{c.symbol}</span> },
    { key: "state", label: "State", sort: (c) => c.state.session_age,
      render: (c) => (
        <Badge tone={STATE_TONE[c.state.state] ?? "neutral"} soft>
          {c.state.label} · s{c.state.session_age}
        </Badge>
      ) },
    { key: "close", label: "Close", sort: (c) => c.last_close ?? 0,
      render: (c) => money(c.last_close), num: true },
    { key: "turnover", label: "Turnover", sort: (c) => c.median_turnover_cr ?? 0,
      render: (c) => c.median_turnover_cr == null ? "—"
        : `₹${c.median_turnover_cr} Cr`, num: true },
    { key: "score", label: "Score", sort: (c) => c.score?.total ?? -99,
      render: (c) => c.score ? String(c.score.total) : "—", num: true },
    { key: "blocked", label: "Stopped at", sort: (c) => c.blocked_by ?? "",
      render: (c) => c.blocked_by
        ? <Badge tone="warn" soft>{c.blocked_by}</Badge>
        : <Badge tone="pass" soft>clear</Badge> },
    { key: "reason", label: "Why", sort: (c) => c.reason,
      render: (c) => <span className="ipo-reason">{c.reason}</span> },
  ], []);

  if (!result && !running) {
    return (
      <div className="page">
        <div className="topbar">
          <h2>IPO Tracker</h2>
          <p>
            Listings under 200 sessions old, on their own rules. The swing
            framework's moving averages do not exist yet for these names.
          </p>
        </div>
        <Empty icon="sparkle" title="No scan yet">
          <p>
            The daily sequence walks every mainboard listing from the exchange
            register, resolves its lifecycle state, and runs the module's rules
            in order.
          </p>
          <Button variant="primary" icon="scan" onClick={() => void runScan()}>
            Run the daily sequence
          </Button>
        </Empty>
        {error ? <Note tone="warn">{error}</Note> : null}
      </div>
    );
  }

  if (running) {
    return (
      <div className="page">
        <div className="topbar"><h2>IPO Tracker</h2></div>
        <Card><div className="row"><Spinner /> <span>{stage}</span></div></Card>
      </div>
    );
  }

  const r = result!;
  const di = r.data_integrity;
  const board = [...r.signals, ...r.watchlist];

  return (
    <div className="page">
      <div className="topbar">
        <div className="row ipo-split">
          <div>
            <h2>IPO Tracker</h2>
            <p>
              {r.scanned} listings · {r.duration_s.toFixed(1)}s · bar{" "}
              {r.scan_date}
            </p>
          </div>
          <Button icon="refresh" onClick={() => void runScan()}>Re-run</Button>
        </div>
      </div>

      {r.mode === "shadow" ? (
        <Note tone="info">
          <b>Shadow mode.</b> Signals are recorded and marked forward on the
          module's own rules — they are a record of what the rules would have
          done, not an instruction to trade. Nothing here reaches the journal
          or the open book.
        </Note>
      ) : null}

      <Card className={r.regime.allows_entries ? "ipo-regime open" : "ipo-regime shut"}>
        <div className="row ipo-split">
          <h3>
            <Icon name={r.regime.allows_entries ? "check" : "x"} />{" "}
            {r.regime.allows_entries ? "Entries permitted" : "Module shut"}
          </h3>
          <Badge soft>size ×{r.regime.size_mult.toFixed(2)}</Badge>
        </div>
        <p>{r.regime.reason}</p>
        <div className="ipo-regime-checks">
          {r.regime.checks.map((c: IpoCheck) => <CheckRow key={c.id} c={c} />)}
        </div>
      </Card>

      <div className="grid ipo-funnel">
        {[
          ["universe", "Listings"], ["state", "In an entry state"],
          ["gates", "Past R1xx"], ["base", "With a base"],
          ["trigger", "Triggered"], ["sized", "Sized"],
        ].map(([k, label]) => (
          <Stat key={k} label={label} value={String(r.funnel[k] ?? 0)} />
        ))}
      </div>

      <div className="tabs">
        {(["board", "record", "data"] as const).map((t) => (
          <button key={t} className={tab === t ? "tab on" : "tab"}
                  onClick={() => setTab(t)}>
            {t === "board" ? `Board (${board.length})`
              : t === "record" ? "Shadow record" : "Data integrity"}
          </button>
        ))}
      </div>

      {tab === "board" ? (
        <>
          {r.signals.length ? (
            <Card>
              <h3>Signals ({r.signals.length})</h3>
              <DataTable rows={r.signals} cols={cols} rowKey={(c) => c.symbol}
                         onRow={setSelected} initialSort={{ key: "score", asc: false }} />
            </Card>
          ) : null}
          <Card>
            <h3>Watchlist ({r.watchlist.length})</h3>
            <p className="muted">
              Every listing that reached the rules and stopped, with the rule
              that stopped it.
            </p>
            <DataTable rows={r.watchlist} cols={cols} rowKey={(c) => c.symbol}
                       onRow={setSelected} initialSort={{ key: "state", asc: true }}
                       empty="Nothing reached the base rules." />
          </Card>
          {r.tracking.length ? (
            <Card>
              <h3>Tracking ({r.tracking.length})</h3>
              <p className="muted">
                Under session 12 — watchlist only, and where the unlock
                calendar gets built.
              </p>
              <DataTable rows={r.tracking} cols={cols} rowKey={(c) => c.symbol}
                         onRow={setSelected} initialSort={{ key: "state", asc: true }} />
            </Card>
          ) : null}
        </>
      ) : null}

      {tab === "record" ? (
        <Card>
          <h3>Shadow record</h3>
          <p className="muted">
            Marked forward on the module's own exit rules with no discretion.
            Read as "which signals beat which", not as what the strategy
            returns.
          </p>
          {Object.entries(r.kill_switches).map(([tier, ks]) => (
            <Note key={tier} tone={ks.active ? "info" : "warn"}>
              <b>Tier {tier}</b> — {ks.reason}
            </Note>
          ))}
          {trades == null ? <Spinner /> : trades.length === 0 ? (
            <p className="muted">No signals recorded yet.</p>
          ) : (
            <table className="tbl">
              <thead>
                <tr><th>Symbol</th><th>Tier</th><th>Signalled</th><th>Entry</th>
                  <th>Exit</th><th>Rule</th><th>R</th></tr>
              </thead>
              <tbody>
                {trades.map((t) => (
                  <tr key={t.id}>
                    <td className="mono">{t.symbol}</td>
                    <td>{t.tier}</td>
                    <td>{t.signal_date}</td>
                    <td>{money(t.entry_price)}</td>
                    <td>{money(t.exit_price)}</td>
                    <td>{t.exit_rule_id ?? "—"}</td>
                    <td className={(t.r_multiple ?? 0) >= 0 ? "pos" : "neg"}>
                      {t.r_multiple == null ? "—" : t.r_multiple.toFixed(2)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Card>
      ) : null}

      {tab === "data" ? (
        <Card>
          <h3>Data integrity</h3>
          <p className="muted">
            Section 8, step 14. Four of this module's gates read fields no feed
            supplies; a stock missing one is rejected rather than passed, which
            is why this list is usually long before you have filled anything in.
          </p>
          {Object.keys(di.missing_counts).length === 0 ? (
            <p>Every required input was available.</p>
          ) : (
            <table className="tbl">
              <thead><tr><th>Field</th><th>Listings blocked</th><th>Examples</th></tr></thead>
              <tbody>
                {Object.entries(di.missing_counts)
                  .sort((a, b) => b[1] - a[1])
                  .map(([field, n]) => (
                    <tr key={field}>
                      <td className="mono">{field}</td>
                      <td>{n}</td>
                      <td className="muted">
                        {(di.missing_by_field[field] ?? []).slice(0, 8).join(", ")}
                      </td>
                    </tr>
                  ))}
              </tbody>
            </table>
          )}

          {Object.keys(di.unverified_counts).length ? (
            <>
              <h4>Passed unverified</h4>
              <p className="muted">
                These rules did not reject only because their data policy is
                "flag". That is not the same as passing.
              </p>
              {Object.entries(di.unverified_counts).map(([rule, n]) => (
                <div key={rule}>
                  <Badge tone="warn" soft>{rule}</Badge> {n} listings
                </div>
              ))}
            </>
          ) : null}

          <h4>Needs manual entry ({di.needs_manual_entry_total})</h4>
          <div className="ipo-nudge-list">
            {di.needs_manual_entry.slice(0, 40).map((row) => (
              <button key={row.symbol} className="ipo-nudge"
                      onClick={() => setFactsFor(row.symbol)}>
                <span className="mono">{row.symbol}</span>
                <span className="muted">{row.missing.length} missing</span>
              </button>
            ))}
          </div>

          <h4>NSE archive cache</h4>
          <p className="muted">
            {di.archive_cache.bhavcopy_sessions} daily files cached
            {di.archive_cache.oldest
              ? `, ${di.archive_cache.oldest} to ${di.archive_cache.newest}`
              : ""}. These never change once published, so they are kept
            permanently.
          </p>
        </Card>
      ) : null}

      {r.warnings.length ? (
        <Card>
          {r.warnings.slice(0, 6).map((w, i) => (
            <Note key={i} tone="warn">{w}</Note>
          ))}
        </Card>
      ) : null}

      {selected ? (
        <CandidateDetail c={selected} onClose={() => setSelected(null)}
                         onEditFacts={() => {
                           setFactsFor(selected.symbol);
                           setSelected(null);
                         }} />
      ) : null}
      {factsFor ? (
        <FactsModal symbol={factsFor} onClose={() => setFactsFor(null)} />
      ) : null}
    </div>
  );
}
