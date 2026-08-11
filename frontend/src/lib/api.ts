/* Typed client for the Python API.
 *
 * Cookies carry the session, so every request sends credentials and a 401 is
 * treated as "signed out" rather than as an error the caller must handle. */

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, {
    credentials: "same-origin",
    headers: init?.body ? { "Content-Type": "application/json" } : undefined,
    ...init,
  });
  const text = await res.text();
  const data = text ? safeParse(text) : null;
  if (!res.ok) {
    const detail =
      (data && typeof data === "object" && "detail" in data
        ? String((data as { detail: unknown }).detail)
        : "") || `${res.status} ${res.statusText}`;
    throw new ApiError(res.status, detail);
  }
  return data as T;
}

function safeParse(text: string): unknown {
  try {
    return JSON.parse(text);
  } catch {
    return null;
  }
}

const get = <T,>(p: string) => request<T>(p);
const post = <T,>(p: string, body?: unknown) =>
  request<T>(p, { method: "POST", body: body ? JSON.stringify(body) : undefined });
const put = <T,>(p: string, body: unknown) =>
  request<T>(p, { method: "PUT", body: JSON.stringify(body) });
const patch = <T,>(p: string, body: unknown) =>
  request<T>(p, { method: "PATCH", body: JSON.stringify(body) });
const del = <T,>(p: string) => request<T>(p, { method: "DELETE" });

/* ---------------- types ---------------- */

/* ---------------- IPO Tracker ---------------- */

export interface IpoCheck {
  id: string; name: string; state: string; value: string; detail: string;
  missing_field: string | null; policy: string | null;
}
export interface IpoState {
  state: string; label: string; meaning: string; session_age: number;
  listing_date: string; sessions_to_next: number | null;
  next_state: string | null; allows_entry: boolean; tier: string | null;
  live_bar_excluded: boolean;
}
export interface IpoScoreComponent {
  key: string; label: string; points: number; value: string;
  detail: string; available: boolean;
}
export interface IpoUnlock {
  id: number | null; symbol: string; event_type: string; label: string;
  unlock_date: string; released_shares: number | null;
  pct_of_equity: number | null; holder_count: number | null;
  source: string; computed: boolean; days_away?: number;
  window_starts?: string; window_ends?: string; material?: boolean;
  basis?: string; in_blackout?: boolean;
}
export interface IpoCandidate {
  symbol: string; name: string; sector: string | null; state: IpoState;
  market_cap_cr: number | null; last_close: number | null;
  median_turnover_cr: number | null; series: string | null;
  gates: { checks?: IpoCheck[]; unverified?: string[]; missing_fields?: string[] };
  base: Record<string, number | boolean> | null;
  base_checks: IpoCheck[];
  score: { total: number; components: IpoScoreComponent[]; unread: string[];
           delivery_slope: number | null; range: number[] } | null;
  trigger: Record<string, number | string | null> | null;
  trigger_checks: IpoCheck[];
  sizing: Record<string, unknown> | null;
  unlocks: IpoUnlock[];
  missing_facts: string[]; unverified: string[];
  stage: string; blocked_by: string | null; reason: string;
}
export interface IpoRegime {
  allows_entries: boolean; size_mult: number; reason: string;
  checks: IpoCheck[]; flags: string[];
  cohort_health_pct: number | null; cohort_n: number; as_of: string;
}
export interface IpoKillSwitch {
  tier: string; active: boolean; closed_trades: number;
  win_rate: number | null; cumulative_r: number | null;
  triggered: string[]; reason: string;
}
export interface IpoScanResult {
  regime: IpoRegime; mode: string;
  signals: IpoCandidate[]; watchlist: IpoCandidate[];
  tracking: IpoCandidate[]; rejected: IpoCandidate[];
  exits: Record<string, unknown>[];
  kill_switches: Record<string, IpoKillSwitch>;
  benchmark: Record<string, unknown>;
  funnel: Record<string, number>;
  data_integrity: {
    missing_by_field: Record<string, string[]>;
    missing_counts: Record<string, number>;
    unverified_by_rule: Record<string, string[]>;
    unverified_counts: Record<string, number>;
    needs_manual_entry: { symbol: string; missing: string[] }[];
    needs_manual_entry_total: number;
    archive_cache: Record<string, string | number | null>;
  };
  warnings: string[]; scanned: number;
  counts: Record<string, number>;
  started_at: string; finished_at: string; duration_s: number; scan_date: string;
}
export interface IpoFactsPayload {
  symbol: string;
  facts: Record<string, { field: string; label: string; value: number | null;
                          provenance: string; as_of: string; stale: boolean;
                          note: string | null }>;
  unlocks: IpoUnlock[]; missing: string[]; free_float_pct: number | null;
  form?: { field: string; label: string; help: string;
           stale_after_sessions: number | null; required_for: string[] }[];
  event_types?: { value: string; label: string }[];
  found?: Record<string, unknown>; errors?: string[];
}
export interface IpoTrade {
  id: number; symbol: string; tier: string; mode: string; signal_date: string;
  entry_date: string | null; entry_price: number | null;
  stop_price: number | null; exit_date: string | null;
  exit_price: number | null; exit_rule_id: string | null;
  r_multiple: number | null; score: number | null;
  candlestick_tag: string; is_open: boolean; filled: boolean;
  notes: string | null;
}



