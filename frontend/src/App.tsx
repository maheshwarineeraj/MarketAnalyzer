import { useCallback, useEffect, useState } from "react";
import {
  api, ApiError, type AppProfile, type AppUser, type Bootstrap,
  type ScanResult, type ScreenDef,
} from "./lib/api";
import { Icon, type IconName } from "./components/Icon";
import { Badge, Button, Spinner, TooltipHost } from "./components/ui";
import { Auth } from "./views/Auth";
import { Scanner } from "./views/Scanner";
import { Ipo } from "./views/Ipo";
import { Journal } from "./views/Journal";
import { Screens, Settings } from "./views/Misc";
import { Positions } from "./views/Positions";
import { History } from "./views/History";
import { Watchlist } from "./views/Watchlist";
import { Learn } from "./views/Learn";

type Theme = "light" | "dark";

function useTheme(): [Theme, () => void] {
  const [theme, setTheme] = useState<Theme>(() =>
    (localStorage.getItem("ma-theme") as Theme) ??
    (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light"));
  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem("ma-theme", theme);
  }, [theme]);
  return [theme, () => setTheme((t) => (t === "dark" ? "light" : "dark"))];
}

export default function App() {
  const [boot, setBoot] = useState<Bootstrap | null>(null);
  const [user, setUser] = useState<AppUser | null>(null);
  const [profiles, setProfiles] = useState<AppProfile[]>([]);
  const [active, setActive] = useState<AppProfile | null>(null);
  const [screens, setScreens] = useState<ScreenDef[]>([]);
  const [view, setView] = useState(() => location.hash.slice(1) || "scan");
  const [ready, setReady] = useState(false);
  const [, setLastScan] = useState<ScanResult | null>(null);
  const [theme, toggleTheme] = useTheme();

  const refreshSession = useCallback(async () => {
    try {
      const me = await api.me();
      setUser(me.user); setProfiles(me.profiles); setActive(me.active_profile);
      const s = await api.screens();
      setScreens(s.screens);
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) setUser(null);
    } finally { setReady(true); }
  }, []);

  useEffect(() => {
    api.bootstrap().then((b) => { setBoot(b); return refreshSession(); })
      .catch(() => setReady(true));
  }, [refreshSession]);

  useEffect(() => {
    const onHash = () => setView(location.hash.slice(1) || "scan");
    addEventListener("hashchange", onHash);
    return () => removeEventListener("hashchange", onHash);
  }, []);

  const reloadScreens = useCallback(async () => {
    setScreens((await api.screens()).screens);
  }, []);

  async function switchProfile(id: number) {
    await api.activateProfile(id);
    await refreshSession();
    await reloadScreens();
  }

  async function signOut() {
    await api.logout();
    setUser(null); setProfiles([]); setActive(null);
  }

  if (!ready || !boot) {
    return <div className="auth-wrap"><Spinner size={26} /></div>;
  }

  if (!user) {
    return (
      <Auth needsSetup={boot.needs_setup}
            onDone={() => { setReady(false); refreshSession(); }} />
    );
  }

  const groups = new Map<string, (typeof boot.modules[number] & { soon?: boolean })[]>();
  for (const m of boot.modules) {
    groups.set(m.group, [...(groups.get(m.group) ?? []), m]);
  }
  for (const m of boot.planned_modules) {
    groups.set(m.group, [...(groups.get(m.group) ?? []), { ...m, soon: true }]);
  }

  return (
    <TooltipHost>
      <div className="shell">
        <nav className="side">
          <div className="brand">
            <span className="brand-mark"><Icon name="trendUp" size={17} /></span>
            <div className="brand-name">{boot.app.name}</div>
          </div>

          {[...groups].map(([group, items]) => (
            <div key={group}>
              <div className="nav-group">{group}</div>
              {items.map((m) => (
                <button key={m.id} title={m.description}
                        className={`nav-item ${view === m.id ? "on" : ""} ${
                          m.soon ? "soon" : ""}`}
                        disabled={m.soon}
                        onClick={() => { if (!m.soon) location.hash = m.id; }}>
                  <Icon name={m.icon as IconName} size={16} />
                  <span>{m.label}</span>
                  {m.soon && <span className="nav-tag">soon</span>}
                </button>
              ))}
            </div>
          ))}

          <div className="side-foot">
            {profiles.length > 0 && active && (
              <div style={{ marginBottom: 12 }}>
                <div className="nav-group" style={{ padding: "0 12px 6px" }}>
                  Profile
                </div>
                <select value={active.id}
                        onChange={(e) => switchProfile(Number(e.target.value))}>
                  {profiles.map((p) => (
                    <option key={p.id} value={p.id}>{p.label}</option>
                  ))}
                </select>
              </div>
            )}

            <div style={{ display: "flex", alignItems: "center", gap: 8,
                          marginBottom: 12 }}>
              <Icon name="user" size={14} />
              <span style={{ fontSize: 12.5, fontWeight: 560, flex: 1,
                             overflow: "hidden", textOverflow: "ellipsis" }}>
                {user.display_name}
              </span>
              {user.is_admin && <Badge tone="accent" soft>admin</Badge>}
            </div>

            <div style={{ display: "flex", gap: 6, marginBottom: 14 }}>
              <Button size="sm" variant="subtle"
                      icon={theme === "dark" ? "sun" : "moon"}
                      onClick={toggleTheme}>
                {theme === "dark" ? "Light" : "Dark"}
              </Button>
              <Button size="sm" variant="subtle" icon="logout" onClick={signOut}>
                Sign out
              </Button>
            </div>

            <p className="disclaimer">
              Experimental project. Screening output only — <b>not</b> buy or
              sell recommendations, and not investment advice. Data may be
              delayed or wrong.
            </p>
          </div>
        </nav>

        <main className="main">
          {view === "scan" && (
            <Scanner boot={boot} screens={screens} onScanned={setLastScan} />
          )}
          {view === "ipo" && <Ipo />}
          {view === "journal" && <Journal />}
          {view === "positions" && <Positions />}
          {view === "history" && <History />}
          {view === "watchlist" && <Watchlist />}
          {view === "screens" && <Screens onChanged={reloadScreens} />}
          {view === "learn" && <Learn />}
          {view === "settings" && active && (
            <Settings profile={active} onProfilesChanged={refreshSession} />
          )}
        </main>
      </div>
    </TooltipHost>
  );
}
