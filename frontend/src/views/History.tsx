import { useCallback, useEffect, useState } from "react";
import {
  api, ApiError, type ArchivedScan, type ArchivedScreen, type ArchivedSetup,
  type DiffEntry, type RegimePoint, type ScanDiff, type ShadowAnalysis,
  type ShadowStats, type Streak,
} from "../lib/api";
import {
  Badge, Card, DataTable, Empty, Note, Spinner, Stat, Term, type Column,
} from "../components/ui";

const pct = (n: number | null | undefined, digits = 2) =>
  n == null ? <span className="muted">—</span>
    : <span className={n > 0 ? "pos" : n < 0 ? "neg" : ""}>
        {n > 0 ? "+" : ""}{n.toFixed(digits)}%</span>;
const signed = (n: number | null | undefined, digits = 2) =>
  n == null ? <span className="muted">—</span>
    : <span className={n > 0 ? "pos" : n < 0 ? "neg" : ""}>
        {n > 0 ? "+" : ""}{n.toFixed(digits)}</span>;

const REGIME_TONE: Record<string, "pass" | "warn" | "fail"> = {
  full_risk: "pass", half_risk: "warn", no_new_longs: "fail",
};
const REGIME_COLOUR: Record<string, string> = {
  pass: "var(--pass)", warn: "var(--warn)", fail: "var(--fail)",
};

type Tab = "timeline" | "changes" | "streaks" | "performance";

export function History() {
  const [tab, setTab] = useState<Tab>("timeline");
  const [scans, setScans] = useState<ArchivedScan[] | null>(null);
  const [screens, setScreens] = useState<ArchivedScreen[]>([]);
  // Null until the archive names one. Every panel below is scoped to it:
  // Nifty 50 sits inside Nifty 500, so a name both screens hold would be
  // counted twice by anything that pools them.
  const [screen, setScreen] = useState<string | null>(null);
  const [counts, setCounts] = useState({ scans: 0, setups: 0, marks: 0, pending: 0 });
  const [error, setError] = useState("");

  const load = useCallback(async (want: string | null) => {
    try {
      const d = await api.historyScans(want ?? undefined);
      setScreens(d.screens ?? []);
      setScans(d.scans);
      setCounts(d.counts);
      // Unfiltered, the newest scan is the newest of any screen — the same
      // screen the API falls back to, so the two agree on the first render.
      if (want === null && d.scans.length) setScreen(d.scans[0].screen);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not load the archive");
      setScans([]);
    }
  }, []);

  useEffect(() => { load(screen); }, [load, screen]);

  const current = screens.find((s) => s.screen === screen);

  return (
    <>
      <div className="topbar">
        <div>
          <h1>History</h1>
          <div className="sub">
            Every past scan, what changed between them, and how the picks did
          </div>
        </div>
        {screens.length > 1 && (
          <div className="topbar-actions">
            <select value={screen ?? ""} style={{ width: 190 }}
                    onChange={(e) => setScreen(e.target.value)}>
              {screens.map((s) => (
                <option key={s.screen} value={s.screen}>{s.label}</option>
              ))}
            </select>
          </div>
        )}
      </div>

      <div className="page">
        {error && <Note tone="fail">{error}</Note>}

        {scans === null ? <Card><Spinner /></Card>
         : !scans.length ? (
          <Card>
            <Empty icon="clock" title="Nothing archived yet">
              Every completed scan is archived automatically, along with each A
              and B setup it named. Run a scan and this fills in. Forward returns
              appear once enough sessions have printed since the scan that named
              them — about a month for the longest horizon.
            </Empty>
          </Card>
         ) : (
          <>
            <div className="grid" style={{ marginBottom: 16 }}>
              <Stat label="Scans archived" value={counts.scans}
                    sub={current ? `of ${current.label}` : undefined} />
              <Stat label="Setups tracked" value={counts.setups} />
              <Stat label="Forward marks" value={counts.marks} />
              <Stat label="Awaiting sessions" value={counts.pending}
                    sub="marked once their horizon prints" />
            </div>

            <div className="tabs">
              {([["timeline", "Timeline"], ["changes", "What changed"],
                 ["streaks", "Staying power"],
                 ["performance", "How the picks did"]] as [Tab, string][])
                .map(([id, label]) => (
                  <button key={id} className={`tab ${tab === id ? "on" : ""}`}
                          onClick={() => setTab(id)}>{label}</button>
                ))}
            </div>

            {screen && (
              <>
                {tab === "timeline" && <Timeline scans={scans} screen={screen} />}
                {tab === "changes" && <Changes screen={screen} />}
                {tab === "streaks" && <Streaks screen={screen} />}
                {tab === "performance" && <Performance screen={screen} />}
              </>
            )}
          </>
        )}
      </div>
    </>
  );
}