export interface AppUser {
  id: number; username: string; display_name: string;
  is_admin: boolean; created_at: string; last_login_at: string | null;
}
export interface AppProfile {
  id: number; slug: string; label: string;
  overrides: Record<string, unknown>; created_at: string;
}
export interface ModuleDef {
  id: string; label: string; icon: string; group: string; description: string;
}
export interface FunnelStage { id: string; label: string; hint: string; }
export interface Bootstrap {
  app: { name: string; version: string };
  needs_setup: boolean;
  funnel_stages: FunnelStage[];
  modules: ModuleDef[];
  planned_modules: ModuleDef[];
}
export interface Check {
  id: string; layer: string; name: string; state: string; mark: string;
  value: string; detail: string; score: number; max_score: number;
  upgrade: string | null; margin: number | null; fragile: boolean;
}
/* Candle and range shapes on the recent daily and weekly bars. Descriptive
 * only — nothing here feeds a check, the score, the ranking or sizing, and the
 * interface has to keep saying so. Absent on scans archived before patterns
 * existed, so every reader treats it as optional. */
export interface Pattern {
  id: string; name: string; timeframe: "daily" | "weekly"; kind: string;
  what: string; date: string; bars_ago: number; detail: string;
  confirmed: boolean;
}
/* Every shape the detector knows, with the definition it reports by. The Learn
 * gallery draws the pictures and takes the words from here, so a threshold
 * changed in the engine cannot leave the lesson describing the old one. */
