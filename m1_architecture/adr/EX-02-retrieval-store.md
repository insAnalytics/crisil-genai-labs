# EX-02 (worked example): Local hybrid index in the lab; Azure AI Search in production

> **Worked example.** EX-01..EX-03 show the format with decisions this course already made. They are numbered
> EX-nn so they do not clash with the course's own ADR-001..005 (ADR-001 tenancy and ADR-002 identity are written
> jointly in Lab 1; ADR-003 model choice in M2; ADR-004 retrieval design in M3; ADR-005 agent framework in M4).

- **Status**: accepted (lab)
- **Date**: 2026-12-15
- **Owner**: Team 2 (filings-search)

## Context

Analysts ask for exact figures ("Rs 1,090 crore", "Note 18") and for concepts ("why was the outlook revised?").
Keyword search finds exact figures; vector search finds meaning. The lab does not allow Azure AI Search.

## Options considered

| Option | Pros | Cons |
| --- | --- | --- |
| A. Vector search only | Simple | Misses exact numbers and note references |
| B. Local hybrid index: BM25 + vectors + RRF (`common/docstore.py`) | Runs anywhere, transparent files | Single machine; no security trimming service; fine for thousands, not millions, of chunks |
| C. Azure AI Search hybrid + semantic ranker | Managed, scalable, security filters, integrated vectorisation | Not allowed in the lab; cost per search unit |

## Decision

B in the lab. The `Index.search(query, k, mode, role, filters)` interface matches what C offers, so the
capability can move to Azure AI Search on Crisil's tenant behind the same function.

## Consequences

- Role filtering happens before ranking, so restricted text never reaches the model.
- Index version and embedding model are recorded in `indexes/main/manifest.json`.
- Measure: retrieval hit rate on the golden set (Module 5), latency per search.
