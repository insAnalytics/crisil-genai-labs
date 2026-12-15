# AI use-case register (training example)

One row per AI use case, kept by the risk or AI governance office (deck S74). It is the list an auditor starts
from: what AI is in use, who owns it, how risky it is and which controls apply. Each row links to the agent cards
(`agent_card_template.md`) of the agents that implement it. The rows below are the five capstone use cases on our
fictional borrower group; replace them with Crisil's.

## Risk tiers

The tier comes from impact (what happens if the output is wrong) and autonomy (what the system can do without a
person), the deck's autonomy 2x2 (S51).

| Tier | When | Minimum controls |
| --- | --- | --- |
| 1 · Low | Internal, read-only; a person reads the output and nothing happens automatically | golden-set evaluation; tracing; owner named |
| 2 · Medium | Drafts or flags that feed a decision; a named person approves before anything leaves the system | tier 1 + approval step recorded; red-team before go-live; attack set in the release gate; agent card |
| 3 · High | Acts on its own (sends, writes, publishes), is client-facing, or touches confidential client data at scale | tier 2 + allow-list of tools and least privilege; human approval for every write; quarterly red team and review; kill switch tested; incident drill |

A rating action itself is never delegated to AI in this programme: the committee decides.

## Register

| Id | Use case | Owner team | Users | Data class | Autonomy | Risk tier | Key controls | Agent card | Last red team | Status |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| UC-01 | Credit Rating Intelligence: draft credit memo | T3 Agents | rating analysts | internal + restricted committee notes (role-filtered) | drafts for approval | 2 | read-only tools; ratios in code; `request_info` approval; audit; no rating recommendation (output rule) | credit-memo-agent | Lab 6, 22 Dec | pilot |
| UC-02 | Financial Document Intelligence: extraction service | T1 Platform core | analysts, other teams' services | public filings | suggests only | 1 | schema + validators; cascade router with cost cap; key-field accuracy on a golden set | extraction-service | Lab 6, 22 Dec | pilot |
| UC-03 | Relationship knowledge graph | T3 Agents | analysts | public filings, internal notes | suggests only | 1 | read-only Cypher check; provenance on every edge | company-graph | Lab 6, 22 Dec | pilot |
| UC-04 | Corporate Monitoring and Early Warning | T4 Assurance | credit desk | public announcements, regulator orders | acts: sends internal alerts | 3 | escalation rules in code; `send_alert` allowed only for the monitoring agent; alerts acknowledged by a person; audit | early-warning-agent | Lab 6, 22 Dec | pilot |
| UC-05 | Research and Sector Intelligence Q&A | T2 Knowledge | research analysts | public + internal research | suggests only | 1 | citations required; refusal when not found; permission filter before retrieval | filings-search | Lab 6, 22 Dec | pilot |

Columns to add on Crisil's tenant: legal basis or approval reference, data retention, model and version pinned,
date of the next review.
