"""Agentic RAG: the model plans its retrieval, checks if it has enough, and searches again if not.
Also shows context engineering: what goes into the context window, in what order, within a budget.

Loop:
  1. PLAN     break the question into sub-questions
  2. RETRIEVE search for each sub-question
  3. CHECK    "do these sources answer every part? if not, what is missing?"
  4. REPEAT   search for what is missing (at most max_rounds)
  5. PACK     de-duplicate, order by document and page, cut to the token budget
  6. ANSWER   with citations
"""
from pydantic import BaseModel, Field

from common.llm import get_gateway
from common.rag import generate, get_index
from common.tracing import span


class Plan(BaseModel):
    sub_questions: list[str] = Field(description="2 to 4 short search queries")


class Check(BaseModel):
    enough: bool = Field(description="True if the sources answer every part of the question")
    missing: str = Field(description="If not enough: a search query for the missing information, else empty")


def approx_tokens(text: str) -> int:
    return len(text) // 4          # good enough for budgeting; use tiktoken for exact counts


def pack_context(hits: list[dict], budget_tokens: int) -> tuple[list[dict], int]:
    """De-duplicate, order by (document, page) so related text sits together, stop at the budget."""
    unique = {}
    for h in hits:
        unique.setdefault(h["chunk"].id, h)
    ordered = sorted(unique.values(), key=lambda h: (h["chunk"].doc_id, h["chunk"].page))
    packed, used = [], 0
    for h in ordered:
        t = approx_tokens(h["chunk"].text)
        if used + t > budget_tokens:
            continue
        packed.append(h)
        used += t
    return packed, used


def agentic_answer(question: str, role: str = "analyst", k: int = 4, max_rounds: int = 2,
                   budget_tokens: int = 2500, verbose: bool = True) -> dict:
    gw = get_gateway()
    index = get_index()
    trajectory = []
    with span("agentic_rag", question=question[:200]):
        plan, _ = gw.parse([{"role": "user", "content":
                             f"Break this credit research question into 2-4 short search queries:\n{question}"}],
                           Plan, task="classification")
        queries = plan.sub_questions[:4]
        trajectory.append({"step": "plan", "queries": queries})
        if verbose:
            print("  PLAN    :", queries)
        hits = []
        for round_no in range(1, max_rounds + 1):
            for q in queries:
                found = index.search(q, k=k, role=role)
                hits += found
                trajectory.append({"step": "retrieve", "query": q, "found": [h["source"] for h in found]})
                if verbose:
                    print(f"  SEARCH  : {q!r} -> {[h['source'] for h in found]}")
            packed, used = pack_context(hits, budget_tokens)
            listing = "\n\n".join(f"[{h['source']}] {h['chunk'].text[:600]}" for h in packed)
            check, _ = gw.parse([{"role": "user", "content":
                                  f"Question: {question}\n\nSources:\n{listing}\n\n"
                                  "Do these sources answer every part of the question?"}], Check, task="judge")
            trajectory.append({"step": "check", "round": round_no, "enough": check.enough, "missing": check.missing})
            if verbose:
                print(f"  CHECK {round_no} : enough={check.enough}" + (f", missing -> {check.missing!r}" if not check.enough else ""))
            if check.enough or not check.missing:
                break
            queries = [check.missing]
        packed, used = pack_context(hits, budget_tokens)
        if verbose:
            print(f"  PACK    : {len({h['chunk'].id for h in hits})} unique chunks found, {len(packed)} packed, "
                  f"~{used} of {budget_tokens} token budget")
        out = generate(question, packed)
    out.update(trajectory=trajectory, sources_given=[h["source"] for h in packed], hits=packed)
    return out
