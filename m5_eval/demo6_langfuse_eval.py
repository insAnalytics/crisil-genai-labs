"""MODULE 5 - Demo 6: run the golden-set evaluation as a Langfuse experiment.

Langfuse is open source (MIT licence): run it yourself with Docker, or use Langfuse Cloud. For evaluation it keeps:
  dataset      the golden questions, each with the analyst's reference answer and key facts
  experiment   one run of the RAG assistant over the dataset. Every answer is a trace (retrieval, then the
               model call with model name, tokens and cost) and the scores are attached to it
  comparison   two runs side by side (for example k=4 against k=2), question by question

The evaluators are small Python functions. Each returns a Langfuse Evaluation, which is a named score:
  key_facts          share of the analyst's key facts found in the answer (0 to 1)
  correct_refusal    1 if the assistant declined exactly when it should have, else 0
  has_citation       1 if an answer that needs sources cites at least one page, else 0
  judge_correctness  1-5, and judge_faithfulness 1-5: an LLM judge (through the gateway), only with --judge
A run-level evaluator adds pass_rate: the share of questions with every key fact, or with a correct refusal.
Module 7 demo 6 sends live traces to the same Langfuse, so evaluation and monitoring live in one place.

Three modes, chosen from .env (common/langfuse_setup.py, the same as Module 7 demo 6):
  local        no LANGFUSE_PUBLIC_KEY / LANGFUSE_SECRET_KEY. The dataset stays in memory, the same task and the
               same evaluators run here, and the observations are printed. Nothing is sent anywhere except the
               model calls to Azure OpenAI. Use this mode for confidential documents.
  self-hosted  keys + LANGFUSE_BASE_URL=http://localhost:3000 (Langfuse in Docker on your laptop) or the URL of
               the trainer's shared server. Set-up: 00_Start_Here/08_Tools_Deployment_and_Docker.md
  cloud        keys only (https://cloud.langfuse.com)
In the two server modes the dataset crisil-golden-<team> is created in Langfuse (once), the run is stored as an
experiment on it, and each item links to its trace and its scores. Open the link the demo prints.

Results are also saved to runs/eval/langfuse_eval_<prefix>.json. If an earlier run is there (the most recent
other run, or the one named with --baseline), the demo prints the two side by side: pass rate, scores, tokens,
cost, and each question.

Run:  python m5_eval/demo6_langfuse_eval.py                          (k=4, saved as prefix k4)
      python m5_eval/demo6_langfuse_eval.py --k 2 --prefix k2        (a worse configuration, compared with k4)
      python m5_eval/demo6_langfuse_eval.py --ids Q01,Q15 --judge    (add LLM-judge scores: 1 extra model call per question)
      python m5_eval/demo6_langfuse_eval.py --k 6 --prefix k6 --baseline k4   (compare with a run you name)
"""
import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from langfuse import Evaluation, observe
from langfuse.api import NotFoundError
from langfuse.experiment import ExperimentItemResult

from common.config import get_settings
from common.evaluation import is_refusal, key_fact_coverage, llm_judge, load_golden
from common.langfuse_setup import start_langfuse
from common.llm import get_gateway
from common.rag import format_sources, generate, get_index
from common.tracing import read_traces

p = argparse.ArgumentParser()
p.add_argument("--ids", default="Q01,Q02,Q04,Q08,Q13,Q15,Q17", help="golden questions to use (comma-separated)")
p.add_argument("--k", type=int, default=4, help="passages retrieved per question")
p.add_argument("--prefix", default=None, help="name of this run (default: k<k>); used in Langfuse and the results file")
p.add_argument("--judge", action="store_true", help="also score with an LLM judge (more model calls)")
p.add_argument("--baseline", default=None, help="saved run to compare with (default: the most recent other run)")
args = p.parse_args()

S = get_settings()
prefix = args.prefix or f"k{args.k}"
ids = [x.strip() for x in args.ids.split(",") if x.strip()]
golden = [g for g in load_golden() if g["id"] in ids]
if not golden:
    sys.exit(f"No golden questions match --ids {args.ids}")
