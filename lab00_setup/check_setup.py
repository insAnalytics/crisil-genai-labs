"""LAB 0 - Check that everything is ready.

Run from the repository folder:
    python lab00_setup/check_setup.py

It checks: Python version, packages, .env values, a chat call, an embedding call,
the optional fallback endpoint, and that traces are written. Each check prints PASS or FAIL
with a hint. Finish with all PASS before Day 1.
"""
import importlib
import importlib.util
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

RESULTS = []


def check(name, fn, hint=""):
    try:
        detail = fn()
        RESULTS.append((name, True))
        print(f"PASS  {name}" + (f"  ->  {detail}" if detail else ""))
    except SystemExit:
        RESULTS.append((name, False))
        print(f"FAIL  {name}\n      hint: {hint}")
    except Exception as e:
        RESULTS.append((name, False))
        print(f"FAIL  {name}: {type(e).__name__}: {str(e)[:300]}\n      hint: {hint}")


def python_version():
    v = sys.version_info
    assert v >= (3, 10), f"Python {v.major}.{v.minor} found; 3.10 or newer is needed"
    return f"Python {v.major}.{v.minor}.{v.micro}"


def packages():
    names = ["openai", "dotenv", "pydantic", "numpy", "rank_bm25", "pdfplumber", "networkx",
             "fastapi", "uvicorn", "mcp", "agent_framework"]
    missing = []
    for n in names:
        try:
            importlib.import_module(n)
        except ImportError:
            missing.append(n)
    assert not missing, f"missing: {missing}"
    return f"{len(names)} packages found"


def tool_packages():
    """The tools taught in Modules 3-7 (found without importing them, to keep this check fast)."""
    names = ["llama_index.core", "neo4j", "agent_framework_orchestrations", "ragas",
             "nemoguardrails", "langfuse", "opentelemetry.sdk", "opentelemetry.instrumentation.openai_v2",
             "azure.ai.evaluation", "azure.monitor.opentelemetry.exporter"]
    missing = []
    for n in names:
        try:
            if importlib.util.find_spec(n) is None:
                missing.append(n)
        except ModuleNotFoundError:
            missing.append(n)
    assert not missing, f"missing: {missing}"
    return f"{len(names)} tool packages found (LlamaIndex, Neo4j, MAF orchestrations, RAGAS, NeMo, Langfuse, OTel, Azure AI Evaluation)"


def uv_available():
    """The Docling (3.8) and Microsoft GraphRAG (3.11) demos run in their own environment, built by uv."""
    import shutil
    uv = shutil.which("uv")
    return f"uv found ({uv})" if uv else "uv not found: fine for most demos; only 3.8 and 3.11 need it"


def env_file():
    from common.config import ROOT, get_settings
    assert (ROOT / ".env").exists(), "no .env file in the repository folder"
    problems = get_settings().check()
    assert not problems, "; ".join(problems)
    s = get_settings()
    kind = "reasoning model: temperature fixed at 1" if s.is_reasoning() else "chat model"
    note = f"  api-version {s.api_version} -> {s.effective_api_version}" if s.api_version_replaced else ""
    return (f"endpoint={s.endpoint}  chat={s.chat_deployment} ({kind})  embedding={s.embed_deployment}{note}")


def chat_call():
    from common.llm import get_gateway
    gw = get_gateway()
    t0 = time.perf_counter()
    reply = gw.text("Reply with exactly: READY", task="classification", max_tokens=5)
    assert reply.strip(), "empty reply"
    rt = gw.last.get("reasoning_tokens")
    extra = f", {rt} reasoning tokens" if rt else ""
    return f"model said {reply.strip()!r} in {time.perf_counter() - t0:.1f}s{extra}"


def embedding_call():
    from common.llm import get_gateway
    v = get_gateway().embed(["credit rating rationale"])[0]
    assert len(v) > 100, f"unexpected vector length {len(v)}"
    return f"vector of {len(v)} numbers"


def secondary():
    from common.config import get_settings
    from common.llm import Gateway
    if not get_settings().has_secondary:
        return "not configured (optional - fallback demo will use the primary only)"
    gw = Gateway(simulate_down={"primary"})
    gw.text("Reply with exactly: OK", max_tokens=5)
    return f"secondary answered via {gw.last['endpoint']}"


def traces():
    from common.tracing import read_traces, trace_file
    rows = read_traces("llm")
    assert rows, "no model calls logged"
    return f"{len(rows)} model calls logged in {trace_file()}"


if __name__ == "__main__":
    print("\n=== Lab 0: environment check ===\n")
    check("Python version", python_version, "Install Python 3.11 from python.org (tick 'Add to PATH').")
    check("Python packages", packages, "Run: uv sync   (or activate .venv, then: pip install -r requirements.txt -r requirements-tools.txt)")
    check("Tool packages", tool_packages, "Run: uv sync   (or: pip install -r requirements-tools.txt)")
    check("uv", uv_available, "Install uv: https://docs.astral.sh/uv/getting-started/installation/")
    check(".env file", env_file, "Copy .env.example to .env and fill in endpoint, key and deployment names.")
    check("Chat model call", chat_call,
          "401 = wrong key; 404 = wrong deployment name (AZURE_OPENAI_MODEL) or endpoint; 400 api version = set "
          "AZURE_OPENAI_API_VERSION=2025-04-01-preview; 429 = quota; connection error = proxy/firewall.")
    check("Embedding model call", embedding_call,
          "Check AZURE_OPENAI_EMBEDDING_DEPLOYMENT matches the deployment name in Foundry.")
    check("Fallback endpoint (optional)", secondary, "Check the AZURE_OPENAI_SECONDARY_* values.")
    check("Trace file", traces, "The runs/ folder must be writable.")
    ok = sum(1 for _, passed in RESULTS if passed)
    print(f"\n{ok}/{len(RESULTS)} checks passed.")
    if ok == len(RESULTS):
        print("You are ready. Now open the Azure portal and find these calls under Monitoring > Metrics")
        print("(see 00_Start_Here/05_Viewing_Usage_and_Cost_in_Azure.md). Metrics can take 1-5 minutes to appear.")
    sys.exit(0 if ok == len(RESULTS) else 1)