export interface PatternSpec {
  id: string; name: string; kind: string; what: string;
  /** The test actually applied, carrying this profile's own thresholds. */
  rule: string;
  /** What the shape does not establish. */
  caveat: string;
}
export interface PatternCatalogue {
  enabled: boolean; timeframes: string[];
  lookback: Record<string, number>;
  patterns: PatternSpec[];
}
export interface Setup {
  symbol: string; name: string; sector: string; setup: string;
  provisional_a: boolean; soft_conditions: number; quality_score: number;
  rank: number; rank_mode: string; rank_value: number;
  ranks: Record<string, number>; rank_positions: Record<string, number>;
  rank_components: Record<string, number>;
  points_breakdown: Record<string, number>; tier: string; tier_note: string;
  rs: number | null; eliminated_by: string | null;
  upgrade_triggers: string[]; warnings: string[];
  market_cap_cr: number | null; cap_tier: string; checks: Check[];
  risk: { tradeable?: boolean; blockers?: string[]; checks?: RiskCheck[];
          sizing?: Sizing };
  patterns?: Pattern[];
  date: string; close: number; ema20: number; sma50: number; sma200: number;
  ema_band_pct: number; rsi: number; adx: number; plus_di: number;
  minus_di: number; macd_line: number; macd_hist: number; atr: number;
  volume: number; avg_volume: number; turnover_cr: number; is_live_bar: boolean;
}
export interface RiskCheck {
  id: string; name: string; pass: boolean; value: string; detail: string;
  warning?: string;
}
export interface ExitRung {
  atr_multiple: number; price: number; gain_pct: number; r_multiple: number;
  label: string; note: string; profit_at_full_size: number;
}
export interface EntryZone {
  anchor: number; floor: number; ideal_to: number; max: number;
  ideal_pct: number; max_pct: number;
}
export interface Sizing {
  entry: number; stop: number; quantity: number; capital_required: number;
  capital_at_risk: number; breakeven_trigger: number; target_3atr: number;
  atr: number; stop_multiple: number; risk_pct: number; base_risk_pct: number;
  regime_multiplier: number; risk_per_share: number; risk_budget: number;
  cap_note?: string; error?: string;
  held_qty: number; held_risk: number; remaining_qty: number;
  remaining_budget: number; remaining_capital: number; is_topup: boolean;
  exits: ExitRung[]; entry_zone: EntryZone;
}
export interface RegimeCheck {
  name: string; pass: boolean; value: string; detail: string;
}
export interface Regime {
  regime: string; label: string; reason: string; as_of: string;
  max_positions: number; max_total_risk_pct: number; size_multiplier: number;
  allows_new_entries: boolean; vix: number; checks: RegimeCheck[];
  warnings: string[];
}
export interface ScanResult {
  screen: string; screen_label: string; regime: Regime;
  a_setups: Setup[]; b_setups: Setup[]; eliminated: Setup[];
  skipped: { symbol: string; reason: string; stage: string }[];
  portfolio: { positions: Position[]; count: number; total_risk: number;
               sector_counts: Record<string, number> };
  health: Record<string, number>;
  counts: { A: number; B: number; eliminated: number; skipped: number;
            tradeable: number; near_miss: number };
  near_misses: NearMiss[];
  near_miss_max_distance: number;
  scanned: number; duration_s: number; ranking_mode: string;
  warnings: string[]; started_at: string; finished_at: string;
}
export interface ScanStatus {
  id: string; status: "running" | "done" | "error"; stage: string;
  done: number; total: number; screen: string;
  funnel: Record<string, number>; error?: string;
}
export interface Position {
  symbol: string; setup: string; entry_date: string; entry_price: number;
  stop_price: number; quantity: number; sector: string | null;
  risk_amount: number; upgrade_trigger: string | null;
}
export interface StopState {
  stage: "initial" | "breakeven" | "trailing";
  price: number; basis: string; initial: number;
  breakeven: number | null; trail: number | null;
  swing_low: number | null; swing_low_date: string | null;
  peak: number; peak_date: string | null; mfe_atr: number; moved: boolean;
  hit_date: string | null; hit_price: number | null;
}
export interface ExitTrigger {
  id: string; name: string; fired: boolean; action: string;
  value: string; detail: string; exit_reason: string | null;
}
export interface PositionReview {
  symbol: string; setup: string; quantity: number; entry_date: string;
  entry_price: number; recorded_stop: number; stop: StopState;
  triggers: ExitTrigger[]; fired: ExitTrigger[];
  last_close: number; as_of: string; action: string; headline: string;
  atr: number; atr_source: string;
  open_pnl: number; open_pnl_pct: number; open_r: number;
  initial_risk: number; risk_now: number; locked_in: number;
  days_held: number | null; sector: string | null; trade_id: number | null;
  is_live_bar: boolean; warnings: string[];
}
export interface BookReview {
  regime: Regime | null; as_of: string; source: string;
  reviews: PositionReview[]; warnings: string[];
  portfolio: ScanResult["portfolio"];
  totals: {
    positions: number; risk_at_entry_stops: number;
    risk_at_managed_stops: number; risk_released: number; locked_in: number;
    open_pnl: number; open_r: number; stops_moved: number;
    actions: Record<string, number>;
  };
}
export interface Trade {
  id: number; symbol: string; name: string | null; sector: string | null;
  setup: string; entry_date: string; entry_price: number; stop_price: number;
  quantity: number; is_open: boolean; initial_risk: number;
  pnl: number | null; pnl_pct: number | null; r_multiple: number | null;
  days_held: number | null; exit_price: number | null; exit_date: string | null;
  exit_reason: string | null; notes: string | null;
  rs_at_entry: number | null; ema_band_at_entry: number | null;
  rsi_at_entry: number | null; adx_at_entry: number | null;
  plus_di_at_entry: number | null; minus_di_at_entry: number | null;
  macd_line_at_entry: number | null; macd_hist_at_entry: number | null;
  volume_ratio: number | null; ema_stack: string | null;
  vix_at_entry: number | null; regime_at_entry: string | null;
  quality_score: number | null; rank_at_entry: number | null;
  rank_mode: string | null; ranks: Record<string, number>;
  upgrade_trigger: string | null;
}
export interface Stats {
  n: number; win_rate: number; avg_r: number; total_r: number;
  profit_factor: number | null; best_r: number; worst_r: number;
}
export interface Analysis {
  closed_count: number; open_count: number; ready: boolean; reliable: boolean;
  notes: string[]; overall: Stats;
  by_setup?: Record<string, Stats>;
  by_signal?: Record<string, { yes: Stats; no: Stats; edge_r: number | null;
                               reliable: boolean }>;
  by_regime?: Record<string, Stats>;
  by_vix_band?: Record<string, Stats>;
  by_entry_location?: Record<string, Stats>;
  by_rank?: Record<string, Record<string, Stats>>;
  by_exit_reason?: Record<string, Stats>;
  holding_days?: { median: number; avg: number; min: number; max: number };
}