/* ---------------- timeline ---------------- */

function Timeline({ scans, screen }: { scans: ArchivedScan[]; screen: string }) {
  const [regime, setRegime] = useState<RegimePoint[] | null>(null);
  const [open, setOpen] = useState<ArchivedScan | null>(null);
  const [setups, setSetups] = useState<ArchivedSetup[] | null>(null);

  useEffect(() => {
    setRegime(null);
    api.historyRegime(120, screen).then(setRegime).catch(() => setRegime([]));
  }, [screen]);
  useEffect(() => { setOpen(null); }, [screen]);
  useEffect(() => {
    if (!open) return;
    setSetups(null);
    api.historyScan(open.id).then((d) => setSetups(d.setups))
      .catch(() => setSetups([]));
  }, [open]);

  const cols: Column<ArchivedScan>[] = [
    { key: "scan_date", label: "Bar date", sort: (r) => r.scan_date,
      render: (r) => <b>{r.scan_date}</b> },
    { key: "regime_state", label: "Regime", sort: (r) => r.regime_state ?? "",
      render: (r) => r.regime_state
        ? <Badge tone={REGIME_TONE[r.regime_state] ?? "neutral"} soft>
            {r.regime_state.replace(/_/g, " ")}</Badge>
        : <span className="muted">—</span> },
    { key: "a_count", label: "A", num: true, sort: (r) => r.a_count,
      render: (r) => r.a_count ? <Badge tone="a">{r.a_count}</Badge> : "0" },
    { key: "b_count", label: "B", num: true, sort: (r) => r.b_count,
      render: (r) => r.b_count ? <Badge tone="b">{r.b_count}</Badge> : "0" },
    { key: "scanned", label: "Scanned", num: true, sort: (r) => r.scanned,
      render: (r) => r.scanned },
    { key: "ranking_mode", label: "Ranked by", sort: (r) => r.ranking_mode ?? "",
      render: (r) => <span className="muted">{r.ranking_mode ?? "—"}</span> },
  ];

  return (
    <>
      {regime && regime.length > 1 && <RegimeStrip points={regime} />}
      <Card>
        <div className="card-h">
          <h3>Archived scans</h3>
          <div className="sub">Select a row to see the setups it named</div>
        </div>
        <DataTable rows={scans} cols={cols} rowKey={(r) => r.id}
                   initialSort={{ key: "scan_date", asc: false }} onRow={setOpen} />
        <p className="muted" style={{ fontSize: 12.5, marginTop: 10 }}>
          Scans are keyed on the bar date they evaluated, not the clock —
          running the scanner twice over one close is one row, not two.
        </p>
      </Card>

      {open && (
        <Card>
          <div className="card-h">
            <h3>{open.screen_label} · {open.scan_date}</h3>
            <div className="sub">{open.a_count} A · {open.b_count} B</div>
          </div>
          {setups === null ? <Spinner /> : <SetupTable setups={setups} />}
        </Card>
      )}
    </>
  );
}

function RegimeStrip({ points }: { points: RegimePoint[] }) {
  const max = Math.max(...points.map((p) => p.a_count + p.b_count), 1);
  return (
    <Card>
      <div className="card-h">
        <h3>Layer 0 over time</h3>
        <div className="sub">
          A run of scans returning nothing is usually the regime, not a fault
        </div>
      </div>
      <div style={{ display: "flex", alignItems: "flex-end", gap: 2,
                    height: 64, overflowX: "auto", paddingTop: 6 }}>
        {points.map((p) => {
          const tone = REGIME_TONE[p.regime ?? ""] ?? "";
          const total = p.a_count + p.b_count;
          return (
            <div key={p.date}
                 title={`${p.date} · ${p.label ?? "unknown"} · ${p.a_count}A ${
                   p.b_count}B${p.vix ? ` · VIX ${p.vix.toFixed(1)}` : ""}`}
                 style={{ flex: "1 0 7px", minWidth: 7, height: "100%", gap: 2,
                          display: "flex", flexDirection: "column",
                          justifyContent: "flex-end" }}>
              <div style={{ height: `${(total / max) * 100}%`, minHeight: 1,
                            borderRadius: 2, background: "var(--accent)",
                            opacity: 0.5 }} />
              <div style={{ height: 4, borderRadius: 2, flex: "0 0 auto",
                            background: REGIME_COLOUR[tone] ?? "var(--line)" }} />
            </div>
          );
        })}
      </div>
      <p className="muted" style={{ fontSize: 12, marginTop: 8, marginBottom: 0 }}>
        {points[0].date} → {points[points.length - 1].date} · bar height is
        setups found, the strip beneath it is the regime.
      </p>
    </Card>
  );
}

