import { useCallback, useEffect, useState } from "react";
import {
  api, ApiError, type AppProfile, type Position, type ScreenDef,
  type SettingsField, type SettingsPayload,
} from "../lib/api";
import {
  Badge, Button, Card, DataTable, Empty, Field, Modal, Note, Spinner, Stat,
  type Column,
} from "../components/ui";
import { settingHelp } from "../lib/settingsHelp";

const inr = (n: number | null | undefined) =>
  n == null ? "—" : "₹" + Math.round(n).toLocaleString("en-IN");
const inr2 = (n: number | null | undefined) =>
  n == null ? "—" : "₹" + n.toLocaleString("en-IN",
    { minimumFractionDigits: 2, maximumFractionDigits: 2 });

/* ========================================================================== */

export function Positions() {
  const [data, setData] =
    useState<(Awaited<ReturnType<typeof api.positions>>) | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    api.positions().then(setData).catch((e) =>
      setError(e instanceof ApiError ? e.message : "Could not load positions"));
  }, []);

  const cols: Column<Position>[] = [
    { key: "symbol", label: "Symbol", sort: (r) => r.symbol,
      render: (r) => <b>{r.symbol}</b> },
    { key: "setup", label: "Setup", sort: (r) => r.setup,
      render: (r) => <Badge tone={r.setup === "A" ? "a" : "b"}>{r.setup}</Badge> },
    { key: "entry_date", label: "Entry date", sort: (r) => r.entry_date,
      render: (r) => r.entry_date },
    { key: "entry_price", label: "Entry", num: true, sort: (r) => r.entry_price,
      render: (r) => inr2(r.entry_price) },
    { key: "stop_price", label: "Stop", num: true, sort: (r) => r.stop_price,
      render: (r) => inr2(r.stop_price) },
    { key: "quantity", label: "Qty", num: true, sort: (r) => r.quantity,
      render: (r) => r.quantity },
    { key: "risk_amount", label: "At risk", num: true, sort: (r) => r.risk_amount,
      render: (r) => inr(r.risk_amount) },
    { key: "sector", label: "Sector", sort: (r) => r.sector,
      render: (r) => <span className="muted">{r.sector ?? "—"}</span> },
    { key: "upgrade_trigger", label: "Upgrade trigger",
      render: (r) => <span className="wrap muted">{r.upgrade_trigger ?? "—"}</span> },
  ];

  return (
    <>
      <div className="topbar">
        <div>
          <h1>Positions</h1>
          <div className="sub">The open book Layers 5A, 5B and 5E enforce against</div>
        </div>
      </div>
      <div className="page">
        {error && <Note tone="fail">{error}</Note>}
        {!data ? <Card><Spinner /></Card>
          : data.positions.length === 0 ? (
            <Card>
              <Empty icon="layers" title="No open positions">
                Source: <b>{data.source}</b>. Log a trade in the Journal and it
                appears here automatically.
              </Empty>
            </Card>
          ) : (
            <>
              <div className="grid" style={{ marginBottom: 16 }}>
                <Stat label="Open" value={data.count} />
                <Stat label="Total risk" value={inr(data.total_risk)} />
              </div>
              <Card pad={false}>
                <DataTable rows={data.positions} cols={cols}
                           rowKey={(r) => r.symbol} />
              </Card>
              <Card>
                <div className="card-h"><h3>Sector concentration</h3>
                  <span className="sub">Layer 5B caps you at 2 per sector</span></div>
                <div className="grid">
                  {Object.entries(data.sector_counts).map(([k, v]) => (
                    <Stat key={k} label={k} value={`${v} / 2`}
                          tone={v >= 2 ? "warn" : undefined} />
                  ))}
                </div>
              </Card>
            </>
          )}
      </div>
    </>
  );
}

/* ========================================================================== */

