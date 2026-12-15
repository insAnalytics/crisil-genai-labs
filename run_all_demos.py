"""Trainer smoke test: run every demo once, in course order, and report PASS / FAIL.

Run this on the lab the day before the course, after Lab 0 passes:
    uv run python run_all_demos.py        (all modules: about 900 model calls; measured on 14 Dec
                                           2026: USD 0.22 through the gateway, well under USD 1 in all, about
                                           30 minutes (depends on your deployment's quota; keep the laptop awake). The first run of 3.8/3.11 also builds their
                                           own environments (Docling downloads about 1-2 GB of models))
    uv run python run_all_demos.py --lean (skip the two own-environment demos, 3.8 and 3.11)
    uv run python run_all_demos.py --from m5     (start from a module)
    uv run python run_all_demos.py --only m3     (one module)

It answers interactive prompts automatically (approvals are given or refused by flags) and starts
and stops the Module 8 API itself (port 8000; demo 8.3 starts its own platform on 8020 and t3's A2A agent on 8010). Full output of each demo is saved to runs/smoke/<name>.log.
"""
import argparse
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PY = sys.executable
sys.path.insert(0, str(ROOT))
from common.cli import own_env, script_cmd  # noqa: E402  (own-environment demos start with `uv run --script`)
LOGS = ROOT / "runs" / "smoke"

