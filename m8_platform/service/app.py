"""MODULE 8 - The shared GenAI platform API (FastAPI): one service, run once by the trainer, used by all teams.

Endpoints (contract visible at /docs once running):
  GET  /health                      no key needed: status, versions, index, registry
  GET  /v1/whoami                   your tenant: team, roles, limits, today's spend
  POST /v1/chat                     any model call through the platform gateway (messages, or a registered prompt)
  POST /v1/ask                      credit assistant: answer with citations (your team's document role and index)
  POST /v1/ratios                   credit ratios, computed in code
  GET  /v1/graph/{entity}           company graph queries
  GET  /v1/alerts                   early-warning alerts
  GET  /v1/catalog                  search the registries: ?kind=agents&tag=credit&owner=t3&q=memo
  GET  /v1/catalog/{kind}/{name}    one entry (agent card, prompt, tool server, model, dataset, capability)
  POST /v1/agents/{name}/run        call a team's agent (A2A) if the platform policy allows your team
  GET  /v1/usage?team=t1            cost, model calls, requests, p95 per team (admin: every team)
  /v1/<team>/<name>                 capabilities teams publish with the golden path (m8_platform/new_capability.py)

Every /v1 call needs the header  x-api-key: <your team's key>  (and may send x-user: <your name>).
Tenants (teams), keys, rate limits, budgets and allowed capabilities: m8_platform/service/tenants.py.
Too many requests or the day's budget used: HTTP 429 with a clear message. Every call is traced with team, user
and capability (runs/traces.jsonl) and written to the central audit log (runs/platform_audit.jsonl).
SERVICE_API_KEY from .env still works (tenant "default"), so single-team use is unchanged.

Run locally (from the repository folder):
  python -m uvicorn m8_platform.service.app:app --port 8000
  then open http://127.0.0.1:8000/docs
Run it for the whole class: m8_platform/deploy/DEPLOY.md, section "The shared class platform".
"""
import importlib
import json
import os
import sys
import time
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, model_validator

from common import tools as T
from common import tracing
from common.config import get_settings
from common.docstore import Index, build_index
from common.registry import KINDS, get_registry
from common.tracing import span
from m8_platform.service.governance import PlatformPolicy, central_audit
from m8_platform.service.tenants import RateLimiter, Tenant, capability_for, load_tenants
from m8_platform.service.usage import UsageLedger

API_VERSION = "1.1.0"      # 1.1: platform endpoints added; nothing removed or changed, so /v1 callers keep working
S = get_settings()
CAPABILITIES_DIR = Path(__file__).resolve().parents[1] / "capabilities"

# Module 7: OpenTelemetry, on when a trace backend is configured (Jaeger/Grafana via OTLP, or Application Insights)
OTEL_ON = bool(os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "").strip()
               or os.getenv("APPLICATIONINSIGHTS_CONNECTION_STRING", "").strip().startswith("InstrumentationKey"))


class PlatformState:
    """Everything the platform keeps in memory. reload() re-reads tenants and policy (tests use it too)."""

    def __init__(self):
        self.limiter = RateLimiter()
        self.ledger = UsageLedger()
        self.reload()

    def reload(self, verbose: bool = False):
        self.tenants: dict[str, Tenant] = load_tenants(verbose=verbose)
        self.policy = PlatformPolicy()

    def platform_key(self) -> str | None:
        """The key of the platform's own identity (used to call team agents on behalf of a team)."""
        return next((k for k, t in self.tenants.items() if "platform" in t.roles), None)


state = PlatformState()


@asynccontextmanager
async def lifespan(app: FastAPI):
    if OTEL_ON:      # Module 7: OpenTelemetry traces to Jaeger / Grafana / Langfuse / Application Insights (see docker-compose.yml).
        # FastAPI creates a span per request by itself once a tracer provider exists; model calls nest inside.
        from common.otel import setup_tracing
        print("OpenTelemetry:", "; ".join(setup_tracing("crisil-genai-api")))
    if not (S.index_dir / "main" / "manifest.json").exists():
        print("No index found: building it now (first start only)...")
        build_index("main", verbose=False)
    state.reload(verbose=True)
    problems = get_registry().problems()
    print(f"Registry: {sum(len(v) for v in get_registry().entries.values())} entries"
          + (f", {len(problems)} problem(s): {problems[:3]}" if problems else ", valid")
          + (f". Team capabilities: {', '.join(TEAM_CAPABILITIES)}" if TEAM_CAPABILITIES else ""))
    yield


app = FastAPI(title="Crisil GenAI platform (lab)", version=API_VERSION, lifespan=lifespan,
              description="The shared platform of the GenAI Mastery Program: one gateway, one catalogue, filings "
                          "search with citations, credit ratios, company graph, alerts and team agents, used by "
                          "four teams with their own keys, limits and budgets. All data is fictional.")


