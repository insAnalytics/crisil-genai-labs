"""MODULE 8 - Demo 3: one shared platform, four teams (also shown in Module 1 as "the platform we will build").

The trainer runs the platform API once; every team calls it with its own key. This demo plays all the teams:

  STEP 1  t1 and t2 call with different keys: different team, limits, budget, capabilities (whoami); a wrong key
  STEP 2  the catalogue: search the five registries + capabilities; read an agent card
  STEP 3  t1 calls a model through the platform gateway with a REGISTERED prompt (name@version)       1 model call
  STEP 4  t4 calls t3's credit-memo agent through the platform (policy: read -> allowed, A2A on behalf
          of t4); t2 tries the same and gets 403 from the policy                                     2-3 model calls
  STEP 5  a demo tenant with a tiny budget and 3 requests per minute hits both limits (429)           1 model call
  STEP 6  usage per team from the traces: cost, model calls, requests, p95 (trainer key); a team cannot
          read another team's usage
  STEP 7  the central audit log: team, capability and decision in every record; the hash chain holds

Model calls: about 5 (none with --no-model, which skips STEP 3, the allowed half of STEP 4 and the model call of 5).

Run:
  python m8_platform/demo3_multi_team_platform.py               starts its own platform (port 8020) and t3's agent
                                                                 (port 8010) with fresh demo keys, stops them after
  python m8_platform/demo3_multi_team_platform.py --no-model    the Module 1 tour: no model calls
  python m8_platform/demo3_multi_team_platform.py --base-url http://127.0.0.1:8000
                                                                 use a platform that is already running; keys come
                                                                 from env vars / m8_platform/tenants.json
  Short form: uv run demo 8.3 [options]
"""
import argparse
import json
import os
import socket
import subprocess
import sys
import textwrap
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import httpx

from m8_platform.service.tenants import ensure_demo_keys

AGENT_PORT = 8010
SINGULAR = {"models": "model", "prompts": "prompt", "tools": "tool", "agents": "agent", "datasets": "dataset",
            "capabilities": "capability"}


def port_free(port: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) != 0


def wait_for(url: str, seconds: int = 90) -> bool:
    for _ in range(seconds * 2):
        try:
            if httpx.get(url, timeout=2).status_code < 500:
                return True
        except httpx.HTTPError:
            pass
        time.sleep(0.5)
    return False


class Team:
    """One team's view of the platform: a base URL and its key."""

    def __init__(self, base: str, name: str, key: str):
        self.name = name
        self.http = httpx.Client(base_url=base, headers={"x-api-key": key, "x-user": f"{name}-demo"}, timeout=240)

    def call(self, method: str, path: str, **kw) -> tuple[int, dict]:
        r = self.http.request(method, path, **kw)
        try:
            return r.status_code, r.json()
        except ValueError:
            return r.status_code, {"detail": r.text[:200]}