/* ---------------- scan history ---------------- */

export interface ArchivedScan {
  id: number; scan_id: string; screen: string; screen_label: string;
  scan_date: string; finished_at: string | null; duration_s: number | null;
  ranking_mode: string | null; scanned: number;
  a_count: number; b_count: number; setups: number;
  eliminated_count: number; skipped_count: number;
  regime_state: string | null; regime: Record<string, unknown>;
  warnings: string[]; has_result: boolean;
}
export interface Mark {
  mark_date: string; close: number; ret_pct: number;
  mfe_pct: number | null; mae_pct: number | null;
  r_multiple: number | null; stopped: boolean | null;
}
export interface ArchivedSetup {
  id: number; scan_date: string; screen: string; symbol: string;
  name: string | null; sector: string | null; setup: string;
  provisional_a: boolean; tradeable: boolean;
  quality_score: number | null; rs: number | null;
  soft_conditions: number | null; cap_tier: string | null;
  market_cap_cr: number | null; rank: number | null;
  ranks: Record<string, number>; regime_state: string | null;
  reference_price: number; stop: number | null; marked_to: string | null;
  marks: Record<string, Mark>;
}
export interface DiffEntry {
  symbol: string; name: string | null; sector: string | null; setup: string;
  rank: number | null; quality_score: number | null; rs: number | null;
  tradeable: boolean; reference_price: number;
  was?: { setup: string; rank: number | null; quality_score: number | null;
          reference_price: number };
  upgraded?: boolean; downgraded?: boolean;
  rank_change?: number | null; price_change_pct?: number;
}
export interface ScanDiff {
  current: ArchivedScan; previous: ArchivedScan | null;
  new: DiffEntry[]; dropped: DiffEntry[]; held: DiffEntry[];
  upgraded: DiffEntry[]; downgraded: DiffEntry[];
}
export interface Streak extends DiffEntry {
  streak: number; appearances: number; of_scans: number;
  first_seen: string; grades: string;
}
export interface ArchivedScreen {
  screen: string; label: string; scans: number;
  first_scan: string; latest_scan: string;
}
export interface RegimePoint {
  date: string; regime: string | null; label: string | null;
  vix: number | null; nifty_close: number | null;
  a_count: number; b_count: number; scanned: number;
}
export interface ShadowStats {
  n: number; win_rate?: number; avg_ret_pct?: number; median_ret_pct?: number;
  best_ret_pct?: number; worst_ret_pct?: number; avg_r?: number;
  total_r?: number; profit_factor?: number | null; stopped_pct?: number;
  avg_mfe_pct?: number; avg_mae_pct?: number;
}
export interface ShadowLeader extends ArchivedSetup, Mark {}
export interface ShadowAnalysis {
  horizon: number; horizons: number[]; n: number;
  ready: boolean; reliable: boolean; min_sample: number; notes: string[];
  overall: ShadowStats;
  coverage?: { scans: number; from: string; to: string; symbols: number };
  by_setup?: Record<string, ShadowStats>;
  by_rank?: Record<string, Record<string, ShadowStats>>;
  by_score_band?: Record<string, ShadowStats>;
  by_rs_band?: Record<string, ShadowStats>;
  by_regime?: Record<string, ShadowStats>;
  by_cap_tier?: Record<string, ShadowStats>;
  by_soft_conditions?: Record<string, ShadowStats>;
  by_tradeable?: { tradeable: ShadowStats; blocked: ShadowStats;
                   edge_ret_pct: number | null; reliable: boolean };
  ranking_verdict?: { leader: string | null; summary: string;
                      modes?: { mode: string; top_10_ret: number;
                                beyond_30_ret: number; spread: number;
                                n: number; reliable: boolean }[] };
  best?: ShadowLeader[]; worst?: ShadowLeader[];
}