DATASET = f"crisil-golden-{S.team}"
OUT = S.runs_dir / "eval"
OUT.mkdir(parents=True, exist_ok=True)

langfuse, local_spans, lf_mode = start_langfuse()
print(f"\n{lf_mode.describe()}")
print(f"Run '{prefix}': k={args.k}, {len(golden)} questions, judge={'on' if args.judge else 'off'}")


# ------------------------------------------------------------------ the dataset (golden questions)
def to_item(g: dict) -> dict:
    """One golden question in Langfuse's dataset-item shape: input, expected_output, metadata."""
    return {"input": {"question": g["question"], "role": g.get("role", "analyst")},
            "expected_output": {"reference": g["reference"], "key_facts": g.get("key_facts") or []},
            "metadata": {"id": g["id"], "type": g["type"]}}


def server_dataset() -> list:
    """Create the dataset in Langfuse if needed (every golden question), then return the selected items."""
    try:
        existing = langfuse.get_dataset(DATASET).items
    except NotFoundError:
        langfuse.create_dataset(name=DATASET, description="Crisil GenAI course golden set (fictional companies)",
                                metadata={"source": "data/golden/golden_qa.jsonl"})
        existing = []
    have = {(it.metadata or {}).get("id") for it in existing}
    missing = [g for g in load_golden() if g["id"] not in have]
    for g in missing:
        langfuse.create_dataset_item(dataset_name=DATASET, **to_item(g))
    print(f"Langfuse dataset '{DATASET}': {len(have) + len(missing)} items"
          + (f" ({len(missing)} added now)" if missing else ""))
    items = langfuse.get_dataset(DATASET).items
    return [it for it in items if (it.metadata or {}).get("id") in ids]


def field(item, name: str):
    """Dataset items are objects in server mode and dicts in local mode."""
    return item.get(name) if isinstance(item, dict) else getattr(item, name)


# ------------------------------------------------------------------ the app under test, traced
SOURCES: dict[str, str] = {}          # question -> the passages the model saw (for the optional judge)


@observe(name="retrieve", as_type="retriever", capture_output=False)   # we record the sources, not raw chunks
def retrieve(question: str, role: str) -> list[dict]:
    hits = get_index().search(question, k=args.k, mode="hybrid", role=role)
    langfuse.update_current_span(output=[{"source": h["source"], "score": round(h["score"], 4)} for h in hits])
    return hits


@observe(name="answer", as_type="generation", capture_input=False, capture_output=False)
def generate_answer(question: str, hits: list[dict]) -> dict:
    out = generate(question, hits)
    gw = get_gateway()
    update = {"input": question, "output": out["answer"]}
    if out["tokens"]:                         # a model call happened: the gateway's record has model, tokens, cost
        last = gw.last
        update.update(model=last.get("deployment"),
                      usage_details={"input": last.get("prompt_tokens", 0), "output": last.get("completion_tokens", 0)},
                      cost_details={"total": float(last.get("cost_usd") or 0.0)},
                      model_parameters={"reasoning_effort": gw.effort("rag")},
                      metadata={"reasoning_tokens": last.get("reasoning_tokens", 0)})
    langfuse.update_current_generation(**update)
    return out


def task(*, item, **kwargs) -> dict:
    """What the experiment runs for each dataset item: the RAG assistant (retrieve, then generate)."""
    inp = field(item, "input")
    hits = retrieve(inp["question"], inp.get("role", "analyst"))
    SOURCES[inp["question"]] = format_sources(hits)
    out = generate_answer(inp["question"], hits)
    return {"answer": out["answer"], "citations": out["citations"], "tokens": out["tokens"],
            "cost_usd": round(float(out["cost_usd"] or 0.0), 6)}


# ------------------------------------------------------------------ evaluators: plain functions -> Evaluation
def key_facts(*, output, expected_output, **kwargs):
    facts = expected_output.get("key_facts") or []
    if not facts:
        return []                             # nothing to check: a refusal is expected (scored below)
    return Evaluation(name="key_facts", value=key_fact_coverage(output["answer"], facts),
                      comment=f"{len(facts)} key facts expected")


