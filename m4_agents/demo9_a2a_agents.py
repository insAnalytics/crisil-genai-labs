"""MODULE 4 - Demo 9: A2A across teams: discover an agent in the catalogue, call it, the policy decides.

Team t3 owns the credit-memo agent (a Microsoft Agent Framework agent with read-only tools). It publishes an
AGENT CARD in the platform catalogue (m1_architecture/registry/agents.yaml) and serves the agent over A2A, the
open Agent2Agent protocol. Team t4's early-warning monitor (another MAF agent) finds the card in the catalogue
and calls the remote agent as if it were one of its tools. Team t2 tries the same and is refused: the platform
policy (m8_platform/platform_policy.json) says t4 may call it read-only and t2 may not.

  t4 monitor (MAF Agent) --tool--> A2AAgent (client) ==A2A JSON-RPC, x-api-key==> t3's A2A server
                                                                                   |  PlatformGuard: who is calling?
                                                                                   |  policy: t4 -> read: allow
                                                                                   v  central audit (team in every record)
                                                                     A2AExecutor -> credit-memo agent (MAF, read-only tools)

How MAF does A2A (package agent-framework-a2a, imported as agent_framework.a2a):
  serve:  A2AExecutor(agent) + the a2a-sdk server pieces (DefaultRequestHandler, InMemoryTaskStore,
          create_agent_card_routes, create_jsonrpc_routes) in a Starlette app. This is the official way
          shown in the A2AExecutor docstring; MAF has no one-line "host" helper.
  call:   A2AAgent(agent_card=..., http_client=...) is a normal MAF agent, so .run() and .as_tool() work.
MCP connects an agent to TOOLS; A2A connects an agent to another AGENT (with its own model, tools and owner).

Model calls: about 4-6 (t3's agent 2-3, t4's monitor 2). --direct skips t4's own agent (2-3 calls).
The model cost of the remote agent is written to runs/traces.jsonl with the CALLER's team (chargeback).

Run:
  python m4_agents/demo9_a2a_agents.py                    (starts t3's agent itself, then the whole story)
  python m4_agents/demo9_a2a_agents.py --direct           (t4 calls the remote agent directly, fewer calls)
  python m4_agents/demo9_a2a_agents.py --serve            (only t3's A2A server on port 8010, for the platform
                                                           API's POST /v1/agents/credit-memo-agent/run; Ctrl+C)
  python m4_agents/demo9_a2a_agents.py --serve --host 0.0.0.0 --public-url http://<t3-host>:8010/
                                                          (reachable from the shared platform; put the same URL
                                                           in m1_architecture/registry/agents.yaml)
  Short form: uv run demo 4.9 [options]
"""
import argparse
import asyncio
import json
import logging
import socket
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import httpx
import uvicorn
from starlette.applications import Starlette
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

from common import tracing
from common.config import ROOT, get_settings
from common.registry import get_registry
from m8_platform.service.governance import PlatformPolicy, central_audit
from m8_platform.service.tenants import ensure_demo_keys, load_tenants

S = get_settings()
AGENT = "credit-memo-agent"
CARD_PATH = "/.well-known/agent-card.json"
ANNOUNCEMENT = ("Aranya Steel & Power (fictional): lenders to its subsidiary Aranya Renewable Power report a delayed "
                "interest payment and ask whether the parent's corporate guarantee will be honoured.")
logging.getLogger("agent_framework").setLevel(logging.ERROR)
logging.getLogger("a2a").setLevel(logging.ERROR)


# ------------------------------------------------------------------ cost of the remote agent, charged to the caller
def _price(deployment: str) -> dict:
    prices = json.loads((ROOT / "common" / "gateway_config.json").read_text(encoding="utf-8"))["prices_usd_per_1m_tokens"]
    return next((p for n, p in prices.items() if not n.startswith("_") and n in deployment), prices["_fallback"])


