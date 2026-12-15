"""MODULE 3 - Demo 7: compare plain RAG, GraphRAG and agentic RAG with evidence.

Runs the golden questions that need more than one page through each pipeline and scores them
with deterministic metrics (key facts present, citations to the right documents) plus cost and time.
Writes runs/m3_comparison.md.

Run:  python m3_rag/demo7_compare_pipelines.py
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from common.config import get_settings
from common.evaluation import citation_scores, key_fact_coverage, load_golden
from common.rag import answer as rag_answer
from common.tracing import read_traces, span
from m3_rag.agentic import agentic_answer
from m3_rag.graphrag import local_search

s = get_settings()
golden = [g for g in load_golden() if g["type"] in ("multi_page", "multi_doc", "multi_hop")]
PIPELINES = {
    "plain RAG": lambda q: rag_answer(q),
    "GraphRAG": lambda q: local_search(q),
    "agentic RAG": lambda q: agentic_answer(q, verbose=False),
}

rows = []
for name, fn in PIPELINES.items():
    print(f"\n=== {name} ===")
    for g in golden:
        with span("compare", tags={"feature": f"m3-compare-{name}"}) as ctx:
            t0 = time.perf_counter()
            out = fn(g["question"])
            secs = time.perf_counter() - t0
        calls = [r for r in read_traces("llm") if r.get("trace_id") == ctx["trace_id"]]
        cost = sum(r.get("cost_usd", 0) for r in calls)
        facts = key_fact_coverage(out["answer"], g["key_facts"])
        cites = citation_scores(out["citations"], g["sources"])
        rows.append({"pipeline": name, "id": g["id"], "type": g["type"], "facts": facts,
                     "doc_recall": cites["citation_doc_recall"], "calls": len(calls), "secs": secs, "cost": cost})
        print(f"  {g['id']} {g['type']:10s} facts={facts:.2f} doc_recall={cites['citation_doc_recall']} "
              f"calls={len(calls)} {secs:.1f}s")

lines = ["| Pipeline | Key facts found | Cited right documents | Model calls / question | Seconds / question | Cost per 1,000 questions (Rs) |",
         "|---|---|---|---|---|---|"]
for name in PIPELINES:
    rs = [r for r in rows if r["pipeline"] == name]
    n = len(rs)
    lines.append(f"| {name} | {sum(r['facts'] or 0 for r in rs) / n:.0%} | {sum(r['doc_recall'] or 0 for r in rs) / n:.0%} | "
                 f"{sum(r['calls'] for r in rs) / n:.1f} | {sum(r['secs'] for r in rs) / n:.1f} | "
                 f"{sum(r['cost'] for r in rs) / n * 1000 * s.usd_to_inr:.2f} |")
table = "\n".join(lines)
print("\n" + table)
(s.runs_dir / "m3_comparison.md").write_text(
    "# Plain RAG vs GraphRAG vs agentic RAG\n\nQuestions: " + ", ".join(g["id"] for g in golden) + "\n\n" + table + "\n",
    encoding="utf-8")
print(f"\nWritten to {s.runs_dir / 'm3_comparison.md'}")
print("Discuss: which pipeline would you make the default? Would you route by question type instead?")
