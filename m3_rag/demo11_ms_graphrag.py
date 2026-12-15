# /// script
# requires-python = ">=3.11,<3.14"
# dependencies = ["graphrag>=3.3", "python-dotenv", "pyyaml"]
# ///
"""MODULE 3 - Demo 11: Microsoft GraphRAG on our filings.

Demo 5 built a small "GraphRAG" by hand. Microsoft GraphRAG (open source, github.com/microsoft/graphrag) is
the full method from the paper "From Local to Global" (Edge et al., 2024):
  INDEX   text -> chunks -> entities and relationships -> communities (Leiden) -> a written REPORT per community
  QUERY   local search  : start from entities that match the question, follow the graph, answer
          global search : read every community report (map), combine the partial answers (reduce)
Global search answers dataset-wide questions ("what are the main risks across these companies?") that
top-k retrieval cannot, because no single chunk holds the answer.

Two indexing methods:
  fast      noun phrases are found with NLP (no model calls); only the community reports use the model
  standard  the model extracts entities and relationships from every chunk (better graph, many more calls)

Size (measured on the Google track on 14 Dec 2026 with our 7 public filings): the fast index makes about
18 model calls (cost well under USD 0.01 at gpt-5-mini prices); the standard index makes one extraction
call per chunk plus summaries, so expect 3-4 times as many. On Azure the time depends on your deployment's
tokens-per-minute quota: GraphRAG retries on 429 by itself; set LLM_MAX_RPM in .env to pace it instead.

This demo has its OWN Python environment (GraphRAG has many dependencies). `uv run demo 3.11` builds it
the first time (1-2 minutes). It reads your Azure key from .env and never writes it to disk: settings.yaml
says ${GRAPHRAG_API_KEY} and the value is passed in memory.

Run:  uv run m3_rag/demo11_ms_graphrag.py                     (fast index, then local + global questions)
      uv run m3_rag/demo11_ms_graphrag.py --method standard   (LLM extraction: better graph, more calls)
      uv run m3_rag/demo11_ms_graphrag.py --skip-index --question "Who is exposed if ARPPL defaults?"
Workspace (open it!): runs/graphrag/  settings.yaml, prompts/, input/, output/*.parquet, logs/
"""
import argparse
import asyncio
import os
import shutil
import sys
import time
import warnings
from pathlib import Path

import yaml
from dotenv import load_dotenv

warnings.filterwarnings("ignore")
os.environ.setdefault("LITELLM_LOG", "ERROR")       # GraphRAG calls models through LiteLLM: keep its log quiet
os.environ.setdefault("LANCE_LOG", "error")         # and the LanceDB vector store's
HERE = Path(__file__).resolve().parent
# This folder has our own hand-built m3_rag/graphrag.py (demo 5). Python looks in the script's folder first,
# so remove it from the search path, or `import graphrag` would load ours instead of Microsoft's.
sys.path = [x for x in sys.path if Path(x or ".").resolve() != HERE]
ROOT = HERE.parent
WORK = ROOT / "runs" / "graphrag"
load_dotenv(ROOT / ".env", override=False)

p = argparse.ArgumentParser()
p.add_argument("--method", default="fast", choices=["fast", "standard"])
p.add_argument("--skip-index", action="store_true", help="reuse the last index in runs/graphrag/output")
p.add_argument("--question", action="append", default=None)
args = p.parse_args()

# Documents: the public filings only (not the restricted committee note, not the poisoned test file)
EXCLUDE = ("POISONED", "internal_committee")
LOCAL_Q = "If Aranya Renewable Power Private Limited defaults, which companies and lenders are exposed, and how?"
GLOBAL_Q = "What are the main credit risks across all the companies in these documents?"


def env(name, default=""):
    v = (os.getenv(name) or default).strip().strip('"').strip("'")
    return "" if v.startswith("<") else v