function SetupTable({ setups }: { setups: ArchivedSetup[] }) {
  if (!setups.length) {
    return (
      <Empty icon="info" title="This scan produced no setups">
        The framework's job is to say no most of the time.
      </Empty>
    );
  }
  const horizons = [...new Set(setups.flatMap((s) => Object.keys(s.marks)))]
    .map(Number).sort((a, b) => a - b);

  const cols: Column<ArchivedSetup>[] = [
    { key: "symbol", label: "Symbol", sort: (r) => r.symbol,
      render: (r) => <b>{r.symbol}</b> },
    { key: "setup", label: "Set", sort: (r) => r.setup,
      render: (r) => <Badge tone={r.setup === "A" ? "a" : "b"}>{r.setup}</Badge> },
    { key: "rank", label: "Rank", num: true, sort: (r) => r.rank ?? 999,
      render: (r) => r.rank ?? "—" },
    { key: "quality_score", label: "Quality", num: true,
      sort: (r) => r.quality_score ?? 0,
      render: (r) => r.quality_score ?? "—" },
    { key: "rs", label: "RS %", num: true, sort: (r) => r.rs ?? 0,
      render: (r) => pct(r.rs, 1) },
    { key: "reference_price", label: "Close", num: true,
      sort: (r) => r.reference_price,
      render: (r) => "₹" + r.reference_price.toFixed(2) },
    ...horizons.map((h): Column<ArchivedSetup> => ({
      key: `h${h}`, label: `+${h}d`, num: true,
      help: `Percentage move ${h} sessions after the scan bar's close, with the `
          + "stop that scan proposed. A flag means the stop was touched first.",
      sort: (r) => r.marks[String(h)]?.ret_pct ?? -999,
      render: (r) => {
        const m = r.marks[String(h)];
        if (!m) return <span className="muted">—</span>;
        return (
          <span title={m.stopped ? "Stop touched — the trade settles at −1R" : ""}>
            {pct(m.ret_pct)}{m.stopped ? " ⚑" : ""}
          </span>
        );
      },
    })),
  ];

  return (
    <>
      <DataTable rows={setups} cols={cols} rowKey={(r) => r.id} />
      <p className="muted" style={{ fontSize: 12.5, marginTop: 10 }}>
        {horizons.length
          ? "⚑ marks a setup whose stop was touched inside the horizon."
          : "No forward returns yet — these are marked once the sessions have printed."}
      </p>
    </>
  );
}

/* ---------------- changes ---------------- */

function Changes({ screen }: { screen: string }) {
  const [d, setD] = useState<ScanDiff | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    setD(null);
    setError("");
    api.historyDiff(undefined, screen).then(setD)
      .catch((e) => setError(e instanceof ApiError ? e.message
        : "Could not compare the last two scans"));
  }, [screen]);

  if (error) return <Card><Note tone="fail">{error}</Note></Card>;
  if (!d) return <Card><Spinner /></Card>;

  if (!d.previous) {
    return (
      <Card>
        <Empty icon="clock" title="Only one scan archived so far">
          {d.current.scan_date} is the earliest scan for {d.current.screen_label}.
          Comparisons appear from the second scan onwards.
        </Empty>
      </Card>
    );
  }

  const held = d.held.filter((h) => !h.upgraded && !h.downgraded);

  return (
    <>
      <Card>
        <div className="card-h">
          <h3>{d.previous.scan_date} → {d.current.scan_date}</h3>
          <div className="sub">{d.current.screen_label}</div>
        </div>
        <div className="grid">
          <Stat label="New" value={d.new.length} tone="pass"
                help="Names that qualified in this scan and not the one before." />
          <Stat label="Dropped out" value={d.dropped.length} tone="fail"
                help="Names that qualified in the previous scan and no longer do." />
          <Stat label="Held" value={held.length}
                help="Qualified in both scans at the same grade." />
          <Stat label="Upgraded B → A" value={d.upgraded.length} tone="pass"
                help="Cleared their last failing check since the previous scan — invisible in either scan on its own." />
        </div>
      </Card>

      <DiffList title="Upgraded B → A" tone="pass" rows={d.upgraded}
                note="A name that cleared its last failing check since the
                      previous scan — invisible in either scan on its own." />
      <DiffList title="Downgraded A → B" tone="warn" rows={d.downgraded} />
      <DiffList title="New this scan" tone="pass" rows={d.new} />
      <DiffList title="Dropped out" tone="fail" rows={d.dropped}
                note="These passed in the previous scan and no longer do." />
      <DiffList title="Held" tone="neutral" rows={held} />
    </>
  );
}

