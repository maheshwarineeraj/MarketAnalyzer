import { useCallback, useEffect, useState } from "react";
import {
  api, ApiError, type AlertSummary, type AppAlert, type ScheduleState,
  type WatchEntry, type WatchlistPayload,
} from "../lib/api";
import {
  Badge, Button, Card, DataTable, Empty, Note, Spinner, Stat, type Column,
} from "../components/ui";

const LEVEL_TONE = {
  critical: "fail", warning: "warn", info: "accent",
} as const;

const when = (iso: string | null) => {
  if (!iso) return "—";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso
    : d.toLocaleString(undefined, { month: "short", day: "numeric",
                                    hour: "2-digit", minute: "2-digit" });
};

type Tab = "alerts" | "watchlist";

export function Watchlist() {
  const [tab, setTab] = useState<Tab>("alerts");
  const [alerts, setAlerts] = useState<AppAlert[] | null>(null);
  const [summary, setSummary] = useState<AlertSummary | null>(null);
  const [watch, setWatch] = useState<WatchlistPayload | null>(null);
  const [schedule, setSchedule] = useState<ScheduleState | null>(null);
  const [running, setRunning] = useState<string | null>(null);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    try {
      const d = await api.alerts();
      setAlerts(d.alerts);
      setSummary(d.summary);
      setSchedule(d.schedule ?? null);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not load alerts");
      setAlerts([]);
    }
  }, []);

  useEffect(() => { load(); }, [load]);
  useEffect(() => {
    if (tab === "watchlist" && !watch) {
      api.watchlist().then(setWatch).catch(() => setWatch(null));
    }
  }, [tab, watch]);

  async function markRead() {
    await api.markAlertsRead();
    load();
  }

  async function checkNow() {
    setError("");
    try {
      const { watch_id } = await api.runWatch();
      setRunning("Starting");
      // A check scans the universe, so it is polled rather than awaited —
      // the same reason the scanner does not hold its request open.
      const poll = setInterval(async () => {
        try {
          const s = await api.watchStatus(watch_id);
          setRunning(s.stage);
          if (s.status !== "running") {
            clearInterval(poll);
            setRunning(null);
            if (s.status === "error") setError(s.error ?? "The check failed");
            setWatch(null);
            load();
          }
        } catch {
          clearInterval(poll);
          setRunning(null);
        }
      }, 2000);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not start the check");
    }
  }

  return (
    <>
      <div className="topbar">
        <div>
          <h1>Watchlist</h1>
          <div className="sub">
            What the last check turned up, and the names one check away
          </div>
        </div>
        <div className="topbar-actions">
          {summary && summary.unread > 0 && (
            <Button variant="subtle" icon="check" onClick={markRead}>
              Mark all read
            </Button>
          )}
          <Button variant="primary" icon="play" disabled={!!running}
                  onClick={checkNow}>
            {running ? `${running}…` : "Check now"}
          </Button>
        </div>
      </div>

      <div className="page">
        {error && <Note tone="fail">{error}</Note>}

        {summary && (
          <div className="grid" style={{ marginBottom: 16 }}>
            <Stat label="Unread" value={summary.unread}
                  tone={summary.critical ? "fail" : undefined} />
            <Stat label="Critical" value={summary.critical} tone="fail" />
            <Stat label="Warning" value={summary.warning} tone="warn" />
            <Stat label="Last check" value={when(summary.latest)} />
          </div>
        )}

        {schedule && <ScheduleCard schedule={schedule} />}

        <div className="tabs">
          <button className={`tab ${tab === "alerts" ? "on" : ""}`}
                  onClick={() => setTab("alerts")}>Alerts</button>
          <button className={`tab ${tab === "watchlist" ? "on" : ""}`}
                  onClick={() => setTab("watchlist")}>One check away</button>
        </div>

        {tab === "alerts" && <Alerts alerts={alerts} />}
        {tab === "watchlist" && <NearMisses data={watch} />}
      </div>
    </>
  );
}

function ScheduleCard({ schedule }: { schedule: ScheduleState }) {
  if (!schedule.available) {
    return (
      <Card>
        <div className="card-h">
          <h3>Scheduled checks</h3>
          <div className="sub">Not available on this machine</div>
        </div>
        <p className="muted" style={{ fontSize: 12.5, margin: 0 }}>
          Scheduling needs the macOS desktop app. <b>Check now</b> above still
          runs one immediately, and <code>analyzer watch</code> works anywhere.
        </p>
      </Card>
    );
  }
  const on = schedule.enabled && schedule.loaded;
  return (
    <Card>
      <div className="card-h">
        <h3>
          <Badge tone={on ? "pass" : "neutral"} soft>
            {on ? "on" : "off"}
          </Badge>{" "}
          Scheduled checks
        </h3>
        <div className="sub">
          {on ? `Runs at ${schedule.times.join(", ")}`
              : "Nothing runs on its own"}
        </div>
      </div>
      <p className="muted" style={{ fontSize: 12.5, margin: 0 }}>
        The schedule belongs to this Mac rather than to a profile, so it is set
        in the desktop app — its control panel window has a <b>Checks</b>{" "}
        section with the switch, the times and its own Check Now button. This
        page shows what it is currently set to.
        {schedule.enabled && !schedule.loaded && (
          <> The switch is on but no launchd job is loaded — open the desktop
          app once to register it.</>
        )}
      </p>
    </Card>
  );
}

