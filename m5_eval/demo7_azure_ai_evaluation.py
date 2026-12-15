"""MODULE 5 - Demo 7: Microsoft's evaluators (Azure AI Evaluation SDK) on the same RAG answers and agent runs.

Demos 5 and 6 used open-source tools (RAGAS, Langfuse). The azure-ai-evaluation package is Microsoft's
library of judges, the same ones behind the Evaluations page in Azure AI Foundry. It runs on your laptop
and uses YOUR Azure OpenAI deployment as the judge.

Part A  RAG quality, batch mode with evaluate() over a JSONL file (one row per golden question):
          groundedness   is every claim in the answer supported by the retrieved passages?   (1-5)
          relevance      does the answer address the question?                                 (1-5)
          completeness   does the answer contain what the reference answer contains?          (1-5)
          f1             word overlap with the reference answer (no model call)               (0-1)
Part B  Agent quality, one call per case (the evaluators are plain Python callables):
          tool_call_accuracy  were the right tools called, with sensible arguments?           (1-5)
          intent_resolution   did the final answer resolve what the user asked?               (1-5)
        The agent is our own harness (Module 4 demo 1): any agent works if you can list its tool calls.

Each 1-5 judge also returns pass/fail against a threshold (3 by default) and a written REASON: read them.
The judge calls go from the SDK straight to Azure OpenAI (not through our gateway), so they are not in
runs/traces.jsonl; the token counts the SDK reports are added up at the end.

Optional: set AZURE_AI_PROJECT in .env to your Foundry project URL
(https://<resource>.services.ai.azure.com/api/projects/<project>) and run 'az login': the batch results are
then uploaded and appear in the Foundry portal under Evaluations. Without it, everything stays local.

Run:  python m5_eval/demo7_azure_ai_evaluation.py                    (4 questions + 3 agent cases: ~30 judge calls)
      python m5_eval/demo7_azure_ai_evaluation.py --ids Q01,Q05,Q09 --skip-agent
Results: runs/eval/azure_eval_data.jsonl (input), runs/eval/azure_eval_results.json (scores and reasons)
"""
import argparse
import contextlib
import io
import json
import logging
import os
import sys
import time
import warnings
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
warnings.filterwarnings("ignore")
os.environ.setdefault("PF_LOGGING_LEVEL", "WARNING")    # the SDK's batch runner logs every line at INFO
for name in ("azure", "promptflow", "httpx", "azure.ai.evaluation", "execution", "execution.bulk"):
    logging.getLogger(name).setLevel(logging.ERROR)

from azure.ai.evaluation import (AzureOpenAIModelConfiguration, F1ScoreEvaluator, GroundednessEvaluator,
                                 IntentResolutionEvaluator, RelevanceEvaluator, ResponseCompletenessEvaluator,
                                 ToolCallAccuracyEvaluator, evaluate)

from common.config import get_settings
from common.evaluation import load_golden
from common.llm import get_gateway
from common.rag import answer
from common.tools import READ_ONLY_TOOLS, schemas
from m4_agents.harness import run_agent

p = argparse.ArgumentParser()
p.add_argument("--ids", default="Q01,Q02,Q07,Q14", help="golden questions for Part A")
p.add_argument("--cases", default="T1,T2,T3", help="agent cases for Part B (m5_eval/agent_cases.json)")
p.add_argument("--k", type=int, default=4, help="passages retrieved per question")
p.add_argument("--skip-agent", action="store_true")
args = p.parse_args()

S = get_settings()
OUT = S.runs_dir / "eval"
OUT.mkdir(parents=True, exist_ok=True)


# gpt-5-mini is a reasoning model: the evaluators then send max_completion_tokens and no custom temperature.
REASONING = {"is_reasoning_model": True} if S.is_reasoning() else {}


def bounded(evaluator, seconds: int = 90):
    """Cap each judge call. The SDK's default is 600 s per request, so one request that never answers stalled a
    whole run for 10 minutes (seen once in testing). A timed-out call is retried by the SDK itself.
    _LLM_CALL_TIMEOUT is the SDK's own (private) setting, read on every call; harmless if a version lacks it."""
    if hasattr(evaluator, "_LLM_CALL_TIMEOUT"):
        evaluator._LLM_CALL_TIMEOUT = seconds
    return evaluator


