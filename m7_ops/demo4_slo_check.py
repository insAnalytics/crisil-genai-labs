"""MODULE 7 - Demo 4: check service level objectives (SLOs) and raise an incident.

Reads m7_ops/slo.json and the traces from the last window, computes each indicator, and prints
OK / BREACH. On a breach it writes runs/incident_<time>.md from the runbook template.

Indicators: p95 latency, error rate (and the error budget it implies), fallback rate, cost per RAG answer,
time to first token (TTFT, from streamed probe calls) and answer quality (key-fact coverage of the latest golden-set run).

Run:  python m7_ops/demo4_slo_check.py
      python m7_ops/demo4_slo_check.py --probe 3     (also stream 3 short answers to measure TTFT: 3 small model calls)
Try:  run m2_models/demo4_gateway_fallback.py first (it causes failures), then check again.
"""
import argparse
import json
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from common.config import get_settings
from common.tracing import read_traces, write

ap = argparse.ArgumentParser()
ap.add_argument("--probe", type=int, default=0, help="stream N short answers first, to measure time to first token")
args = ap.parse_args()
S = get_settings()

if args.probe:
    from common.llm import get_gateway
    gw = get_gateway()
    ep = gw.endpoints["primary"]
    print(f"Probing time to first token with {args.probe} streamed call(s) (raw SDK, as in Demo 2.1 step 3)...")
    for _ in range(args.probe):
        t0, first = time.perf_counter(), None
        stream = ep.client.chat.completions.create(
            model=ep.chat_deployment, stream=True, messages=[{"role": "user", "content": "In one sentence: what is net debt?"}],
            **gw.sampling(ep, "classification", max_tokens=60))
        for chunk in stream:
            if first is None and chunk.choices and chunk.choices[0].delta.content:
                first = time.perf_counter() - t0
        write({"kind": "probe", "probe": "ttft", "ttft_ms": round((first or (time.perf_counter() - t0)) * 1000),
               "total_ms": round((time.perf_counter() - t0) * 1000), "deployment": ep.chat_deployment})

slo = json.loads((Path(__file__).parent / "slo.json").read_text(encoding="utf-8"))
cutoff = datetime.now(timezone.utc) - timedelta(minutes=slo["window_minutes"])
calls = [c for c in read_traces("llm") if datetime.fromisoformat(c["ts"]) >= cutoff]
spans = [s for s in read_traces("span") if s["name"] == "rag.answer" and datetime.fromisoformat(s["ts"]) >= cutoff]
if not calls:
    raise SystemExit("No calls in the window. Run some demos first.")

obj = slo["objectives"]
tasks = obj["p95_latency_seconds"]["applies_to_tasks"]
lat = sorted(c["latency_ms"] / 1000 for c in calls if c["status"] == "ok" and not c.get("cache_hit") and c["task"] in tasks)
p95 = lat[int(0.95 * (len(lat) - 1))] if lat else 0.0
real = [c for c in calls if c["endpoint"] != "cache"]
error_rate = 100 * sum(1 for c in real if c["status"] != "ok") / max(len(real), 1)
fallback_rate = 100 * sum(1 for c in real if c["endpoint"] == "secondary") / max(len(real), 1)
rag_cost = [sum(c["cost_usd"] for c in calls if c.get("trace_id") == s["trace_id"]) for s in spans]
cost_per_answer = (sum(rag_cost) / len(rag_cost) * S.usd_to_inr) if rag_cost else 0.0

probes = sorted(r["ttft_ms"] / 1000 for r in read_traces("probe") if datetime.fromisoformat(r["ts"]) >= cutoff)
ttft_p95 = probes[int(0.95 * (len(probes) - 1))] if probes else None
latest_eval = S.runs_dir / "eval" / "latest.json"
quality = (json.loads(latest_eval.read_text(encoding="utf-8"))["summary"].get("key_fact_coverage")
           if latest_eval.exists() else None)

indicators = {"p95_latency_seconds": p95, "error_rate_pct": error_rate,
              "fallback_rate_pct": fallback_rate, "cost_per_rag_answer_inr": cost_per_answer,
              "ttft_p95_seconds": ttft_p95, "quality_key_fact_coverage": quality}
breaches = []
print(f"\nSLO check over the last {slo['window_minutes']} minutes ({len(calls)} calls, {len(spans)} RAG answers)\n")
for name, value in indicators.items():
    if name not in obj:
        continue
    target, higher = obj[name]["target"], obj[name].get("higher_is_better", False)
    if value is None:
        hint = "run with --probe 3" if name.startswith("ttft") else "run m5_eval/demo1_rag_eval.py"
        print(f"  {name:26s} {'n/a':>8s}  target {'>=' if higher else '<='} {target:<6}  no data ({hint})")
        continue
    ok = value >= target if higher else value <= target
    if not ok:
        breaches.append((name, value, target))
    print(f"  {name:26s} {value:8.2f}  target {'>=' if higher else '<='} {target:<6}  {'OK' if ok else 'BREACH'}")

# The error-rate SLO as a budget: how much of the allowed failure have we used, and how fast are we burning it?
allowed = obj["error_rate_pct"]["target"] / 100 * len(real)
failed = sum(1 for c in real if c["status"] != "ok")
used = 100 * failed / allowed if allowed else 0.0
burn = error_rate / obj["error_rate_pct"]["target"] if obj["error_rate_pct"]["target"] else 0.0
freeze = slo.get("error_budget", {}).get("freeze_changes_when_used_pct", 100)
print(f"\n  error budget: {obj['error_rate_pct']['target']}% of {len(real)} calls = {allowed:.1f} failed calls allowed; "
      f"{failed} used ({used:.0f}%), burn rate {burn:.2f}")
if used >= freeze:
    print(f"  budget used up: freeze risky changes (new model version, prompt, index) until it recovers")

if breaches:
    stamp = datetime.now().strftime("%Y%m%d_%H%M")
    template = (Path(__file__).parent / "incident_runbook.md").read_text(encoding="utf-8")
    detail = "\n".join(f"- {n}: {v:.2f} (target {t})" for n, v, t in breaches)
    path = S.runs_dir / f"incident_{stamp}.md"
    path.write_text(f"# Incident {stamp}\n\nOpened automatically by the SLO check.\n\n## Breached objectives\n{detail}\n\n"
                    f"---\n\n{template}", encoding="utf-8")
    print(f"\nINCIDENT opened: {path}")
else:
    print("\nAll objectives met.")
