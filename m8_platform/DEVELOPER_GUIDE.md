# Developer guide: the Crisil GenAI platform (lab edition)

This is the page a team reads. Keep it to what they need to start in 15 minutes.

## What you can use

One shared platform API, run by the platform team (the trainer in class). Contract: `<platform-url>/docs`.
Search everything that exists: `GET /v1/catalog` (or `client.catalog(...)`).

| Capability | Interface | Version | Owner | Autonomy | Release gate |
| --- | --- | --- | --- | --- | --- |
| model-gateway (`POST /v1/chat`, registered prompts `name@version`) | REST + Python | 1.0.0 | t1 | n/a | unit tests |
| filings-search (`/v1/ask`, `/v1/ratios`, MCP `search_filings`) | REST + MCP | 1.2.0 | t2 | read-only | `m5_eval/demo4_regression_gate.py` |
| company-graph (`/v1/graph/{entity}`, MCP `query_company_graph`) | REST + MCP | 1.0.0 | t3 | read-only | `m5_eval/demo3_kg_extraction_eval.py` |
| credit-memo-agent (`POST /v1/agents/credit-memo-agent/run`, A2A) | A2A + REST | 0.1.0 | t3 | draft-only | `m5_eval/demo2_agent_trajectory_eval.py` |
| early-warning alerts (`/v1/alerts`) | REST | 0.5.0 | t4 | alerts automatic, escalation needs acknowledgement | pending |
| team capabilities (`POST /v1/<team>/<name>`) | REST + MCP | see catalogue | each team | see catalogue | contract tests + golden set |

Full entries (owner, data, eval scores): `GET /v1/catalog/{kind}/{name}`, files in `m1_architecture/registry/` and
`m8_platform/catalog/capabilities.json`. Who may call which team's agent or tool: `m8_platform/platform_policy.json`.

## Start in three steps

1. Get your **team key** from the platform team (lab) or an Entra ID app role (Crisil). Never share it across teams:
   cost, limits and audit are per key.
2. `pip install requests` and copy `m8_platform/sdk/crisil_genai_client.py` into your project (or use the repo).
3. Call it:

```python
from crisil_genai_client import CrisilGenAIClient
client = CrisilGenAIClient("https://<platform-url>", api_key="<your team key>", user="<your name>")
print(client.whoami())                                        # team, limits, today's spend
a = client.ask("What corporate guarantee has Aranya Steel given?")
print(a.answer, a.citations)
print(client.chat(prompt="platform-hello@1.0.0", variables={"team": "t1"})["text"])
print(client.run_agent("credit-memo-agent", "Write a credit snapshot for Aranya Steel & Power.")["text"])
print(client.call_capability("t3", "sector-brief", company="Aranya Steel & Power"))
```

Model calls from your own code (for example the Module 2 cascade router, Demo 2.7 `call_tier()`, or the Module 6
swap lab) go through the shared platform with `client.chat(messages=[...], task="extraction", max_tokens=...)`, which
is `POST /v1/chat`: same gateway, but under your team key, rate limit, budget, trace and audit.

Agents and VS Code Copilot use the same tools over MCP (`.vscode/mcp.json`; over HTTP: the `url` in
`m1_architecture/registry/tools.yaml`). Agents call other agents over A2A (Module 4, Demo 4.9).

## Onboarding a new team in 15 minutes (checklist)

Platform team (before the clock starts):
- [ ] Add the team to `m8_platform/tenants.json` (or the example + an env var): id, team, roles, `rpm`,
      `daily_budget_usd`, `capabilities`, `index` (`main` = pooled; the team name = its own namespace).
- [ ] Give the team its key; restart the platform (or let the next deploy pick it up).
- [ ] If the team will call another team's agent or tool: add it under `callers` in `platform_policy.json` (by PR).

The new team (target: 15 minutes, timed):
- [ ] (2 min) `GET /health` answers; `client.whoami()` shows your team, limits and capabilities.
- [ ] (3 min) `client.catalog(tag=...)` finds what you need; read its entry (owner, version, autonomy, eval scores).
- [ ] (5 min) First successful call to the capability you need (SDK method, `call_capability`, or `run_agent`);
      note the `request_id`.
- [ ] (2 min) `client.usage()` shows your request and its cost.
- [ ] (3 min) To publish your own capability: `python m8_platform/new_capability.py --team <t> --name <name>`,
      `pytest -q m8_platform/capabilities/<folder>`, then the publishing steps below.

If any step takes longer, write down why: that is a bug in this guide or in the contract, and the owner fixes it.

## Publishing a capability (or a prompt, tool, agent card, dataset)

1. Golden path: `python m8_platform/new_capability.py --team t3 --name sector-brief` (REST router + Pydantic contract,
   SDK method, MCP tool, catalogue entry, golden set, contract tests, pipeline snippet). Prompts, tools, agent cards and
   datasets: add an entry to the matching file in `m1_architecture/registry/`.
2. `pytest -q m8_platform/capabilities/<folder>` and `python m8_platform/demo2_release_check.py` pass.
3. Open a pull request (Azure DevOps). The pipeline runs the same checks; a branch policy requires them.
4. The platform team merges and restarts the platform: the entry is at `GET /v1/catalog`, the endpoint at
   `/v1/<team>/<name>`.
5. Eval scores in the entry come from a measured run (Module 5), with the date in `measured`. Never type them by hand.

## Contract rules

- Versioning: semantic versions. Breaking changes only in a new major version (`/v2/...`); `/v1` keeps working for
  6 months after `/v2` ships. Prompts: never change a published `name@version`; publish a new version.
- Every response carries `x-api-version`, `x-request-id` and `x-team`. Quote the request id when you report a problem.
- `/v1/ask` answers only from indexed documents and cites `[doc p.N]`; when it cannot answer it says
  "Not found in the available documents." Treat that as a valid answer, not an error.
- Errors are JSON (`detail`, `request_id`): `401` bad key, `403` capability or policy does not allow it (the message
  says which), `404` unknown company/entity/entry, `422` invalid request, `429` rate limit (retry after the
  `Retry-After` seconds) or daily budget used (do not retry; ask the platform team), `502` a team's agent is not
  reachable, `5xx` retry with backoff (the SDK does this).

## Limits and cost

- Per team: requests per minute and a daily budget in USD (UTC day), see `client.whoami()`. Usage: `client.usage()`.
- When you call another team's agent, its model cost is booked to your team (the caller pays).
- Indicative cost per `/v1/ask`: under Rs 0.50; a credit snapshot from the memo agent: about USD 0.003 (measured on
  14 Dec 2026 with gpt-5-mini; see `/v1/usage` for actuals).

## Support

Owner team channel (owner in the catalogue entry), plus the platform team for keys, limits, policy and publishing.
