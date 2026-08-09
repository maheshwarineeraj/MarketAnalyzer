"""Self-contained HTML report.

No external assets — the file can be emailed, archived, or opened offline, and
still renders. Layout follows the framework's own order so the report reads
like the morning checklist it is meant to replace.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from jinja2 import Environment

from .scanner import ScanResult

TEMPLATE = """<!doctype html>
<html lang="en"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Swing Scan — {{ r.screen_label }} — {{ date }}</title>
<style>
 :root{
  --bg:#f6f7f9; --card:#fff; --ink:#12141a; --muted:#666e7d; --line:#e3e6eb;
  --pass:#12805c; --partial:#a36a00; --fail:#c0392b; --a:#12805c; --b:#a36a00;
  --accent:#2b5cd9;
 }
 @media (prefers-color-scheme:dark){:root{
  --bg:#0f1115; --card:#171a21; --ink:#e8eaed; --muted:#99a1ad; --line:#262b34;
  --pass:#3fbf90; --partial:#e0a33a; --fail:#e5705f; --a:#3fbf90; --b:#e0a33a;
  --accent:#6f9bff;
 }}
 *{box-sizing:border-box}
 body{margin:0;padding:24px;background:var(--bg);color:var(--ink);
   font:14px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif}
 .wrap{max-width:1180px;margin:0 auto}
 h1{font-size:22px;margin:0 0 4px} h2{font-size:16px;margin:28px 0 10px}
 .disclaimer{margin-top:26px;padding-top:14px;border-top:1px solid var(--line);
 font-size:11.5px;line-height:1.6;color:var(--muted)}
