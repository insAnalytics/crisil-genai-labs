"""Unit tests for the routing rules in the MAF demos 4.7 and 4.8 (no model calls, no Azure needed)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from m4_agents.demo7_maf_approval_workflow import Memo, approved, needs_revision, ready_for_person, rejected
from m4_agents.demo8_maf_orchestrations import SPECIALISTS, WRITER, apply_house_rules


def test_reviewer_sends_back_once_then_a_person_decides():
    first = Memo(run_id="t", company="X", passed=False, revisions=0)
    assert needs_revision(first) and not ready_for_person(first)
    after_one_revision = Memo(run_id="t", company="X", passed=False, revisions=1)
    assert not needs_revision(after_one_revision) and ready_for_person(after_one_revision)
    clean = Memo(run_id="t", company="X", passed=True, revisions=0)
    assert ready_for_person(clean)


def test_exactly_one_approval_edge_fires():
    for decision in ("approve", "reject"):
        m = Memo(run_id="t", company="X", decision={"decision": decision})
        assert approved(m) != rejected(m)
    assert approved(Memo(run_id="t", company="X", decision={"decision": "approve"}))


def test_group_chat_house_rules():
    # the writer may not speak before every specialist has been heard
    assert apply_house_rules(WRITER, [])[0] == SPECIALISTS[0]
    assert apply_house_rules(WRITER, SPECIALISTS[:1])[0] == SPECIALISTS[1]
    # nobody speaks twice in a row once all have been heard
    assert apply_house_rules(SPECIALISTS[2], SPECIALISTS)[0] == WRITER
    # the last turn always goes to the writer, so the chat ends with a note
    assert apply_house_rules(SPECIALISTS[0], SPECIALISTS[1:], last_turn=True)[0] == WRITER
    # otherwise the chair's choice stands
    assert apply_house_rules(WRITER, SPECIALISTS) == (WRITER, "")
    assert apply_house_rules(SPECIALISTS[0], SPECIALISTS) == (SPECIALISTS[0], "")