/* ---------------- alerts and the watchlist ---------------- */

export interface AppAlert {
  key: string; kind: string; level: "critical" | "warning" | "info";
  symbol: string | null; title: string; body: string;
  action: string | null; data: Record<string, unknown>;
  created_at: string; notified_at: string | null; read: boolean;
}
export interface AlertSummary {
  total: number; unread: number; critical: number; warning: number;
  latest: string | null;
}
export interface WatchEntry {
  symbol: string; name: string | null; sector: string | null;
  setup: string; rank: number | null; quality_score: number | null;
  rs: number | null; reference_price: number;
  blocked_by?: string | null; needs?: string | null; distance?: number | null;
  was_blocked_by?: string | null; was_needing?: string | null;
  was_distance?: number | null; scan_date?: string;
}
export interface ScheduleState {
  available: boolean; enabled: boolean; times: string[];
  installed: boolean; loaded: boolean;
}
export interface WatchRun {
  id: string; status: "running" | "done" | "error"; stage: string;
  started: string; finished?: string; error?: string;
  result?: { new: number; notified: number; screen: string;
             stages: Record<string, string>; warnings: string[] };
}
export interface WatchlistPayload {
  watchlist: WatchEntry[];
  scan: ArchivedScan | null;
  upgraded: WatchEntry[];
  closer: WatchEntry[];
}

/* Near misses as a scan reports them, before they reach the archive. */
export interface NearMiss {
  symbol: string; name: string; sector: string; close: number;
  quality_score: number; rs: number | null; cap_tier: string;
  market_cap_cr: number | null;
  check: string | null; check_name: string | null; layer: string | null;
  value: string | null; needs: string | null;
  shortfall: number | null; distance: number | null;
  alternatives: string[];
}

