"""MODULE 2 - Demo 4: routing and fallback in the model gateway.

1. Show the routing table
2. Normal call (primary)
3. Primary region 'down' -> secondary answers
4. Primary key wrong (401) -> secondary answers
5. Every attempt is in runs/traces.jsonl

If you have no second resource, the demo adds a simulated 'secondary' that points at your
primary resource, so you can still watch the mechanism.

Run:  python m2_models/demo4_gateway_fallback.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from openai import AzureOpenAI  # noqa: F401  (kept for readers comparing with the raw SDK)

from common.llm import AllEndpointsFailed, Endpoint, Gateway, make_client
from common.tracing import read_traces, span

gw = Gateway()
if "secondary" not in gw.endpoints:
    p = gw.endpoints["primary"]
    gw.endpoints["secondary"] = Endpoint("secondary", p.client, p.chat_deployment, None, url=p.url,
                                         api_key=p.api_key, api_version=p.api_version, reasoning=p.reasoning)
    print("(No secondary endpoint in .env: using a simulated secondary that points at the primary resource.)")

print("\nSTEP 1 - Routing table: each task has its own settings and endpoint order.")
for task in gw.config["routes"]:
    r = gw.route(task)
    knob = (f"reasoning_effort={gw.effort(task)}" if gw.endpoints["primary"].reasoning
            else f"temperature={r['temperature']}")
    print(f"  {task:15s} -> {r['endpoints']}  {knob}  max_tokens={r['max_tokens']}")

Q = [{"role": "user", "content": "Classify this headline as RISK or NEUTRAL: 'Statutory auditor resigns citing lack of information'. One word."}]

with span("demo.fallback", tags={"feature": "m2-fallback-demo"}):
    print("\nSTEP 2 - Normal call.")
    print("  answer:", gw.chat(Q, task="classification").choices[0].message.content)

    print("\nSTEP 3 - Primary region outage (simulated).")
    gw.simulate_down = {"primary"}
    print("  answer:", gw.chat(Q, task="classification").choices[0].message.content)
    gw.simulate_down = set()

    print("\nSTEP 4 - Primary key revoked (real 401 from Azure).")
    good = gw.endpoints["primary"].client
    gw.endpoints["primary"].client = make_client("wrong-key", endpoint=gw.endpoints["primary"].url, max_retries=0)
    print("  answer:", gw.chat(Q, task="classification").choices[0].message.content)

    print("\nSTEP 5 - Both endpoints down: the caller gets one clear error, not a stack of retries.")
    gw.simulate_down = {"primary", "secondary"}
    try:
        gw.chat(Q, task="classification")
    except AllEndpointsFailed as e:
        print("  caught:", e)
    gw.simulate_down = set()
    gw.endpoints["primary"].client = good

print("\nSTEP 6 - What the trace file recorded for this demo:")
for r in read_traces("llm")[-6:]:
    print(f"  {r['endpoint']:10s} status={r['status']:22s} latency={r['latency_ms']} ms")
print("\nPortal check: in Azure portal > your resource > Metrics, add 'Requests' (or 'Azure OpenAI Requests')")
print("and split by 'StatusCode'. The 401 from step 4 appears there as a failed request.")
