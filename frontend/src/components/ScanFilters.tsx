import { useMemo } from "react";
import type { Setup } from "../lib/api";
import { Button } from "./ui";
import { Icon } from "./Icon";

/* A scan leaves ~140 survivors for 5 slots, so narrowing the list is the main
 * thing you do with it. Filtering happens on data already in the browser —
 * no re-scan, no round trip. */

export interface Filters {
  q: string;
  grade: "" | "A" | "B";
  tier: string;
  cap: string;
  sector: string;
  tradeableOnly: boolean;
  cleanOnly: boolean;
}

export const EMPTY_FILTERS: Filters = {
  q: "", grade: "", tier: "", cap: "", sector: "",
  tradeableOnly: false, cleanOnly: false,
};

export function applyFilters(rows: Setup[], f: Filters): Setup[] {
  const q = f.q.trim().toLowerCase();
  return rows.filter((r) => {
    if (q && !(`${r.symbol} ${r.name}`.toLowerCase().includes(q))) return false;
    if (f.grade && r.setup !== f.grade) return false;
    if (f.tier && r.tier !== f.tier) return false;
    if (f.cap && r.cap_tier !== f.cap) return false;
    if (f.sector && r.sector !== f.sector) return false;
    if (f.tradeableOnly && !r.risk?.tradeable) return false;
    if (f.cleanOnly && r.soft_conditions !== 0) return false;
    return true;
  });
}

export function activeCount(f: Filters): number {
  return (f.q ? 1 : 0) + (f.grade ? 1 : 0) + (f.tier ? 1 : 0) + (f.cap ? 1 : 0)
    + (f.sector ? 1 : 0) + (f.tradeableOnly ? 1 : 0) + (f.cleanOnly ? 1 : 0);
}

const CAP_LABEL: Record<string, string> = {
  large: "Large", mid: "Mid", small: "Small", micro: "Micro",
};

export function ScanFilters({ rows, filters, onChange, shown }: {
  rows: Setup[]; filters: Filters; shown: number;
  onChange: (f: Filters) => void;
}) {
  const set = <K extends keyof Filters>(k: K, v: Filters[K]) =>
    onChange({ ...filters, [k]: v });
  // Toggle semantics: clicking the active chip clears it.
  const pick = <K extends keyof Filters>(k: K, v: Filters[K]) =>
    set(k, (filters[k] === v ? "" : v) as Filters[K]);

  // Only offer values that actually exist in this scan, with their counts —
  // a filter that can only return nothing is worse than no filter.
  const facets = useMemo(() => {
    const count = (get: (r: Setup) => string) => {
      const m = new Map<string, number>();
      for (const r of rows) {
        const k = get(r);
        if (k) m.set(k, (m.get(k) ?? 0) + 1);
      }
      return m;
    };
    return {
      grade: count((r) => r.setup),
      tier: count((r) => r.tier),
      cap: count((r) => r.cap_tier),
      sector: [...count((r) => r.sector).entries()].sort((a, b) => b[1] - a[1]),
    };
  }, [rows]);

  const n = activeCount(filters);

  return (
    <div className="filters">
      <div className="filter-row">
        <div className="filter-search">
          <Icon name="scan" size={14} />
          <input value={filters.q} placeholder="Search symbol or company…"
                 onChange={(e) => set("q", e.target.value)} />
          {filters.q && (
            <button className="filter-clear" onClick={() => set("q", "")}
                    aria-label="Clear search"><Icon name="x" size={12} /></button>
          )}
        </div>

        <select value={filters.sector} onChange={(e) => set("sector", e.target.value)}
                style={{ width: 190 }}>
          <option value="">All sectors</option>
          {facets.sector.map(([s, c]) => (
            <option key={s} value={s}>{s} ({c})</option>
          ))}
        </select>

        <span className="filter-count">
          <b>{shown}</b> of {rows.length}
        </span>

        {n > 0 && (
          <Button size="sm" variant="subtle" icon="refresh"
                  onClick={() => onChange(EMPTY_FILTERS)}>
            Clear {n}
          </Button>
        )}
      </div>

      <div className="filter-row">
        <FacetGroup label="Grade" counts={facets.grade} value={filters.grade}
                    onPick={(v) => pick("grade", v as Filters["grade"])} />
        <FacetGroup label="Tier" counts={facets.tier} value={filters.tier}
                    onPick={(v) => pick("tier", v)} />
        <FacetGroup label="Cap" counts={facets.cap} value={filters.cap}
                    onPick={(v) => pick("cap", v)}
                    render={(k) => CAP_LABEL[k] ?? k} />

        <span className="filter-toggles">
          <button className={`chip ${filters.tradeableOnly ? "on" : ""}`}
                  onClick={() => set("tradeableOnly", !filters.tradeableOnly)}>
            Tradeable only
          </button>
          <button className={`chip ${filters.cleanOnly ? "on" : ""}`}
                  onClick={() => set("cleanOnly", !filters.cleanOnly)}
                  title="No conditions short of a full pass">
            Clean (0 soft)
          </button>
        </span>
      </div>
    </div>
  );
}

function FacetGroup({ label, counts, value, onPick, render }: {
  label: string; counts: Map<string, number>; value: string;
  onPick: (v: string) => void; render?: (k: string) => string;
}) {
  if (counts.size === 0) return null;
  return (
    <span className="facet">
      <span className="facet-l">{label}</span>
      {[...counts.entries()].map(([k, c]) => (
        <button key={k} className={`chip ${value === k ? "on" : ""}`}
                onClick={() => onPick(k)}>
          {render ? render(k) : k} <em>{c}</em>
        </button>
      ))}
    </span>
  );
}
