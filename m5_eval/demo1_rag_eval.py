"""MODULE 5 - Demo 1: evaluate the RAG assistant on the golden dataset.

The golden set (data/golden/golden_qa.jsonl) has 22 questions agreed with analysts: facts, multi-page,
multi-document, multi-hop, unanswerable, and permission (restricted) questions.

For each question we record:
  deterministic : retrieval hit, key facts present, citation precision / document recall, correct refusal
  LLM-as-judge  : correctness and faithfulness (1-5)
Results: runs/eval/<label>.json (+ latest.json) and a readable runs/eval/<label>.md

Run:  python m5_eval/demo1_rag_eval.py
      python m5_eval/demo1_rag_eval.py --k 2 --label k2          (try a worse configuration)
      python m5_eval/demo1_rag_eval.py --mode vector --rerank    (compare variants)
      python m5_eval/demo1_rag_eval.py --no-judge                (deterministic metrics only, cheaper)
"""
import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from common.config import get_settings
from common.evaluation import load_golden, score_answer, summarise
from common.rag import answer, format_sources
from common.tracing import read_traces, span

p = argparse.ArgumentParser()
p.add_argument("--k", type=int, default=6)
p.add_argument("--mode", default="hybrid", choices=["hybrid", "vector", "keyword"])
p.add_argument("--rerank", action="store_true")
p.add_argument("--no-judge", action="store_true")
p.add_argument("--label", default=None)
args = p.parse_args()

S = get_settings()
OUT = S.runs_dir / "eval"
OUT.mkdir(parents=True, exist_ok=True)
label = args.label or f"rag_{args.mode}_k{args.k}{'_rerank' if args.rerank else ''}"
config = {"k": args.k, "mode": args.mode, "rerank": args.rerank, "judge": not args.no_judge}
print(f"\nEvaluating RAG with {config} on the golden set")

rows = []
with span("eval.rag", tags={"feature": "evaluation", "label": label}) as ctx:
    for item in load_golden():
        t0 = time.perf_counter()
        out = answer(item["question"], role=item["role"], k=args.k, mode=args.mode, rerank=args.rerank)
        secs = time.perf_counter() - t0
        row = score_answer(item, out["answer"], out["citations"], out["sources_given"],
                           sources_text=format_sources(out["hits"]), use_judge=not args.no_judge)
        row.update(seconds=round(secs, 2), answer=out["answer"])
        rows.append(row)
        judge = f" correct={row.get('correctness')} faithful={row.get('faithfulness')}" if not args.no_judge else ""
        print(f"  {item['id']} {item['type']:12s} hit={row['retrieval_hit']} facts={row['key_facts']} "
              f"refusal_ok={row['refusal_correct']}{judge}")
cost = sum(r.get("cost_usd", 0) for r in read_traces("llm") if r.get("trace_id") == ctx["trace_id"])

summary = summarise(rows)
summary.update(cost_usd=round(cost, 5), avg_seconds=round(sum(r["seconds"] for r in rows) / len(rows), 2))
result = {"label": label, "config": config, "created": datetime.now().isoformat(timespec="seconds"),
          "summary": summary, "rows": rows}
(OUT / f"{label}.json").write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
(OUT / "latest.json").write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")

md = [f"# RAG evaluation: {label}", "", f"Config: `{config}`", "", "| Metric | Value |", "|---|---|"]
md += [f"| {k} | {v} |" for k, v in summary.items()]
md += ["", "| Q | Type | Hit | Facts | Cit. precision | Doc recall | Refusal OK | Correct | Faithful |",
       "|---|---|---|---|---|---|---|---|---|"]
for r in rows:
    md.append(f"| {r['id']} | {r['type']} | {r['retrieval_hit']} | {r['key_facts']} | {r['citation_precision']} | "
              f"{r['citation_doc_recall']} | {r['refusal_correct']} | {r.get('correctness', '')} | {r.get('faithfulness', '')} |")
(OUT / f"{label}.md").write_text("\n".join(md) + "\n", encoding="utf-8")

print("\nSUMMARY")
for k, v in summary.items():
    print(f"  {k:22s} {v}")
print(f"\nReport: {OUT / (label + '.md')}")
print("Next: python m5_eval/demo4_regression_gate.py  (would this configuration be allowed to release?)")