def judge_config() -> AzureOpenAIModelConfiguration:
    """The judge is your own chat deployment, from the same .env values as the gateway."""
    if S.use_v1:      # AZURE_OPENAI_API_VERSION=v1: OpenAI-style config on https://<resource>/openai/v1/ (key auth)
        from azure.ai.evaluation import OpenAIModelConfiguration
        return OpenAIModelConfiguration(type="openai", base_url=S.v1_url(S.endpoint), api_key=S.api_key,
                                        model=S.chat_deployment)
    cfg = AzureOpenAIModelConfiguration(azure_endpoint=S.endpoint, azure_deployment=S.chat_deployment,
                                        api_version=S.effective_api_version)
    if S.auth_mode == "entra":
        from azure.identity import DefaultAzureCredential
        cfg["credential"] = DefaultAzureCredential()       # az login; no key in the code
    else:
        cfg["api_key"] = S.api_key
    return cfg


def num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def tokens_in(d: dict) -> tuple[int, int]:
    """Add up the judge tokens the SDK reports with each score (in the *_properties dict of each result)."""
    pin = pout = 0
    for v in d.values():
        if isinstance(v, dict):
            pin += int(num(v.get("prompt_tokens")) or 0)
            pout += int(num(v.get("completion_tokens")) or 0)
    return pin, pout


judge = judge_config()
t0, tok_in, tok_out = time.perf_counter(), 0, 0

# ------------------------------------------------------------------ Part A: RAG answers, batch evaluate()
ids = [x.strip() for x in args.ids.split(",")]
golden = [g for g in load_golden() if g["id"] in ids and g.get("reference")]
print(f"\nPART A  RAG quality: {len(golden)} golden questions, k={args.k}. Answering with our RAG pipeline ...")
data_file = OUT / "azure_eval_data.jsonl"
with open(data_file, "w", encoding="utf-8") as f:
    for g in golden:
        out = answer(g["question"], role=g.get("role", "analyst"), k=args.k)
        context = "\n\n".join(f"[{h['chunk'].doc_id} p.{h['chunk'].page}] {h['chunk'].text}" for h in out["hits"])
        f.write(json.dumps({"id": g["id"], "query": g["question"], "response": out["answer"],
                            "context": context, "ground_truth": g["reference"]}, ensure_ascii=False) + "\n")
print(f"Wrote {data_file.relative_to(S.root)} (open it: this is exactly what the judges see)")

evaluators = {
    "groundedness": bounded(GroundednessEvaluator(judge, **REASONING)),
    "relevance": bounded(RelevanceEvaluator(judge, **REASONING)),
    "completeness": bounded(ResponseCompletenessEvaluator(judge, **REASONING)),
    "f1": F1ScoreEvaluator(),
}
# Which data column feeds which evaluator input (${data.<column>})
mapping = {
    "groundedness": {"query": "${data.query}", "response": "${data.response}", "context": "${data.context}"},
    "relevance": {"query": "${data.query}", "response": "${data.response}"},
    "completeness": {"response": "${data.response}", "ground_truth": "${data.ground_truth}"},
    "f1": {"response": "${data.response}", "ground_truth": "${data.ground_truth}"},
}
project = (os.getenv("AZURE_AI_PROJECT") or "").strip()
project = project if project and "<" not in project else None
print(f"Judging with evaluate() ({'results will be uploaded to your Foundry project' if project else 'local only'}) ...")
# The SDK prints a long run summary and progress lines: keep the table readable (errors still show in the rows)
with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
    result = evaluate(data=str(data_file), evaluators=evaluators,
                      evaluator_config={k: {"column_mapping": v} for k, v in mapping.items()},
                      evaluation_name=f"crisil-rag-{S.team}", azure_ai_project=project,
                      output_path=str(OUT / "azure_eval_results.json"))

METRICS = [("groundedness", "groundedness"), ("relevance", "relevance"),
           ("completeness", "response_completeness"), ("f1", "f1_score")]


def cell(row, ev, key):
    return row.get(f"outputs.{ev}.{key}")


print(f"\n{'id':5}" + "".join(f"{ev:>14}" for ev, _ in METRICS) + "   pass/fail (threshold 3)")
for row in result["rows"]:
    tok = tokens_in(row)
    tok_in, tok_out = tok_in + tok[0], tok_out + tok[1]
    vals = [num(cell(row, ev, key)) for ev, key in METRICS]
    verdicts = " ".join(f"{ev[:5]}={cell(row, ev, key + '_result') or '-'}" for ev, key in METRICS[:3])
    print(f"{row.get('inputs.id', '?'):5}" + "".join(f"{v:14.2f}" if v is not None else f"{'error':>14}" for v in vals)
          + f"   {verdicts}")
means = {ev: num(result["metrics"].get(f"{ev}.{key}")) for ev, key in METRICS}
print("mean " + "".join(f"{v:14.2f}" if v is not None else f"{'-':>14}" for v in means.values()))
if project and result.get("studio_url"):
    print(f"Open in Foundry: {result['studio_url']}")

