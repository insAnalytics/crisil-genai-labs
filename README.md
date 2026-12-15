# crisil-genai-labs

Hands-on code for the **GenAI Mastery Program for Crisil**. Every demo runs in VS Code on your laptop and calls
two Azure OpenAI models (`gpt-5-mini`, `text-embedding-3-small`, East US 2) through keys in a `.env` file.
Everything else (search index, graph, agents, evaluation, dashboards) runs locally, so it works within the lab's limits.

All companies, people and figures in `data/` are **fictional**. To use real public documents, see "Your own documents" below.

## Quick start (15 minutes)

Full step-by-step with screenshots described: `../00_Start_Here/04_VS_Code_Setup_Step_by_Step.md`.

### Option A (recommended): uv

[uv](https://docs.astral.sh/uv/) installs the right Python (3.11, from `.python-version`) and the exact package versions
(`uv.lock`) in one step.

```bash
# install uv once
#   Windows (PowerShell):  powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
#   macOS / Linux:         curl -LsSf https://astral.sh/uv/install.sh | sh      (or: brew install uv)
cd crisil-genai-labs
uv sync                              # creates .venv with Python 3.11 and every package (about 30 seconds)
cp .env.example .env                 # Windows: Copy-Item .env.example .env ; then fill in endpoint, key, deployments
uv run demo check                    # Lab 0
```

Then run any demo by its number, or any file:

```bash
uv run demo                          # list all demos
uv run demo 2.1                      # Module 2, demo 1
uv run demo 3.3 --chat               # options after the number go to the demo
uv run demo api                      # Module 8 API (Ctrl+C to stop)
uv run demo all                      # every demo (about 30-45 minutes; --lean skips [own env])
uv run m2_models/demo1_first_call_and_tokens.py    # a file directly, same result
```
`uv run` always uses the project's `.venv`: no need to activate it. (VS Code: *Python: Select Interpreter* > `.venv`.)
If the lab machine blocks installing uv, use Option B; only demos 3.8, 3.11 and 4.8 need uv.

### Option B: pip and venv

**Windows (PowerShell, in VS Code: Terminal > New Terminal)**
```powershell
cd crisil-genai-labs
py -3.11 -m venv .venv
.venv\Scripts\Activate.ps1          # if blocked: Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
pip install -r requirements.txt -r requirements-tools.txt
Copy-Item .env.example .env          # then open .env and fill in endpoint + key
python lab00_setup/check_setup.py
```

**macOS / Linux**
```bash
cd crisil-genai-labs
python3.11 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt -r requirements-tools.txt
cp .env.example .env                 # then open .env and fill in endpoint + key
python lab00_setup/check_setup.py
```

All checks must say PASS. Always run commands **from the `crisil-genai-labs` folder**: with uv, prefix them with
`uv run` (e.g. `uv run python m3_rag/demo1_ingest.py` or `uv run demo 3.1`); with pip, keep the `.venv` active.
`requirements.txt` and `pyproject.toml` hold the same versions.

## Demo index

Tool demos are in **bold**. Demos marked [own env] declare their own packages at the top of the file and need uv:
`uv run demo <id>` builds that environment on the first run (1-5 minutes, once). They are kept apart because
they are large (3.8 Docling pulls PyTorch) or pin their own versions (3.11 Microsoft GraphRAG).
Optional services (Neo4j, Langfuse, Application Insights, Jaeger, a Foundry project) are set in `.env`
section 6; without them each demo runs in a local mode and says so.

| Module | Command | What it shows |
| --- | --- | --- |
| Lab 0 | `python lab00_setup/check_setup.py` | Environment, keys, both models, traces |
| M1 | `python m1_architecture/demo1_platform_registry.py` (`--no-ping`) | The five registries (models, prompts, tools, agents, datasets) as YAML, validated with Pydantic; endpoints and routes; see `registry/`, `reference_architecture.md`, `adr/` |
| M1 | `python m1_architecture/demo2_c4_drawio.py` | **C4 model in draw.io** (3 levels) + Mermaid, generated from code |
| M2 | `python m2_models/demo1_first_call_and_tokens.py` | Tokens, cost, temperature, streaming, system prompts |
| M2 | `python m2_models/demo2_structured_extraction.py` | Financial tables into a strict schema, checked against answers |
| M2 | `python m2_models/demo3_benchmark_scorecard.py` | Accuracy, key-field accuracy, cost, mean and p95 latency scorecard of configurations (`--repeats 2`) |
| M2 | `python m2_models/demo4_gateway_fallback.py` | Routing, regional fallback, 401 handling |
| M2 | `python m2_models/demo5_long_context_vs_retrieval.py` | Whole documents in the prompt vs 2 retrieved pages |
| M2 | `python m2_models/demo6_pydantic_validators.py` | **Pydantic** validators + re-ask loop on Azure OpenAI structured output |
| M2 | `python m2_models/demo7_cascade_router.py` | Cascade router: rules, cheapest tier first, validate, re-ask, escalate, cost cap, fallback (`--force-timeout`) |
| M3 | `python m3_rag/demo1_ingest.py` | Parse PDFs (tables kept whole), chunk, embed, versioned index |
| M3 | `python m3_rag/demo2_search_compare.py` | Keyword vs vector vs hybrid search, reranking |
| M3 | `python m3_rag/demo3_rag_with_citations.py` | Answers with page citations, role filtering, refusals (`--chat` to ask your own) |
| M3 | `python m3_rag/demo4_build_knowledge_graph.py` | Ontology, LLM extraction, entity resolution, graph export |
| M3 | `python m3_rag/demo5_graphrag.py` (`--global`) | GraphRAG vs plain RAG on multi-hop questions |
| M3 | `python m3_rag/demo6_agentic_rag.py` | Plan, retrieve, check, retrieve again; context budget |
| M3 | `python m3_rag/demo7_compare_pipelines.py` | RAG vs GraphRAG vs agentic RAG with evidence |
| M3 | `uv run m3_rag/demo8_docling_parse.py` | **Docling** vs pdfplumber: layout, tables, chunking [own env] |
| M3 | `python m3_rag/demo9_llamaindex_rag.py` | **LlamaIndex** RAG on the same chunks, compared with ours |
| M3 | `python m3_rag/demo10_neo4j_graph.py` | **Neo4j** + Cypher (local mode without a database), Text2Cypher with a read-only check |
| M3 | `uv run m3_rag/demo11_ms_graphrag.py` | **Microsoft GraphRAG** on Azure OpenAI: index, local and global search [own env] |
| M3 | `python m3_rag/optional_blob_sync.py upload` | (optional) documents to an Azure Storage account |
| M4 | `python m4_agents/demo1_agent_loop_from_scratch.py` | The agent harness: tools, limits, failures |
| M4 | `python m4_agents/demo2_maf_agent.py` | Same agent with Microsoft Agent Framework, sessions |
| M4 | `python m4_agents/demo3_mcp_client.py` | Tools as an MCP server; used by MAF and VS Code Copilot |
| M4 | `python m4_agents/demo4_credit_memo_workflow.py` | Multi-agent memo: state, approval, crash and resume |
| M4 | `python m4_agents/demo5_maf_sequential_workflow.py` | The same pipeline as a MAF workflow with checkpoints |
| M4 | `python m4_agents/demo6_early_warning_agent.py` | Monitoring agent: classify, graph impact, escalate |
| M4 | `python m4_agents/demo7_maf_approval_workflow.py` | **Microsoft Agent Framework** graph workflow: reviewer loop, human approval, checkpoint, resume in a new terminal |
| M4 | `python m4_agents/demo8_maf_orchestrations.py` | **Microsoft Agent Framework** multi-agent orchestration: concurrent analysts, group chat with a manager |
| M4 | `python m4_agents/demo9_a2a_agents.py` (`--direct`, `--serve`) | **A2A** (agent-framework-a2a): t3's MAF agent served with an agent card; t4's agent finds it in the catalogue and calls it; t2 refused by the platform policy |
| M5 | `python m5_eval/demo1_rag_eval.py` | Golden-set evaluation: deterministic + LLM-as-judge |
| M5 | `python m5_eval/demo2_agent_trajectory_eval.py` | Agent trajectory and tool-call evaluation |
| M5 | `python m5_eval/demo3_kg_extraction_eval.py` | Graph extraction precision / recall |
| M5 | `python m5_eval/demo4_regression_gate.py` | Release gate for CI/CD |
| M5 | `python m5_eval/demo5_ragas_eval.py` | **RAGAS** metrics on the golden set |
| M5 | `python m5_eval/demo6_langfuse_eval.py` | **Langfuse** experiments: dataset, scores, compare two configurations (local mode without keys) |
| M5 | `python m5_eval/demo7_azure_ai_evaluation.py` | **Azure AI Evaluation SDK**: groundedness, relevance, completeness; tool-call accuracy |
| M6 | `python m6_security/demo1_prompt_injection_redteam.py` | Hidden-text attack, defences, before/after |
| M6 | `python m6_security/demo2_guardrails_pii.py` | PII masking, content filter, output guardrail |
| M6 | `python m6_security/demo3_policy_and_audit.py` | Allow / approve / deny tools, hash-chained audit |
| M6 | `python m6_security/demo4_keyvault_and_entra.py` | (optional) Key Vault secrets, keyless access |
| M6 | `python m6_security/demo5_nemo_guardrails.py` | **NeMo Guardrails**: the attacks from demo 1, without and with rails |
| M7 | `python m7_ops/demo1_trace_dashboard.py` | Cost and latency dashboard from traces |
| M7 | `python m7_ops/demo2_caching.py` | Exact and semantic caching |
| M7 | `python m7_ops/demo3_load_test.py` | Throughput, p95, 429s |
| M7 | `python m7_ops/demo4_slo_check.py` | SLOs and incident creation |
| M7 | `python m7_ops/demo5_opentelemetry.py` | **OpenTelemetry** traces with automatic Azure OpenAI spans (Application Insights / Jaeger optional) |
| M7 | `python m7_ops/demo6_langfuse.py` | **Langfuse** traces, cost and scores (local mode without keys) |
| M7 | `python m7_ops/demo7_trace_maf_agent.py` | **MAF OpenTelemetry** on the Demo 4.7 agent workflow: span tree, tokens per agent, team/user/use-case tags; file, OTLP, Langfuse |
| M8 | `python -m uvicorn m8_platform.service.app:app --port 8000` | The shared platform API (`/docs`): per-team keys, limits, budgets, `/v1/chat`, `/v1/catalog`, `/v1/agents`, `/v1/usage`, central audit |
| M8 | `python m8_platform/demo1_use_the_sdk.py` | Another team uses the API through the SDK |
| M8 | `python m8_platform/demo2_release_check.py` | Release check before pushing to **Azure DevOps** (or GitHub) and **Docker** (`--docker` builds the image); validates the registries, catalogue and platform policy |
| M8 | `python m8_platform/demo3_multi_team_platform.py` (`--no-model`) | One platform, four teams: keys, catalogue, cross-team agent (allowed / denied), 429 rate and budget, usage per team, audit |
| M8 | `python m8_platform/new_capability.py --team t3 --name sector-brief` | The golden path: router + contract, SDK method, MCP tool, catalogue entry, golden set, tests, pipeline snippet |
| All | `python run_all_demos.py` | Trainer smoke test of every demo |
| Tests | `pytest -q` | Unit tests (no model calls) |

## Folder map

```
common/          shared code: config, model gateway, tracing, index, RAG, graph, ratios, tools, evaluation
data/docs/       the PDFs the assistant reads, and catalog.json (metadata + who may read each file)
data/golden/     golden question set for evaluation
data/feeds/      announcements for the early-warning agent
data/structured/ hand-checked financial figures (answer key + ratio tool source)
data/graph/      hand-built reference graph (answer key)
lab00_setup/ .. m8_platform/   one folder per module
runs/            everything the demos produce: traces, reports, memos, dashboard (safe to delete)
indexes/         search index and extracted graph (rebuild with m3_rag/demo1_ingest.py)
pyproject.toml, uv.lock   the uv project (same versions as requirements.txt); `uv run demo` is common/cli.py
docker-compose.yml   Module 8: the API container; profiles add Jaeger (observability) and Neo4j (graph)
azure-pipelines.yml, azure-pipelines-eval.yml   Azure DevOps CI and the evaluation gate (.github/workflows/: same for GitHub)
deploy/langfuse/     how to run one shared Langfuse server for the class
```

## Your own documents

1. Download public PDFs (annual reports, results, rating rationales) from NSE, BSE or the rating agency websites.
2. Put them in `data/docs/`. Optionally add an entry to `data/docs/catalog.json` (title, company, roles).
3. Run `python m3_rag/demo1_ingest.py`. Only new or changed files are embedded.
4. Add questions with known answers to `data/golden/golden_qa.jsonl` before trusting the answers.

Do not put Crisil confidential or client data into the lab tenant.
