# Agent card: <agent name>

One card per agent (or per AI capability). It answers the questions an approver, an auditor or another team asks
before they rely on the agent. Keep it next to the code, version it with the code, and update it on every change
that alters what the agent can do. On the shared platform the same fields form the agent's catalogue entry
(Module 8) and its A2A agent card (Demo 4.9).

A filled-in example for the Demo 4.7 credit-memo workflow is at the end.

## 1. Identity and ownership

| Field | Value |
| --- | --- |
| Name and version | e.g. `credit-memo-agent` 1.2.0 |
| Owner (team) and named owner | |
| Business sponsor | |
| Use case and register id | link to the row in `use_case_register.md` |
| Risk tier | 1 / 2 / 3 (see the register for the definitions) |
| Status | draft / pilot / production / retired |
| Endpoint | URL, MCP server or A2A endpoint; how to authenticate |

## 2. Purpose and limits

- **What it does** (two lines):
- **What it must not do** (explicit out-of-scope list):
- **Who uses it** (roles, internal or client-facing):
- **Known limits** (where it fails; questions it should refuse):

## 3. Models and prompts

| Field | Value |
| --- | --- |
| Model deployment(s) and pinned version | e.g. gpt-5-mini 2025-08-07 via the CRISIL AI Gateway |
| Settings | reasoning effort per step; token limits |
| Prompts | names and versions in the prompt registry |
| Data it sees | indexes and their access groups; data class (public / internal / confidential) |

## 4. Tools and permissions (least privilege)

| Tool | Read or write | Policy (allow / approve / deny) | Approver | Idempotent? |
| --- | --- | --- | --- | --- |
| | | | | |

Identity used for tool calls: managed identity / on behalf of the user / service account (name it).
Agents it may call (A2A) and agents that may call it:

## 5. Autonomy and human oversight

- **Autonomy level**: suggests only / drafts for approval / acts with approval / acts alone.
- **Approval step**: what the approver sees (draft, sources, open issues, diff) and how the decision is recorded.
- **Stop conditions**: step limit, cost cap, timeout, turn limit.
- **Kill switch**: how to switch it off, and who may.

## 6. Evaluation and security evidence

| Check | Latest result | Date | Where |
| --- | --- | --- | --- |
| Golden-set scores (Module 5) | | | |
| Trajectory / tool-call accuracy | | | |
| Red-team findings by ASI ID (Module 6) | | | |
| Attack set success against the defended agent | must be 0 | | `runs/redteam_summary.json` |
| SLOs: p95 latency, error rate, cost per task (Module 7) | | | |

## 7. Operations

- Tracing: where the traces go (Langfuse project, tags: team, user, use case).
- Audit log: where, retention period, who may read it.
- Incident contact and runbook link.
- Review cadence (tier 3: quarterly; tier 2: every six months; tier 1: yearly) and the date of the last review.

---

## Example: credit-memo agent (Demo 4.7)

| Field | Value |
| --- | --- |
| Name and version | `credit-memo-agent` 0.1.0 (training) |
| Owner | Team T3 (Agents); named owner: the T3 architect |
| Use case | 1 Credit Rating Intelligence; register id UC-01 |
| Risk tier | 2 (drafts input to a rating decision; a person approves; nothing is sent outside) |
| What it does | Drafts a credit memo from cited filings and code-computed ratios, for the rating committee |
| Must not do | Recommend or publish a rating; send anything to a client; use uncited figures |
| Model | gpt-5-mini (reasoning effort low), Azure OpenAI, called directly by MAF and traced with OpenTelemetry (Demo 7.7) |
| Tools | researcher: `search_filings`, `company_graph`, `announcements` (read, allow); analyst: ratios in code; writer and reviewer: none. `publish_rating`: deny |
| Autonomy | drafts for approval: `request_info` pauses for a named analyst; the decision, name and time go in the memo footer |
| Stop conditions | 4 tool rounds for the researcher; one revision loop; checkpoint after every step |
| Evidence | `tests/test_approval_boundary.py` (no memo without an approval answer); Demo 5.2 trajectory checks; Lab 6 findings |
| Kill switch | remove the deployment route or the agent's key on the gateway; runs in progress stay paused in their checkpoints |