# ----------------------------------------------------------------------------- who is calling
@dataclass
class Caller:
    tenant: Tenant
    user: str

    @property
    def team(self) -> str:
        return self.tenant.team


def caller(request: Request, x_api_key: str = Header(default=""), x_user: str = Header(default="")) -> Caller:
    """Authenticate (401), check the capability (403) and the rate limit (429)."""
    tenant = state.tenants.get(x_api_key)
    if not tenant:
        raise HTTPException(status_code=401, detail="missing or invalid x-api-key header")
    cap = capability_for(request.url.path)
    if cap and not tenant.may_use(cap):
        raise HTTPException(status_code=403, detail=f"tenant '{tenant.id}' may not use capability '{cap}' "
                                                    f"(allowed: {', '.join(tenant.capabilities) or 'none'})")
    ok, wait = state.limiter.check(tenant.id, tenant.rpm)
    if not ok:
        raise HTTPException(status_code=429, headers={"Retry-After": str(int(wait) + 1)},
                            detail=f"rate limit: tenant '{tenant.id}' may send {tenant.rpm} requests per minute; "
                                   f"retry in {wait} s")
    return Caller(tenant, x_user or tenant.id)


def spender(c: Caller = Depends(caller)) -> Caller:
    """For calls that cost model tokens: also check the team's daily budget (429)."""
    spent = state.ledger.spent_today(c.team)
    if spent >= c.tenant.daily_budget_usd:
        raise HTTPException(status_code=429, detail=(
            f"budget: team '{c.team}' has used its daily budget of USD {c.tenant.daily_budget_usd:.5f} "
            f"(spent today: USD {spent:.5f}, UTC day). Ask the platform team for more, or wait until 00:00 UTC."))
    return c


@app.middleware("http")
async def trace_requests(request: Request, call_next):
    """Trace and audit every call with team, user and capability."""
    request_id = uuid.uuid4().hex[:12]
    t0 = time.perf_counter()
    path = request.url.path
    tenant = state.tenants.get(request.headers.get("x-api-key", ""))
    team = tenant.team if tenant else "anonymous"
    user = request.headers.get("x-user") or (tenant.id if tenant else "anonymous")
    capability = capability_for(path) or "-"
    if OTEL_ON:      # FastAPI makes the OpenTelemetry request span itself; we add our request id to it
        from opentelemetry import trace
        trace.get_current_span().set_attribute("app.request_id", request_id)
    tags = {"feature": f"api:{path.split('/')[2] if path.count('/') > 1 else path}", "request_id": request_id,
            "team": team, "user": user, "capability": capability, "platform": True}
    request.state.request_id = request_id
    with span("api.request", path=path, method=request.method, tags=tags) as ctx:
        response = await call_next(request)
        ctx["tags"]["status_code"] = response.status_code       # written with the span when the block ends
    if path.startswith("/v1/"):
        central_audit(event="platform_call", team=team, user=user, tenant=tenant.id if tenant else None,
                      capability=capability, method=request.method, path=path, status=response.status_code,
                      decision="allow" if response.status_code < 400 else "deny", request_id=request_id)
    response.headers["x-request-id"] = request_id
    response.headers["x-api-version"] = API_VERSION
    response.headers["x-team"] = team
    response.headers["x-elapsed-ms"] = str(round((time.perf_counter() - t0) * 1000))
    return response


@app.exception_handler(HTTPException)
async def json_errors(request: Request, exc: HTTPException):
    """Errors are JSON with a clear message and the request id, never a stack trace."""
    return JSONResponse(status_code=exc.status_code, headers=exc.headers,
                        content={"detail": exc.detail, "request_id": getattr(request.state, "request_id", None)})


# ----------------------------------------------------------------------------- contracts
class AskRequest(BaseModel):
    question: str = Field(min_length=5, max_length=1000, examples=["What corporate guarantee has Aranya Steel given?"])
    k: int = Field(default=6, ge=1, le=12)


class AskResponse(BaseModel):
    answer: str
    citations: list[str]
    sources_retrieved: list[str]
    role: str
    api_version: str = API_VERSION


class RatiosRequest(BaseModel):
    company: str = Field(examples=["Aranya Steel & Power Limited"])
    year: str = Field(default="FY2026", examples=["FY2026"])


class ChatMessage(BaseModel):
    role: Literal["system", "user", "assistant"]
    content: str = Field(max_length=20000)


