import { Icon } from "./Icon";
import { Card, Stat } from "./ui";
import type { Regime } from "../lib/api";

/* The framework's own vocabulary — "Layer 0", "Full Risk", "50 DMA slope" —
 * is precise but assumes you already know it. Everything shown to the user is
 * translated here; the technical name stays visible alongside so the two can
 * be connected, and so the CLI and reports remain consistent with the docs. */

const REGIME_COPY: Record<string, {
  headline: string; meaning: string; action: string;
}> = {
  FULL_RISK: {
    headline: "Good conditions",
    meaning: "The market is trending up and calm. Setups have a fair chance of working.",
    action: "Trade normally — full position sizes.",
  },
  HALF_RISK: {
    headline: "Mixed conditions",
    meaning: "The trend is intact but nerves are up. Stops get hit more often on noise alone.",
    action: "Trade smaller — half position sizes, fewer positions.",
  },
  NO_NEW_LONGS: {
    headline: "Poor conditions",
    meaning: "The market is falling or fear is climbing. Even good setups tend to fail here.",
    action: "No new buys today. Manage what you already hold.",
  },
};

/** Plain-English gloss for each Layer 0 check, keyed by its technical name. */
const CHECK_COPY: Record<string, { title: string; what: string }> = {
  "Nifty vs 50 DMA": {
    title: "Is the market trending up?",
    what: "Compares the Nifty to its average price over the last 50 days. Above it means buyers have been in control.",
  },
  "50 DMA slope": {
    title: "Is that trend still building?",
    what: "Checks whether the 50-day average is itself climbing. A rising average means a real trend, not just a bounce.",
  },
  "India VIX level": {
    title: "How nervous is the market?",
    what: "VIX measures the volatility traders expect. Low means calm, and moves tend to follow through. High means random swings.",
  },
  "India VIX direction": {
    title: "Is that nervousness growing?",
    what: "Compares today's VIX with three sessions ago. Rising fear can undo a setup that looks fine on the chart.",
  },
};

export function RegimeBanner({ regime }: { regime: Regime }) {
  const copy = REGIME_COPY[regime.regime] ?? {
    headline: regime.label, meaning: regime.reason, action: "",
  };

  return (
    <Card className={`regime regime--${regime.regime}`}>
      {/* as_of is the last COMPLETED session, not the calendar date. Before
          the open those differ, and calling it "today" was simply wrong. */}
      <div className="regime-eyebrow">
        Market as of · {regime.as_of}
      </div>

      <div className="regime-headline">
        <span className="regime-label">{copy.headline}</span>
        <span className="regime-tech">
          framework calls this <b>{regime.label}</b>
        </span>
      </div>

      <p className="regime-meaning">{copy.meaning}</p>
      {copy.action && <p className="regime-action">{copy.action}</p>}

      <div className="tbl-wrap">
        <table className="tbl regime-tbl">
          <thead>
            <tr>
              <th style={{ width: 34 }}></th>
              <th>What we check</th>
              <th>Why it matters</th>
              <th>Reading</th>
              <th className="num">Numbers</th>
            </tr>
          </thead>
          <tbody>
            {regime.checks.map((c) => {
              const g = CHECK_COPY[c.name];
              return (
                <tr key={c.name}>
                  <td>
                    <span className={c.pass ? "s-PASS" : "s-FAIL"}
                          title={c.pass ? "Condition met" : "Condition not met"}>
                      <Icon name={c.pass ? "check" : "x"} size={15} />
                    </span>
                  </td>
                  <td>
                    <div className="rc-title">{g?.title ?? c.name}</div>
                    <div className="rc-tech">{c.name}</div>
                  </td>
                  <td className="rc-what">{g?.what ?? ""}</td>
                  <td className="rc-reading">{c.detail}</td>
                  <td className="num rc-nums">{c.value}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>

      <div className="grid" style={{ marginTop: 16 }}>
        <Stat label="Max positions" value={regime.max_positions}
              sub="most you may hold at once" />
        <Stat label="Max total risk" value={`${regime.max_total_risk_pct}%`}
              sub="of account, across all trades" />
        <Stat label="Size multiplier" value={`×${regime.size_multiplier}`}
              sub={regime.size_multiplier < 1 ? "positions are halved today"
                                              : "normal position sizes"}
              tone={regime.size_multiplier < 1 ? "warn" : undefined} />
      </div>
    </Card>
  );
}