def show(status: int, body: dict, keys: tuple = ()) -> None:
    if status >= 400:
        print(f"   -> HTTP {status}: {body.get('detail')}")
    else:
        print(f"   -> HTTP {status}: " + ", ".join(f"{k}={body.get(k)}" for k in keys))


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--base-url", default=None, help="use a running platform instead of starting one")
    p.add_argument("--port", type=int, default=8020, help="port for the platform this demo starts")
    p.add_argument("--no-model", action="store_true", help="no model calls (Module 1 tour)")
    a = p.parse_args()
    keys = ensure_demo_keys()          # real keys from env / tenants.json; random demo keys only where none are set
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "LLM_LOG": "off"}
    procs = []
    base = a.base_url
    try:
        if base is None:
            base = f"http://127.0.0.1:{a.port}"
            if not port_free(a.port):
                raise SystemExit(f"Port {a.port} is in use. Use --port, or --base-url to use that platform.")
            print(f"\nSTEP 0 - The trainer starts the platform ({base}) and team t3 starts its A2A agent "
                  f"(port {AGENT_PORT}).")
            procs.append(subprocess.Popen([sys.executable, "-m", "uvicorn", "m8_platform.service.app:app",
                                           "--port", str(a.port)], cwd=ROOT, env=env,
                                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
            if port_free(AGENT_PORT):
                procs.append(subprocess.Popen([sys.executable, "m4_agents/demo9_a2a_agents.py", "--serve"], cwd=ROOT,
                                              env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
            else:
                print(f"   port {AGENT_PORT} is in use: using the agent that is already running there")
            if not wait_for(f"{base}/health"):
                raise SystemExit("the platform did not start; run it by hand to see the error: "
                                 f"python -m uvicorn m8_platform.service.app:app --port {a.port}")
            wait_for(f"http://127.0.0.1:{AGENT_PORT}/.well-known/agent-card.json", 30)
        health = httpx.get(f"{base}/health", timeout=10).json()
        print(f"   platform: api {health['api_version']}, index v{health.get('index_version')}, "
              f"{health.get('tenants')} tenants with keys, registry {health.get('registry_entries')}")
        t = {name: Team(base, name, keys[name]) for name in ("t1", "t2", "t4", "trainer", "demo-tiny")}

        print("\nSTEP 1 - Two teams, two keys: the platform knows who is calling")
        for name in ("t1", "t2"):
            st, me = t[name].call("GET", "/v1/whoami")
            if st == 401:
                raise SystemExit(f"   {name}'s key is not accepted by {base}. Set PLATFORM_KEY_T1 ... (see "
                                 "m8_platform/tenants.example.json) to the platform's keys, or run without --base-url.")
            print(f"   {name}: team={me['team']} rpm={me['rpm']} budget/day=USD {me['daily_budget_usd']} "
                  f"spent today=USD {me['spent_today_usd']} capabilities={me['capabilities']}")
        st, body = Team(base, "nobody", "wrong-key").call("GET", "/v1/whoami")
        print("   wrong key:", end="")
        show(st, body)

        print("\nSTEP 2 - The catalogue: one place to find models, prompts, tools, agents, datasets, capabilities")
        for params in ({"kind": "agents"}, {"owner": "t3"}, {"kind": "tools", "tag": "mcp"}):
            st, body = t["t4"].call("GET", "/v1/catalog", params=params)
            print(f"   GET /v1/catalog {params} -> {body['count']}: {[SINGULAR[i['kind']] + ':' + i['ref'] for i in body['items']]}")
        st, card = t["t4"].call("GET", "/v1/catalog/agents/credit-memo-agent")
        print(f"   agent card: {card['ref']} owner={card['owner']} protocol={card['protocol']} endpoint={card['endpoint']}\n"
              f"               autonomy={card['autonomy']} skills={[s['id'] for s in card['skills']]} "
              f"eval={card['eval']['scores'] or 'not measured yet'}")

        if not a.no_model:
            print("\nSTEP 3 - t1 calls the model through the platform with a registered prompt (platform-hello@1.0.0)")
            st, body = t["t1"].call("POST", "/v1/chat", json={"prompt": "platform-hello@1.0.0", "variables": {"team": "t1"}})
            show(st, body, ("prompt", "task", "cost_usd", "request_id"))
            if st == 200:
                print(f"   text: {body['text'][:200]}")

        print("\nSTEP 4 - Cross-team agents: the platform policy decides (m8_platform/platform_policy.json)")
        ask = {"input": "Write a credit snapshot for Aranya Steel & Power."}
        print("   t2 -> credit-memo-agent (owner t3):", end="")
        st, body = t["t2"].call("POST", "/v1/agents/credit-memo-agent/run", json=ask)
        show(st, body)
        if not a.no_model:
            print("   t4 -> credit-memo-agent (owner t3): the platform calls t3's agent over A2A on behalf of t4 ...")
            st, body = t["t4"].call("POST", "/v1/agents/credit-memo-agent/run", json=ask)
            show(st, body, ("agent", "skill", "decision", "a2a_state"))
            if st == 200:
                lines = [w for ln in body["text"].splitlines() for w in textwrap.wrap(ln, 110) or [""]]
                print("\n".join("      " + ln for ln in lines[:14]) + ("\n      ..." if len(lines) > 14 else ""))

        print("\nSTEP 5 - Limits: tenant demo-tiny has 3 requests per minute and a budget of USD 0.00002 a day")
        st, me = t["demo-tiny"].call("GET", "/v1/whoami")       # request 1 of 3
        over = me.get("spent_today_usd", 0) >= me.get("daily_budget_usd", 0)
        if not a.no_model and not over:
            print("   1st chat (allowed: nothing spent yet today):", end="")
            st, body = t["demo-tiny"].call("POST", "/v1/chat", json={"prompt": "platform-hello@1.0.0",
                                                                    "variables": {"team": "demo"}})
            show(st, body, ("cost_usd",))
        elif over:
            print(f"   (already over budget from an earlier run today: spent USD {me['spent_today_usd']})")
        if not a.no_model or over:              # over budget: refused before any model call
            print("   next chat:", end="")
            st, body = t["demo-tiny"].call("POST", "/v1/chat", json={"prompt": "platform-hello@1.0.0",
                                                                    "variables": {"team": "demo"}})
            show(st, body)
        for i in range(3):
            st, body = t["demo-tiny"].call("GET", "/v1/catalog", params={"kind": "models"})
            if st == 429:
                print(f"   catalogue call {i + 1}:", end="")
                show(st, body)
                break

        print("\nSTEP 6 - Usage per team, from the traces (trainer key sees every team)")
        st, body = t["trainer"].call("GET", "/v1/usage")
        print(f"   {'team':9s} {'cost today':>11s} {'budget/day':>10s} {'calls':>6s} {'requests':>8s} {'429s':>5s} {'p95 ms':>7s}")
        for u in body.get("teams", []):
            print(f"   {u['team']:9s} {u['cost_today_usd']:>11.5f} {u['daily_budget_usd'] or 0:>10.5f} "
                  f"{u['model_calls']:>6d} {u['requests']:>8d} {u['rate_or_budget_429']:>5d} {u['p95_ms'] or 0:>7.0f}")
        print("   t2 asks for t1's usage:", end="")
        show(*t["t2"].call("GET", "/v1/usage", params={"team": "t1"}))

        audit = ROOT / "runs" / "platform_audit.jsonl"
        if a.base_url is None and audit.exists():
            from m8_platform.service.governance import verify_audit
            print("\nSTEP 7 - Central audit (runs/platform_audit.jsonl), last 6 records")
            rows = [json.loads(x) for x in audit.read_text(encoding="utf-8").splitlines() if x.strip()]
            for r in rows[-6:]:
                what = r.get("capability") or r.get("target") or r.get("agent")
                print(f"   {r['at']} team={r.get('team'):9s} {r.get('event'):20s} {what!s:24s} "
                      f"status={r.get('status', r.get('allowed'))}")
            print("   hash chain:", verify_audit()[1])
        print("\nOne gateway, one catalogue, one policy, one audit log; four teams with their own keys, limits and bills.")
    finally:
        for proc in procs:
            proc.terminate()
        for proc in procs:
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()


if __name__ == "__main__":
    main()
