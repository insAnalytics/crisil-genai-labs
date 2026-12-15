"""MODULE 7 - Demo 1: from traces to an operations dashboard (observability and cost attribution).

Every gateway call wrote one line to runs/traces.jsonl with: task, endpoint, tokens, latency,
cost, status, and tags (team, user, feature). This script turns that into:
  - a terminal summary
  - runs/dashboard.html (open it in a browser)

Then compare with the Azure portal (Monitoring > Metrics on your resource): request and token
counts should match, apart from calls that bypassed the gateway (e.g. MAF demos, streaming demo).

Run:  python m7_ops/demo1_trace_dashboard.py
      python m7_ops/demo1_trace_dashboard.py --since-minutes 60
"""
import argparse
import html
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from common.config import get_settings
from common.tracing import read_traces

p = argparse.ArgumentParser()
p.add_argument("--since-minutes", type=int, default=0)
args = p.parse_args()
S = get_settings()

calls = read_traces("llm")
if args.since_minutes:
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=args.since_minutes)
    calls = [c for c in calls if datetime.fromisoformat(c["ts"]) >= cutoff]
if not calls:
    raise SystemExit("No model calls in runs/traces.jsonl yet. Run some demos first.")


def pct(values, q):
    v = sorted(values)
    return v[min(len(v) - 1, int(round(q * (len(v) - 1))))] if v else 0


ok = [c for c in calls if c["status"] == "ok"]
real = [c for c in ok if not c.get("cache_hit")]
lat = [c["latency_ms"] for c in real]
tokens = sum(c.get("prompt_tokens", 0) + c.get("completion_tokens", 0) for c in calls)
cost = sum(c.get("cost_usd", 0) for c in calls)
kpis = {
    "Model calls": f"{len(calls):,}",
    "Tokens": f"{tokens:,}",
    "Cost": f"${cost:.4f} (Rs {cost * S.usd_to_inr:.2f})",
    "p50 / p95 latency": f"{pct(lat, .5) / 1000:.2f}s / {pct(lat, .95) / 1000:.2f}s",
    "Error rate": f"{100 * (len(calls) - len(ok)) / len(calls):.1f}%",
    "Cache hit rate": f"{100 * sum(1 for c in ok if c.get('cache_hit')) / max(len(ok), 1):.1f}%",
}


def group(key_fn, value_fn):
    out = defaultdict(float)
    for c in calls:
        out[key_fn(c)] += value_fn(c)
    return dict(sorted(out.items(), key=lambda kv: -kv[1]))


cost_by_feature = group(lambda c: (c.get("tags") or {}).get("feature", "(untagged)"), lambda c: c.get("cost_usd", 0))
cost_by_user = group(lambda c: f"{(c.get('tags') or {}).get('team', '?')} / {(c.get('tags') or {}).get('user', '?')}",
                     lambda c: c.get("cost_usd", 0))
lat_by_task = {}
for task in sorted({c["task"] for c in real}):
    v = [c["latency_ms"] for c in real if c["task"] == task]
    lat_by_task[task] = pct(v, .95) / 1000
lat_by_task = dict(sorted(lat_by_task.items(), key=lambda kv: -kv[1]))
status = Counter(f"{c['endpoint']}: {c['status']}" for c in calls)

# ----------------------------------------------------------------------------- terminal
print("\n=== Operations summary ===")
for k, v in kpis.items():
    print(f"  {k:20s} {v}")
print("\nCost by feature (USD):")
for k, v in list(cost_by_feature.items())[:10]:
    print(f"  {k:32s} {v:.5f}")
print("\np95 latency by task (s):")
for k, v in lat_by_task.items():
    print(f"  {k:32s} {v:.2f}")
print("\nCalls by endpoint and status:")
for k, v in status.most_common():
    print(f"  {k:40s} {v}")


# ----------------------------------------------------------------------------- html
def bars(title, data, fmt, note=""):
    if not data:
        return ""
    top = max(data.values()) or 1
    rows = []
    for label, value in list(data.items())[:12]:
        w = max(1.0, 100 * value / top)
        txt = html.escape(f"{label}: {fmt(value)}")
        rows.append(f'<div class="row" tabindex="0" title="{txt}"><span class="lab">{html.escape(str(label))}</span>'
                    f'<span class="track"><span class="bar" style="width:{w:.1f}%"></span></span>'
                    f'<span class="val">{html.escape(fmt(value))}</span></div>')
    return f'<section><h2>{html.escape(title)}</h2>{"".join(rows)}<p class="note">{html.escape(note)}</p></section>'