DEMOS = [
    ("lab0", ["lab00_setup/check_setup.py"]),
    ("m1", ["m1_architecture/demo1_platform_registry.py"]),
    ("m1", ["m1_architecture/demo2_c4_drawio.py"]),
    ("m2", ["m2_models/demo1_first_call_and_tokens.py"]),
    ("m2", ["m2_models/demo2_structured_extraction.py"]),
    ("m2", ["m2_models/demo3_benchmark_scorecard.py"]),
    ("m2", ["m2_models/demo4_gateway_fallback.py"]),
    ("m2", ["m2_models/demo5_long_context_vs_retrieval.py"]),
    ("m2", ["m2_models/demo6_pydantic_validators.py"]),
    ("m2", ["m2_models/demo7_cascade_router.py"]),
    ("m3", ["m3_rag/demo1_ingest.py"]),
    ("m3", ["m3_rag/demo2_search_compare.py"]),
    ("m3", ["m3_rag/demo3_rag_with_citations.py"]),
    ("m3", ["m3_rag/demo4_build_knowledge_graph.py"]),
    ("m3", ["m3_rag/demo5_graphrag.py"]),
    ("m3", ["m3_rag/demo5_graphrag.py", "--global"]),
    ("m3", ["m3_rag/demo6_agentic_rag.py"]),
    ("m3", ["m3_rag/demo7_compare_pipelines.py"]),
    ("m3", ["m3_rag/demo8_docling_parse.py"]),
    ("m3", ["m3_rag/demo9_llamaindex_rag.py"]),
    ("m3", ["m3_rag/demo10_neo4j_graph.py"]),
    ("m3", ["m3_rag/demo11_ms_graphrag.py"]),
    ("m4", ["m4_agents/demo1_agent_loop_from_scratch.py"]),
    ("m4", ["m4_agents/demo2_maf_agent.py"]),
    ("m4", ["m4_agents/demo3_mcp_client.py"]),
    ("m4", ["m4_agents/demo4_credit_memo_workflow.py", "--company", "Aranya Steel", "--decision", "approve",
            "--comments", "smoke test"]),
    ("m4", ["m4_agents/demo5_maf_sequential_workflow.py"]),
    ("m4", ["m4_agents/demo6_early_warning_agent.py", "--reset"]),
    ("m4", ["m4_agents/demo7_maf_approval_workflow.py", "--auto-approve"]),
    ("m4", ["m4_agents/demo8_maf_orchestrations.py", "--pattern", "concurrent"]),
    ("m4", ["m4_agents/demo9_a2a_agents.py", "--direct"]),
    ("m5", ["m5_eval/demo1_rag_eval.py"]),
    ("m5", ["m5_eval/demo2_agent_trajectory_eval.py"]),
    ("m5", ["m5_eval/demo3_kg_extraction_eval.py"]),
    ("m5", ["m5_eval/demo4_regression_gate.py"]),
    ("m5", ["m5_eval/demo5_ragas_eval.py"]),
    ("m5", ["m5_eval/demo6_langfuse_eval.py", "--prefix", "smoke"]),
    ("m5", ["m5_eval/demo7_azure_ai_evaluation.py"]),
    ("m6", ["m6_security/demo1_prompt_injection_redteam.py"]),
    ("m6", ["m6_security/demo2_guardrails_pii.py"]),
    ("m6", ["m6_security/demo3_policy_and_audit.py", "--auto"]),
    ("m6", ["m6_security/demo5_nemo_guardrails.py"]),
    ("m7", ["m7_ops/demo1_trace_dashboard.py"]),
    ("m7", ["m7_ops/demo2_caching.py"]),
    ("m7", ["m7_ops/demo3_load_test.py"]),
    ("m7", ["m7_ops/demo4_slo_check.py"]),
    ("m7", ["m7_ops/demo5_opentelemetry.py"]),
    ("m7", ["m7_ops/demo6_langfuse.py"]),
    ("m7", ["m7_ops/demo7_trace_maf_agent.py"]),
    ("m8", ["m8_platform/demo1_use_the_sdk.py"]),
    ("m8", ["m8_platform/demo2_release_check.py"]),
    # starts its own platform (port 8020) and t3's A2A agent (port 8010) with demo keys, and stops them
    ("m8", ["m8_platform/demo3_multi_team_platform.py"]),
    ("m8", ["m8_platform/new_capability.py", "--team", "t3", "--name", "sector-brief", "--out", "runs/smoke_capability",
            "--force"]),
]
# Exit code 1 is the expected outcome for the release gate when quality is below threshold.
INFORMATIONAL = {"m5_eval/demo4_regression_gate.py"}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--from", dest="start", default=None)
    p.add_argument("--only", default=None)
    p.add_argument("--lean", action="store_true",
                   help="skip the demos with their own environment (3.8 Docling, 3.11 Microsoft GraphRAG)")
    a = p.parse_args()
    LOGS.mkdir(parents=True, exist_ok=True)
    order = list(dict.fromkeys(m for m, _ in DEMOS))
    selected = [(m, cmd) for m, cmd in DEMOS
                if (not a.only or m == a.only) and (not a.start or order.index(m) >= order.index(a.start))
                and not (a.lean and own_env(cmd[0]))]
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    api = None
    results = []
    for module, cmd in selected:
        if module == "m8" and api is None:
            api = subprocess.Popen([PY, "-m", "uvicorn", "m8_platform.service.app:app", "--port", "8000"],
                                   cwd=ROOT, env={**env, "LLM_LOG": "off"},
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            time.sleep(8)
        name = Path(cmd[0]).stem + ("_" + cmd[1].strip("-") if len(cmd) > 1 and cmd[1].startswith("--") else "")
        t0 = time.perf_counter()
        # Own process group, so a timeout also stops the children (uv starts the demo as a child process).
        proc = subprocess.Popen(script_cmd(cmd[0], cmd[1:]), cwd=ROOT, env=env, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
                                stdin=subprocess.DEVNULL, start_new_session=True)
        try:
            stdout, stderr = proc.communicate(timeout=900)
            code, out = proc.returncode, stdout + "\n--- stderr ---\n" + stderr
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.communicate()
            code, out = -1, "TIMEOUT after 900s"
        secs = time.perf_counter() - t0
        (LOGS / f"{module}_{name}.log").write_text(out, encoding="utf-8")
        status = "PASS" if code == 0 else ("INFO" if cmd[0] in INFORMATIONAL and code == 1 else "FAIL")
        results.append((module, " ".join(cmd), status, secs))
        print(f"{status:4s}  {module:4s} {' '.join(cmd)[:70]:70s} {secs:6.1f}s", flush=True)
        if status == "FAIL":
            tail = [ln for ln in out.splitlines() if ln.strip()][-4:]
            for ln in tail:
                print("        " + ln[:150])
    if api:
        api.terminate()
    failed = [r for r in results if r[2] == "FAIL"]
    print(f"\n{len(results) - len(failed)}/{len(results)} demos ran without errors. Logs: {LOGS}")
    print("Then: python m7_ops/demo1_trace_dashboard.py  for the cost of this run, and compare with the Azure portal.")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
