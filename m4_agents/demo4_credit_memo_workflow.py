"""MODULE 4 - Demo 4: multi-agent credit memo with saved state, human approval and recovery.
(Use case 1: Credit Rating Intelligence Assistant, the "draft the credit memo" workflow)

   researcher -> financial analyst -> writer -> reviewer -> ANALYST APPROVAL -> final memo
                                        ^          |
                                        +-- fix ---+   (at most one revision)

- Each agent gets ONLY the tools it needs (least privilege).
- Ratios are computed in code by the analyst step, never by a model.
- After every step the state is saved to runs/memo_runs/<run_id>.json (durable execution):
  if a step fails, or the analyst approves tomorrow, the run resumes where it stopped.
- No agent can approve or publish: the approval step is a person.

Run:
  python m4_agents/demo4_credit_memo_workflow.py --company "Aranya Steel"
  python m4_agents/demo4_credit_memo_workflow.py --company "Aranya Steel" --fail-at writer   (simulate a crash)
  python m4_agents/demo4_credit_memo_workflow.py --resume <run_id>                           (continue)
  python m4_agents/demo4_credit_memo_workflow.py --resume <run_id> --decision approve        (approve later)
  python m4_agents/demo4_credit_memo_workflow.py --list
"""
import argparse
import json
import re
import sys
import uuid
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pydantic import BaseModel, Field

from common.config import get_settings
from common.llm import get_gateway
from common.ratios import match_company
from common.tools import compute_credit_ratios
from common.tracing import span
from m4_agents.harness import run_agent

RUNS = get_settings().runs_dir / "memo_runs"
MEMOS = get_settings().runs_dir / "memos"
RUNS.mkdir(parents=True, exist_ok=True)
MEMOS.mkdir(parents=True, exist_ok=True)
STEPS = ["researcher", "analyst", "writer", "reviewer", "approval", "finalise"]


class InjectedFailure(Exception):
    pass


# ----------------------------------------------------------------------------- state
def save(state):
    state["updated"] = datetime.now().isoformat(timespec="seconds")
    (RUNS / f"{state['run_id']}.json").write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")


def load(run_id):
    path = RUNS / f"{run_id}.json"
    if not path.exists():
        raise SystemExit(f"No run {run_id}. Use --list to see runs.")
    return json.loads(path.read_text(encoding="utf-8"))


def log(state, msg):
    state["history"].append(f"{datetime.now().strftime('%H:%M:%S')} {msg}")
    print("  " + msg)


# ----------------------------------------------------------------------------- the agents
def researcher(state):
    """Gathers facts. Tools: documents, graph, announcements. Cannot calculate or write the memo."""
    task = (f"Collect facts for a credit memo on {state['company']}: business, recent performance, debt and "
            "leverage, group companies it supports (guarantees, loans), rating drivers and downgrade triggers, "
            "and recent announcements. Return concise bullet points, each with its citation.")
    out = run_agent(task, tools=["search_documents", "query_company_graph", "get_announcements"], max_steps=8)
    return {"notes": out["answer"], "tool_calls": out["tool_calls"]}


def analyst(state):
    """Financial analyst: ratios are code; the model only comments on them."""
    ratios = {y: compute_credit_ratios(state["company"], y) for y in ("FY2025", "FY2026")}
    table = json.dumps({y: r.get("ratios", r) for y, r in ratios.items()}, indent=1)
    comment = get_gateway().text(
        f"Ratios computed in code for {state['company']}:\n{table}\n\nResearch notes:\n{state['steps']['researcher']['notes']}\n\n"
        "In 3 bullet points, explain the trend and compare it with any downgrade thresholds in the notes. "
        "Use the ratio values exactly as given.", task="default")
    return {"ratios": {y: r.get("ratios", r) for y, r in ratios.items()}, "commentary": comment}


def writer(state, issues=None):
    """Drafts the memo from the research notes and the ratio table. No tools."""
    fix = f"\n\nA reviewer found these issues in your previous draft; fix them all:\n{issues}" if issues else ""
    draft = get_gateway().text(
        f"Write a draft credit memo for {state['company']} in Markdown with sections: "
        "1. Summary, 2. Business and recent performance, 3. Financial risk (include a ratio table using the "
        "exact computed values), 4. Group support and contingent liabilities, 5. Rating sensitivities, "
        "6. Key monitorables. Keep every citation from the notes, e.g. [doc p.N]. Do not add facts that are not in the inputs. "
        "Do not recommend a rating; that is the committee's decision.\n\n"
        f"RESEARCH NOTES:\n{state['steps']['researcher']['notes']}\n\n"
        f"COMPUTED RATIOS:\n{json.dumps(state['steps']['analyst']['ratios'], indent=1)}\n\n"
        f"ANALYST COMMENTARY:\n{state['steps']['analyst']['commentary']}{fix}",
        task="writing")
    return {"draft": draft}


class Review(BaseModel):
    passed: bool = Field(description="True if the memo has no factual or citation problems")
    issues: list[str] = Field(description="Specific problems to fix; empty if passed")


