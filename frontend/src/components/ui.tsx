import {
  createContext, useCallback, useContext, useEffect, useLayoutEffect,
  useMemo, useRef, useState, type ReactNode,
} from "react";
import { Icon, type IconName } from "./Icon";
import { lookup } from "../lib/glossary";

/* ==========================================================================
   Tooltip — one node at the document root, positioned on hover.
   Rendering it outside the table means a scroll container cannot clip it.
   ========================================================================== */

type TipState = { text: string; x: number; y: number } | null;
const TipCtx = createContext<(t: TipState) => void>(() => {});

export function TooltipHost({ children }: { children: ReactNode }) {
  const [tip, setTip] = useState<TipState>(null);
  const ref = useRef<HTMLDivElement>(null);
  const [pos, setPos] = useState({ left: 0, top: 0 });

  useLayoutEffect(() => {
    if (!tip || !ref.current) return;
    const r = ref.current.getBoundingClientRect();
    const pad = 8;
    let left = tip.x - r.width / 2;
    left = Math.max(pad, Math.min(left, window.innerWidth - r.width - pad));
    let top = tip.y + 12;
    if (top + r.height > window.innerHeight - pad) top = tip.y - r.height - 12;
    top = Math.max(pad, Math.min(top, window.innerHeight - r.height - pad));
    setPos({ left, top });
  }, [tip]);

  useEffect(() => {
    const hide = () => setTip(null);
    // Scrolling strands the tooltip away from its anchor; a route change
    // unmounts the anchor entirely and would otherwise leave it on screen.
    window.addEventListener("scroll", hide, true);
    window.addEventListener("hashchange", hide);
    document.addEventListener("mousedown", hide);
    return () => {
      window.removeEventListener("scroll", hide, true);
      window.removeEventListener("hashchange", hide);
      document.removeEventListener("mousedown", hide);
    };
  }, []);

  return (
    <TipCtx.Provider value={setTip}>
      {children}
      {tip && (
        <div ref={ref} className="tip" style={{ left: pos.left, top: pos.top }}
             role="tooltip">
          {tip.text}
        </div>
      )}
    </TipCtx.Provider>
  );
}

/** The (i) affordance itself, for callers that supply their own text. */
export function InfoDot({ text, label }: { text: string; label: string }) {
  const setTip = useContext(TipCtx);
  const show = (e: React.MouseEvent | React.FocusEvent) => {
    const r = (e.currentTarget as HTMLElement).getBoundingClientRect();
    setTip({ text, x: r.left + r.width / 2, y: r.bottom });
  };
  return (
    <button className="term-i" onMouseEnter={show} onFocus={show}
            onMouseLeave={() => setTip(null)} onBlur={() => setTip(null)}
            onClick={(e) => e.stopPropagation()}
            aria-label={`What is ${label}?`} type="button">
      <Icon name="info" size={11} />
    </button>
  );
}

/** A label plus an (i) affordance.
 *
 * `help` wins when given; otherwise the glossary is consulted. Settings labels
 * are raw config keys, which the glossary cannot disambiguate, so those pass
 * their own text. */
export function Term({ children, help }: { children: string; help?: string }) {
  const text = help ?? lookup(children);
  if (!text) return <>{children}</>;
  return (
    <span className="term">
      {children}
      <InfoDot text={text} label={children} />
    </span>
  );
}

/** Market-cap tier badge.
 *
 * India classifies by RANK, not by absolute value: SEBI puts the top 100
 * companies in large cap, 101-250 in mid, and everything past 250 in small.
 * A profitable ₹37,000 Cr company is therefore a small cap here, which
 * surprises people often enough to be worth spelling out. */