tiles = "".join(f'<div class="tile"><div class="k">{html.escape(k)}</div><div class="v">{html.escape(v)}</div></div>'
                for k, v in kpis.items())
table_rows = "".join(f"<tr><td>{html.escape(k)}</td><td>{v}</td></tr>" for k, v in status.most_common())
page = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>GenAI operations dashboard</title>
<style>
.viz-root {{ color-scheme: light; --surface-1:#ffffff; --surface-2:#f5f5f4; --text-primary:#191919;
  --text-secondary:#666666; --grid:#e5e5e5; --series-1:#257de0; }}
@media (prefers-color-scheme: dark) {{ .viz-root {{ color-scheme: dark; --surface-1:#191919; --surface-2:#232323;
  --text-primary:#efefef; --text-secondary:#9c9c9c; --grid:#333333; --series-1:#338ced; }} }}
body {{ margin:0; font-family: system-ui, Segoe UI, sans-serif; }}
.viz-root {{ background:var(--surface-1); color:var(--text-primary); padding:24px; min-height:100vh; }}
h1 {{ font-size:20px; margin:0 0 4px; }} h2 {{ font-size:15px; margin:0 0 10px; }}
.sub, .note {{ color:var(--text-secondary); font-size:12px; }}
.tiles {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(170px,1fr)); gap:12px; margin:16px 0 24px; }}
.tile {{ background:var(--surface-2); border-radius:8px; padding:12px; }}
.tile .k {{ color:var(--text-secondary); font-size:12px; }} .tile .v {{ font-size:18px; font-weight:600; margin-top:4px; }}
.grid {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(380px,1fr)); gap:24px; }}
section {{ background:var(--surface-1); border:1px solid var(--grid); border-radius:8px; padding:16px; }}
.row {{ display:grid; grid-template-columns:200px 1fr 110px; align-items:center; gap:8px; padding:3px 0; font-size:13px; }}
.row:hover, .row:focus {{ background:var(--surface-2); outline:none; }}
.lab {{ overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }}
.track {{ height:12px; }} .bar {{ display:block; height:12px; background:var(--series-1); border-radius:0 4px 4px 0; }}
.val {{ text-align:right; font-variant-numeric:tabular-nums; color:var(--text-secondary); }}
table {{ border-collapse:collapse; font-size:13px; width:100%; }} td {{ border-bottom:1px solid var(--grid); padding:4px 6px; }}
</style></head><body><div class="viz-root">
<h1>GenAI operations dashboard</h1>
<div class="sub">From runs/traces.jsonl, {len(calls)} model calls, generated {datetime.now():%d %b %Y %H:%M}.
Costs are estimates from list prices in common/gateway_config.json; Azure Cost Management is the billing record.</div>
<div class="tiles">{tiles}</div>
<div class="grid">
{bars("Cost by feature (USD)", cost_by_feature, lambda v: f"${v:.5f}", "Feature comes from the tags passed to tracing.span(...). Untagged = no feature tag.")}
{bars("Cost by team / user (USD)", cost_by_user, lambda v: f"${v:.5f}", "From APP_TEAM and APP_USER in .env.")}
{bars("p95 latency by task (seconds)", lat_by_task, lambda v: f"{v:.2f}s", "Cache hits and failed calls excluded.")}
<section><h2>Calls by endpoint and status</h2><table>{table_rows}</table>
<p class="note">Non-ok statuses: AuthenticationError (401), RateLimitError (429), SimulatedOutage, content_filter.</p></section>
</div></div></body></html>"""
out = S.runs_dir / "dashboard.html"
out.write_text(page, encoding="utf-8")
print(f"\nDashboard: {out}  (open in a browser)")
print("Portal check: Azure portal > resource > Metrics > 'Requests' and 'Processed Prompt Tokens'/'Input Tokens',")
print("split by ModelDeploymentName, last hour. Do the totals match the 'primary' and 'secondary' calls above?")