export function Screens({ onChanged }: { onChanged: () => void }) {
  const [screens, setScreens] = useState<ScreenDef[] | null>(null);
  const [indices, setIndices] = useState<string[]>([]);
  const [editing, setEditing] = useState<ScreenDef | null>(null);
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    const d = await api.screens();
    setScreens(d.screens); setIndices(d.indices);
  }, []);
  useEffect(() => { load(); }, [load]);

  async function remove(name: string) {
    if (!confirm(`Delete screen "${name}"?`)) return;
    try { await api.deleteScreen(name); await load(); onChanged(); }
    catch (e) { setError(e instanceof ApiError ? e.message : "Delete failed"); }
  }

  return (
    <>
      <div className="topbar">
        <div>
          <h1>Screens</h1>
          <div className="sub">Named universes — one per strategy, sector or tier</div>
        </div>
        <div className="topbar-actions">
          <Button variant="primary" icon="plus" onClick={() => setCreating(true)}>
            New screen
          </Button>
        </div>
      </div>
      <div className="page">
        {error && <Note tone="fail">{error}</Note>}
        {!screens ? <Card><Spinner /></Card> : (
          <Card pad={false}>
            <DataTable rows={screens} rowKey={(r) => r.name}
                       cols={[
                         { key: "name", label: "Name", sort: (r) => r.name,
                           render: (r) => <b>{r.name}</b> },
                         { key: "label", label: "Label", sort: (r) => r.label,
                           render: (r) => r.label },
                         { key: "source", label: "Source", sort: (r) => r.source,
                           render: (r) => <Badge tone="neutral">{r.source}</Badge> },
                         { key: "universe", label: "Universe",
                           render: (r) => r.source === "index" ? r.index
                             : `${r.symbols.length} symbols` },
                         { key: "description", label: "Description",
                           render: (r) => <span className="wrap muted">
                             {r.description}</span> },
                         { key: "act", label: "", render: (r) => (
                             <span style={{ display: "flex", gap: 6 }}>
                               <Button size="sm" onClick={() => setEditing(r)}>
                                 Edit
                               </Button>
                               <Button size="sm" variant="danger" icon="trash"
                                       onClick={() => remove(r.name)} />
                             </span>
                           ) },
                       ]} />
          </Card>
        )}
      </div>
      {(creating || editing) && (
        <ScreenForm indices={indices} existing={editing}
                    onClose={() => { setCreating(false); setEditing(null); }}
                    onSaved={async () => {
                      setCreating(false); setEditing(null);
                      await load(); onChanged();
                    }} />
      )}
    </>
  );
}

/** Create or edit a screen.
 *
 * Editing a built-in writes a copy into the profile's own screens directory,
 * which then shadows the shared one. The shipped file is never modified, so a
 * profile can retune `nifty500` without changing it for anyone else — and
 * deleting the copy restores the original.
 */
function ScreenForm({ indices, existing, onClose, onSaved }: {
  indices: string[]; existing: ScreenDef | null;
  onClose: () => void; onSaved: () => void;
}) {
  const liq = (existing?.overrides as { liquidity?: Record<string, number> })
    ?.liquidity ?? {};
  const [name, setName] = useState(existing?.name ?? "");
  const [label, setLabel] = useState(existing?.label ?? "");
  const [description, setDescription] = useState(existing?.description ?? "");
  const [source, setSource] =
    useState<"symbols" | "index">((existing?.source as "symbols" | "index") ?? "symbols");
  const [index, setIndex] = useState(existing?.index ?? indices[0] ?? "NIFTY500");
  const [symbols, setSymbols] = useState((existing?.symbols ?? []).join(", "));
  const [mcap, setMcap] = useState(String(liq.min_mcap_cr ?? 0));
  const [turn, setTurn] = useState(String(liq.min_turnover_cr ?? 0));
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const isEdit = !!existing;

  async function save() {
    setBusy(true); setError("");
    try {
      await api.saveScreen({
        name, label: label || name, description, source,
        index: source === "index" ? index : null,
        symbols: source === "symbols"
          ? symbols.split(/[\s,]+/).filter(Boolean) : [],
        min_mcap_cr: Number(mcap) || 0, min_turnover_cr: Number(turn) || 0,
      });
      onSaved();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Save failed"); setBusy(false);
    }
  }

  return (
    <Modal title={isEdit ? `Edit screen — ${existing!.name}` : "New screen"}
           onClose={onClose}>
      {error && <Note tone="fail">{error}</Note>}
      <div className="grid" style={{ gridTemplateColumns: "1fr 1fr" }}>
        <Field label="Name" hint={isEdit ? "Renaming creates a separate screen."
                                         : "Lowercase, no spaces."}>
          <input value={name} onChange={(e) => setName(e.target.value)}
                 placeholder="my-momentum" />
        </Field>
        <Field label="Label">
          <input value={label} onChange={(e) => setLabel(e.target.value)}
                 placeholder="My Momentum List" />
        </Field>
        <Field label="Source">
          <select value={source}
                  onChange={(e) => setSource(e.target.value as "symbols" | "index")}>
            <option value="symbols">Symbol list</option>
            <option value="index">NSE index</option>
          </select>
        </Field>
        {source === "index" && (
          <Field label="Index">
            <select value={index} onChange={(e) => setIndex(e.target.value)}>
              {indices.map((i) => <option key={i}>{i}</option>)}
            </select>
          </Field>
        )}
        <Field label="Min mcap ₹Cr" help="Skip anything smaller before any layer runs. 0 disables the check.">
          <input type="number" value={mcap} onChange={(e) => setMcap(e.target.value)} />
        </Field>
        <Field label="Min turnover ₹Cr" help="Median daily traded value. Guards against names you can enter but not exit.">
          <input type="number" value={turn} onChange={(e) => setTurn(e.target.value)} />
        </Field>
      </div>

      {source === "symbols" && (
        <div style={{ marginTop: 14 }}>
          <Field label="Symbols" hint="Comma or newline separated NSE tickers.">
            <textarea value={symbols} onChange={(e) => setSymbols(e.target.value)}
                      placeholder="MARUTI, TITAN, POLYCAB" />
          </Field>
        </div>
      )}

      <div style={{ marginTop: 14 }}>
        <Field label="Description" hint="Shown in the screens list.">
          <input value={description}
                 onChange={(e) => setDescription(e.target.value)} />
        </Field>
      </div>

      {isEdit && (
        <Note tone="info">
          Saving writes this screen into your profile. If it is one of the
          built-ins, your copy shadows the shipped file rather than replacing
          it — delete your copy to go back to the original.
        </Note>
      )}

      <div style={{ marginTop: 16, display: "flex", gap: 8 }}>
        <Button variant="primary" onClick={save} disabled={busy || !name}>
          {busy ? "Saving…" : isEdit ? "Save changes" : "Create screen"}
        </Button>
        <Button onClick={onClose}>Cancel</Button>
      </div>
    </Modal>
  );
}

