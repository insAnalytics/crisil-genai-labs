"""MODULE 3 - Demo 6: agentic RAG and context engineering (Use case 5: Research & Sector Intelligence).

The question needs a sector report AND a company's call transcript AND a rating rationale.
Watch the agent plan, search, notice what is missing, search again, then pack a context
within a token budget.

Run:  python m3_rag/demo6_agentic_rag.py
      python m3_rag/demo6_agentic_rag.py --question "..." --budget 1500
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from common.rag import answer as rag_answer
from m3_rag.agentic import agentic_answer

parser = argparse.ArgumentParser()
parser.add_argument("--question", default=(
    "According to the sector outlook, which steel producers are most vulnerable to rating pressure? "
    "Does Aranya fit that description, and has its support to ARPPL moved closer to the downgrade trigger?"))
parser.add_argument("--budget", type=int, default=2500, help="context budget in tokens")
args = parser.parse_args()

print(f"\nQUESTION: {args.question}")
print("\n--- PLAIN RAG (one search) ---")
plain = rag_answer(args.question)
print("retrieved:", ", ".join(plain["sources_given"]))
print(plain["answer"])

print("\n--- AGENTIC RAG ---")
out = agentic_answer(args.question, budget_tokens=args.budget)
print("\n" + out["answer"])
print("\ncited:", ", ".join(out["citations"]))
print("\nTry: --budget 800. What gets dropped, and does the answer suffer?")