export function CapTier({ tier, mcapCr }: {
  tier: string; mcapCr?: number | null;
}) {
  if (!tier || tier === "unknown") return null;
  const copy: Record<string, { label: string; tone: "pass" | "accent" | "warn" | "fail"; why: string }> = {
    large: { label: "Large cap", tone: "accent",
      why: "Among the 100 largest listed companies by market cap. Deepest liquidity and the smallest gap risk." },
    mid: { label: "Mid cap", tone: "pass",
      why: "Ranked 101-250 by market cap. More volatile than large caps, still well traded." },
    small: { label: "Small cap", tone: "warn",
      why: "Ranked beyond 250 by market cap. India classifies by rank, not value — a large-sounding company can still sit here. Expect wider spreads and harder gaps." },
    micro: { label: "Micro cap", tone: "fail",
      why: "Outside the top 500. Thin trading and severe gap risk; the framework's liquidity gate removes most of these before any layer runs." },
  };
  const c = copy[tier];
  if (!c) return null;
  const extra = mcapCr && mcapCr < 10000
    ? " Below ₹10,000 Cr, so Layer 5D shaves the position size for gap risk."
    : "";
  return (
    <span style={{ display: "inline-flex", alignItems: "center" }}>
      <Badge tone={c.tone} soft>{c.label}</Badge>
      <InfoDot text={c.why + extra} label={c.label} />
    </span>
  );
}

/* ==========================================================================
   Layout + display primitives
   ========================================================================== */

export function Card({ children, className = "", pad = true, ...rest }: {
  children: ReactNode; className?: string; pad?: boolean;
} & React.HTMLAttributes<HTMLDivElement>) {
  return (
    <div className={`card ${pad ? "" : "card--flush"} ${className}`} {...rest}>
      {children}
    </div>
  );
}

export function Stat({ label, value, tone, sub, help }: {
  label: string; value: ReactNode; tone?: "pass" | "warn" | "fail";
  sub?: string; help?: string;
}) {
  return (
    <div className="stat">
      <div className="stat-k"><Term help={help}>{label}</Term></div>
      <div className={`stat-v ${tone ? `t-${tone}` : ""}`}>{value}</div>
      {sub && <div className="stat-sub">{sub}</div>}
    </div>
  );
}

export function Badge({ children, tone = "neutral", soft }: {
  children: ReactNode; tone?: "a" | "b" | "pass" | "warn" | "fail" | "accent" | "neutral";
  soft?: boolean;
}) {
  return <span className={`badge badge--${tone} ${soft ? "badge--soft" : ""}`}>{children}</span>;
}

export function Button({ children, variant = "ghost", icon, size = "md", ...rest }: {
  children?: ReactNode; variant?: "primary" | "ghost" | "danger" | "subtle";
  icon?: IconName; size?: "sm" | "md";
} & React.ButtonHTMLAttributes<HTMLButtonElement>) {
  return (
    <button className={`btn btn--${variant} btn--${size}`} {...rest}>
      {icon && <Icon name={icon} size={size === "sm" ? 13 : 15} />}
      {children}
    </button>
  );
}

export function Field({ label, hint, help, children }: {
  label: string; hint?: string; help?: string; children: ReactNode;
}) {
  return (
    <label className="field">
      <span className="field-l"><Term help={help}>{label}</Term></span>
      {children}
      {hint && <span className="field-h">{hint}</span>}
    </label>
  );
}

export function Empty({ icon = "info", title, children }: {
  icon?: IconName; title: string; children?: ReactNode;
}) {
  return (
    <div className="empty">
      <div className="empty-icon"><Icon name={icon} size={22} /></div>
      <h3>{title}</h3>
      {children && <p>{children}</p>}
    </div>
  );
}

export function Note({ tone = "warn", children }: {
  tone?: "warn" | "fail" | "info"; children: ReactNode;
}) {
  return (
    <div className={`note note--${tone}`}>
      <Icon name={tone === "info" ? "info" : "alert"} size={15} />
      <span>{children}</span>
    </div>
  );
}

export function Spinner({ size = 16 }: { size?: number }) {
  return <span className="spinner" style={{ width: size, height: size }} />;
}

