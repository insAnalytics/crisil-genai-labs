"""MODULE 7 - Demo 3: a small load test (capacity planning).

Sends N questions with C concurrent workers through the gateway and reports throughput, p50/p95
latency, errors and 429s (rate limits). Your deployment's tokens-per-minute (TPM) quota sets the
ceiling: raise concurrency until 429s appear, then look at the portal metrics.

KEEP IT SMALL IN THE LAB: the defaults use about 20 short calls.

Run:  python m7_ops/demo3_load_test.py
      python m7_ops/demo3_load_test.py --requests 40 --concurrency 10
      python m7_ops/demo3_load_test.py --simulate-down primary   (load + a provider outage: watch the fallback)
"""
import argparse
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from openai import RateLimitError

from common.llm import AllEndpointsFailed, Endpoint, get_gateway

p = argparse.ArgumentParser()
p.add_argument("--requests", type=int, default=20)
p.add_argument("--concurrency", type=int, default=5)
p.add_argument("--simulate-down", default="", help="endpoint to treat as down during the test, e.g. primary")
args = p.parse_args()

gw = get_gateway()
gw.settings.log_calls = False
if args.simulate_down:
    prim = gw.endpoints["primary"]
    if "secondary" not in gw.endpoints:      # as in Demo 2.4: a stand-in secondary on the same resource
        gw.endpoints["secondary"] = Endpoint("secondary", prim.client, prim.chat_deployment, None, url=prim.url,
                                             api_key=prim.api_key, api_version=prim.api_version, reasoning=prim.reasoning)
        print("(No secondary endpoint in .env: a stand-in secondary points at the primary resource.)")
    gw.simulate_down = {args.simulate_down}
    print(f"Simulated outage of '{args.simulate_down}' for the whole test.")
HEADLINES = ["Statutory auditor resigns", "Promoter pledge rises to 31%", "Q2 EBITDA down 28%",
             "Toll collections up 6%", "CFO resigns", "Blast furnace shut for 45 days", "New HAM project won",
             "Board to consider NCD issue", "Solar plant delayed nine months", "Investor day announced"]


def one(i):
    t0 = time.perf_counter()
    try:
        gw.chat([{"role": "user", "content": f"Classify as RISK or NEUTRAL, one word: {HEADLINES[i % len(HEADLINES)]}"}],
                task="classification", max_tokens=3, tags={"feature": "m7-loadtest"}, cache=False)
        return ("ok" if gw.last.get("endpoint") != "secondary" else "ok via fallback"), time.perf_counter() - t0
    except (RateLimitError, AllEndpointsFailed) as e:
        return ("429" if "RateLimit" in str(e) else "failed"), time.perf_counter() - t0
    except Exception as e:
        return type(e).__name__, time.perf_counter() - t0


print(f"\nSending {args.requests} requests with {args.concurrency} workers ...")
t0 = time.perf_counter()
with ThreadPoolExecutor(max_workers=args.concurrency) as pool:
    results = list(pool.map(one, range(args.requests)))
wall = time.perf_counter() - t0
lat = sorted(r[1] for r in results if r[0].startswith("ok"))
statuses = {s: sum(1 for r in results if r[0] == s) for s in {r[0] for r in results}}
print(f"  wall time      : {wall:.1f}s")
print(f"  throughput     : {args.requests / wall:.1f} requests/s")
if lat:
    print(f"  latency p50/p95: {lat[len(lat) // 2]:.2f}s / {lat[int(0.95 * (len(lat) - 1))]:.2f}s")
print(f"  results        : {statuses}")
print("\nThe SDK retries 429s automatically (LLM_MAX_RETRIES in .env), which shows up as higher latency.")
print("Portal: Metrics > 'Requests' split by StatusCode shows 429s; Foundry > Deployments shows the TPM quota.")
