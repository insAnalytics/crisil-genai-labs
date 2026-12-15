"""MODULE 5 - Demo 5: evaluate the RAG assistant with RAGAS.

Demo 1 wrote its own metrics (key facts, citations, an LLM judge). RAGAS is the best-known open-source
library of RAG metrics. Each metric is an LLM-assisted recipe that you can read in the RAGAS source:

  faithfulness       split the answer into claims; what share of the claims do the retrieved passages support?
  answer_relevancy   generate questions from the answer; how close are they to the real question? (embeddings)
  context_precision  for each retrieved passage: was it useful for the reference answer? (rank-weighted)
  context_recall     split the reference answer into claims; what share can be found in the passages?
  factual_correctness  claims in the answer vs claims in the reference (precision/recall/F1)   [--metrics]

All scores run from 0 to 1. RAGAS calls go through our gateway (common/adapters.py), so they are paced,
logged and costed like everything else. Each question costs about 12 model calls (measured): start small.

Run:  python m5_eval/demo5_ragas_eval.py                         (4 questions, 4 metrics: about 50 model calls, 2-4 minutes)
      python m5_eval/demo5_ragas_eval.py --ids Q01,Q05,Q09,Q11,Q14
      python m5_eval/demo5_ragas_eval.py --metrics faithfulness,factual_correctness
Results: runs/eval/ragas.json, next to demo 1's numbers for the same questions.
"""
import argparse
import json
import sys
import time
import warnings
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
warnings.filterwarnings("ignore", category=DeprecationWarning)

from ragas.metrics.collections import (AnswerRelevancy, ContextPrecision, ContextRecall, FactualCorrectness,
                                       Faithfulness)

from common.adapters import ragas_embedding, ragas_llm
from common.config import get_settings
from common.evaluation import load_golden
from common.rag import answer
from common.tracing import read_traces

p = argparse.ArgumentParser()
p.add_argument("--ids", default="Q01,Q02,Q07,Q14", help="golden questions to score (answerable ones)")
p.add_argument("--metrics", default="faithfulness,answer_relevancy,context_precision,context_recall")
p.add_argument("--k", type=int, default=4, help="passages retrieved per question")
args = p.parse_args()

llm, emb = ragas_llm(task="judge"), ragas_embedding()
ALL = {
    "faithfulness": lambda: Faithfulness(llm=llm),
    "answer_relevancy": lambda: AnswerRelevancy(llm=llm, embeddings=emb, strictness=1),
    "context_precision": lambda: ContextPrecision(llm=llm),
    "context_recall": lambda: ContextRecall(llm=llm),
    "factual_correctness": lambda: FactualCorrectness(llm=llm, mode="f1"),
}
chosen = [m.strip() for m in args.metrics.split(",")]
metrics = {m: ALL[m]() for m in chosen}


def score(name, metric, q, resp, ctx, ref) -> float | None:
    inputs = {"faithfulness": dict(user_input=q, response=resp, retrieved_contexts=ctx),
              "answer_relevancy": dict(user_input=q, response=resp),
              "context_precision": dict(user_input=q, reference=ref, retrieved_contexts=ctx),
              "context_recall": dict(user_input=q, retrieved_contexts=ctx, reference=ref),
              "factual_correctness": dict(response=resp, reference=ref)}[name]
    try:
        return float(metric.score(**inputs).value)
    except Exception as e:                      # one failed metric should not stop the run
        print(f"      {name}: failed ({type(e).__name__}: {str(e)[:100]})")
        return None


ids = [x.strip() for x in args.ids.split(",")]
golden = [g for g in load_golden() if g["id"] in ids and g.get("key_facts")]
S = get_settings()
calls_before = len(read_traces("llm"))
print(f"\nRAGAS on {len(golden)} golden questions, metrics: {', '.join(chosen)} (k={args.k})\n")
rows, t0 = [], time.perf_counter()
for g in golden:
    out = answer(g["question"], role=g.get("role", "analyst"), k=args.k)
    contexts = [h["chunk"].text for h in out["hits"]]
    print(f"{g['id']} {g['question'][:90]}")
    row = {"id": g["id"], "type": g["type"]}
    for name, metric in metrics.items():
        row[name] = score(name, metric, g["question"], out["answer"], contexts, g["reference"])
        if row[name] is not None:
            print(f"      {name:20} {row[name]:.2f}")
    rows.append(row)

# Demo 1's numbers for the same questions, if you ran it
ours = {}
latest = S.runs_dir / "eval" / "latest.json"
if latest.exists():
    ours = {r["id"]: r for r in json.loads(latest.read_text(encoding="utf-8"))["rows"]}

print(f"\n{'id':5}" + "".join(f"{m[:13]:>14}" for m in chosen) + f"{'demo1 faith':>14}{'demo1 facts':>12}")
for r in rows:
    o = ours.get(r["id"], {})
    line = f"{r['id']:5}" + "".join(f"{r[m]:14.2f}" if r[m] is not None else f"{'-':>14}" for m in chosen)
    kf = o.get("key_facts")
    line += f"{(str(o.get('faithfulness', '-')) + '/5'):>14}{(f'{kf:.2f}' if isinstance(kf, (int, float)) else '-'):>12}"
    print(line)
means = {m: round(sum(r[m] for r in rows if r[m] is not None) / max(1, sum(r[m] is not None for r in rows)), 3)
         for m in chosen}
print("mean " + "".join(f"{means[m]:14.2f}" for m in chosen))

new = read_traces("llm")[calls_before:]
cost = sum(t.get("cost_usd", 0) or 0 for t in new)
print(f"\n{len(new)} model calls, USD {cost:.4f} (Rs {cost * S.usd_to_inr:.2f}), {time.perf_counter() - t0:.0f} s")
(S.runs_dir / "eval").mkdir(parents=True, exist_ok=True)
(S.runs_dir / "eval" / "ragas.json").write_text(json.dumps({"metrics": chosen, "k": args.k, "rows": rows,
                                                            "means": means}, indent=2), encoding="utf-8")
print("Saved runs/eval/ragas.json")
print("\nWhat to notice:")
print("  - context_recall low  -> retrieval missed something the reference needs (fix chunking, k, hybrid search).")
print("  - faithfulness low    -> the answer says things the passages do not (fix the prompt, or add a check).")
print("  - context_precision   -> how much of what we retrieved was useful: low means noisy context, higher cost.")
print("  - RAGAS and demo 1 should broadly agree. Where they do not, read the answer yourself: metrics are")
print("    models too. Use a library for breadth, and your own checks (key facts, citations) for what matters most.")