# One reason, so learners read what the judge wrote
first = result["rows"][0] if result["rows"] else {}
reason = cell(first, "groundedness", "groundedness_reason")
if reason:
    print(f"\nThe judge's reason for {first.get('inputs.id')} groundedness:\n  {str(reason)[:400]}")

# ------------------------------------------------------------------ Part B: agent runs, evaluators called directly
agent_rows = []
if not args.skip_agent:
    cases = json.loads((S.root / "m5_eval" / "agent_cases.json").read_text(encoding="utf-8"))["cases"]
    chosen = [c for c in cases if c["id"] in [x.strip() for x in args.cases.split(",")]]
    tool_defs =[{"name": t["function"]["name"], "description": t["function"]["description"],
                  "parameters": t["function"]["parameters"]} for t in schemas(READ_ONLY_TOOLS)]
    tca = bounded(ToolCallAccuracyEvaluator(judge, **REASONING))
    intent = bounded(IntentResolutionEvaluator(judge, **REASONING))
    print(f"\nPART B  Agent quality: {len(chosen)} cases from m5_eval/agent_cases.json (our harness, read-only tools)")
    for c in chosen:
        run = run_agent(c["task"], max_steps=c.get("max_steps", 6), verbose=False)
        calls = [{"type": "tool_call", "tool_call_id": f"call_{i}", "name": tc["tool"],
                  "arguments": json.loads(tc["args"] or "{}")} for i, tc in enumerate(run["tool_calls"])]
        r1 = tca(query=c["task"], tool_calls=calls, tool_definitions=tool_defs) if calls else \
            {"tool_call_accuracy": None, "tool_call_accuracy_reason": "the agent called no tools"}
        r2 = intent(query=c["task"], response=run["answer"])
        for r in (r1, r2):
            tok = tokens_in(r)
            tok_in, tok_out = tok_in + tok[0], tok_out + tok[1]
        expected_ok = all(t in [x["name"] for x in calls] for t in c.get("expected_tools", []))
        agent_rows.append({"id": c["id"], "tools": [x["name"] for x in calls], "expected_tools_called": expected_ok,
                           "tool_call_accuracy": num(r1.get("tool_call_accuracy")),
                           "tool_call_accuracy_reason": r1.get("tool_call_accuracy_reason"),
                           "intent_resolution": num(r2.get("intent_resolution")),
                           "intent_resolution_reason": r2.get("intent_resolution_reason")})
    print(f"\n{'id':4} {'tools called':44} {'expected?':>9} {'tool acc':>9} {'intent':>7}")
    for r in agent_rows:
        ta, ir = r["tool_call_accuracy"], r["intent_resolution"]
        print(f"{r['id']:4} {', '.join(r['tools'])[:44]:44} {('yes' if r['expected_tools_called'] else 'NO'):>9} "
              f"{(f'{ta:.0f}' if ta is not None else '-'):>9} {(f'{ir:.0f}' if ir is not None else '-'):>7}")
    if agent_rows and agent_rows[0].get("tool_call_accuracy_reason"):
        print(f"\nThe judge's reason for {agent_rows[0]['id']} tool calls:\n  {str(agent_rows[0]['tool_call_accuracy_reason'])[:400]}")

# ------------------------------------------------------------------ cost and save
gw = get_gateway()
cost = gw.cost_usd(S.chat_deployment, tok_in, tok_out)
print(f"\nJudge tokens reported by the SDK: {tok_in:,} in + {tok_out:,} out = USD {cost:.4f} "
      f"(Rs {cost * S.usd_to_inr:.2f}), {time.perf_counter() - t0:.0f} s in total")
summary = {"rag_means": means, "rag_rows": [{k: v for k, v in r.items() if not k.endswith("_reason")}
                                           for r in result["rows"]], "agent_rows": agent_rows}
(OUT / "azure_eval_summary.json").write_text(json.dumps(summary, indent=2, default=str), encoding="utf-8")
print("Saved runs/eval/azure_eval_results.json (full, with reasons) and runs/eval/azure_eval_summary.json")
print("\nWhat to notice:")
print("  - groundedness here and RAGAS faithfulness (demo 5) measure the same idea with different prompts and")
print("    scales (1-5 vs 0-1). Where they disagree, read both reasons and the answer yourself.")
print("  - completeness and f1 both compare with the reference answer: f1 counts shared words (cheap, crude),")
print("    the judge reads for meaning. Keep a cheap metric in CI and a judge for the release decision.")
print("  - Part B scores a TRAJECTORY, not only an answer: compare with demo 2's rule-based checks.")
