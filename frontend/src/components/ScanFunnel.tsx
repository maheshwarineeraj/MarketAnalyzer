import { Icon } from "./Icon";
import { Ticker, Term } from "./ui";
import type { FunnelStage } from "../lib/api";

/** Live funnel: how many stocks are still alive at each layer.
 *
 * The counts come from the scan's own progress callback, so nothing extra runs
 * in the evaluation loop — this only draws numbers the scanner already had. */
export function ScanFunnel({ stages, counts, activeStage, done }: {
  stages: FunnelStage[];
  counts: Record<string, number>;
  activeStage: string;
  done: boolean;
}) {
  const first = counts[stages[0]?.id] ?? 0;
  // The deepest stage with a count is the one currently filling.
  const reached = stages.reduce(
    (acc, s, i) => ((counts[s.id] ?? 0) > 0 ? i : acc), 0);

  return (
    <div className="funnel">
      {stages.map((s, i) => {
        const n = counts[s.id] ?? 0;
        const prev = i > 0 ? counts[stages[i - 1].id] ?? 0 : n;
        const dropped = Math.max(prev - n, 0);
        const isActive = !done && i === reached;
        const isDone = done || i < reached;
        const width = first > 0 ? Math.max((n / first) * 100, n > 0 ? 3 : 0) : 0;

        return (
          <div key={s.id}
               className={`fstage ${isActive ? "active" : ""} ${isDone ? "done" : ""}`}
               style={{ animationDelay: `${i * 40}ms` }}>
            <span className="fstage-n">
              {isDone ? <Icon name="check" size={12} /> : i}
            </span>
            <div style={{ minWidth: 0 }}>
              <div className="fstage-l"><Term>{s.label}</Term></div>
              <div className="fstage-h">{s.hint}</div>
              <div className="meter" aria-hidden="true">
                <i style={{ width: `${width}%` }} />
              </div>
            </div>
            <div>
              <div className="fstage-c"><Ticker value={n} /></div>
              {/* Only once the stage has settled: while counts are still
                  climbing the big number is mid-animation and a drop figure
                  computed from the settled values disagrees with it. */}
              {dropped > 0 && i > 0 && (isDone || done) && (
                <div className="fstage-drop">−{dropped.toLocaleString("en-IN")}</div>
              )}
            </div>
          </div>
        );
      })}
      <div className="muted" style={{ fontSize: 11.5, marginTop: 4 }}>
        {done
          ? "Every stage complete. The framework's job is to say no most of the time."
          : activeStage}
      </div>
    </div>
  );
}
