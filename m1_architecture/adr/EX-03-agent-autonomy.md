# EX-03 (worked example): Agents get read-only tools by default

> **Worked example.** EX-01..EX-03 show the format with decisions this course already made. They are numbered
> EX-nn so they do not clash with the course's own ADR-001..005 (ADR-001 tenancy and ADR-002 identity are written
> jointly in Lab 1; ADR-003 model choice in M2; ADR-004 retrieval design in M3; ADR-005 agent framework in M4).

- **Status**: accepted (lab)
- **Date**: 2026-12-17
- **Owner**: Central AI team

## Context

Agents can call tools. Some tools only read (search, ratios, graph); some change things (send an alert,
publish a rating). Ratings decisions must stay with people.

## Decision

Three autonomy levels, enforced in code by `m6_security/policy.json`:

| Level | Meaning | Examples |
| --- | --- | --- |
| `allow` | Agent may call freely; every call is audited | search_documents, compute_credit_ratios |
| `approve` | A named person must approve each call | send_alert |
| `deny` | Never available to agents | publish_rating |

## Consequences

- Every tool call writes an audit record (who, which tool, arguments, decision).
- New tools start at `deny` until the owner asks for a level and the Central AI team approves it.