class ChatRequest(BaseModel):
    """Either messages, or a registered prompt (name@version) with its variables."""
    messages: list[ChatMessage] | None = None
    prompt: str | None = Field(default=None, examples=["platform-hello@1.0.0"])
    variables: dict[str, str] = Field(default={}, examples=[{"team": "t1"}])
    task: Literal["default", "extraction", "classification", "judge", "rag", "agent", "writing"] | None = None
    max_tokens: int | None = Field(default=None, ge=16, le=2000)

    @model_validator(mode="after")
    def one_input(self):
        if bool(self.messages) == bool(self.prompt):
            raise ValueError("send either 'messages' or 'prompt', not both")
        return self


class ChatResponse(BaseModel):
    text: str
    model: str | None
    task: str
    prompt: str | None
    prompt_tokens: int
    completion_tokens: int
    reasoning_tokens: int
    cost_usd: float
    team: str
    request_id: str


class AgentRunRequest(BaseModel):
    input: str = Field(min_length=3, max_length=4000, examples=["Write a credit snapshot for Aranya Steel & Power."])
    skill: str | None = Field(default=None, description="skill id from the agent card; default: its first skill")


class AgentRunResponse(BaseModel):
    agent: str
    skill: str
    caller_team: str
    decision: str
    text: str
    a2a_task_id: str | None
    a2a_state: str


# ----------------------------------------------------------------------------- endpoints
@app.get("/health")
def health():
    manifest_path = S.index_dir / "main" / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else {}
    reg = get_registry()
    return {"status": "ok", "api_version": API_VERSION, "chat_deployment": S.chat_deployment,
            "index_version": manifest.get("version"), "index_chunks": manifest.get("chunks"),
            "tenants": len(state.tenants), "registry_entries": {k: len(v) for k, v in reg.entries.items()}}


@app.get("/v1/whoami")
def whoami(c: Caller = Depends(caller)):
    spent = state.ledger.spent_today(c.team)
    return {**c.tenant.public(), "user": c.user, "spent_today_usd": round(spent, 6),
            "budget_left_usd": round(max(0.0, c.tenant.daily_budget_usd - spent), 6)}


@app.post("/v1/chat", response_model=ChatResponse)
def chat(req: ChatRequest, request: Request, c: Caller = Depends(spender)):
    from common.llm import AllEndpointsFailed, ContentFilterError, get_gateway
    gw = get_gateway()
    try:
        if req.prompt:
            entry = get_registry().prompt(req.prompt)
            task = req.task or entry.task
            resp = gw.run_prompt(entry.ref, req.variables, task=task, max_tokens=req.max_tokens)
        else:
            entry, task = None, req.task or "default"
            resp = gw.chat([m.model_dump() for m in req.messages], task=task, max_tokens=req.max_tokens)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e).strip("'\""))
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    except ContentFilterError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except AllEndpointsFailed as e:
        raise HTTPException(status_code=503, detail=str(e))
    u = resp.usage
    pt, ct = (u.prompt_tokens, u.completion_tokens) if u else (0, 0)
    return ChatResponse(text=resp.choices[0].message.content or "", model=resp.model, task=task,
                        prompt=entry.ref if entry else None, prompt_tokens=pt, completion_tokens=ct,
                        reasoning_tokens=gw.reasoning_tokens(u),
                        cost_usd=round(gw.cost_usd(resp.model or S.chat_deployment, pt, ct), 6), team=c.team,
                        request_id=request.state.request_id)


@app.post("/v1/ask", response_model=AskResponse)
def ask(req: AskRequest, c: Caller = Depends(spender)):
    from common.rag import answer, get_index
    if not (Index.folder(c.tenant.index) / "manifest.json").exists():
        raise HTTPException(status_code=503, detail=f"index namespace '{c.tenant.index}' of team {c.team} is not "
                                                    "built yet (bridge tenancy: build_index('<team>') first)")
    role = c.tenant.document_role
    out = answer(req.question, role=role, k=req.k, index=get_index(c.tenant.index))
    return AskResponse(answer=out["answer"], citations=out["citations"], sources_retrieved=out["sources_given"], role=role)


@app.post("/v1/ratios")
def ratios(req: RatiosRequest, c: Caller = Depends(caller)):
    result = T.compute_credit_ratios(req.company, req.year)
    if "error" in result:
        raise HTTPException(status_code=404, detail=result["error"])
    return result


@app.get("/v1/graph/{entity}")
def graph(entity: str, question: Literal["relationships", "exposure_if_default", "shared_directors"] = "relationships",
          c: Caller = Depends(caller)):
    result = T.query_company_graph(entity, question)
    if "error" in result:
        raise HTTPException(status_code=404, detail=result["error"])
    return result


@app.get("/v1/alerts")
def alerts(c: Caller = Depends(caller)):
    path = S.runs_dir / "alerts.jsonl"
    if not path.exists():
        return {"alerts": [], "note": "Run m4_agents/demo6_early_warning_agent.py to create alerts."}
    return {"alerts": [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]}


