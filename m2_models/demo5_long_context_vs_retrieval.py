"""MODULE 2 - Demo 5: long context versus retrieval (the first context-engineering lesson).

Question whose answer is a footnote on the last page of a report (Note 18).
  A. Put ALL documents into the prompt (long context)
  B. Put only the 2 best-matching pages (simple keyword retrieval, no embeddings needed)
Compare correctness, tokens, cost and time.

Run:  python m2_models/demo5_long_context_vs_retrieval.py
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from rank_bm25 import BM25Okapi

from common.docstore import document_files, parse_document, tokenize
from common.llm import get_gateway

gw = get_gateway()
s = gw.settings
QUESTION = "Which interest-bearing liabilities of Aranya Steel are NOT included in its total debt of Rs 4,450 crore, and how much are they?"
EXPECTED = "520"

pages = []
for doc_id, path, meta in document_files():
    if "analyst" not in meta.get("allowed_roles", []):
        continue
    for p in parse_document(path):
        tables = "\n".join(t["markdown"] for t in p["tables"])
        pages.append({"source": f"{doc_id} p.{p['page']}", "text": p["text"] + "\n" + tables})


def ask(context_pages):
    context = "\n\n".join(f"[{p['source']}]\n{p['text']}" for p in context_pages)
    t0 = time.perf_counter()
    reply = gw.text(f"Documents:\n{context}\n\nQuestion: {QUESTION}\nAnswer in one sentence with the source.",
                    system="Answer only from the documents.", task="rag")
    return reply, time.perf_counter() - t0, gw.last


print(f"\nQuestion: {QUESTION}\n")
results = {}
print("A. LONG CONTEXT: all", len(pages), "pages in the prompt")
results["A all pages"] = ask(pages)

print("\nB. RETRIEVAL: the 2 best pages by keyword score (BM25)")
bm25 = BM25Okapi([tokenize(p["text"]) for p in pages])
scores = bm25.get_scores(tokenize(QUESTION))
best = [pages[i] for i in sorted(range(len(pages)), key=lambda i: -scores[i])[:2]]
print("   chosen pages:", [p["source"] for p in best])
results["B top-2 pages"] = ask(best)

print("\n| Approach | Correct? | Prompt tokens | Time (s) | Cost per 1,000 questions (Rs) |")
print("|---|---|---|---|---|")
for name, (reply, secs, last) in results.items():
    correct = "yes" if EXPECTED in reply.replace(",", "") else "NO"
    print(f"| {name} | {correct} | {last['prompt_tokens']} | {secs:.1f} | {last['cost_usd'] * 1000 * s.usd_to_inr:.2f} |")
for name, (reply, _, _) in results.items():
    print(f"\n{name}: {reply}")
print("\nLesson: both may be right here, but A costs many times more and grows with every document.")
print("With 500 annual reports A is impossible; B scales. Module 3 makes B robust (hybrid search, citations).")
