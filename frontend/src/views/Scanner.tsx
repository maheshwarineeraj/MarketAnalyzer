import { useEffect, useMemo, useRef, useState } from "react";
import {
  api, ApiError, type Bootstrap, type Regime, type ScanResult,
  type ScreenDef, type Setup,
} from "../lib/api";
import {
  Badge, Button, Card, CapTier, DataTable, Empty, Note, Spinner, Stat,
  type Column,
} from "../components/ui";
import { ScanFunnel } from "../components/ScanFunnel";
import { SetupDetail } from "../components/SetupDetail";
import { RegimeBanner } from "../components/RegimeBanner";
import { ScanFilters, applyFilters, EMPTY_FILTERS, type Filters }
  from "../components/ScanFilters";

const inr2 = (n: number | null | undefined) =>
  n == null ? "—" : "₹" + n.toLocaleString("en-IN",
    { minimumFractionDigits: 2, maximumFractionDigits: 2 });

export function Scanner({ boot, screens, onScanned }: {
  boot: Bootstrap; screens: ScreenDef[]; onScanned: (r: ScanResult) => void;
}) {
  const [regime, setRegime] = useState<Regime | null>(null);
  const [screen, setScreen] = useState(screens[0]?.name ?? "nifty500");
  const [fresh, setFresh] = useState(false);
  const [scanning, setScanning] = useState(false);
  const [stage, setStage] = useState("");
  const [progress, setProgress] = useState({ done: 0, total: 0 });
  const [funnel, setFunnel] = useState<Record<string, number>>({});
  const [result, setResult] = useState<ScanResult | null>(null);
  const [error, setError] = useState("");
  const [tab, setTab] = useState<
    "setups" | "near" | "eliminated" | "skipped">("setups");
  const [detail, setDetail] = useState<Setup | null>(null);
  const [filters, setFilters] = useState<Filters>(EMPTY_FILTERS);
  const scanIdRef = useRef<string | null>(null);

  useEffect(() => {
    api.regime().then(setRegime).catch((e) =>
      setError(e instanceof ApiError ? e.message : "Could not read the regime"));
  }, []);

  async function run() {
    setError(""); setScanning(true); setResult(null);
    setFunnel({}); setStage("Starting"); setProgress({ done: 0, total: 0 });
    setFilters(EMPTY_FILTERS);
    try {
      const { scan_id } = await api.startScan(screen, fresh);
      scanIdRef.current = scan_id;
      for (;;) {
        await new Promise((r) => setTimeout(r, 400));
        const s = await api.scanStatus(scan_id);
        setStage(s.stage);
        setProgress({ done: s.done, total: s.total });
        if (s.funnel) setFunnel(s.funnel);
        if (s.status === "error") throw new ApiError(500, s.error ?? "Scan failed");
        if (s.status === "done") {
          const r = await api.scanResult(scan_id);
          setResult(r); setRegime(r.regime); onScanned(r);
          break;
        }
      }
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Scan failed");
    } finally {
      setScanning(false);
    }
  }

  const setups = useMemo(
    () => (result ? [...result.a_setups, ...result.b_setups] : []), [result]);
  const visible = useMemo(
    () => applyFilters(setups, filters), [setups, filters]);

  const pointsMode = result?.ranking_mode === "points";

  const cols: Column<Setup>[] = [
    { key: "rank", label: "#", num: true, width: 52,
      sort: (r) => r.rank, render: (r) => r.rank },
    { key: "symbol", label: "Symbol", sort: (r) => r.symbol,
      render: (r) => (
        <span style={{ fontWeight: 640 }}>{r.symbol}</span>
      ) },
    { key: "setup", label: "Set", sort: (r) => r.setup, render: (r) => (
        <span style={{ display: "flex", gap: 4 }}>
          <Badge tone={r.setup === "A" ? "a" : "b"}>{r.setup}</Badge>
          {r.provisional_a && <Badge tone="accent" soft>A pending</Badge>}
        </span>
      ) },
    { key: "rank_value", label: pointsMode ? "Points" : "Rank", num: true,
      sort: (r) => r.rank_value,
      render: (r) => pointsMode ? r.rank_value.toFixed(0) : r.rank_value.toFixed(1) },
    ...(pointsMode ? [{
      key: "tier", label: "Tier", sort: (r: Setup) => r.tier,
      render: (r: Setup) => (
        <Badge soft tone={r.tier === "Top tier" ? "pass" : r.tier === "Strong"
          ? "accent" : r.tier === "Acceptable" ? "warn" : "fail"}>{r.tier}</Badge>
      ),
    }] : []),
    { key: "rs", label: "RS %", num: true, sort: (r) => r.rs,
      render: (r) => <span className={(r.rs ?? 0) > 0 ? "pos" : "neg"}>
        {r.rs == null ? "—" : `${r.rs > 0 ? "+" : ""}${r.rs.toFixed(1)}`}</span> },
    { key: "ema_band_pct", label: "Band %", num: true, sort: (r) => r.ema_band_pct,
      render: (r) => r.ema_band_pct.toFixed(2) },
    { key: "rsi", label: "RSI", num: true, sort: (r) => r.rsi,
      render: (r) => r.rsi.toFixed(0) },
    { key: "adx", label: "ADX", num: true, sort: (r) => r.adx,
      render: (r) => r.adx.toFixed(0) },
    { key: "macd_hist", label: "MACD h", num: true, sort: (r) => r.macd_hist,
      render: (r) => <span className={r.macd_hist > 0 ? "pos" : "neg"}>
        {r.macd_hist.toFixed(2)}</span> },
    { key: "soft_conditions", label: "Soft", num: true,
      sort: (r) => r.soft_conditions,
      render: (r) => <span className={r.soft_conditions === 0 ? "pos" : ""}>
        {r.soft_conditions}</span> },
    { key: "quality_score", label: "Quality", num: true,
      sort: (r) => r.quality_score, render: (r) => r.quality_score.toFixed(0) },
    { key: "close", label: "Price", num: true, sort: (r) => r.close,
      render: (r) => inr2(r.close) },
    { key: "cap_tier", label: "Cap", sort: (r) => r.market_cap_cr,
      render: (r) => <CapTier tier={r.cap_tier} mcapCr={r.market_cap_cr} /> },
    { key: "sector", label: "Sector", sort: (r) => r.sector,
      render: (r) => <span className="muted">{r.sector}</span> },
    { key: "status", label: "Status", render: (r) =>
        r.risk?.tradeable
          ? <Badge tone="pass" soft>tradeable</Badge>
          : <span style={{ display: "flex", gap: 6, alignItems: "center" }}>
              <Badge tone="fail" soft>blocked</Badge>
              <span className="muted" style={{ fontSize: 11.5 }}>
                {(r.risk?.blockers ?? [])[0]}</span>
            </span> },
  ];

  const pct = progress.total > 1
    ? Math.round((progress.done / progress.total) * 100) : 0;

  return (
    <>
      <div className="topbar">
        <div>
          <h1>Swing Scanner</h1>
          <div className="sub">
            {result
              ? `${result.screen_label} · ${result.scanned} symbols · ${result.duration_s}s · ranked by ${result.ranking_mode}`
              : "Run the five-layer framework over a screen"}
          </div>
        </div>
        <div className="topbar-actions">
          <select value={screen} onChange={(e) => setScreen(e.target.value)}
                  style={{ width: 190 }} disabled={scanning}>
            {screens.map((s) => (
              <option key={s.name} value={s.name}>{s.label}</option>
            ))}
          </select>
          <label style={{ display: "flex", alignItems: "center", gap: 6,
                          fontSize: 12.5, color: "var(--ink-2)" }}>
            <input type="checkbox" checked={fresh}
                   onChange={(e) => setFresh(e.target.checked)} /> fresh
          </label>
          <Button variant="primary" icon={scanning ? undefined : "play"}
                  onClick={run} disabled={scanning}>
            {scanning ? <Spinner /> : null}
            {scanning ? "Scanning…" : "Run scan"}
          </Button>
        </div>
      </div>

      <div className="page">
        {error && <Note tone="fail">{error}</Note>}
        {regime ? <RegimeBanner regime={regime} />
                : <Card><Spinner /> <span className="muted">Reading the market…</span></Card>}

        {(scanning || (result && !scanning)) && (
          <Card>
            <div className="card-h">
              <h3>Funnel</h3>
              <span className="sub">
                {scanning ? `${stage}${progress.total > 1
                  ? ` · ${progress.done}/${progress.total}` : ""}`
                  : "How the universe narrowed"}
              </span>
              {scanning && <Spinner />}
            </div>
            <ScanFunnel stages={boot.funnel_stages} counts={funnel}
                        activeStage={stage} done={!scanning && !!result} />
            {scanning && progress.total > 1 && (
              <div className="fbar"><i style={{ width: `${pct}%` }} /></div>
            )}
          </Card>
        )}

        {!result && !scanning && (
          <Card>
            <Empty icon="scan" title="No scan yet">
              Pick a screen and hit <b>Run scan</b>. Every stock is put through
              all five layers, and you get the reasoning behind each check —
              including for the ones that fail.
            </Empty>
          </Card>
        )}

        {result && (
          <>
            {result.warnings.map((w) => <Note key={w}>{w}</Note>)}

            <div className="grid" style={{ marginBottom: 16 }}>
              <Stat label="A-setups" value={result.counts.A} tone="pass" />
              <Stat label="B-setups" value={result.counts.B} tone="warn" />
              <Stat label="Tradeable" value={result.counts.tradeable} />
              <Stat label="One check away" value={result.counts.near_miss ?? 0} />
              <Stat label="Eliminated" value={result.counts.eliminated} />
              <Stat label="Not evaluated" value={result.counts.skipped} />
            </div>

            <div className="tabs">
              {([["setups", `Setups (${setups.length})`],
                 ["near", `One check away (${(result.near_misses ?? []).length})`],
                 ["eliminated", `Eliminated (${result.eliminated.length})`],
                 ["skipped", `Not evaluated (${result.skipped.length})`]] as const)
                .map(([k, l]) => (
                  <button key={k} className={`tab ${tab === k ? "on" : ""}`}
                          onClick={() => setTab(k)}>{l}</button>
                ))}
            </div>

            {tab === "setups" && (
              <ScanFilters rows={setups} filters={filters} shown={visible.length}
                           onChange={setFilters} />
            )}

            <Card pad={false}>
              {tab === "setups" && (
                <DataTable rows={visible} cols={cols} rowKey={(r) => r.symbol}
                           initialSort={{ key: "rank", asc: true }}
                           onRow={setDetail}
                           empty={setups.length ? (
                             <Empty icon="filter" title="No setups match these filters">
                               {setups.length} setup(s) passed the scan — widen or
                               clear the filters to see them.
                             </Empty>
                           ) : (
                             <Empty icon="shield" title="Nothing qualified today">
                               That is the framework working, not failing.
                             </Empty>
                           )} />
              )}
              {tab === "near" && (
                <DataTable rows={result.near_misses ?? []}
                           rowKey={(r) => r.symbol}
                           initialSort={{ key: "distance", asc: true }}
                           empty={
                             <Empty icon="filter" title="Nothing close today">
                               A near miss is a name where exactly one failing
                               check stands between it and a B-setup.
                             </Empty>
                           }
                           cols={[
                             { key: "symbol", label: "Symbol", sort: (r) => r.symbol,
                               render: (r) => <b>{r.symbol}</b> },
                             { key: "check_name", label: "Blocking check",
                               sort: (r) => r.check_name ?? "",
                               render: (r) => r.check_name ?? "—" },
                             { key: "value", label: "Now",
                               render: (r) => r.value ?? "—" },
                             { key: "distance", label: "Gap", num: true,
                               sort: (r) => r.distance ?? 99,
                               render: (r) => r.distance == null ? "—"
                                 : <span className={r.distance <= 0.5 ? "pos" : ""}>
                                     {r.distance.toFixed(2)}</span> },
                             { key: "needs", label: "What would clear it",
                               render: (r) => <span className="wrap muted">
                                 {r.needs}</span> },
                           ]} />
              )}
              {tab === "eliminated" && (
                <DataTable rows={result.eliminated} rowKey={(r) => r.symbol}
                           initialSort={{ key: "quality_score", asc: false }}
                           onRow={setDetail}
                           cols={[
                             { key: "symbol", label: "Symbol", sort: (r) => r.symbol,
                               render: (r) => <b>{r.symbol}</b> },
                             { key: "quality_score", label: "Quality", num: true,
                               sort: (r) => r.quality_score,
                               render: (r) => r.quality_score.toFixed(0) },
                             { key: "rs", label: "RS %", num: true, sort: (r) => r.rs,
                               render: (r) => r.rs?.toFixed(1) ?? "—" },
                             { key: "sector", label: "Sector", sort: (r) => r.sector,
                               render: (r) => <span className="muted">{r.sector}</span> },
                             { key: "eliminated_by", label: "Eliminated by",
                               render: (r) => <span className="wrap muted">
                                 {r.eliminated_by}</span> },
                           ]} />
              )}
              {tab === "skipped" && (
                <DataTable rows={result.skipped} rowKey={(r) => r.symbol}
                           cols={[
                             { key: "symbol", label: "Symbol", sort: (r) => r.symbol,
                               render: (r) => <b>{r.symbol}</b> },
                             { key: "stage", label: "Stage", sort: (r) => r.stage,
                               render: (r) => <Badge tone="neutral">{r.stage}</Badge> },
                             { key: "reason", label: "Reason",
                               help: "Why no layer ever saw this symbol.",
                               render: (r) => <span className="wrap muted">{r.reason}</span> },
                           ]} />
              )}
            </Card>
          </>
        )}
      </div>

      {detail && (
        <SetupDetail setup={detail} scanId={scanIdRef.current}
                     onClose={() => setDetail(null)} />
      )}
    </>
  );
}

export { inr2 };