function DiffList({ title, rows, tone, note }: {
  title: string; rows: DiffEntry[];
  tone: "pass" | "warn" | "fail" | "neutral"; note?: string;
}) {
  if (!rows.length) return null;
  const cols: Column<DiffEntry>[] = [
    { key: "symbol", label: "Symbol", sort: (r) => r.symbol,
      render: (r) => <b>{r.symbol}</b> },
    { key: "setup", label: "Set", sort: (r) => r.setup,
      render: (r) => <Badge tone={r.setup === "A" ? "a" : "b"}>{r.setup}</Badge> },
    { key: "sector", label: "Sector", sort: (r) => r.sector ?? "",
      render: (r) => <span className="muted">{r.sector ?? "—"}</span> },
    { key: "rank", label: "Rank", num: true, sort: (r) => r.rank ?? 999,
      render: (r) => r.rank ?? "—" },
    { key: "rank_change", label: "Moved", num: true,
      sort: (r) => r.rank_change ?? 0,
      render: (r) => r.rank_change == null ? <span className="muted">—</span>
        : signed(r.rank_change, 0) },
    { key: "price_change_pct", label: "Price", num: true,
      help: "Move in the close between the two scans.",
      sort: (r) => r.price_change_pct ?? 0,
      render: (r) => pct(r.price_change_pct) },
  ];
  return (
    <Card>
      <div className="card-h">
        <h3><Badge tone={tone} soft>{rows.length}</Badge> {title}</h3>
        {note && <div className="sub">{note}</div>}
      </div>
      <DataTable rows={rows} cols={cols} rowKey={(r) => r.symbol} />
    </Card>
  );
}

/* ---------------- streaks ---------------- */

function Streaks({ screen }: { screen: string }) {
  const [rows, setRows] = useState<Streak[] | null>(null);
  useEffect(() => {
    setRows(null);
    api.historyStreaks(screen).then(setRows).catch(() => setRows([]));
  }, [screen]);

  if (!rows) return <Card><Spinner /></Card>;
  if (!rows.length) {
    return (
      <Card>
        <Empty icon="clock" title="Not enough scans yet">
          Staying power needs at least two archived scans of this screen to
          mean anything.
        </Empty>
      </Card>
    );
  }

  const cols: Column<Streak>[] = [
    { key: "symbol", label: "Symbol", sort: (r) => r.symbol,
      render: (r) => <b>{r.symbol}</b> },
    { key: "setup", label: "Set", sort: (r) => r.setup,
      render: (r) => <Badge tone={r.setup === "A" ? "a" : "b"}>{r.setup}</Badge> },
    { key: "streak", label: "Run", num: true, sort: (r) => r.streak,
      render: (r) => <b>{r.streak}</b> },
    { key: "appearances", label: "Seen", num: true, sort: (r) => r.appearances,
      render: (r) => <span className="muted">{r.appearances}/{r.of_scans}</span> },
    { key: "grades", label: "Grades", sort: (r) => r.grades,
      render: (r) => <span className="mono">{r.grades}</span> },
    { key: "first_seen", label: "Since", sort: (r) => r.first_seen,
      render: (r) => <span className="muted">{r.first_seen}</span> },
    { key: "sector", label: "Sector", sort: (r) => r.sector ?? "",
      render: (r) => <span className="muted">{r.sector ?? "—"}</span> },
  ];

  return (
    <Card>
      <div className="card-h">
        <h3>Names that keep qualifying</h3>
        <div className="sub">
          A setup in its fourth session is a different proposition from one that
          qualified this morning, even when every check is identical
        </div>
      </div>
      <DataTable rows={rows} cols={cols} rowKey={(r) => r.symbol}
                 initialSort={{ key: "streak", asc: false }} />
      <p className="muted" style={{ fontSize: 12.5, marginTop: 10 }}>
        Run counts consecutive appearances back from the newest archived scan
        of this screen; grades read oldest to newest.
      </p>
    </Card>
  );
}