def charge_caller_middleware():
    """MAF chat middleware: every model call of the agent becomes one trace record tagged with the CALLER's team.

    MAF calls Azure directly (not through common/llm.py), so without this the platform could not bill the caller.
    """
    from agent_framework import chat_middleware

    @chat_middleware
    async def _charge(context, call_next):
        t0 = time.perf_counter()
        await call_next()
        u = getattr(context.result, "usage_details", None) or {}
        get = u.get if isinstance(u, dict) else (lambda k, d=None: getattr(u, k, d))
        pt, ct = get("input_token_count") or 0, get("output_token_count") or 0
        p = _price(S.chat_deployment)
        tracing.write({"kind": "llm", "operation": "maf-agent", "task": "agent", "endpoint": "maf",
                       "deployment": S.chat_deployment, "status": "ok", "prompt_tokens": pt, "completion_tokens": ct,
                       "cost_usd": (pt * p["input"] + ct * p["output"]) / 1_000_000,
                       "latency_ms": round((time.perf_counter() - t0) * 1000),
                       "tags": {**tracing.current_tags(), "agent": AGENT}})
    return _charge


# ------------------------------------------------------------------ t3: the agent and its A2A server
class PlatformGuard(BaseHTTPMiddleware):
    """Who is calling, and may they? Runs in t3's server before the agent sees anything.

    The agent card is public (discovery). Every other request needs a platform key. A direct caller is the team
    of its key; the platform's own identity may say on whose behalf it calls (x-on-behalf-of), like an Entra ID
    on-behalf-of token. The decision comes from the shared platform policy and goes to the central audit log.
    """

    def __init__(self, app, card_entry):
        super().__init__(app)
        self.card = card_entry
        self.tenants = load_tenants()
        self.policy = PlatformPolicy()

    async def dispatch(self, request, call_next):
        if request.method == "GET" and request.url.path == CARD_PATH:
            return await call_next(request)
        tenant = self.tenants.get(request.headers.get("x-api-key", ""))
        if tenant is None:
            return JSONResponse({"detail": "missing or invalid x-api-key"}, status_code=401)
        via = "platform" if "platform" in tenant.roles and request.headers.get("x-on-behalf-of") else "direct"
        team = request.headers["x-on-behalf-of"] if via == "platform" else tenant.team
        user = request.headers.get("x-user") or tenant.id
        skill = next((s for s in self.card.skills if s.id == request.headers.get("x-a2a-skill")), self.card.skills[0])
        allowed, reason = self.policy.decide(team, "agents", self.card.name, need=skill.access)
        central_audit(event="agent_call_received", agent=self.card.ref, owner=self.card.owner, team=team, user=user,
                      via=via, skill=skill.id, allowed=allowed, reason=reason,
                      request_id=request.headers.get("x-request-id", ""))
        if not allowed:
            return JSONResponse({"detail": reason}, status_code=403)
        tags = {"team": team, "user": user, "capability": f"agent:{self.card.name}", "owner_team": self.card.owner,
                "via": via, "platform": True}
        with tracing.span("a2a.request", agent=self.card.ref, tags=tags):
            return await call_next(request)