/* ========================================================================== */

export function Settings({ profile, onProfilesChanged }: {
  profile: AppProfile; onProfilesChanged: () => void;
}) {
  const [data, setData] = useState<SettingsPayload | null>(null);
  const [draft, setDraft] = useState<Record<string, unknown>>({});
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState(false);

  const load = useCallback(async () => {
    const d = await api.settings();
    setData(d);
    setDraft(Object.fromEntries(
      d.schema.flatMap((g) => g.fields.map((f) => [f.key, d.effective[f.key]]))));
  }, []);
  useEffect(() => { load(); }, [load, profile.id]);

  function nest(flat: Record<string, unknown>): Record<string, unknown> {
    const out: Record<string, unknown> = {};
    for (const [key, v] of Object.entries(flat)) {
      const parts = key.split(".");
      let cur = out as Record<string, unknown>;
      for (const p of parts.slice(0, -1)) {
        cur[p] = (cur[p] as Record<string, unknown>) ?? {};
        cur = cur[p] as Record<string, unknown>;
      }
      cur[parts.at(-1)!] = v;
    }
    return out;
  }

  async function save() {
    setSaving(true); setError(""); setSaved(false);
    try {
      // PUT replaces the whole override set, so send every field — not just
      // the ones touched — or unedited values would be dropped.
      await api.saveSettings(nest(draft));
      await load();
      setSaved(true);
      setTimeout(() => setSaved(false), 2400);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not save");
    } finally { setSaving(false); }
  }

  async function reset() {
    if (!confirm("Reset this profile to the defaults in config.yaml?")) return;
    await api.resetSettings(); await load();
  }

  if (!data) return (<><div className="topbar"><h1>Settings</h1></div>
    <div className="page"><Card><Spinner /></Card></div></>);

  return (
    <>
      <div className="topbar">
        <div>
          <h1>Settings</h1>
          <div className="sub">
            Applies to the <b>{profile.label}</b> profile only — other profiles
            keep their own values
          </div>
        </div>
        <div className="topbar-actions">
          {saved && <Badge tone="pass" soft>saved</Badge>}
          <Button icon="refresh" onClick={reset}>Reset to defaults</Button>
          <Button variant="primary" icon="check" onClick={save} disabled={saving}>
            {saving ? "Saving…" : "Save changes"}
          </Button>
        </div>
      </div>

      <div className="page">
        {error && <Note tone="fail">{error}</Note>}
        <Note tone="info">
          These override <span className="mono">config.yaml</span> for this
          profile. Values are validated the same way the file is — a change that
          breaks an invariant is rejected rather than silently skewing scans.
        </Note>

        {data.schema.map((g) => (
          <Card key={g.group}>
            <div className="card-h"><h3 style={{ textTransform: "capitalize" }}>
              {g.group.replace(/_/g, " ")}</h3></div>
            <div className="grid" style={{
              gridTemplateColumns: "repeat(auto-fit, minmax(210px, 1fr))" }}>
              {g.fields.map((f) => (
                <SettingInput key={f.key} field={f} value={draft[f.key]}
                              onChange={(v) => setDraft((d) => ({ ...d, [f.key]: v }))} />
              ))}
            </div>
          </Card>
        ))}

        <ProfileManager profile={profile} onChanged={onProfilesChanged} />
      </div>
    </>
  );
}

