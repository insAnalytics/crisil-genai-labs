"""Unit tests for the shared platform: registry, tenancy, rate and budget limits, cross-team policy, API, golden path.

No model calls and no network: the API is exercised with FastAPI's TestClient, traces go to a temporary folder.
"""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient
from pydantic import ValidationError

from common import tracing
from common.config import get_settings
from common.registry import AgentCardEntry, PromptEntry, Registry, load_registry
from m8_platform.service import tenants as tenants_mod
from m8_platform.service.a2a_call import reply_text
from m8_platform.service.governance import PlatformPolicy, verify_audit
from m8_platform.service.tenants import RateLimiter, Tenant, capability_for, load_tenants
from m8_platform.service.usage import UsageLedger, p95

KEYS = {"PLATFORM_KEY_T1": "key-t1", "PLATFORM_KEY_T2": "key-t2", "PLATFORM_KEY_T4": "key-t4",
        "PLATFORM_KEY_TRAINER": "key-trainer", "PLATFORM_KEY_DEMO": "key-demo"}


# ----------------------------------------------------------------------------- registry
def test_registry_files_are_valid():
    reg = load_registry()
    assert reg.problems() == []
    assert {k: len(v) > 0 for k, v in reg.entries.items()} == {k: True for k in reg.entries}


def test_registry_rejects_bad_entries():
    with pytest.raises(ValidationError):
        AgentCardEntry.model_validate({"name": "Bad Name", "version": "1", "owner": "t9", "description": "x",
                                       "purpose": "x", "protocol": "a2a", "endpoint": "e", "autonomy": "act",
                                       "skills": []})
    with pytest.raises(ValidationError, match="placeholders"):
        PromptEntry.model_validate({"name": "memo", "version": "1.0.0", "owner": "t1", "description": "a prompt here",
                                    "task": "default", "system": "s", "user": "{a} {b}", "variables": ["a"]})


def test_registry_reference_check_and_duplicates():
    reg = load_registry()
    card = reg.get("agents", "credit-memo-agent")
    broken = Registry({**reg.entries, "agents": [card.model_copy(update={"prompt": "nope@1.0.0"}), card, card]})
    problems = broken.problems()
    assert any("nope@1.0.0" in p for p in problems)
    assert any("listed twice" in p for p in problems)


def test_prompt_by_name_and_version():
    reg = load_registry()
    assert reg.prompt("credit-snapshot").ref == "credit-snapshot@1.0.0"      # newest ACTIVE, not the 1.1.0 draft
    assert reg.prompt("credit-snapshot@1.1.0").status == "draft"
    msgs = reg.prompt("credit-snapshot@1.0.0").messages(company="Aranya")
    assert msgs[0]["role"] == "system" and "Aranya" in msgs[1]["content"]
    with pytest.raises(ValueError, match="needs variables"):
        reg.prompt("credit-snapshot@1.0.0").messages()
    with pytest.raises(KeyError):
        reg.prompt("missing@1.0.0")


def test_catalogue_search_filters():
    reg = load_registry()
    agents = reg.search(kind="agents")
    assert {a["name"] for a in agents} >= {"credit-memo-agent"}
    assert all(h["owner"] == "t3" for h in reg.search(owner="t3"))
    assert any(h["name"] == "credit-memo-agent" for h in reg.search(tag="snapshot"))   # skill tags count
    assert reg.search(q="no-such-thing-anywhere") == []


# ----------------------------------------------------------------------------- tenancy, limits, usage
@pytest.fixture
def example_tenants(monkeypatch, tmp_path):
    monkeypatch.setattr(tenants_mod, "TENANTS_FILE", tmp_path / "no-real-file.json")   # always the example file
    for k, v in KEYS.items():
        monkeypatch.setenv(k, v)
    for k in ("PLATFORM_KEY_T3", "PLATFORM_SERVICE_KEY"):
        monkeypatch.delenv(k, raising=False)


def test_tenants_keys_from_env_placeholders_off(example_tenants):
    by_key = load_tenants()
    assert by_key["key-t1"].team == "t1" and by_key["key-demo"].rpm == 3
    assert "t3" not in {t.id for t in by_key.values()}                         # no key: switched off
    default = by_key[get_settings().service_api_key]                          # SERVICE_API_KEY still works
    assert default.id == "default" and default.may_use("anything")


