"""MODULE 3 - Demo 2: keyword vs vector vs hybrid search, then reranking.

Keyword (BM25) is good at exact figures and note numbers. Vector search is good at meaning.
Hybrid merges both lists with Reciprocal Rank Fusion. A reranker re-orders the top results.

Run:  python m3_rag/demo2_search_compare.py
      python m3_rag/demo2_search_compare.py --query "your own question"
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from common.rag import get_index, llm_rerank

parser = argparse.ArgumentParser()
parser.add_argument("--query", default=None)
args = parser.parse_args()

QUERIES = [args.query] if args.query else [
    "Rs 520 crore acceptances Note 18",                        # exact figure: keyword should win
    "Why has the rating agency become more cautious about Aranya?",  # meaning: vector should win
    "risk from small business borrowers at the housing finance company",
    "traffic growth on toll roads",
]
index = get_index()

for q in QUERIES:
    print(f"\nQUERY: {q}")
    for mode in ("keyword", "vector", "hybrid"):
        hits = index.search(q, k=3, mode=mode)
        print(f"  {mode:8s}: " + " | ".join(f"{h['source']} ({h['chunk'].kind})" for h in hits))

q = QUERIES[1] if len(QUERIES) > 1 else QUERIES[0]
print(f"\nRERANKING the top 8 hybrid results for: {q}")
hits = index.search(q, k=8, mode="hybrid")
print("  before: " + " | ".join(h["source"] for h in hits[:4]))
reranked = llm_rerank(q, hits, top_n=4)
print("  after : " + " | ".join(f"{h['source']} (score {h.get('rerank_score', 0):.0f})" for h in reranked))
print("\nDiscuss: reranking costs one more model call. When is it worth it? (Measure it in Module 5.)")