.disclaimer b{color:var(--fail)}
.sub{color:var(--muted);font-size:13px;margin-bottom:18px}
 .card{background:var(--card);border:1px solid var(--line);border-radius:10px;
   padding:16px;margin-bottom:14px}
 .regime{border-left:4px solid var(--{{ regime_color }})}
 .regime .big{font-size:19px;font-weight:650;color:var(--{{ regime_color }})}
 .grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin-top:12px}
 .stat{background:var(--bg);border-radius:8px;padding:9px 11px}
 .stat .k{color:var(--muted);font-size:11px;text-transform:uppercase;letter-spacing:.4px}
 .stat .v{font-size:17px;font-weight:640;margin-top:2px}
 .warn{background:#fff4e0;border:1px solid #f0d090;color:#7a4d00;
   padding:9px 12px;border-radius:8px;margin-bottom:10px;font-size:13px}
 @media (prefers-color-scheme:dark){.warn{background:#2e2410;border-color:#5a4718;color:#e5c583}}
 .stock{border-left:4px solid var(--line)}
 .stock.A{border-left-color:var(--a)} .stock.B{border-left-color:var(--b)}
 .sh{display:flex;flex-wrap:wrap;align-items:baseline;gap:10px;margin-bottom:4px}
 .sym{font-size:17px;font-weight:680}
 .badge{font-size:11px;font-weight:680;padding:2px 8px;border-radius:20px;
   text-transform:uppercase;letter-spacing:.4px}
 .badge.A{background:var(--a);color:#fff} .badge.B{background:var(--b);color:#fff}
 .badge.prov{background:var(--accent);color:#fff}
 .badge.blocked{background:var(--fail);color:#fff}
 .badge.ok{background:var(--pass);color:#fff}
 .score{margin-left:auto;font-size:20px;font-weight:700}
 .meta{color:var(--muted);font-size:12px;margin-bottom:10px}
 table{width:100%;border-collapse:collapse;font-size:13px}
 .scroll{overflow-x:auto}
 th,td{text-align:left;padding:6px 9px;border-bottom:1px solid var(--line);vertical-align:top}
 th{color:var(--muted);font-size:11px;text-transform:uppercase;letter-spacing:.4px;font-weight:600}
 td.m{font-weight:700;width:26px;text-align:center;font-size:15px}
 .PASS{color:var(--pass)} .PARTIAL{color:var(--partial)}
 .FAIL,.HARD_FAIL{color:var(--fail)}
 .num{font-variant-numeric:tabular-nums;white-space:nowrap}
 .box{background:var(--bg);border-radius:8px;padding:10px 12px;margin-top:10px}
 .box h4{margin:0 0 6px;font-size:12px;text-transform:uppercase;
   letter-spacing:.4px;color:var(--muted)}
 .box ul{margin:0;padding-left:18px} .box li{margin:3px 0}
 .elim td{padding:5px 9px}
 details summary{cursor:pointer;font-weight:600;padding:6px 0}
 .foot{color:var(--muted);font-size:12px;margin-top:26px;
   border-top:1px solid var(--line);padding-top:12px}
</style></head><body><div class="wrap">

<h1>Swing Scan — {{ r.screen_label }}</h1>
<div class="sub">Swing Scanner &middot; {{ date }} &middot;
  {{ r.scanned }} symbols scanned in {{ "%.1f"|format(r.duration_s) }}s</div>

{% for w in r.warnings %}<div class="warn">⚠ {{ w }}</div>{% endfor %}

<div class="card regime">
  <div class="k" style="color:var(--muted);font-size:11px;text-transform:uppercase;
    letter-spacing:.4px">Layer 0 — Market Regime</div>
  <div class="big">{{ g.label }}</div>
  <div style="margin-top:6px">{{ g.reason }}</div>
  <div class="scroll"><table style="margin-top:12px">
    <tr><th></th><th>Check</th><th>Value</th><th>Reading</th></tr>
    {% for c in g.checks %}<tr>
      <td class="m {{ 'PASS' if c.pass else 'FAIL' }}">{{ '✓' if c.pass else '✗' }}</td>
      <td>{{ c.name }}</td><td class="num">{{ c.value }}</td><td>{{ c.detail }}</td>
    </tr>{% endfor %}
  </table></div>
  <div class="grid">
    <div class="stat"><div class="k">Max positions</div><div class="v">{{ g.max_positions }}</div></div>
    <div class="stat"><div class="k">Max total risk</div><div class="v">{{ g.max_total_risk_pct }}%</div></div>
    <div class="stat"><div class="k">Open positions</div>
      <div class="v">{{ h.open_positions }} / {{ h.max_positions }}</div></div>
    <div class="stat"><div class="k">Open risk</div>
      <div class="v">₹{{ "{:,.0f}".format(h.total_risk) }}</div></div>
    <div class="stat"><div class="k">A-setups</div><div class="v">{{ r.a_setups|length }}</div></div>
    <div class="stat"><div class="k">B-setups</div><div class="v">{{ r.b_setups|length }}</div></div>
  </div>
</div>

{% macro stock_card(e) %}
<div class="card stock {{ e.setup }}">
  <div class="sh">
    <span class="sym">{{ e.symbol }}</span>
    <span class="badge {{ e.setup }}">{{ e.setup }}-setup</span>
    {% if e.provisional_a %}<span class="badge prov">A pending close</span>{% endif %}
    {% if e.risk.tradeable %}<span class="badge ok">Tradeable</span>
    {% else %}<span class="badge blocked">Blocked</span>{% endif %}
    <span class="score">{{ "%.0f"|format(e.quality_score) }}<span
      style="font-size:12px;color:var(--muted)">/100</span></span>
  </div>
  <div class="meta">{{ e.name }} &middot; {{ e.sector }}
    {%- if e.market_cap_cr %} &middot; ₹{{ "{:,.0f}".format(e.market_cap_cr) }} Cr{% endif %}
    &middot; ₹{{ "{:,.2f}".format(e.close) }}
    &middot; turnover ₹{{ e.turnover_cr }} Cr
    &middot; {{ e.soft_conditions }} condition{{ 's' if e.soft_conditions != 1 }}
      short of an A-setup</div>

  {% for w in e.warnings %}<div class="warn">⚠ {{ w }}</div>{% endfor %}

  <div class="scroll"><table>
    <tr><th></th><th>Layer</th><th>Check</th><th>Value</th><th>Reasoning</th></tr>
    {% for c in e.checks %}<tr>
      <td class="m {{ c.state }}">{{ c.mark }}</td>
      <td class="num">{{ c.id }}</td><td>{{ c.name }}</td>
      <td class="num">{{ c.value }}</td><td>{{ c.detail }}</td>
    </tr>{% endfor %}
  </table></div>

  {% if e.patterns %}
  <div class="scroll"><table style="margin-top:10px">
    <tr><th></th><th>Chart pattern</th><th>Bar</th>
      <th>What the bars did — context only, no check or score reads this</th></tr>
    {% for p in e.patterns %}<tr>
      <td class="m">{{ 'D' if p.timeframe == 'daily' else 'W' }}</td>
      <td>{{ p.name }}{% if not p.confirmed %}
        <em style="color:var(--partial)">(bar still open)</em>{% endif %}</td>
      <td class="num">{{ p.date }}</td>
      <td>{{ p.detail }}</td>
    </tr>{% endfor %}
  </table></div>
  {% endif %}

  {% if e.risk.checks %}
  <div class="scroll"><table style="margin-top:10px">
    <tr><th></th><th>Layer 5</th><th>Check</th><th>Value</th><th>Reasoning</th></tr>
    {% for c in e.risk.checks %}<tr>
      <td class="m {{ 'PASS' if c.pass else 'FAIL' }}">{{ '✓' if c.pass else '✗' }}</td>
      <td class="num">{{ c.id }}</td><td>{{ c.name }}</td>
      <td class="num">{{ c.value }}</td>
      <td>{{ c.detail }}{% if c.warning %}<br><em style="color:var(--partial)">{{ c.warning }}</em>{% endif %}</td>
    </tr>{% endfor %}
  </table></div>
  {% endif %}

  {% set s = e.risk.sizing %}
  {% if s and not s.error %}
  <div class="box"><h4>Position plan</h4>
    <div class="grid">
      <div class="stat"><div class="k">Entry</div><div class="v num">₹{{ "{:,.2f}".format(s.entry) }}</div></div>
      <div class="stat"><div class="k">Stop ({{ s.stop_multiple }}× ATR)</div>
        <div class="v num">₹{{ "{:,.2f}".format(s.stop) }}</div></div>
      <div class="stat"><div class="k">Quantity</div><div class="v num">{{ s.quantity }}</div></div>
      <div class="stat"><div class="k">Capital</div>
        <div class="v num">₹{{ "{:,.0f}".format(s.capital_required) }}</div></div>
      <div class="stat"><div class="k">At risk</div>
        <div class="v num">₹{{ "{:,.0f}".format(s.capital_at_risk) }}</div></div>
      <div class="stat"><div class="k">Breakeven at</div>
        <div class="v num">₹{{ "{:,.2f}".format(s.breakeven_trigger) }}</div></div>
      <div class="stat"><div class="k">3× ATR target</div>
        <div class="v num">₹{{ "{:,.2f}".format(s.target_3atr) }}</div></div>
    </div>
    {% if s.cap_note %}<div style="margin-top:8px;color:var(--muted)">{{ s.cap_note }}</div>{% endif %}
  </div>
  {% endif %}

  {% if e.risk.blockers %}
  <div class="box"><h4>Blocked by</h4><ul>
    {% for b in e.risk.blockers %}<li>{{ b }}</li>{% endfor %}</ul></div>
  {% endif %}

  {% if e.upgrade_triggers %}
  <div class="box"><h4>Upgrade trigger{{ 's' if e.upgrade_triggers|length > 1 }} —
    watch for this exact condition to repair</h4><ul>
    {% for u in e.upgrade_triggers %}<li>{{ u }}</li>{% endfor %}</ul></div>
  {% endif %}
</div>
{% endmacro %}

<h2>A-setups — full position size ({{ r.a_setups|length }})</h2>
{% if r.a_setups %}{% for e in r.a_setups %}{{ stock_card(e) }}{% endfor %}
{% else %}<div class="card" style="color:var(--muted)">
  No A-setups. The framework is designed to say no most of the time — a day with
  zero A-setups is the filter working, not failing.</div>{% endif %}

<h2>B-setups — half position size ({{ r.b_setups|length }})</h2>
{% if r.b_setups %}{% for e in r.b_setups %}{{ stock_card(e) }}{% endfor %}
{% else %}<div class="card" style="color:var(--muted)">No B-setups.</div>{% endif %}

{% if eliminated %}
<h2>Eliminated ({{ eliminated|length }})</h2>
<details><summary>Show why each name was rejected</summary>
<div class="card"><div class="scroll"><table class="elim">
  <tr><th>Symbol</th><th>Score</th><th>RS</th><th>Band</th><th>RSI</th>
      <th>ADX</th><th>Eliminated by</th></tr>
  {% for e in eliminated %}<tr>
    <td><strong>{{ e.symbol }}</strong></td>
    <td class="num">{{ "%.0f"|format(e.quality_score) }}</td>
    <td class="num">{{ "%+.1f"|format(e.rs) if e.rs is not none else "—" }}%</td>
    <td class="num">{{ "%+.1f"|format(e.ema_band_pct) }}%</td>
    <td class="num">{{ e.rsi }}</td><td class="num">{{ e.adx }}</td>
    <td>{{ e.eliminated_by }}</td>
  </tr>{% endfor %}
</table></div></div></details>
{% endif %}

{% if skipped %}
<h2>Not evaluated ({{ skipped|length }})</h2>
<details><summary>Filtered out before the layers ran</summary>
<div class="card"><div class="scroll"><table class="elim">
  <tr><th>Symbol</th><th>Stage</th><th>Reason</th></tr>
  {% for s in skipped %}<tr><td><strong>{{ s.symbol }}</strong></td>
    <td>{{ s.stage }}</td><td>{{ s.reason }}</td></tr>{% endfor %}
</table></div></div></details>
{% endif %}

<div class="foot">
  Generated {{ generated }} &middot; screen <strong>{{ r.screen }}</strong> &middot;
  data from Yahoo Finance, constituents and sectors from NSE.<br>
  Scores rank setups within a bucket; they never override a framework pass/fail.
  Verify result dates on the exchange site before entering.
</div>
<div class="disclaimer">
  <b>Experimental project — not investment advice.</b> Screening output only, not
  buy or sell recommendations. Data may be delayed or wrong. Trading carries real
  risk of loss. Verify independently before risking money.
</div>
</div></body></html>
"""

REGIME_COLOR = {"FULL_RISK": "pass", "HALF_RISK": "partial", "NO_NEW_LONGS": "fail"}


def render(result: ScanResult, include: str = "eliminated") -> str:
    data = result.to_dict(include=include)
    # Keep Jinja's built-in printf-style `format` filter — the template relies
    # on it (`"%.1f"|format(x)`) alongside str.format calls.
    env = Environment(autoescape=True)
    tpl = env.from_string(TEMPLATE)
    return tpl.render(
        r=data,
        g=data["regime"],
        h=data["health"],
        eliminated=data.get("eliminated", []),
        skipped=data.get("skipped", []),
        regime_color=REGIME_COLOR.get(data["regime"]["regime"], "muted"),
        date=data["regime"]["as_of"],
        generated=datetime.now().strftime("%d %b %Y %H:%M"),
    )


def write(result: ScanResult, out_dir: Path | str, include: str = "eliminated") -> Path:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d_%H%M")
    path = out_dir / f"scan_{result.screen}_{stamp}.html"
    path.write_text(render(result, include), encoding="utf-8")
    return path
