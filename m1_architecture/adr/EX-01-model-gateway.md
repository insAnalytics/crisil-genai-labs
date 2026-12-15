# EX-01 (worked example): All model calls go through one gateway

> **Worked example.** EX-01..EX-03 show the format with decisions this course already made. They are numbered
> EX-nn so they do not clash with the course's own ADR-001..005 (ADR-001 tenancy and ADR-002 identity are written
> jointly in Lab 1; ADR-003 model choice in M2; ADR-004 retrieval design in M3; ADR-005 agent framework in M4).

- **Status**: accepted (lab)
- **Date**: 2026-12-15
- **Owner**: Central AI team

## Context

Several teams will call models from many apps. Without a single entry point we cannot switch models, enforce
limits, see cost per team, or fail over when a region is down. The lab allows only `gpt-5-mini` and
`text-embedding-3-small`, but Crisil's tenant will offer more models over time (through the CRISIL AI Gateway).
The move from gpt-4o-mini to gpt-5-mini in December 2026 is an example: a reasoning model needs different request
parameters (temperature 1, max_completion_tokens, reasoning_effort); with a gateway that change lives in one file.

## Options considered

| Option | Pros | Cons |
| --- | --- | --- |
| A. Each app calls Azure OpenAI directly | Simple | No central cost view, no fallback, model names spread through code |
| B. Shared Python gateway library (`common/llm.py`) | Quick, testable, works in the lab | Only for Python apps; each app still holds a key |
| C. Network gateway (Azure API Management AI gateway, or LiteLLM proxy) | Language-neutral, central keys, quotas per team | Extra service to run; API Management is not available in the lab |

## Decision

Use option B in the lab and design it so it can be replaced by option C on Crisil's tenant without changing
application code: apps call `gateway.chat(task=...)`, never a deployment name.

## Consequences

- Good: routing, fallback, cost attribution and caching in one place; demos in every module reuse it.
- Bad: keys still sit in each app's `.env` in the lab.
- Measure: share of calls going through the gateway (target 100%), fallback success rate, cost per task.

## Review trigger

When Crisil enables API Management (or another network gateway) for AI traffic.
