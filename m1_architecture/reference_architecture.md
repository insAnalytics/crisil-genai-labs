# Crisil GenAI reference architecture (v1, lab version)

Open this file in VS Code and press `Ctrl+Shift+V` (Windows) or `Cmd+Shift+V` (Mac) to see the diagrams.
The diagrams need the "Markdown Preview Mermaid Support" extension (recommended in `.vscode/extensions.json`).

## 1. Context: who uses the platform

```mermaid
graph LR
  A[Analysts<br/>Ratings, Research, Risk] --> P[Crisil GenAI platform]
  D[Delivery teams<br/>building apps] --> P
  C[Central AI team<br/>owns platform] --> P
  P --> M[Azure AI Foundry<br/>models]
  P --> S[Document stores<br/>filings, rationales]
  P --> G[Governance<br/>Entra ID, Key Vault, audit]
```

## 2. Layers (platform vs application)

```mermaid
graph TB
  subgraph Apps["Application layer (owned by delivery teams)"]
    A1[Credit rating assistant]
    A2[Financial document intelligence]
    A3[Early warning monitor]
  end
  subgraph Caps["Reusable capabilities (shared catalogue)"]
    C1[filings-search<br/>MCP + REST]
    C2[company-graph<br/>MCP]
    C3[ratio tool]
    C4[release gate<br/>eval suite]
  end
  subgraph Plat["Platform layer (owned by Central AI team)"]
    P1[Model gateway<br/>routing, fallback, cost]
    P2[Tracing and cost attribution]
    P3[Policy and audit]
    P4[Registry]
  end
  subgraph Az["Azure"]
    Z1[Microsoft Foundry / Azure OpenAI<br/>gpt-5-mini, text-embedding-3-small]
    Z2[Key Vault]
    Z3[Storage]
    Z4[App Service]
  end
  Apps --> Caps --> Plat --> Az
```

| Layer | Owner | In this repository | On Crisil's tenant (target) |
| --- | --- | --- | --- |
| Application | Delivery team | `m4_agents/*`, `m8_platform/service` | Team apps |
| Capabilities | Owning team, listed in catalogue | `common/rag.py`, `common/kg.py`, `common/tools.py` | Versioned MCP/REST services |
| Platform | Central AI team | `common/llm.py`, `common/tracing.py`, `m6_security/policy.json` | API Management AI gateway, Azure Monitor, Entra ID |
| Azure resources | Cloud team | Foundry resource, Key Vault, Storage, App Service | Same, per environment (dev, test, prod) |

## 3. Request path for one question

```mermaid
sequenceDiagram
  participant U as Analyst
  participant App as Assistant API
  participant Pol as Policy check
  participant R as filings-search
  participant GW as Model gateway
  participant AOAI as Azure OpenAI
  U->>App: question + role
  App->>Pol: may this role use these tools and documents?
  Pol-->>App: allowed (logged to audit)
  App->>R: hybrid search, filtered by role
  R->>GW: embed query
  GW->>AOAI: text-embedding-3-small
  App->>GW: answer with sources (task=rag)
  GW->>AOAI: gpt-5-mini (primary, then secondary endpoint)
  GW-->>App: answer + tokens + cost (trace written)
  App-->>U: answer with [doc p.N] citations
```

## 4. Key decisions (see `adr/`)

Worked examples (numbered EX-nn so they do not clash with the course ADRs below):

| ADR | Decision |
| --- | --- |
| EX-01 | All model calls go through one gateway |
| EX-02 | Local hybrid index in the lab; Azure AI Search in production |
| EX-03 | Agents get read-only tools by default; anything with side effects needs human approval |

The course ADRs, written by the teams: ADR-001 tenancy and ADR-002 identity (joint, Lab 1), ADR-003 model choice
(M2), ADR-004 retrieval design (M3), ADR-005 agent framework (M4), plus one ADR per team for its own capability.

## 5. Tenancy and identity

- **Lab**: one shared tenant, API keys in `.env`, one resource per learner or team for Labs 0 to 7; one **shared
  platform API** for the class (`m8_platform/service/app.py`): pooled index, a key, rate limit, daily budget and
  allowed capabilities per team (`m8_platform/tenants.example.json`), cross-team policy (`m8_platform/platform_policy.json`),
  central audit. A bridge namespace per team is one field (`"index"`); silos are not built in the lab.
- **Crisil**: separate resources per environment (dev, test, prod); keyless access with Entra ID managed identities; keys, if any, in Key Vault; per-team cost tags; private endpoints.

## 6. Provider independence checklist

- [ ] Application code never calls a model SDK directly, only the gateway
- [ ] Model and deployment names live in config, not in code
- [ ] Prompts are stored with the capability and versioned
- [ ] Output formats are enforced with schemas, so a new model must pass the same schema
- [ ] The golden test set runs against any new model before a switch
- [ ] Embedding model and index version are recorded together (changing one means re-indexing)