def build_server(port: int, public_url: str | None = None) -> Starlette:
    """t3's A2A server: the agent card from the catalogue + the MAF agent behind A2AExecutor.

    public_url is the address other machines use (it goes into the card); default http://127.0.0.1:<port>/.
    """
    from a2a.server.request_handlers import DefaultRequestHandler
    from a2a.server.routes import create_agent_card_routes, create_jsonrpc_routes
    from a2a.server.tasks import InMemoryTaskStore
    from a2a.types import AgentCapabilities, AgentCard, AgentInterface, AgentProvider, AgentSkill
    from agent_framework import Agent
    from agent_framework.a2a import A2AExecutor

    from m4_agents.maf_common import chat_client, company_graph, credit_ratios, model_options, search_filings

    entry = get_registry().get("agents", AGENT)                    # the catalogue entry IS the source of the card
    prompt = get_registry().prompt(entry.prompt)
    card = AgentCard(
        name=entry.name, description=entry.description, version=entry.version,
        provider=AgentProvider(organization=f"Crisil GenAI platform, team {entry.owner}", url=entry.endpoint),
        supported_interfaces=[AgentInterface(url=public_url or f"http://127.0.0.1:{port}/", protocol_binding="JSONRPC")],
        capabilities=AgentCapabilities(streaming=False), default_input_modes=["text"], default_output_modes=["text"],
        skills=[AgentSkill(id=s.id, name=s.name, description=s.description, tags=s.tags, examples=s.examples)
                for s in entry.skills])
    agent = Agent(chat_client(), name="CreditMemoAgent", description=entry.description, instructions=prompt.system,
                  tools=[search_filings, credit_ratios, company_graph], default_options=model_options(),
                  middleware=[charge_caller_middleware()])
    handler = DefaultRequestHandler(agent_executor=A2AExecutor(agent), task_store=InMemoryTaskStore(), agent_card=card)
    app = Starlette(routes=[*create_agent_card_routes(card), *create_jsonrpc_routes(handler, rpc_url="/")])
    app.add_middleware(PlatformGuard, card_entry=entry)
    return app


def port_free(port: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) != 0


def start_in_thread(app, port: int) -> uvicorn.Server:
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(100):
        if server.started:
            return server
        time.sleep(0.1)
    raise SystemExit(f"the A2A server did not start on port {port}")


# ------------------------------------------------------------------ t2 and t4: discover and call
async def discover(base_url: str | None = None) -> tuple:
    """Find a credit agent in the catalogue, then fetch its live agent card from the endpoint the entry names."""
    from a2a.client import A2ACardResolver
    hits = [h for h in get_registry().search(kind="agents", tag="credit")]
    print(f"   catalogue search kind=agents tag=credit -> {[h['ref'] + ' (owner ' + h['owner'] + ')' for h in hits]}")
    entry = get_registry().get("agents", hits[0]["name"])
    url = base_url or entry.endpoint
    async with httpx.AsyncClient(timeout=10) as http:
        card = await A2ACardResolver(http, url).get_agent_card()
    print(f"   agent card from {url.rstrip('/')}{CARD_PATH}: name={card.name} version={card.version} "
          f"skills={[s.id for s in card.skills]} interface={card.supported_interfaces[0].protocol_binding}")
    return entry, card


async def call_as(team_key: str, user: str, card, text: str):
    from agent_framework.a2a import A2AAgent
    async with httpx.AsyncClient(headers={"x-api-key": team_key, "x-user": user}, timeout=240) as http:
        remote = A2AAgent(agent_card=card, http_client=http, name=card.name, description=card.description)
        return await remote.run(text)


async def monitor_with_remote_tool(team_key: str, card) -> None:
    """t4's own MAF agent, with t3's remote agent as one of its tools (A2AAgent.as_tool())."""
    from agent_framework import Agent
    from agent_framework.a2a import A2AAgent

    from m4_agents.maf_common import UsageMeter, chat_client, model_options
    prompt = get_registry().prompt("alert-summary@1.0.0")
    meter = UsageMeter()
    async with httpx.AsyncClient(headers={"x-api-key": team_key, "x-user": "t4-monitor"}, timeout=240) as http:
        remote = A2AAgent(agent_card=card, http_client=http, name=card.name, description=card.description)
        monitor = Agent(chat_client(), name="EarlyWarningMonitor", instructions=prompt.system,
                        tools=[remote.as_tool(name="credit_memo_agent", arg_name="request",
                                              description="Remote agent of team t3 (A2A): credit snapshot of a company")],
                        default_options=model_options(), middleware=[meter.track("t4 monitor")])
        r = await monitor.run(prompt.user.format(announcement=ANNOUNCEMENT))
    print("\n" + "\n".join("   " + ln for ln in r.text.splitlines()))
    print("\n   t4's own model calls (t3's are in t3's server and in the traces):\n" + meter.report())