def test_capability_mapping_and_patterns():
    assert capability_for("/v1/chat") == "model-gateway"
    assert capability_for("/v1/graph/Aranya") == "company-graph"
    assert capability_for("/v1/t3/sector-brief") == "team:t3/sector-brief"
    t = Tenant(id="x", team="x", capabilities=["filings-search", "team:*"])
    assert t.may_use("team:t3/sector-brief") and t.may_use("catalog") and not t.may_use("model-gateway")


def test_rate_limiter_sliding_window():
    now = [0.0]
    rl = RateLimiter(clock=lambda: now[0])
    assert [rl.check("a", 2)[0] for _ in range(3)] == [True, True, False]
    assert rl.check("b", 2)[0]                                                # per tenant
    now[0] = 61
    assert rl.check("a", 2)[0]                                                # window moved on


def _write_traces(path: Path, rows: list[dict]):
    with open(path, "a", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")


def test_usage_ledger_counts_only_platform_calls(tmp_path):
    path = tmp_path / "traces.jsonl"
    today = tracing.now_iso()
    _write_traces(path, [
        {"kind": "llm", "status": "ok", "cost_usd": 0.01, "ts": today, "tags": {"team": "t1", "platform": True}},
        {"kind": "llm", "status": "ok", "cost_usd": 5.00, "ts": today, "tags": {"team": "t1"}},     # a laptop demo
        {"kind": "llm", "status": "ok", "cost_usd": 0.02, "ts": "2026-01-01T00:00:00", "tags": {"team": "t1", "platform": True}},
        {"kind": "span", "name": "api.request", "duration_ms": 100, "tags": {"team": "t1", "platform": True, "status_code": 200}},
        {"kind": "span", "name": "api.request", "duration_ms": 1, "tags": {"team": "t1", "platform": True, "status_code": 429}},
    ])
    ledger = UsageLedger(path_fn=lambda: path)
    assert ledger.spent_today("t1") == pytest.approx(0.01)
    s = ledger.summary("t1")
    assert s["cost_total_usd"] == pytest.approx(0.03) and s["model_calls"] == 2
    assert s["requests"] == 2 and s["rate_or_budget_429"] == 1 and s["p95_ms"] == 100
    _write_traces(path, [{"kind": "llm", "status": "ok", "cost_usd": 0.5, "ts": today, "tags": {"team": "t1", "platform": True}}])
    assert ledger.spent_today("t1") == pytest.approx(0.51)                     # incremental read
    assert p95([]) is None and p95(range(1, 101)) == 95


# ----------------------------------------------------------------------------- cross-team policy
def test_platform_policy_cross_team():
    pol = PlatformPolicy()
    assert pol.decide("t4", "agents", "credit-memo-agent")[0]                 # read-only caller
    assert not pol.decide("t4", "agents", "credit-memo-agent", need="write")[0]
    assert not pol.decide("t2", "agents", "credit-memo-agent")[0]             # explicitly denied
    assert pol.decide("t3", "agents", "credit-memo-agent", need="write")[0]   # the owner
    assert pol.decide("t1", "tools", "crisil-filings")[0]                     # '*' read
    assert not pol.decide("t1", "tools", "crisil-actions")[0]
    assert not pol.decide("t4", "agents", "unknown-agent")[0]                 # default deny
    reg = load_registry()
    assert pol.problems({a.name for a in reg.all("agents")}, {t.name for t in reg.all("tools")},
                        {"t1", "t2", "t3", "t4", "trainer"}) == []


# ----------------------------------------------------------------------------- the API (TestClient, no lifespan)
@pytest.fixture
def api(example_tenants, monkeypatch, tmp_path):
    monkeypatch.setattr(get_settings(), "runs_dir", tmp_path)                 # traces and audit go to tmp
    import m8_platform.service.app as appmod
    appmod.state.limiter = RateLimiter()
    appmod.state.ledger = UsageLedger()
    appmod.state.reload()
    yield appmod, (lambda key: TestClient(appmod.app, headers={"x-api-key": key}))
    appmod.state.reload()


def test_api_tenants_whoami_and_auth(api):
    _, client = api
    assert client("key-t1").get("/v1/whoami").json()["team"] == "t1"
    assert client("key-t2").get("/v1/whoami").json()["team"] == "t2"
    r = client("wrong").get("/v1/whoami")
    assert r.status_code == 401 and "x-api-key" in r.json()["detail"] and r.json()["request_id"]
    r = client("key-demo").post("/v1/ask", json={"question": "What guarantee was given?"})
    assert r.status_code == 403 and "filings-search" in r.json()["detail"]   # capability not allowed


def test_api_catalogue(api):
    _, client = api
    body = client("key-t4").get("/v1/catalog", params={"kind": "agents", "tag": "credit"}).json()
    assert body["count"] == 1 and body["items"][0]["name"] == "credit-memo-agent"
    card = client("key-t4").get("/v1/catalog/agents/credit-memo-agent").json()
    assert card["owner"] == "t3" and card["protocol"] == "a2a"
    assert client("key-t4").get("/v1/catalog", params={"kind": "bogus"}).status_code == 400
    assert client("key-t4").get("/v1/catalog/agents/nope").status_code == 404


def test_api_rate_limit_429(api):
    _, client = api
    codes = [client("key-demo").get("/v1/catalog").status_code for _ in range(4)]
    assert codes == [200, 200, 200, 429]


def test_api_budget_429_and_usage(api, tmp_path):
    _, client = api
    _write_traces(tmp_path / "traces.jsonl", [{"kind": "llm", "status": "ok", "cost_usd": 0.001, "ts": tracing.now_iso(),
                                               "tags": {"team": "demo", "platform": True, "capability": "model-gateway"}}])
    r = client("key-demo").post("/v1/chat", json={"prompt": "platform-hello@1.0.0", "variables": {"team": "demo"}})
    assert r.status_code == 429 and r.json()["detail"].startswith("budget")
    usage = client("key-trainer").get("/v1/usage").json()["teams"]
    assert next(u for u in usage if u["team"] == "demo")["cost_today_usd"] == pytest.approx(0.001)
    assert client("key-t2").get("/v1/usage", params={"team": "t1"}).status_code == 403
    assert [u["team"] for u in client("key-t2").get("/v1/usage").json()["teams"]] == ["t2"]


def test_api_chat_contract_and_agent_policy(api):
    _, client = api
    both = {"prompt": "platform-hello@1.0.0", "messages": [{"role": "user", "content": "hi"}]}
    assert client("key-t1").post("/v1/chat", json=both).status_code == 422
    r = client("key-t2").post("/v1/agents/credit-memo-agent/run", json={"input": "Write a credit snapshot."})
    assert r.status_code == 403 and "may not call" in r.json()["detail"]     # denied before any network call
    assert client("key-t4").post("/v1/agents/nope/run", json={"input": "hello"}).status_code == 404


def test_api_audit_has_team_in_every_record(api, tmp_path):
    _, client = api
    client("key-t1").get("/v1/whoami")
    client("wrong").get("/v1/whoami")
    rows = [json.loads(x) for x in (tmp_path / "platform_audit.jsonl").read_text().splitlines()]
    assert [r["team"] for r in rows] == ["t1", "anonymous"] and rows[1]["status"] == 401
    assert verify_audit()[0]


# ----------------------------------------------------------------------------- golden path and A2A parsing
def test_new_capability_template(tmp_path):
    import importlib.util

    from m8_platform.new_capability import create
    target = create("t3", "sector-brief", out=tmp_path)
    files = {f.name for f in target.iterdir()}
    assert {"router.py", "sdk_method.py", "mcp_tool.py", "catalog_entry.json", "golden_set.jsonl",
            "test_contract.py", "azure-pipelines.snippet.yml"} <= files
    assert not any("{{" in (target / f).read_text() for f in files)
    spec = importlib.util.spec_from_file_location("t3_router", target / "router.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    from fastapi import FastAPI
    app = FastAPI()
    app.include_router(mod.router, prefix="/v1/t3/sector-brief")
    assert TestClient(app).post("/v1/t3/sector-brief", json={"company": "Aranya"}).json()["stub"] is True


def test_a2a_reply_text_parsing():
    task = {"task": {"id": "1", "status": {"state": "TASK_STATE_COMPLETED",
                                           "message": {"role": "ROLE_AGENT", "parts": [{"text": "from status"}]}},
                     "artifacts": []}}
    assert reply_text(task) == "from status"
    assert reply_text({"task": {"artifacts": [{"parts": [{"text": "a"}, {"text": "b"}]}]}}) == "a\nb"
    assert reply_text({"message": {"parts": [{"text": "direct"}]}}) == "direct"