def correct_refusal(*, output, expected_output, **kwargs):
    should_refuse = not expected_output.get("key_facts")
    refused = is_refusal(output["answer"])
    return Evaluation(name="correct_refusal", value=int(refused == should_refuse),
                      comment=f"should refuse={should_refuse}, refused={refused}")


def has_citation(*, output, expected_output, **kwargs):
    if not expected_output.get("key_facts"):
        return []
    return Evaluation(name="has_citation", value=int(bool(output["citations"])))


def judge(*, input, output, expected_output, **kwargs):
    """LLM-as-judge through the gateway (common/evaluation.py): correctness and faithfulness, 1 to 5."""
    j = llm_judge(input["question"], expected_output["reference"], output["answer"], SOURCES.get(input["question"], ""))
    return [Evaluation(name="judge_correctness", value=j.correctness, comment=j.reason),
            Evaluation(name="judge_faithfulness", value=j.faithfulness)]


EVALUATORS = [key_facts, correct_refusal, has_citation] + ([judge] if args.judge else [])


def passed(scores: dict) -> bool:
    return scores["key_facts"] == 1.0 if "key_facts" in scores else scores.get("correct_refusal") == 1


def run_summary(*, item_results, **kwargs):
    """Run-level evaluator: one score for the whole experiment (stored on the run in server mode)."""
    rows = [{e.name: e.value for e in r.evaluations} for r in item_results]
    kf = [s["key_facts"] for s in rows if "key_facts" in s]
    return [Evaluation(name="pass_rate", value=sum(passed(s) for s in rows) / max(1, len(rows)),
                       comment="share of questions with every key fact, or a correct refusal"),
            Evaluation(name="avg_key_facts", value=sum(kf) / len(kf) if kf else 0.0)]


# ------------------------------------------------------------------ local mode: the same steps, kept here
def run_local(items: list[dict]) -> tuple[list, list]:
    """What run_experiment does, without a server: trace each item, run the evaluators, keep the scores here."""
    results = []
    for item in items:
        with langfuse.start_as_current_observation(name="experiment-item-run", as_type="span",
                                                   input=item["input"], metadata=item["metadata"]) as span:
            output = task(item=item)
            span.update(output=output)
        evaluations = []
        for ev in EVALUATORS:
            try:
                r = ev(input=item["input"], output=output, expected_output=item["expected_output"],
                       metadata=item["metadata"])
            except Exception as e:                # like run_experiment: a failing evaluator does not stop the run
                print(f"   evaluator {ev.__name__} failed on {item['metadata']['id']}: {e}")
                continue
            evaluations += r if isinstance(r, list) else [r]
        results.append(ExperimentItemResult(item=item, output=output, evaluations=evaluations, trace_id=span.trace_id))
    return results, run_summary(item_results=results)


# ------------------------------------------------------------------ run it
calls_before, t0 = len(read_traces("llm")), time.perf_counter()
started = datetime.now()
run_name = f"{prefix} {S.user} {started:%Y-%m-%d %H:%M:%S}"
experiment_url = None
if lf_mode.online:
    data = server_dataset()
    result = langfuse.run_experiment(
        name=f"credit-rag {prefix}", run_name=run_name, data=data, task=task,
        description=f"RAG assistant, hybrid retrieval, k={args.k}", evaluators=EVALUATORS,
        run_evaluators=[run_summary], max_concurrency=1,
        metadata={"k": str(args.k), "mode": "hybrid", "model": S.chat_deployment, "judge": str(args.judge)})
    item_results, run_evals, experiment_url = result.item_results, result.run_evaluations, result.experiment_url
else:
    print(f"Dataset '{DATASET}' kept in memory ({len(golden)} items); nothing is uploaded.")
    item_results, run_evals = run_local([to_item(g) for g in golden])
langfuse.flush()
seconds = time.perf_counter() - t0
calls = read_traces("llm")[calls_before:]

# ------------------------------------------------------------------ results table
rows = []
for r in item_results:
    meta = field(r.item, "metadata") or {}
    scores = {e.name: e.value for e in r.evaluations}
    rows.append({"id": meta.get("id"), "type": meta.get("type"), "scores": scores, "passed": passed(scores),
                 "tokens": r.output["tokens"], "cost_usd": r.output["cost_usd"], "trace_id": r.trace_id,
                 "answer": r.output["answer"]})
