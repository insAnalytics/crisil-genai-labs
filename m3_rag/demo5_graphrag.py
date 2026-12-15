"""MODULE 3 - Demo 5: GraphRAG versus plain RAG on multi-hop questions.

No single page says "if ARPPL defaults, these five companies are exposed". The answer is spread over
several pages and needs following links. Plain RAG retrieves pages that look similar to the question;
GraphRAG walks the relationships, then pulls the evidence pages.

Run:  python m3_rag/demo5_graphrag.py
      python m3_rag/demo5_graphrag.py --question "..."
      python m3_rag/demo5_graphrag.py --global      (portfolio-level question using community summaries)
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from common import kg
from common.rag import answer as rag_answer
from m3_rag.graphrag import global_search, local_search

parser = argparse.ArgumentParser()
parser.add_argument("--question")
parser.add_argument("--global", dest="global_", action="store_true")
args = parser.parse_args()

G, name = kg.load_graph()
print(f"\nUsing graph: {name} ({G.number_of_nodes()} nodes, {G.number_of_edges()} edges)")
if name == "reference_graph.json":
    print("(No extracted graph found, so the hand-built reference graph is used. Run demo4 to build your own.)")

if args.global_:
    q = args.question or "Across all these companies, where are the main group-level credit risk concentrations?"
    print(f"\nGLOBAL QUESTION: {q}")
    out = global_search(q)
    for sline in out["community_summaries"]:
        print("\n " + sline.replace("\n", "\n  "))
    print("\nANSWER:\n" + out["answer"])
    raise SystemExit

questions = [args.question] if args.question else [
    "If Aranya Renewable Power defaults, which companies in the documents could be affected and how?",
    "Which other companies share an independent director with Aranya Steel & Power, and who are those directors?",
]
for q in questions:
    print("\n" + "=" * 100 + f"\nQUESTION: {q}")
    plain = rag_answer(q)
    print("\n--- PLAIN RAG ---")
    print("retrieved:", ", ".join(plain["sources_given"]))
    print(plain["answer"])

    graph = local_search(q)
    print("\n--- GRAPHRAG ---")
    print("plan:", graph["plan"])
    print("graph facts:")
    for f in graph["graph_facts"][:8]:
        print("  -", f[:220])
    print("evidence pages:", ", ".join(sorted(set(graph["sources_given"]))))
    print(graph["answer"])

print("\nDiscuss: which answer would you put in a credit memo? What did plain RAG miss, and why?")