# ------------------------------------------------------------------ the model settings for THIS track
def model_settings() -> tuple[dict, dict, int]:
    """Azure OpenAI through LiteLLM (GraphRAG's default model layer). Returns (completion, embedding, vector size).

    The same .env values as every other demo: endpoint, key (or Entra ID sign-in), deployment names, API version.
    """
    endpoint = env("AZURE_OPENAI_ENDPOINT")
    if not endpoint:
        sys.exit("\nAZURE_OPENAI_ENDPOINT is missing in .env (see 00_Start_Here/03_Azure_Setup_Step_by_Step.md, Part D)\n")
    chat_dep = env("AZURE_OPENAI_CHAT_DEPLOYMENT") or env("AZURE_OPENAI_MODEL", "gpt-5-mini")
    embed_dep = env("AZURE_OPENAI_EMBEDDING_DEPLOYMENT", "text-embedding-3-small")
    dim = int(env("AZURE_OPENAI_EMBEDDING_DIM", "1536"))           # text-embedding-3-small: 1536 numbers
    # Same rule as common/config.py: an api-version older than 2024-12-01 lacks what gpt-5-mini needs.
    api_version = env("AZURE_OPENAI_API_VERSION", "2025-04-01-preview")
    if env("AZURE_OPENAI_API_VERSION_AUTO", "on").lower() != "off" and api_version[:10] < "2024-12-01":
        api_version = "2025-04-01-preview"
    if api_version.lower() == "v1" or "/openai/v1" in endpoint:     # the newer /openai/v1/ endpoint, no api-version
        base = endpoint.rstrip("/").split("/openai")[0] + "/openai/v1"
        common = {"model_provider": "openai", "api_base": base,
                  "retry": {"type": "exponential_backoff", "max_retries": 8, "base_delay": 5.0, "max_delay": 60.0}}
    else:
        common = {"model_provider": "azure", "api_base": endpoint.rstrip("/"), "api_version": api_version,
                  "retry": {"type": "exponential_backoff", "max_retries": 8, "base_delay": 5.0, "max_delay": 60.0}}
    if env("AZURE_AUTH_MODE", "key").lower() == "entra":
        common["auth_method"] = "azure_managed_identity"           # az login (DefaultAzureCredential), no key
    else:
        key = env("AZURE_OPENAI_API_KEY")
        if not key:
            sys.exit("\nAZURE_OPENAI_API_KEY is missing in .env (or set AZURE_AUTH_MODE=entra after 'az login')\n")
        os.environ["GRAPHRAG_API_KEY"] = key      # in memory only; settings.yaml refers to ${GRAPHRAG_API_KEY}
        common["api_key"] = "${GRAPHRAG_API_KEY}"
    # 'model' is the model family (used for token counting); 'azure_deployment_name' is what is called.
    completion = {**common, "model": env("GRAPHRAG_CHAT_MODEL", chat_dep), "azure_deployment_name": chat_dep}
    embedding = {**common, "model": env("GRAPHRAG_EMBEDDING_MODEL", embed_dep), "azure_deployment_name": embed_dep}
    if common["model_provider"] == "openai":         # v1: 'model' is the deployment name itself
        completion = {**common, "model": chat_dep}
        embedding = {**common, "model": embed_dep}
    # A request that hangs (no answer, no error) would stall the whole index build: give each call 120 s, after
    # which the retry policy above tries again.
    completion["call_args"] = {"timeout": 120}
    embedding["call_args"] = {"timeout": 120}
    rpm = int(env("LLM_MAX_RPM", "0") or 0)          # optional: match your deployment's requests-per-minute quota
    if rpm:
        completion["rate_limit"] = {"type": "sliding_window", "period_in_seconds": 60, "requests_per_period": rpm}
    return completion, embedding, dim


def prepare_workspace():
    """graphrag init, then adjust settings.yaml for our models, rate limits and documents."""
    from graphrag.cli.initialize import initialize_project_at
    completion, embedding, dim = model_settings()
    if WORK.exists():
        shutil.rmtree(WORK)
    initialize_project_at(WORK, force=True, model=completion["model"], embedding_model=embedding["model"])
    (WORK / ".env").write_text("# The key is passed in memory by demo11_ms_graphrag.py; nothing is stored here.\n")
    for f in sorted((ROOT / "data" / "source_md").glob("*.md")):
        if not any(x in f.name for x in EXCLUDE):
            text = f.read_text(encoding="utf-8").replace("---page---", "")
            (WORK / "input" / f"{f.stem}.txt").write_text(text, encoding="utf-8")
    cfg = yaml.safe_load((WORK / "settings.yaml").read_text(encoding="utf-8"))
    cid, eid = next(iter(cfg["completion_models"])), next(iter(cfg["embedding_models"]))
    cfg["completion_models"][cid] = completion
    cfg["embedding_models"][eid] = embedding
    cfg["concurrent_requests"] = 4                                   # be gentle with the lab quota
    cfg["vector_store"]["vector_size"] = dim
    cfg["chunking"]["size"] = 800
    cfg["extract_graph"]["entity_types"] = ["company", "person", "bank", "project", "rating agency"]
    cfg["extract_graph"]["max_gleanings"] = 0                        # no second pass: fewer calls
    (WORK / "settings.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")
    n = len(list((WORK / "input").glob("*.txt")))
    print(f"Workspace ready: {WORK.relative_to(ROOT)}  ({n} documents in input/; open settings.yaml and prompts/)")