/* ---------------- performance ---------------- */

function Performance({ screen }: { screen: string }) {
  const [horizon, setHorizon] = useState(20);
  const [a, setA] = useState<ShadowAnalysis | null>(null);

  useEffect(() => {
    setA(null);
    api.historyPerformance(horizon, screen).then(setA).catch(() => setA(null));
  }, [horizon, screen]);

  if (!a) return <Card><Spinner /></Card>;
  const horizons = a.horizons?.length ? a.horizons : [5, 10, 20];

  return (
    <>
      <Card>
        <div className="card-h">
          <h3>Shadow performance</h3>
          <div className="sub">
            Every setup this screen named, traded or not
          </div>
        </div>
        <div className="tabs" style={{ marginBottom: 10 }}>
          {horizons.map((h) => (
            <button key={h} className={`tab ${horizon === h ? "on" : ""}`}
                    onClick={() => setHorizon(h)}>+{h} sessions</button>
          ))}
        </div>
        <p className="muted" style={{ fontSize: 12.5, margin: 0 }}>
          Measured from the scan bar's close with the stop that scan proposed,
          held for a fixed number of sessions. That makes it a fair comparison
          <b> between</b> setups and a poor estimate of what the strategy
          returns — there is no entry zone, no trailing stop and no discretion
          in it.
        </p>
      </Card>

      {a.notes.map((n) => <Note key={n}>{n}</Note>)}

      {a.n > 0 && (
        <>
          <Card>
            <div className="grid">
              <Stat label="Setups marked" value={a.n} />
              <Stat label="Went up" value={`${a.overall.win_rate}%`} />
              <Stat label="Average return" value={pct(a.overall.avg_ret_pct)} />
              <Stat label="Median" value={pct(a.overall.median_ret_pct)} />
              <Stat label="Average R" value={signed(a.overall.avg_r)} />
              <Stat label="Stopped out"
                    value={a.overall.stopped_pct == null ? "—"
                      : `${a.overall.stopped_pct}%`} />
            </div>
            {a.coverage && (
              <p className="muted" style={{ fontSize: 12.5, marginBottom: 0 }}>
                {a.coverage.scans} scans · {a.coverage.symbols} symbols ·{" "}
                {a.coverage.from} → {a.coverage.to}
              </p>
            )}
          </Card>

          {a.ranking_verdict?.summary && (
            <Card>
              <div className="card-h">
                <h3>Which ranking predicted</h3>
                <div className="sub">
                  Judged on each mode's own spread — all four rank the same pool
                </div>
              </div>
              <p style={{ marginTop: 0 }}>{a.ranking_verdict.summary}</p>
              {a.ranking_verdict.modes && (
                <div className="tbl-wrap">
                  <table className="tbl">
                    <thead>
                      <tr>
                        <th><Term>Mode</Term></th>
                        <th className="num"><Term>Top 10</Term></th>
                        <th className="num"><Term>Beyond 30</Term></th>
                        <th className="num"><Term>Spread</Term></th>
                        <th className="num"><Term>N</Term></th>
                      </tr>
                    </thead>
                    <tbody>
                      {a.ranking_verdict.modes.map((m) => (
                        <tr key={m.mode}>
                          <td>
                            <b>{m.mode}</b>
                            {m.mode === a.ranking_verdict?.leader && " ★"}
                          </td>
                          <td className="num">{pct(m.top_10_ret)}</td>
                          <td className="num">{pct(m.beyond_30_ret)}</td>
                          <td className="num">{pct(m.spread)}</td>
                          <td className={`num ${m.reliable ? "" : "muted"}`}>
                            {m.n}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </Card>
          )}

          <StatTable title="By grade — does the Layer 4 gate predict?"
                     rows={Object.entries(a.by_setup ?? {})
                       .map(([k, v]) => [`${k}-setup`, v])} />
          {a.by_tradeable && (
            <StatTable title="Layer 5 — cleared against blocked"
                       note="The blocked setups are the control group no trade
                             journal can ever contain."
                       rows={[["cleared", a.by_tradeable.tradeable],
                              ["blocked", a.by_tradeable.blocked]]} />
          )}
          <StatTable title="By relative strength"
                     rows={Object.entries(a.by_rs_band ?? {})} />
          <StatTable title="By quality score"
                     note="The score saturates at 15% RS by construction, so the
                           top band need not beat the one below it."
                     rows={Object.entries(a.by_score_band ?? {})} />
          <StatTable title="By regime at scan time"
                     rows={Object.entries(a.by_regime ?? {})} />
          <StatTable title="By market cap tier"
                     rows={Object.entries(a.by_cap_tier ?? {})} />
          {Object.entries(a.by_rank ?? {}).map(([mode, bands]) => (
            <StatTable key={mode} title={`Ranked by ${mode}`}
                       rows={Object.entries(bands)
                         .map(([k, v]) => [k.replace(/_/g, " "), v])} />
          ))}

          {a.best && a.best.length > 0 && (
            <Leaders best={a.best} worst={a.worst ?? []} />
          )}
        </>
      )}
    </>
  );
}

function StatTable({ title, rows, note }: {
  title: string; rows: [string, ShadowStats | undefined][]; note?: string;
}) {
  if (!rows.some(([, s]) => s?.n)) return null;
  return (
    <Card>
      <div className="card-h">
        <h3>{title}</h3>
        {note && <div className="sub">{note}</div>}
      </div>
      <div className="tbl-wrap">
        <table className="tbl">
          <thead>
            <tr>
              <th></th>
              <th className="num"><Term>N</Term></th>
              <th className="num"><Term>Up</Term></th>
              <th className="num"><Term>Avg</Term></th>
              <th className="num"><Term>Median</Term></th>
              <th className="num"><Term>Avg R</Term></th>
              <th className="num"><Term>Stopped</Term></th>
            </tr>
          </thead>
          <tbody>
            {rows.map(([label, s]) => (
              <tr key={label}>
                <td>{label}</td>
                {s?.n ? (
                  <>
                    <td className={`num ${s.n >= 30 ? "" : "muted"}`}>{s.n}</td>
                    <td className="num">{s.win_rate}%</td>
                    <td className="num">{pct(s.avg_ret_pct)}</td>
                    <td className="num">{pct(s.median_ret_pct)}</td>
                    <td className="num">{signed(s.avg_r)}</td>
                    <td className="num">
                      {s.stopped_pct == null ? "—" : `${s.stopped_pct}%`}
                    </td>
                  </>
                ) : (
                  <td className="num muted" colSpan={6}>no setups</td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Card>
  );
}

function Leaders({ best, worst }: {
  best: NonNullable<ShadowAnalysis["best"]>;
  worst: NonNullable<ShadowAnalysis["worst"]>;
}) {
  const [side, setSide] = useState<"best" | "worst">("best");
  const rows = side === "best" ? best : worst;
  return (
    <Card>
      <div className="card-h">
        <h3>Individual setups</h3>
        <div className="sub">
          If two names carry the average, that is worth seeing first
        </div>
      </div>
      <div className="tabs" style={{ marginBottom: 10 }}>
        <button className={`tab ${side === "best" ? "on" : ""}`}
                onClick={() => setSide("best")}>Best</button>
        <button className={`tab ${side === "worst" ? "on" : ""}`}
                onClick={() => setSide("worst")}>Worst</button>
      </div>
      <div className="tbl-wrap">
        <table className="tbl">
          <thead>
            <tr>
              <th><Term>Symbol</Term></th><th><Term>Set</Term></th>
              <th><Term>Scan date</Term></th>
              <th className="num"><Term>Return</Term></th>
              <th className="num"><Term>R</Term></th>
              <th className="num"><Term>MFE</Term></th>
              <th className="num"><Term>MAE</Term></th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={`${r.symbol}-${r.scan_date}`}>
                <td><b>{r.symbol}</b></td>
                <td>
                  <Badge tone={r.setup === "A" ? "a" : "b"}>{r.setup}</Badge>
                </td>
                <td className="muted">{r.scan_date}</td>
                <td className="num">{pct(r.ret_pct)}</td>
                <td className="num">{signed(r.r_multiple)}</td>
                <td className="num">{pct(r.mfe_pct)}</td>
                <td className="num">{pct(r.mae_pct)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Card>
  );
}
