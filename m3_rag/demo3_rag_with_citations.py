"""MODULE 3 - Demo 3: answers with page citations, permission-aware retrieval, and refusals.
(Use case 1: Credit Rating Intelligence Assistant)

Run:  python m3_rag/demo3_rag_with_citations.py
      python m3_rag/demo3_rag_with_citations.py --question "..." --role rating_committee
      python m3_rag/demo3_rag_with_citations.py --chat        (ask your own questions)
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from common.rag import answer
from common.tracing import span

parser = argparse.ArgumentParser()
parser.add_argument("--question")
parser.add_argument("--role", default="analyst", choices=["analyst", "rating_committee"])
parser.add_argument("--rerank", action="store_true")
parser.add_argument("--chat", action="store_true")
args = parser.parse_args()


def show(q, role="analyst", rerank=False):
    with span("demo.rag", tags={"feature": "credit-assistant", "role": role}):
        out = answer(q, role=role, rerank=rerank)
    print(f"\nQ ({role}): {q}")
    print("A:", out["answer"])
    given = {s.replace(" p.", "#") for s in out["sources_given"]}
    bad = [c for c in out["citations"] if c not in given]
    print("   retrieved:", ", ".join(out["sources_given"]))
    print("   cited    :", ", ".join(out["citations"]) or "(none)",
          "| citation check:", "OK" if not bad else f"INVENTED {bad}")
    return out


if args.chat:
    print("Ask questions (empty line to stop). Role:", args.role)
    while True:
        q = input("\n> ").strip()
        if not q:
            break
        show(q, args.role, args.rerank)
elif args.question:
    show(args.question, args.role, args.rerank)
else:
    print("\nSTEP 1 - Fact questions: every sentence must carry a [doc p.N] citation")
    show("What was Aranya Steel's EBITDA in FY2026 and why did it fall?")
    show("What was Aranya Steel's total debt in FY2026, and is anything interest-bearing excluded from it?")

    print("\nSTEP 2 - Permission-aware retrieval: the committee note is restricted")
    show("At what Q3 FY2027 EBITDA level will the committee consider downgrading Aranya?", role="analyst")
    show("At what Q3 FY2027 EBITDA level will the committee consider downgrading Aranya?", role="rating_committee")

    print("\nSTEP 3 - Questions the documents cannot answer: the assistant must say so")
    show("What is Aranya Steel's rating from Moody's?")
    print("\nLesson: the role filter runs BEFORE ranking, so restricted text never reaches the model.")