def reviewer(state):
    """Checks the draft: deterministic ratio check first, then a model review of citations and claims."""
    draft = state["steps"]["writer"]["draft"]
    problems = []
    for year, r in state["steps"]["analyst"]["ratios"].items():
        v = r.get("net_debt_to_ebitda")
        if v is not None and year == "FY2026" and f"{v:.2f}".rstrip("0").rstrip(".") not in draft and f"{v:.1f}" not in draft:
            problems.append(f"{year} net debt to EBITDA should appear as {v} (computed in code).")
    uncited = [ln for ln in draft.splitlines() if re.search(r"\d", ln) and "|" not in ln
               and not re.search(r"\[[^\]]+p\.?\s*\d+\]", ln) and len(ln) > 60]
    review, _ = get_gateway().parse(
        [{"role": "user", "content":
          "Review this draft credit memo against the research notes. Flag: figures not in the notes or ratio table, "
          "missing citations, a rating recommendation (not allowed), and unsupported claims.\n\n"
          f"NOTES:\n{state['steps']['researcher']['notes']}\n\nRATIOS:\n{json.dumps(state['steps']['analyst']['ratios'])}"
          f"\n\nDRAFT:\n{draft}"}], Review, task="judge")
    issues = problems + review.issues + ([f"{len(uncited)} lines with figures but no citation"] if len(uncited) > 2 else [])
    return {"passed": review.passed and not problems, "issues": issues}


# ----------------------------------------------------------------------------- the workflow engine
def run(state, fail_at=None, decision=None, comments=""):
    gw = get_gateway()
    print(f"\nRun {state['run_id']} for {state['company']} (status: {state['status']})")
    with span("memo.workflow", tags={"feature": "credit-memo", "run_id": state["run_id"]}):
        for step in STEPS:
            if step in state["steps"]:
                print(f"  [skip] {step} already done")
                continue
            state["current_step"] = step
            try:
                if fail_at == step:
                    raise InjectedFailure(f"simulated crash in step '{step}'")
                if step == "researcher":
                    state["steps"][step] = researcher(state)
                elif step == "analyst":
                    state["steps"][step] = analyst(state)
                elif step == "writer":
                    state["steps"][step] = writer(state)
                elif step == "reviewer":
                    review = reviewer(state)
                    if not review["passed"] and state.get("revisions", 0) < 1:
                        log(state, f"reviewer found {len(review['issues'])} issue(s); sending back to writer once")
                        state["revisions"] = state.get("revisions", 0) + 1
                        state["steps"]["writer"] = writer(state, issues="\n".join(review["issues"]))
                        review = reviewer(state)
                    state["steps"][step] = review
                elif step == "approval":
                    print("\n" + "-" * 80 + "\n" + state["steps"]["writer"]["draft"] + "\n" + "-" * 80)
                    print("Reviewer:", "PASSED" if state["steps"]["reviewer"]["passed"] else "ISSUES REMAIN")
                    for i in state["steps"]["reviewer"]["issues"]:
                        print("   -", i)
                    if decision is None:
                        if not sys.stdin.isatty():
                            state["status"] = "awaiting_approval"
                            log(state, "waiting for analyst approval (resume with --decision approve|reject)")
                            save(state)
                            return state
                        decision = input("\nANALYST: approve / reject / later ? ").strip().lower() or "later"
                        if decision == "later":
                            state["status"] = "awaiting_approval"
                            log(state, "analyst will decide later; state saved")
                            save(state)
                            return state
                        comments = input("Comments (optional): ").strip()
                    state["steps"][step] = {"decision": decision, "by": gw.settings.user, "comments": comments,
                                            "at": datetime.now().isoformat(timespec="seconds")}
                    if decision != "approve":
                        state["status"] = "rejected"
                        log(state, f"rejected by {gw.settings.user}: {comments}")
                        save(state)
                        return state
                elif step == "finalise":
                    a = state["steps"]["approval"]
                    memo = (state["steps"]["writer"]["draft"] +
                            f"\n\n---\nDRAFT approved for committee discussion by {a['by']} at {a['at']}. "
                            f"Comments: {a['comments'] or 'none'}. Generated by AI from cited sources; "
                            "the rating decision rests with the rating committee.\n")
                    path = MEMOS / f"{re.sub(r'[^a-z0-9]+', '_', state['company'].lower())}_{state['run_id']}.md"
                    path.write_text(memo, encoding="utf-8")
                    state["steps"][step] = {"memo_file": str(path)}
                    state["status"] = "completed"
                log(state, f"step '{step}' done")
                save(state)
            except Exception as e:
                state["status"] = "failed"
                log(state, f"step '{step}' FAILED: {e}. Fix the cause, then: --resume {state['run_id']}")
                save(state)
                return state
    print(f"\nFinal memo: {state['steps']['finalise']['memo_file']}")
    return state


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--company", default="Aranya Steel & Power")
    p.add_argument("--resume")
    p.add_argument("--fail-at", choices=STEPS)
    p.add_argument("--decision", choices=["approve", "reject"])
    p.add_argument("--comments", default="")
    p.add_argument("--list", action="store_true")
    a = p.parse_args()
    if a.list:
        for f in sorted(RUNS.glob("*.json")):
            s = json.loads(f.read_text(encoding="utf-8"))
            print(f"{s['run_id']}  {s['company']:32s} {s['status']:18s} at step {s.get('current_step')}  {s['updated']}")
        raise SystemExit
    if a.resume:
        state = load(a.resume)
        state["status"] = "running"
    else:
        company = match_company(a.company) or a.company
        state = {"run_id": uuid.uuid4().hex[:8], "company": company, "status": "running", "steps": {},
                 "history": [], "created": datetime.now().isoformat(timespec="seconds")}
        save(state)
    run(state, fail_at=a.fail_at, decision=a.decision, comments=a.comments)
    print(f"\nState file: {RUNS / (state['run_id'] + '.json')}  (status: {state['status']})")