function Alerts({ alerts }: { alerts: AppAlert[] | null }) {
  if (alerts === null) return <Card><Spinner /></Card>;
  if (!alerts.length) {
    return (
      <Card>
        <Empty icon="bell" title="Nothing to report">
          Press <b>Check now</b> above to run one immediately, or turn on
          <b>{" "}Scheduled checks</b> in the desktop app to have it happen on
          its own. Anything worth knowing about shows up here — and nothing
          fires twice, so a trigger you have already seen stays quiet.
        </Empty>
      </Card>
    );
  }
  return (
    <>
      {alerts.map((a) => (
        <Card key={a.key + a.created_at}>
          <div className="card-h">
            <h3>
              <Badge tone={LEVEL_TONE[a.level] ?? "neutral"} soft>{a.level}</Badge>
              {" "}{a.title}
              {!a.read && <span className="pos" style={{ marginLeft: 6 }}>●</span>}
            </h3>
            <div className="sub">{when(a.created_at)}</div>
          </div>
          <p style={{ margin: 0 }}>{a.body}</p>
          {Array.isArray(a.data?.triggers) && (
            <p className="muted" style={{ fontSize: 12.5, marginBottom: 0 }}>
              {(a.data.triggers as { name: string }[])
                .map((t) => t.name).join(" · ")}
            </p>
          )}
        </Card>
      ))}
    </>
  );
}

function NearMisses({ data }: { data: WatchlistPayload | null }) {
  if (data === null) return <Card><Spinner /></Card>;

  const cols: Column<WatchEntry>[] = [
    { key: "symbol", label: "Symbol", sort: (r) => r.symbol,
      render: (r) => <b>{r.symbol}</b> },
    { key: "blocked_by", label: "Blocking check",
      sort: (r) => r.blocked_by ?? "",
      render: (r) => r.blocked_by ?? <span className="muted">—</span> },
    { key: "distance", label: "Gap", num: true,
      sort: (r) => r.distance ?? 99,
      render: (r) => r.distance == null ? <span className="muted">—</span>
        : <span className={r.distance <= 0.5 ? "pos" : ""}>
            {r.distance.toFixed(2)}</span> },
    { key: "needs", label: "What would clear it", sort: (r) => r.needs ?? "",
      render: (r) => <span className="muted">{r.needs ?? "—"}</span> },
    { key: "sector", label: "Sector", sort: (r) => r.sector ?? "",
      render: (r) => <span className="muted">{r.sector ?? "—"}</span> },
  ];

  return (
    <>
      {data.upgraded.length > 0 && (
        <Card>
          <div className="card-h">
            <h3><Badge tone="pass" soft>{data.upgraded.length}</Badge>{" "}
              Became a setup since the previous scan</h3>
            <div className="sub">
              These were one check away last time, and that check has cleared
            </div>
          </div>
          <ul style={{ margin: 0, paddingLeft: 18, fontSize: 13 }}>
            {data.upgraded.map((r) => (
              <li key={r.symbol}>
                <b>{r.symbol}</b> — was blocked on {r.was_blocked_by}
                {r.setup && <> · now a <Badge tone={r.setup === "A" ? "a" : "b"}>
                  {r.setup}</Badge></>}
              </li>
            ))}
          </ul>
        </Card>
      )}

      <Card>
        <div className="card-h">
          <h3>One check away</h3>
          <div className="sub">
            {data.scan ? `${data.scan.screen_label} · ${data.scan.scan_date}`
                       : "No archived scan yet"}
          </div>
        </div>
        {!data.watchlist.length ? (
          <Empty icon="filter" title="Nothing on the list">
            A near miss is a name where exactly one failing check stands between
            it and a B-setup. Run a scan and anything close enough shows up here.
          </Empty>
        ) : (
          <>
            <DataTable rows={data.watchlist} cols={cols}
                       rowKey={(r) => r.symbol}
                       initialSort={{ key: "distance", asc: true }} />
            <p className="muted" style={{ fontSize: 12.5, marginTop: 10 }}>
              Gap is how far the blocking check sits from its threshold, in
              units of one ordinary session's move for that check — so a name
              at 0.30 is roughly a third of a normal session from clearing.
              These are <b>eliminated</b>, not setups: nothing here is
              tradeable today.
            </p>
          </>
        )}
      </Card>
    </>
  );
}