rows.sort(key=lambda x: x["id"])


def fmt(v, digits: int = 2):
    if v is None:
        return "-"
    if isinstance(v, float):
        return f"{v:.5f}" if 0 < abs(v) < 0.01 else f"{v:.{digits}f}"
    return str(v)


judge_cols = f" {'judge C/F':>9}" if args.judge else ""
print(f"\n{'id':4} {'type':13} {'key_facts':>9} {'refusal ok':>10} {'cited':>5} {'pass':>5}{judge_cols} {'tokens':>7}  answer")
for r in rows:
    s = r["scores"]
    j = f" {fmt(s.get('judge_correctness')) + '/' + fmt(s.get('judge_faithfulness')):>9}" if args.judge else ""
    print(f"{r['id']:4} {r['type']:13} {fmt(s.get('key_facts')):>9} {fmt(s.get('correct_refusal')):>10} "
          f"{fmt(s.get('has_citation')):>5} {'yes' if r['passed'] else 'NO':>5}{j} {r['tokens']:>7}  {r['answer'][:55]!r}")


def mean(name):
    vals = [r["scores"][name] for r in rows if name in r["scores"]]
    return round(sum(vals) / len(vals), 3) if vals else None


run_scores = {e.name: round(float(e.value), 3) for e in run_evals}
summary = {"pass_rate": run_scores.get("pass_rate"), "avg_key_facts": mean("key_facts"),
           "refusal_accuracy": mean("correct_refusal"), "citation_rate": mean("has_citation"),
           "judge_correctness_1to5": mean("judge_correctness"), "judge_faithfulness_1to5": mean("judge_faithfulness"),
           "model_calls": len(calls), "tokens": sum((c.get("prompt_tokens") or 0) + (c.get("completion_tokens") or 0) for c in calls),
           "cost_usd": round(sum(c.get("cost_usd") or 0 for c in calls), 5), "seconds": round(seconds, 1)}
print("\nSUMMARY  (pass_rate and avg_key_facts come from the run-level evaluator; tokens and cost from runs/traces.jsonl,"
      " all model calls incl. embeddings" + (" and the judge)" if args.judge else ")"))
for k, v in summary.items():
    if v is not None:
        print(f"  {k:24} {f'{v:.0%}' if k == 'pass_rate' else v}")

# ------------------------------------------------------------------ save, then compare with an earlier run
path = OUT / f"langfuse_eval_{prefix}.json"
previous_same = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
record = {"prefix": prefix, "run_name": run_name, "created": started.isoformat(timespec="seconds"),
          "langfuse_mode": lf_mode.mode, "langfuse_url": lf_mode.base_url or None, "experiment_url": experiment_url,
          "config": {"k": args.k, "mode": "hybrid", "judge": args.judge, "model": S.chat_deployment, "ids": ids},
          "summary": summary, "rows": rows}
path.write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")
print(f"\nSaved: {path.relative_to(S.root)}")

if args.baseline:                          # a run you name, e.g. --baseline k4
    chosen = OUT / f"langfuse_eval_{args.baseline}.json"
    baseline = json.loads(chosen.read_text(encoding="utf-8")) if chosen.exists() and chosen != path else previous_same
    if not chosen.exists():
        print(f"(no saved run called '{args.baseline}' in {OUT.relative_to(S.root)})")
else:                                      # otherwise the most recent other run, else this configuration's last run
    others = sorted((x for x in OUT.glob("langfuse_eval_*.json") if x != path), key=lambda x: x.stat().st_mtime,
                    reverse=True)
    baseline = json.loads(others[0].read_text(encoding="utf-8")) if others else previous_same