export function Modal({ title, onClose, children, wide, header }: {
  title: ReactNode; onClose: () => void; children: ReactNode;
  wide?: boolean; header?: ReactNode;
}) {
  useEffect(() => {
    const esc = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    document.addEventListener("keydown", esc);
    document.body.style.overflow = "hidden";
    return () => {
      document.removeEventListener("keydown", esc);
      document.body.style.overflow = "";
    };
  }, [onClose]);
  return (
    <div className="scrim" onClick={onClose}>
      <div className={`modal ${wide ? "modal--wide" : ""}`}
           onClick={(e) => e.stopPropagation()} role="dialog" aria-modal="true">
        <header className="modal-h">
          <div className="modal-title">{title}</div>
          {header}
          <Button icon="close" onClick={onClose} aria-label="Close" />
        </header>
        <div className="modal-b">{children}</div>
      </div>
    </div>
  );
}

/* ==========================================================================
   Sortable table
   ========================================================================== */

export interface Column<T> {
  key: string;
  label: string;
  /** Overrides the glossary. Needed where the label is built at runtime, or
   *  where a generic word ("Reason", "Price") means something narrower here. */
  help?: string;
  num?: boolean;
  width?: number;
  sort?: (r: T) => number | string | null;
  render: (r: T) => ReactNode;
}

export function DataTable<T>({ rows, cols, initialSort, onRow, empty, rowKey }: {
  rows: T[]; cols: Column<T>[]; initialSort?: { key: string; asc: boolean };
  onRow?: (r: T) => void; empty?: ReactNode; rowKey: (r: T) => string | number;
}) {
  const [sort, setSort] = useState(initialSort ?? { key: cols[0].key, asc: true });

  const sorted = useMemo(() => {
    const col = cols.find((c) => c.key === sort.key);
    if (!col?.sort) return rows;
    const dir = sort.asc ? 1 : -1;
    return [...rows].sort((a, b) => {
      const av = col.sort!(a), bv = col.sort!(b);
      if (typeof av === "string" || typeof bv === "string")
        return String(av ?? "").localeCompare(String(bv ?? "")) * dir;
      return (((av as number) ?? -Infinity) - ((bv as number) ?? -Infinity)) * dir;
    });
  }, [rows, cols, sort]);

  const toggle = useCallback((key: string) => {
    setSort((s) => (s.key === key ? { key, asc: !s.asc } : { key, asc: false }));
  }, []);

  if (!rows.length) return <>{empty ?? <Empty title="Nothing here yet." />}</>;

  return (
    <div className="tbl-wrap">
      <table className="tbl">
        <thead>
          <tr>
            {cols.map((c) => (
              <th key={c.key} style={c.width ? { width: c.width } : undefined}
                  className={`${c.num ? "num" : ""} ${c.sort ? "sortable" : ""} ${
                    sort.key === c.key ? (sort.asc ? "sorted asc" : "sorted") : ""}`}
                  onClick={c.sort ? () => toggle(c.key) : undefined}>
                <Term help={c.help}>{c.label}</Term>
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {sorted.map((r, i) => (
            <tr key={rowKey(r)} onClick={onRow ? () => onRow(r) : undefined}
                className={onRow ? "clickable" : ""}
                style={{ animationDelay: `${Math.min(i, 16) * 14}ms` }}>
              {cols.map((c) => (
                <td key={c.key} className={c.num ? "num" : ""}>{c.render(r)}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** Number that eases to its target — used for live funnel counts. */
export function Ticker({ value, duration = 420 }: { value: number; duration?: number }) {
  const [shown, setShown] = useState(value);
  const from = useRef(value);
  const raf = useRef(0);

  useEffect(() => {
    const start = performance.now();
    const a = from.current, b = value;
    if (a === b) return;
    const step = (t: number) => {
      const p = Math.min((t - start) / duration, 1);
      // easeOutCubic — fast to start, settles rather than stops.
      const e = 1 - Math.pow(1 - p, 3);
      setShown(Math.round(a + (b - a) * e));
      if (p < 1) raf.current = requestAnimationFrame(step);
      else from.current = b;
    };
    raf.current = requestAnimationFrame(step);
    return () => cancelAnimationFrame(raf.current);
  }, [value, duration]);

  return <>{shown.toLocaleString("en-IN")}</>;
}