export interface ScreenDef {
  name: string; label: string; description: string; source: string;
  index: string | null; symbols: string[];
  overrides: Record<string, unknown>;
}
export interface SettingsField {
  path: string[]; key: string; label: string;
  type: "integer" | "number" | "boolean" | "string" | "enum";
  default: unknown; options?: string[];
}
export interface SettingsPayload {
  schema: { group: string; fields: SettingsField[] }[];
  overrides: Record<string, unknown>;
  effective: Record<string, unknown>;
  profile: AppProfile;
}

/* ---------------- endpoints ---------------- */

export const api = {
  bootstrap: () => get<Bootstrap>("/api/bootstrap"),

  setup: (b: { username: string; password: string; display_name?: string }) =>
    post<{ user: AppUser; profiles: AppProfile[] }>("/api/auth/setup", b),
  login: (b: { username: string; password: string }) =>
    post<{ user: AppUser; profiles: AppProfile[] }>("/api/auth/login", b),
  logout: () => post<{ ok: boolean }>("/api/auth/logout"),
  me: () => get<{ user: AppUser; profiles: AppProfile[];
                  active_profile: AppProfile }>("/api/auth/me"),
  changePassword: (b: { current_password: string; new_password: string }) =>
    post<{ ok: boolean }>("/api/auth/password", b),

  users: () => get<{ users: AppUser[] }>("/api/users"),
  createUser: (b: { username: string; password: string; display_name?: string }) =>
    post<AppUser>("/api/users", b),
  deleteUser: (id: number) => del<{ deleted: number }>(`/api/users/${id}`),

  profiles: () => get<{ profiles: AppProfile[]; active_id: number }>("/api/profiles"),
  createProfile: (b: { slug: string; label: string }) =>
    post<AppProfile>("/api/profiles", b),
  activateProfile: (id: number) => post<AppProfile>(`/api/profiles/${id}/activate`),
  renameProfile: (id: number, label: string) =>
    patch<AppProfile>(`/api/profiles/${id}`, { label }),
  deleteProfile: (id: number) => del<{ deleted: number }>(`/api/profiles/${id}`),

  settings: () => get<SettingsPayload>("/api/settings"),
  saveSettings: (overrides: Record<string, unknown>) =>
    put<AppProfile>("/api/settings", { overrides }),
  resetSettings: () => post<AppProfile>("/api/settings/reset"),

  screens: () => get<{ screens: ScreenDef[]; indices: string[] }>("/api/screens"),
  saveScreen: (b: Record<string, unknown>) =>
    post<{ saved: string; path: string }>("/api/screens", b),
  deleteScreen: (name: string) =>
    del<{ deleted: string }>(`/api/screens/${encodeURIComponent(name)}`),

  regime: () => get<Regime>("/api/regime"),
  positions: () => get<ScanResult["portfolio"] & { source: string }>("/api/positions"),
  positionsReview: (noCache = false) =>
    get<BookReview>(`/api/positions/review${noCache ? "?no_cache=true" : ""}`),

  startScan: (screen: string, noCache: boolean) =>
    post<{ scan_id: string }>("/api/scan", { screen, no_cache: noCache }),
  scanStatus: (id: string) => get<ScanStatus>(`/api/scan/${id}`),
  scanResult: (id: string) => get<ScanResult>(`/api/scan/${id}/result`),

  simulate: (b: Record<string, number>) => post<Setup>("/api/simulate", b),

  startIpoScan: (noCache: boolean) =>
    post<{ scan_id: string }>("/api/ipo/scan", { no_cache: noCache }),
  ipoScanStatus: (id: string) => get<ScanStatus>(`/api/ipo/scan/${id}`),
  ipoScanResult: (id: string) => get<IpoScanResult>(`/api/ipo/scan/${id}/result`),
  ipoFacts: (symbol: string) => get<IpoFactsPayload>(`/api/ipo/facts/${symbol}`),
  saveIpoFacts: (symbol: string, values: Record<string, number | null>,
                 asOf?: string) =>
    put<IpoFactsPayload & { written: string[] }>(
      `/api/ipo/facts/${symbol}`, { values, as_of: asOf ?? null }),
  fetchIpoFacts: (symbol: string) =>
    post<IpoFactsPayload>(`/api/ipo/facts/${symbol}/fetch`),
  addIpoUnlock: (symbol: string, body: Record<string, unknown>) =>
    post<IpoFactsPayload>(`/api/ipo/unlocks/${symbol}`, body),
  deleteIpoUnlock: (id: number) => del<{ ok: boolean }>(`/api/ipo/unlocks/${id}`),
  ipoTrades: (mode = "shadow") =>
    get<{ summary: Record<string, unknown>; trades: IpoTrade[];
          kill_switches: Record<string, IpoKillSwitch>;
          benchmark: Record<string, unknown> }>(`/api/ipo/trades?mode=${mode}`),

  patternCatalogue: () => get<PatternCatalogue>("/api/patterns"),

  trades: () => get<{ trades: Trade[]; exit_reasons: string[];
                      totals: { open: number; closed: number; total_r: number } }>(
    "/api/journal/trades"),
  addTrade: (b: Record<string, unknown>) =>
    post<{ id: number; captured_from_scan: boolean }>("/api/journal/trades", b),
  closeTrade: (id: number, b: Record<string, unknown>) =>
    post<Trade>(`/api/journal/trades/${id}/close`, b),
  deleteTrade: (id: number) => del<{ deleted: number }>(`/api/journal/trades/${id}`),
  journalStats: () => get<Analysis>("/api/journal/stats"),

  historyScans: (screen?: string, limit = 60) =>
    get<{ scans: ArchivedScan[]; screens: ArchivedScreen[];
          counts: { scans: number; setups: number; marks: number; pending: number };
          settings: { horizons: number[]; keep_full_results: number } }>(
      `/api/history/scans?limit=${limit}${screen ? `&screen=${screen}` : ""}`),
  historyScan: (id: number) =>
    get<{ scan: ArchivedScan; setups: ArchivedSetup[] }>(
      `/api/history/scans/${id}`),
  historyDiff: (current?: number, screen?: string) =>
    get<ScanDiff>(`/api/history/diff?${current ? `current=${current}` : ""}${
      screen ? `&screen=${screen}` : ""}`),
  historyStreaks: (screen?: string, lookback = 20) =>
    get<Streak[]>(`/api/history/streaks?lookback=${lookback}${
      screen ? `&screen=${screen}` : ""}`),
  historyRegime: (limit = 120, screen?: string) =>
    get<RegimePoint[]>(`/api/history/regime?limit=${limit}${
      screen ? `&screen=${screen}` : ""}`),
  historyPerformance: (horizon = 20, screen?: string) =>
    get<ShadowAnalysis>(`/api/history/performance?horizon=${horizon}${
      screen ? `&screen=${screen}` : ""}`),
  runWatch: (screen?: string, scan = true) =>
    post<{ watch_id: string }>("/api/watch", { screen, scan }),
  watchStatus: (id: string) => get<WatchRun>(`/api/watch/${id}`),
  alerts: (unread = false, limit = 50) =>
    get<{ alerts: AppAlert[]; summary: AlertSummary;
          settings: Record<string, unknown>; schedule: ScheduleState }>(
      `/api/alerts?limit=${limit}${unread ? "&unread=true" : ""}`),
  markAlertsRead: () => post<{ marked: number }>("/api/alerts/read", {}),
  watchlist: (screen?: string) =>
    get<WatchlistPayload>(`/api/watchlist${screen ? `?screen=${screen}` : ""}`),

  historySymbol: (symbol: string) =>
    get<{ symbol: string; setups: ArchivedSetup[] }>(
      `/api/history/symbol/${encodeURIComponent(symbol)}`),
};