@app.get("/v1/catalog")
def catalog(kind: str | None = None, tag: str | None = None, owner: str | None = None, q: str | None = None,
            c: Caller = Depends(caller)):
    if kind and kind not in KINDS:
        raise HTTPException(status_code=400, detail=f"unknown kind '{kind}'; use one of: {', '.join(KINDS)}")
    items = get_registry().search(kind=kind, tag=tag, owner=owner, q=q)
    return {"count": len(items), "items": items}


@app.get("/v1/catalog/{kind}/{name}")
def catalog_entry(kind: str, name: str, version: str | None = None, c: Caller = Depends(caller)):
    if kind not in KINDS:
        raise HTTPException(status_code=400, detail=f"unknown kind '{kind}'; use one of: {', '.join(KINDS)}")
    entry = get_registry().get(kind, name, version)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"no {kind} entry '{name}'" + (f" version {version}" if version else ""))
    return {"kind": kind, "ref": entry.ref, **entry.model_dump()}


@app.post("/v1/agents/{name}/run", response_model=AgentRunResponse)
def run_agent(name: str, req: AgentRunRequest, request: Request, c: Caller = Depends(spender)):
    """Call a team's agent through the platform: catalogue lookup, policy check, then A2A with on-behalf-of."""
    from m8_platform.service.a2a_call import A2ACallError, send_message
    card = get_registry().get("agents", name)
    if card is None:
        raise HTTPException(status_code=404, detail=f"no agent '{name}' in the catalogue")
    skill = next((s for s in card.skills if s.id == (req.skill or card.skills[0].id)), None)
    if skill is None:
        raise HTTPException(status_code=404, detail=f"agent '{name}' has no skill '{req.skill}'")
    allowed, reason = state.policy.decide(c.team, "agents", name, need=skill.access)
    central_audit(event="policy_decision", team=c.team, user=c.user, target=f"agents/{name}", skill=skill.id,
                  need=skill.access, allowed=allowed, reason=reason, request_id=request.state.request_id)
    if not allowed:
        raise HTTPException(status_code=403, detail=reason)
    if card.protocol != "a2a":
        raise HTTPException(status_code=501, detail=f"agent '{name}' is offered over {card.protocol}, not A2A: "
                                                    f"call {card.endpoint} directly")
    key = state.platform_key()
    if not key:
        raise HTTPException(status_code=503, detail="the platform's own identity has no key (PLATFORM_SERVICE_KEY)")
    try:
        out = send_message(card.endpoint, req.input, api_key=key, on_behalf_of=c.team, user=c.user,
                           skill=skill.id, request_id=request.state.request_id)
    except A2ACallError as e:
        raise HTTPException(status_code=e.status if e.status in (403, 404) else 502, detail=e.detail)
    return AgentRunResponse(agent=card.ref, skill=skill.id, caller_team=c.team, decision=reason, text=out["text"],
                            a2a_task_id=out["task_id"], a2a_state=out["state"])


@app.get("/v1/usage")
def usage(team: str | None = None, c: Caller = Depends(caller)):
    if not c.tenant.is_admin:
        if team and team != c.team:
            raise HTTPException(status_code=403, detail=f"team '{c.team}' may see only its own usage")
        team = c.team
    teams = [team] if team else state.ledger.teams()
    budgets = {t.team: t.daily_budget_usd for t in state.tenants.values()}
    return {"day_utc": tracing.now_iso()[:10],
            "teams": [{**state.ledger.summary(t), "daily_budget_usd": budgets.get(t)} for t in teams]}


# ----------------------------------------------------------------------------- team capabilities (golden path)
def include_team_capabilities() -> list[str]:
    """Mount every m8_platform/capabilities/<team>_<name>/router.py at /v1/<team>/<name>.

    Created by m8_platform/new_capability.py and published by pull request. A broken router is skipped (and
    printed), so one team's mistake cannot take the shared platform down.
    """
    mounted = []
    for f in sorted(CAPABILITIES_DIR.glob("*/router.py")):
        try:
            mod = importlib.import_module(f"m8_platform.capabilities.{f.parent.name}.router")
            app.include_router(mod.router, prefix=f"/v1/{mod.TEAM}/{mod.NAME}", tags=[f"{mod.TEAM}: {mod.NAME}"],
                               dependencies=[Depends(caller)])
            mounted.append(f"/v1/{mod.TEAM}/{mod.NAME}")
        except Exception as e:                           # noqa: BLE001 - keep the platform up
            print(f"Skipped team capability {f.parent.name}: {type(e).__name__}: {e}")
    return mounted


TEAM_CAPABILITIES = include_team_capabilities()
