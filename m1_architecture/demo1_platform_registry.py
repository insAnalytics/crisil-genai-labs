"""MODULE 1 - Demo 1: the platform registry (the five registries, as YAML in Git, validated).

A platform team keeps one place that answers: which models, prompts, tools, agents and datasets exist, who owns
them, which version is live, and are they healthy right now? The deck's advice: start as YAML in Git.

  STEP 1  endpoints from .env, pinged (keys are never printed or stored)                1 model call per endpoint
  STEP 2  routes from common/gateway_config.json: applications ask for a TASK, not a model
  STEP 3  the five registries in m1_architecture/registry/ (+ the capability catalogue), each entry checked
          against a Pydantic model (common/registry.py)
  STEP 4  what validation catches: three broken entries a reviewer would reject
  STEP 5  using it: catalogue search, and a prompt loaded by name@version
It writes runs/platform_registry.json. The platform API serves the same registry at GET /v1/catalog (Module 8).

Run:  python m1_architecture/demo1_platform_registry.py
      python m1_architecture/demo1_platform_registry.py --no-ping      (no model calls)
"""
import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pydantic import ValidationError

from common.config import require_azure
from common.llm import Gateway
from common.registry import AgentCardEntry, PromptEntry, Registry, load_registry

p = argparse.ArgumentParser()
p.add_argument("--no-ping", action="store_true", help="do not call the endpoints (no model calls)")
args = p.parse_args()

s = require_azure()
gw = Gateway()

print("\nSTEP 1 - Endpoints (from .env). Keys are never printed or stored in the registry.")
endpoints = []
for name, ep in gw.endpoints.items():
    health, ms = "not pinged", None
    if not args.no_ping:
        t0 = time.perf_counter()
        try:
            # gw.sampling() picks the right parameters for this model (gpt-5-mini: max_completion_tokens, temperature 1)
            ep.client.chat.completions.create(model=ep.chat_deployment, messages=[{"role": "user", "content": "ping"}],
                                              **gw.sampling(ep, "classification", max_tokens=16))
            health, ms = "healthy", round((time.perf_counter() - t0) * 1000)
        except Exception as e:
            health, ms = f"unhealthy ({type(e).__name__})", None
    url = str(ep.client.base_url).split("/openai")[0]
    endpoints.append({"name": name, "url": url, "chat_deployment": ep.chat_deployment,
                      "reasoning_model": ep.reasoning, "api_version": ep.api_version,
                      "embedding_deployment": ep.embed_deployment, "auth": s.auth_mode,
                      "health": health, "latency_ms": ms})
    print(f"  {name:10s} {url:55s} {health:12s} {ms} ms")

print("\nSTEP 2 - Routing policy (common/gateway_config.json): which task uses which settings.")
routes = {k: gw.route(k) for k in gw.config["routes"]}
for task, r in routes.items():
    knob = (f"reasoning_effort={gw.effort(task)}" if gw.endpoints["primary"].reasoning
            else f"temperature={r['temperature']}")
    print(f"  {task:15s} endpoints={r['endpoints']}  {knob}  max_tokens={r['max_tokens']}"
          f"  model={r.get('model', '(endpoint default)')}")

print("\nSTEP 3 - The five registries (m1_architecture/registry/*.yaml) + capabilities, validated with Pydantic.")
reg = load_registry()
DETAIL = {
    "models": lambda e: f"{e.kind:9s} {e.provider:12s} data={','.join(e.data_classes)}",
    "prompts": lambda e: f"task={e.task:14s} vars={e.variables}",
    "tools": lambda e: f"{e.interface:6s} " + ", ".join(f"{t.name}({t.access}/{t.risk})" for t in e.tools)[:70],
    "agents": lambda e: f"{e.protocol:4s} autonomy={e.autonomy:17s} skills={[k.id for k in e.skills]}",
    "datasets": lambda e: f"{e.kind:10s} {e.path}",
    "capabilities": lambda e: f"{e.interface:11s} autonomy={e.autonomy[:30]}",
}
for kind, entries in reg.entries.items():
    print(f"  {kind}:")
    for e in entries:
        print(f"    {e.ref:28s} owner={e.owner:3s} {e.status:7s} {DETAIL[kind](e)}")
problems = reg.problems()
print(f"  -> {'valid: no bad entries, duplicates or broken references' if not problems else problems}")

print("\nSTEP 4 - What validation catches (each of these would fail the release check on the pull request):")
broken = [
    (AgentCardEntry, {"name": "Memo Agent", "version": "1.0", "owner": "t9", "description": "drafts memos",
                      "purpose": "x", "protocol": "a2a", "endpoint": "http://x", "autonomy": "full", "skills": []}),
    (PromptEntry, {"name": "memo", "version": "1.0.0", "owner": "t3", "description": "memo prompt v1",
                   "task": "writing", "system": "You write memos.", "user": "Memo for {company} in {year}",
                   "variables": ["company"]}),
]
for model, item in broken:
    try:
        model.model_validate(item)
    except ValidationError as e:
        print(f"  {model.__name__} '{item['name']}': {len(e.errors())} problem(s)")
        for err in e.errors()[:5]:
            print(f"     - {'.'.join(str(x) for x in err['loc']) or 'entry'}: {err['msg'][:90]}")
card = reg.get("agents", "credit-memo-agent").model_copy(update={"prompt": "credit-snapshot@9.9.9"})
print("  Reference check across files (an agent card that points to a prompt version nobody published):")
for problem in Registry({**reg.entries, "agents": [card]}).problems():
    print(f"     - {problem}")

print("\nSTEP 5 - Using it: search the catalogue, load a prompt by name@version (no model call)")
for h in reg.search(tag="credit"):
    print(f"  tag=credit -> {h['kind']:12s} {h['ref']:28s} owner={h['owner']}")
prompt = reg.prompt("credit-snapshot@1.0.0")
print(f"  prompt {prompt.ref} (task {prompt.task}) -> user message: {prompt.messages(company='Aranya Steel')[1]['content']!r}")
print("  in code: get_gateway().run_prompt('credit-snapshot@1.0.0', {'company': 'Aranya Steel'})")

registry = {
    "generated": datetime.now().isoformat(timespec="seconds"),
    "tenant_note": "Lab tenant. On Crisil's tenant the same file is produced by the platform pipeline.",
    "endpoints": endpoints,
    "routes": routes,
    "prices_usd_per_1m_tokens": gw.config["prices_usd_per_1m_tokens"],
    "registries": {k: [e.model_dump() for e in v] for k, v in reg.entries.items()},
    "problems": problems,
}
out = s.runs_dir / "platform_registry.json"
out.write_text(json.dumps(registry, indent=2), encoding="utf-8")
print(f"\nRegistry written to {out}")
print("Publishing: change a YAML file in a pull request; m8_platform/demo2_release_check.py validates it; the platform\n"
      "API serves it at GET /v1/catalog. Discuss: who approves an entry, and what makes an agent card complete?")
