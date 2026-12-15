"""Evaluation helpers shared by Module 3 (comparisons) and Module 5 (evaluation framework).

Two kinds of metric:
  deterministic  - computed by code, cheap, repeatable (key facts present, citations correct, refusals)
  LLM-as-judge   - a model grades the answer against the reference and the sources (faithfulness, correctness)

These mirror the metrics in libraries such as RAGAS and Azure AI Evaluation, written out in full
so you can see exactly what each one measures.
"""
import json
from pathlib import Path

from pydantic import BaseModel, Field

from .config import get_settings
from .llm import get_gateway
from .rag import NOT_FOUND

REFUSAL_MARKERS = ["not found in the available documents", "not available", "no information",
                   "cannot find", "do not contain", "does not contain", "not in the documents",
                   "not have access", "not provided"]


def load_golden(path: Path | None = None) -> list[dict]:
    path = path or get_settings().data_dir / "golden" / "golden_qa.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def normalise_number_text(s: str) -> str:
    return (s or "").replace(",", "").lower()


def is_refusal(answer: str) -> bool:
    a = (answer or "").lower()
    return NOT_FOUND.lower() in a or any(m in a for m in REFUSAL_MARKERS)


def key_fact_coverage(answer: str, key_facts: list[str]) -> float | None:
    """Share of required facts (numbers, names) that appear in the answer."""
    if not key_facts:
        return None
    a = normalise_number_text(answer)
    return sum(1 for f in key_facts if normalise_number_text(f) in a) / len(key_facts)


def source_groups(expected: list[str]) -> list[list[str]]:
    """Golden 'sources' entries are 'doc#page'. When the same fact is printed in two documents (for example a
    results extract and the full call transcript), an entry can list alternatives: 'docA#2|docB#2'.
    Any one alternative satisfies that entry."""
    return [[s.strip() for s in e.split("|") if s.strip()] for e in expected]


def citation_scores(cited: list[str], expected: list[str]) -> dict:
    """cited / expected are lists like 'doc#page' (expected entries may hold alternatives 'a#1|b#2').
    precision = cited pages that are expected; recall = expected entries whose document was cited (doc level)."""
    if not expected:
        return {"citation_precision": None, "citation_doc_recall": None}
    groups = source_groups(expected)
    exp_pages = {p for g in groups for p in g}
    exp_docs = {p.split("#")[0] for p in exp_pages}
    cited_docs = {c.split("#")[0] for c in cited}
    precision = sum(1 for c in cited if c in exp_pages or c.split("#")[0] in exp_docs) / len(cited) if cited else 0.0
    doc_groups = {frozenset(p.split("#")[0] for p in g) for g in groups}    # one entry per document (or set of alternatives)
    recall = sum(1 for g in doc_groups if g & cited_docs) / len(doc_groups)
    return {"citation_precision": round(precision, 2), "citation_doc_recall": round(recall, 2)}


def retrieval_hit(sources_given: list[str], expected: list[str]) -> float | None:
    """Did retrieval put at least one expected page in front of the model? (hit rate @ k)"""
    if not expected:
        return None
    given = {s.replace(" p.", "#") for s in sources_given}
    return 1.0 if given & {p for g in source_groups(expected) for p in g} else 0.0


class Judgement(BaseModel):
    correctness: int = Field(description="1-5: does the answer agree with the reference answer?")
    faithfulness: int = Field(description="1-5: is every claim in the answer supported by the sources?")
    reason: str = Field(description="One sentence explaining the scores")


JUDGE_PROMPT = """You are grading an AI assistant's answer for a credit research team.

Question: {question}
Reference answer (written by an analyst): {reference}
Sources the assistant was given:
{sources}

Assistant's answer:
{answer}

Score correctness (agreement with the reference; 5 = same facts, 1 = wrong or missing) and
faithfulness (5 = every claim is supported by the sources, 1 = claims not in the sources).
If the reference says the information is not available and the assistant declines, correctness is 5."""


def llm_judge(question: str, reference: str, answer: str, sources_text: str) -> Judgement:
    j, _ = get_gateway().parse(
        [{"role": "user", "content": JUDGE_PROMPT.format(question=question, reference=reference,
                                                         sources=sources_text[:6000], answer=answer)}],
        Judgement, task="judge")
    return j


def score_answer(item: dict, answer: str, cited: list[str], sources_given: list[str],
                 sources_text: str = "", use_judge: bool = True) -> dict:
    """All metrics for one golden question."""
    expect_refusal = item["type"] in ("unanswerable",) or (item["type"] == "restricted" and not item["sources"])
    refused = is_refusal(answer)
    row = {"id": item["id"], "type": item["type"], "refused": refused,
           "refusal_correct": refused == expect_refusal,
           "key_facts": key_fact_coverage(answer, item["key_facts"]),
           "retrieval_hit": retrieval_hit(sources_given, item["sources"]),
           **citation_scores(cited, item["sources"])}
    if use_judge:
        j = llm_judge(item["question"], item["reference"], answer, sources_text)
        row.update(correctness=j.correctness, faithfulness=j.faithfulness, judge_reason=j.reason)
    return row


def summarise(rows: list[dict]) -> dict:
    def mean(key):
        vals = [r[key] for r in rows if r.get(key) is not None]
        return round(sum(vals) / len(vals), 3) if vals else None
    return {
        "questions": len(rows),
        "refusal_accuracy": mean("refusal_correct"),
        "key_fact_coverage": mean("key_facts"),
        "retrieval_hit_rate": mean("retrieval_hit"),
        "citation_precision": mean("citation_precision"),
        "citation_doc_recall": mean("citation_doc_recall"),
        "correctness_1to5": mean("correctness"),
        "faithfulness_1to5": mean("faithfulness"),
    }