function SettingInput({ field: f, value, onChange }: {
  field: SettingsField; value: unknown; onChange: (v: unknown) => void;
}) {
  const changed = value !== f.default;
  return (
    <Field label={f.label} help={settingHelp(f.path)}
           hint={changed ? `default ${String(f.default)}` : undefined}>
      {f.type === "boolean" ? (
        <select value={String(value)}
                onChange={(e) => onChange(e.target.value === "true")}>
          <option value="true">yes</option>
          <option value="false">no</option>
        </select>
      ) : f.type === "enum" ? (
        <select value={String(value)} onChange={(e) => onChange(e.target.value)}>
          {f.options!.map((o) => <option key={o}>{o}</option>)}
        </select>
      ) : (
        <input type="number" value={String(value ?? "")}
               step={f.type === "integer" ? 1 : "any"}
               onChange={(e) => onChange(
                 f.type === "integer" ? parseInt(e.target.value, 10)
                                      : parseFloat(e.target.value))} />
      )}
    </Field>
  );
}

function ProfileManager({ profile, onChanged }: {
  profile: AppProfile; onChanged: () => void;
}) {
  const [profiles, setProfiles] = useState<AppProfile[]>([]);
  const [slug, setSlug] = useState("");
  const [label, setLabel] = useState("");
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    const d = await api.profiles(); setProfiles(d.profiles);
  }, []);
  useEffect(() => { load(); }, [load]);

  async function add() {
    try {
      await api.createProfile({ slug, label: label || slug });
      setSlug(""); setLabel(""); await load(); onChanged();
    } catch (e) { setError(e instanceof ApiError ? e.message : "Failed"); }
  }
  async function remove(id: number) {
    if (!confirm("Delete this profile? Its data directory is kept on disk.")) return;
    try { await api.deleteProfile(id); await load(); onChanged(); }
    catch (e) { setError(e instanceof ApiError ? e.message : "Failed"); }
  }

  return (
    <Card>
      <div className="card-h">
        <h3>Profiles</h3>
        <span className="sub">
          Each keeps its own settings, journal, positions and screens
        </span>
      </div>
      {error && <Note tone="fail">{error}</Note>}
      <div className="tbl-wrap">
        <table className="tbl">
          <thead><tr><th>Profile</th><th>Id</th><th>Created</th><th></th></tr></thead>
          <tbody>
            {profiles.map((p) => (
              <tr key={p.id}>
                <td><b>{p.label}</b>{p.id === profile.id &&
                  <> <Badge tone="accent" soft>active</Badge></>}</td>
                <td className="mono muted">{p.slug}</td>
                <td className="muted">{p.created_at.slice(0, 10)}</td>
                <td>
                  {profiles.length > 1 && (
                    <Button size="sm" variant="danger" icon="trash"
                            onClick={() => remove(p.id)} />
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="row" style={{ marginTop: 14 }}>
        <div style={{ width: 180 }}>
          <Field label="New profile id"><input value={slug}
            onChange={(e) => setSlug(e.target.value)} placeholder="aggressive" />
          </Field>
        </div>
        <div style={{ width: 200 }}>
          <Field label="Label"><input value={label}
            onChange={(e) => setLabel(e.target.value)} placeholder="Aggressive" />
          </Field>
        </div>
        <Button icon="plus" onClick={add} disabled={!slug}>Add profile</Button>
      </div>
    </Card>
  );
}