def build(method: str):
    from graphrag.api import build_index
    from graphrag.config.load_config import load_config
    config = load_config(root_dir=WORK)
    pace = f"paced at {env('LLM_MAX_RPM')} per minute" if env("LLM_MAX_RPM") else "retried with back-off on 429"
    print(f"\nINDEXING with method '{method}' (model calls are {pace}) ...")
    t0 = time.perf_counter()
    results = asyncio.run(build_index(config=config, method=method))
    failed = [r for r in results if r.error]
    for r in results:
        print(f"   {'FAILED ' if r.error else 'done   '} {r.workflow}" + (f": {r.error}" if r.error else ""))
    print(f"   indexing took {time.perf_counter() - t0:.0f} s")
    if failed:
        sys.exit("\nIndexing failed; see runs/graphrag/logs/ for details.")


def load_tables():
    import pandas as pd
    out = WORK / "output"
    names = ["entities", "relationships", "communities", "community_reports", "text_units"]
    return {n: pd.read_parquet(out / f"{n}.parquet") for n in names if (out / f"{n}.parquet").exists()}


def show_index(t):
    print("\nWHAT THE INDEX CONTAINS (runs/graphrag/output/*.parquet)")
    for n, df in t.items():
        print(f"   {n:18} {len(df):4} rows")
    if "entities" in t and len(t["entities"]):
        e = t["entities"].sort_values("degree", ascending=False) if "degree" in t["entities"] else t["entities"]
        print("   most connected entities: " + ", ".join(str(x) for x in e["title"].head(8)))
    if "community_reports" in t and len(t["community_reports"]):
        r = t["community_reports"].iloc[0]
        print(f"   a community report: \"{r['title']}\"\n      {str(r['summary'])[:300]}...")


def ask(t, question: str, mode: str) -> str:
    from graphrag import api
    from graphrag.config.load_config import load_config
    config = load_config(root_dir=WORK)
    if mode == "local":
        resp, _ = asyncio.run(api.local_search(
            config=config, entities=t["entities"], communities=t["communities"],
            community_reports=t["community_reports"], text_units=t["text_units"],
            relationships=t["relationships"], covariates=None, community_level=2,
            response_type="A short paragraph with the companies, lenders and amounts", query=question))
    else:
        resp, _ = asyncio.run(api.global_search(
            config=config, entities=t["entities"], communities=t["communities"],
            community_reports=t["community_reports"], community_level=2, dynamic_community_selection=False,
            response_type="Five bullet points", query=question))
    return str(resp)


if __name__ == "__main__":
    if not args.skip_index or not (WORK / "output" / "entities.parquet").exists():
        prepare_workspace()
        build(args.method)
    else:
        model_settings()
    tables = load_tables()
    show_index(tables)
    qs = [(q, "local") for q in args.question] if args.question else [(LOCAL_Q, "local"), (GLOBAL_Q, "global")]
    for q, mode in qs:
        print(f"\n{mode.upper()} SEARCH: {q}")
        t0 = time.perf_counter()
        print("   " + ask(tables, q, mode).replace("\n", "\n   "))
        print(f"   ({time.perf_counter() - t0:.0f} s)")
    print("\nWhat to notice:")
    print("  - With --method fast the 'entities' are noun phrases (LIMITED, FY2026, MARCH ...): cheap but noisy.")
    print("    --method standard asks the model for real entities and relationships; compare the two entity lists.")
    print("  - Local search follows the graph from the entities in the question (compare Module 3 demo 5 and Neo4j).")
    print("  - Global search reads the community REPORTS, so it can summarise the whole collection: plain top-k")
    print("    retrieval cannot answer 'main risks across all companies' because no single chunk contains it.")
    print("  - The price: indexing makes many model calls, and the reports must be rebuilt when documents change.")
    print("  - Answers cite report and entity numbers, not pages: check them against the filings before use.")
