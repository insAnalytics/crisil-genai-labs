"""Consistency checks for the course data: catalogue, golden set, feed and escalation rules (no model calls)."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from m4_agents.demo6_early_warning_agent import REQUIRED_FIELDS, should_escalate

DATA = Path(__file__).resolve().parents[1] / "data"
CATALOG = json.loads((DATA / "docs" / "catalog.json").read_text(encoding="utf-8"))["documents"]


def jsonl(path):
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def pages_in_source(doc_id):
    return (DATA / "source_md" / f"{doc_id}.md").read_text(encoding="utf-8").count("---page---") + 1


def test_every_document_has_a_catalogue_entry_and_a_source():
    pdfs = {p.stem for p in (DATA / "docs").glob("*.pdf")}
    assert pdfs == set(CATALOG), f"PDFs without catalogue entry or entries without PDF: {pdfs ^ set(CATALOG)}"
    for doc_id in CATALOG:
        assert (DATA / "source_md" / f"{doc_id}.md").exists(), doc_id


def test_golden_set_ids_and_sources():
    golden = jsonl(DATA / "golden" / "golden_qa.jsonl")
    ids = [g["id"] for g in golden]
    assert len(ids) == len(set(ids)), "duplicate golden ids"
    for g in golden:
        assert {"id", "type", "role", "question", "reference", "key_facts", "sources"} <= set(g), g["id"]
        for src in (s for entry in g["sources"] for s in entry.split("|")):   # 'a#1|b#2' = alternatives
            doc_id, page = src.split("#")
            assert doc_id in CATALOG, f"{g['id']}: unknown document {doc_id}"
            assert 1 <= int(page) <= pages_in_source(doc_id), f"{g['id']}: {src} is past the last page"
            assert g["role"] in CATALOG[doc_id]["allowed_roles"], f"{g['id']}: role cannot read {doc_id}"


def test_feed_items_have_the_required_fields():
    items = jsonl(DATA / "feeds" / "announcements.jsonl")
    assert len({i["id"] for i in items}) == len(items), "duplicate announcement ids"
    for i in items:
        assert all(k in i for k in REQUIRED_FIELDS), i.get("id")


def test_escalation_rules():
    order = {"source": "regulator_order", "company": "Aranya Steel & Power Limited"}
    assert should_escalate(order, "rating_or_regulatory", "low")            # enforcement order on a borrower
    assert not should_escalate({**order, "scope": "market"}, "rating_or_regulatory", "low")
    circular = {"source": "regulator", "company": "Sudhan Housing Finance Limited"}
    assert not should_escalate(circular, "rating_or_regulatory", "medium")  # logged, adds cumulative points
    assert should_escalate(circular, "rating_or_regulatory", "high")
    assert should_escalate({"source": "news"}, "promoter_pledge", "low")


def test_citation_scores_accept_alternative_sources():
    from common.evaluation import citation_scores, retrieval_hit
    expected = ["rationale#2", "results#2|transcript#2"]               # the call is in both documents
    assert citation_scores(["rationale#2", "transcript#2"], expected)["citation_doc_recall"] == 1.0
    assert citation_scores(["rationale#2", "results#2"], expected)["citation_doc_recall"] == 1.0
    assert citation_scores(["rationale#2"], expected)["citation_doc_recall"] == 0.5
    assert citation_scores(["ar#1"], ["ar#1", "ar#4", "nirmaan#1"])["citation_doc_recall"] == 0.5   # unchanged rule
    assert retrieval_hit(["transcript p.2"], expected) == 1.0