async def story(keys: dict, direct: bool, base_url: str) -> None:
    print("\nSTEP 1 - Discover: t4 searches the catalogue and reads the agent card (no model call)")
    entry, card = await discover(base_url)

    print("\nSTEP 2 - t2 calls the agent with its own key: the agent's PlatformGuard asks the platform policy")
    try:
        await call_as(keys["t2"], "t2-analyst", card, "Write a credit snapshot for Aranya Steel & Power.")
        print("   unexpected: the call was allowed")
    except Exception as e:                                   # the A2A client raises on HTTP 403
        print(f"   DENIED: {str(e).splitlines()[0][:160]}")
    print(f"   {PlatformPolicy().decide('t2', 'agents', AGENT)[1]}")

    print(f"\nSTEP 3 - t4 calls it ({'directly' if direct else 'as a tool of its own MAF monitor agent'})")
    print(f"   {PlatformPolicy().decide('t4', 'agents', AGENT)[1]}")
    print(f"   announcement: {ANNOUNCEMENT}")
    if direct:
        r = await call_as(keys["t4"], "t4-monitor", card, "Write a credit snapshot for Aranya Steel & Power.")
        print("\n" + "\n".join("   " + ln for ln in r.text.splitlines()))
    else:
        await monitor_with_remote_tool(keys["t4"], card)


def show_audit() -> None:
    from m8_platform.service.governance import audit_file, verify_audit
    rows = [json.loads(x) for x in audit_file().read_text(encoding="utf-8").splitlines() if x.strip()]
    print("\nSTEP 4 - Central audit (runs/platform_audit.jsonl): the team is in every record")
    for r in [r for r in rows if r.get("event") == "agent_call_received"][-3:]:
        print(f"   {r['at']}  team={r['team']:3s} via={r['via']:8s} agent={r['agent']}  allowed={r['allowed']}  ({r['reason']})")
    print("   hash chain:", verify_audit()[1])


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--serve", action="store_true", help="only run t3's A2A server (Ctrl+C to stop)")
    p.add_argument("--port", type=int, default=8010)
    p.add_argument("--host", default="127.0.0.1", help="with --serve: 0.0.0.0 to accept calls from other machines")
    p.add_argument("--public-url", default=None, help="with --serve: the URL other machines use (goes into the card)")
    p.add_argument("--direct", action="store_true", help="t4 calls the remote agent directly (fewer model calls)")
    a = p.parse_args()
    keys = ensure_demo_keys()                    # real keys from env / tenants.json; random ones only if missing
    entry = get_registry().get("agents", AGENT)
    if f":{a.port}/" not in entry.endpoint:
        print(f"Note: the catalogue says {entry.endpoint}; this server runs on port {a.port}.")
    if not port_free(a.port):
        raise SystemExit(f"Port {a.port} is in use (another A2A server?). Stop it, or use --port.")
    app = build_server(a.port, a.public_url if a.serve else None)
    if a.serve:
        print(f"t3's credit-memo agent on http://{a.host}:{a.port}/  (card: {CARD_PATH}). Ctrl+C to stop.")
        uvicorn.run(app, host=a.host, port=a.port, log_level="warning")
        return
    print(f"\nt3 starts its credit-memo agent as an A2A server on http://127.0.0.1:{a.port}/")
    server = start_in_thread(app, a.port)
    try:
        asyncio.run(story(keys, a.direct, f"http://127.0.0.1:{a.port}/"))
        show_audit()
    finally:
        server.should_exit = True
        time.sleep(0.5)
    print("\nDiscuss: what should the agent card say about data, autonomy and eval scores before t2 is allowed in?")


if __name__ == "__main__":
    main()