if baseline:
    b, a = baseline, record
    same = " (the previous run of this same configuration)" if baseline is previous_same else ""
    print(f"\nCOMPARISON  {b['prefix']} (k={b['config']['k']}, {b['created']}){same}  vs  {a['prefix']} (k={a['config']['k']}, this run)")
    for k in ("pass_rate", "avg_key_facts", "refusal_accuracy", "citation_rate", "judge_correctness_1to5",
              "tokens", "cost_usd"):
        x, y = b["summary"].get(k), a["summary"].get(k)
        if x is None and y is None:
            continue
        if isinstance(x, int) and isinstance(y, int) and not isinstance(x, bool):
            delta = f"{y - x:+d}"
        elif isinstance(x, (int, float)) and isinstance(y, (int, float)):
            delta = f"{y - x:+.5f}" if k == "cost_usd" else f"{y - x:+.2f}"
        else:
            delta = ""
        print(f"  {k:24} {fmt(x):>10} {fmt(y):>10}  {delta}")
    old = {r["id"]: r for r in b["rows"]}
    common = [r for r in a["rows"] if r["id"] in old]
    print(f"\n  {'id':4} {'key_facts':>17} {'pass':>11}")
    for r in common:
        o = old[r["id"]]
        kf_o, kf_n = o["scores"].get("key_facts"), r["scores"].get("key_facts")
        change = "WORSE" if o["passed"] and not r["passed"] else ("better" if r["passed"] and not o["passed"] else "")
        print(f"  {r['id']:4} {fmt(kf_o):>7} -> {fmt(kf_n):>6} {('yes' if o['passed'] else 'NO'):>4} -> "
              f"{('yes' if r['passed'] else 'NO'):<4} {change}")
    if len(common) < len(a["rows"]):
        print(f"  ({len(a['rows']) - len(common)} question(s) were not in the earlier run)")
else:
    print("\nNo earlier run to compare with yet. Now run:  python m5_eval/demo6_langfuse_eval.py --k 2 --prefix k2")

# ------------------------------------------------------------------ where to look
if lf_mode.online:
    print(f"\nOpen the experiment in Langfuse: {experiment_url or lf_mode.base_url}")
    print(f"   Datasets > {DATASET}: each run is listed there; select two runs to compare them question by question.")
    print(f"   Each item links to its trace (retrieve > answer, with tokens and cost) and its scores.")
else:
    spans = sorted(local_spans.get_finished_spans(), key=lambda s: s.start_time)
    first = next((s for s in spans if s.name == "experiment-item-run"), None)
    print(f"\nWHAT LANGFUSE RECORDED in memory: {len(spans)} observations for {len(rows)} items. First item:")
    depth = {}
    for sp in spans:
        if first is None or sp.context.trace_id != first.context.trace_id:
            continue
        depth[sp.context.span_id] = depth.get(sp.parent.span_id, -1) + 1 if sp.parent else 0
        a = dict(sp.attributes or {})
        extra = [f"model={a['langfuse.observation.model.name']}"] if a.get("langfuse.observation.model.name") else []
        extra += [f"{k.split('.')[-1]}={a[k]}" for k in ("langfuse.observation.usage_details",
                                                          "langfuse.observation.cost_details") if a.get(k)]
        name = "  " * depth[sp.context.span_id] + sp.name
        print(f"   {a.get('langfuse.observation.type', 'span'):11} {name:22} {(sp.end_time - sp.start_time) / 1e6:6.0f} ms  "
              + "  ".join(extra))
    print("   scores for this item (in server mode they are attached to this trace): "
          + ", ".join(f"{n}={fmt(v)}" for n, v in rows[0]["scores"].items()) if rows else "")
    print(f"   Langfuse network requests attempted: {len(lf_mode.blocked)} (local mode refuses them all)")
    print("   To see it in the Langfuse UI: add LANGFUSE_PUBLIC_KEY / LANGFUSE_SECRET_KEY (and LANGFUSE_BASE_URL for a "
          "self-hosted server) to .env and run again.")

print("\nWhat to notice:")
print("  - The evaluators are a few small functions; Langfuse adds storage, history and side-by-side comparison.")
print("  - Each score sits on a trace: from a failed question you go straight to what was retrieved and what it cost.")
print("  - Compare k=4 with k=2: fewer passages are cheaper, but watch which questions lose key facts.")
print("  - Confidential documents: use local mode, or a self-hosted Langfuse inside Crisil's network (Docker).")
