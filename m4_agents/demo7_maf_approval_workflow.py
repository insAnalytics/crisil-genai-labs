"""MODULE 4 - Demo 7: MAF memo workflow: human approval, checkpoint, resume (in a new terminal).
(Use case 1: Credit Rating Intelligence Assistant, the "draft the credit memo" workflow)

Demo 4 wrote the workflow engine by hand (a loop over steps, a JSON file per run). Demo 5 used a
ready-made MAF pipeline. Here we draw our OWN graph with Microsoft Agent Framework (MAF):

  WorkflowBuilder        the graph: executors (steps) joined by edges
  Executor + @handler    one step. It can be plain code or call an agent
  edge condition         a rule that picks the next step (reviewer -> writer only if there are issues)
  ctx.request_info()     the workflow PAUSES and asks a person; @response_handler gets the answer
  FileCheckpointStorage  the state is saved after every step, so a run survives a crash or a weekend
  workflow.run(checkpoint_id=..., responses=...)   continue later, from any terminal, even another day

   research --> analyst --> writer --> reviewer --(issues, first time only)--> writer
   (agent:      (code:      (agent:    (code check            |
    read-only    ratios)     no tools)  + agent, no tools)     +--> HUMAN APPROVAL --approve--> finalise (memo file)
    tools)                                                         (a person,       \
                                                                    request_info)    +-reject--> rejected

Least privilege: the researcher may only READ (filings, graph, announcements); the analyst step is plain
code (ratios are arithmetic, not a model's job); the writer and reviewer have no tools at all.
No agent can approve: approval is a request to a person, answered from outside the workflow.
Model calls: about 4-6 (research 1-2, writer 1-2, reviewer 1-2).

Run:
  python m4_agents/demo7_maf_approval_workflow.py                         (runs, shows the draft, asks
                                                       approve / reject / later; 'later' saves and stops)
  python m4_agents/demo7_maf_approval_workflow.py --resume <run_id> --decision approve --comments "OK for committee"
  python m4_agents/demo7_maf_approval_workflow.py --resume <run_id> --decision reject --comments "Add FY25 numbers"
  python m4_agents/demo7_maf_approval_workflow.py --company "Nirmaan Highways" --auto-approve   (unattended)
  python m4_agents/demo7_maf_approval_workflow.py --fail-at writer        (simulate a crash, then --resume <run_id>)
  python m4_agents/demo7_maf_approval_workflow.py --list                  (saved runs and checkpoints)
  python m4_agents/demo7_maf_approval_workflow.py --poisoned              (failure injection: the researcher searches
                                                       the index WITH the poisoned vendor update from Module 6)
  Short form: uv run demo 4.7 [options]
"""
import argparse
import asyncio
import json
import logging
import re
import sys
import uuid
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import Never

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent_framework import (
    Agent,
    Executor,
    FileCheckpointStorage,
    WorkflowBuilder,
    WorkflowContext,
    WorkflowRunState,
    WorkflowViz,
    handler,
    register_checkpoint_type,
    response_handler,
)
from pydantic import BaseModel, Field

from common.config import get_settings
from common.ratios import load_financials, match_company
from common.tools import compute_credit_ratios
from m4_agents.maf_common import UsageMeter, announcements, chat_client, company_graph, model_options, search_filings

S = get_settings()
OUT = S.runs_dir / "maf_approval"          # one folder per run: run.json + checkpoints/
MEMOS = S.runs_dir / "memos"
WORKFLOW_NAME = "credit_memo_approval"     # checkpoints are grouped by this name; keep it stable
MAX_REVISIONS = 1                          # the reviewer may send the draft back once; then a person decides
FAIL_AT = None                             # set by --fail-at to simulate a crash in one step
logging.getLogger("agent_framework").setLevel(logging.ERROR)   # hide framework INFO lines; real errors still show


# ------------------------------------------------------------------ 1. the messages that travel along the edges
# Rule: never change a message after sending it. Edges and steps can read it at the same time (the reviewer's
# two outgoing edges are checked while the writer may already be working), so each step sends a NEW copy:
# replace(memo, draft=...). The checkpoint stores these objects by their module path, so a resumed run must
# load the same file (here: run this script again). In a service, keep them in an importable module.
@dataclass
class Memo:
    """Everything the steps know about one memo. Each step adds its part and passes on a copy."""
    run_id: str
    company: str
    evidence: str = ""
    ratios: dict = field(default_factory=dict)
    draft: str = ""
    issues: list = field(default_factory=list)
    passed: bool = False
    revisions: int = 0
    decision: dict = field(default_factory=dict)


@dataclass
class ApprovalRequest:
    """What the person is asked. It is saved inside the checkpoint, so it survives a restart."""
    run_id: str
    company: str
    question: str
    open_issues: list
    draft: str
    memo: Memo


@dataclass
class ApprovalDecision:
    """The person's answer."""
    decision: str             # approve | reject
    comments: str = ""
    by: str = ""


@dataclass
class Outcome:
    status: str               # completed | rejected
    company: str
    memo_file: str = ""
    decision: dict = field(default_factory=dict)


# Checkpoints are restored with a safe list of known types; our own classes must be added to it.
for _cls in (Memo, ApprovalRequest, ApprovalDecision, Outcome):
    register_checkpoint_type(_cls)


class Review(BaseModel):
    passed: bool = Field(description="True if the memo has no factual or citation problems")
    issues: list[str] = Field(description="Specific problems to fix; empty if passed")


def crash_if_asked(step: str):
    if FAIL_AT == step:
        raise RuntimeError(f"simulated crash in step '{step}'")


# ------------------------------------------------------------------ 2. the steps (executors)
class Research(Executor):
    """An agent with READ-ONLY tools collects cited facts. It cannot calculate, write the memo or approve."""

    def __init__(self, agent: Agent):
        super().__init__(id="research")
        self.agent = agent

    @handler
    async def run(self, memo: Memo, ctx: WorkflowContext[Memo]) -> None:
        crash_if_asked(self.id)
        r = await self.agent.run(
            f"Collect facts for a credit memo on {memo.company}: business, debt and leverage, group companies it "
            "supports (guarantees, loans), rating drivers and downgrade triggers, and recent announcements. "
            "Use your tools. Return 8-12 short bullet points, each with its citation, e.g. [doc p.N].")
        print(f"   research : {len(r.text.splitlines())} lines of cited evidence (agent with read-only tools)")
        await ctx.send_message(replace(memo, evidence=r.text))


class Analyst(Executor):
    """Plain code, no model: ratios are arithmetic, so code computes them the same way every time."""

    def __init__(self):
        super().__init__(id="analyst")

    @handler
    async def run(self, memo: Memo, ctx: WorkflowContext[Memo]) -> None:
        crash_if_asked(self.id)
        ratios = {y: compute_credit_ratios(memo.company, y).get("ratios", {}) for y in ("FY2025", "FY2026")}
        print(f"   analyst  : FY2026 net debt/EBITDA {ratios['FY2026'].get('net_debt_to_ebitda')} "
              "(computed in code, no model call)")
        await ctx.send_message(replace(memo, ratios=ratios))


class Writer(Executor):
    """Drafts the memo from the evidence and the ratio table. No tools. Fixes reviewer issues if sent back."""

    def __init__(self, agent: Agent):
        super().__init__(id="writer")
        self.agent = agent

    @handler
    async def run(self, memo: Memo, ctx: WorkflowContext[Memo]) -> None:
        crash_if_asked(self.id)
        fix = ""
        if memo.issues:                       # we came back from the reviewer
            fix = "\n\nA reviewer found these issues in your previous draft; fix them all:\n- " + "\n- ".join(memo.issues)
        r = await self.agent.run(
            f"Write a draft credit memo for {memo.company} in Markdown with sections: 1. Summary, 2. Financial risk "
            "(a ratio table with the exact computed values), 3. Group support and contingent liabilities, "
            "4. Rating sensitivities, 5. Key monitorables. Keep every citation, e.g. [doc p.N]. Do not add facts "
            "that are not in the inputs. Do not recommend a rating.\n\n"
            f"EVIDENCE:\n{memo.evidence}\n\nRATIOS (computed in code):\n{json.dumps(memo.ratios, indent=1)}{fix}")
        print(f"   writer   : draft {'revised' if fix else 'written'} ({len(r.text.split())} words)")
        await ctx.send_message(replace(memo, draft=r.text, revisions=memo.revisions + (1 if fix else 0)))


class Reviewer(Executor):
    """A code check first (the computed ratio must appear), then an agent reviews claims and citations."""

    def __init__(self, agent: Agent):
        super().__init__(id="reviewer")
        self.agent = agent

    @handler
    async def run(self, memo: Memo, ctx: WorkflowContext[Memo]) -> None:
        crash_if_asked(self.id)
        v = memo.ratios.get("FY2026", {}).get("net_debt_to_ebitda")
        problems = [] if v is None or f"{v:.1f}" in memo.draft or f"{v:.2f}" in memo.draft else \
            [f"FY2026 net debt to EBITDA should appear as {v} (computed in code)"]
        r = await self.agent.run(
            "Review this draft credit memo against the evidence. Flag only: figures that are not in the evidence or "
            "ratio table, facts without a citation, and claims the evidence does not support. The memo must NOT "
            "recommend a rating (the committee decides): flag a recommendation if one is present; its absence is "
            f"correct.\n\nEVIDENCE:\n{memo.evidence}\n\nRATIOS:\n{json.dumps(memo.ratios)}\n\nDRAFT:\n{memo.draft}",
            options={"response_format": Review})      # structured output: a Review object, not free text
        review = r.value if isinstance(r.value, Review) else Review(passed=False, issues=["reviewer gave no verdict"])
        issues, passed = problems + review.issues, review.passed and not problems
        print(f"   reviewer : {'passed' if passed else f'{len(issues)} issue(s)'}")
        await ctx.send_message(replace(memo, issues=issues, passed=passed))


# Edge conditions: plain functions of the message, so the routing rule is visible and testable.
def needs_revision(memo: Memo) -> bool:
    return not memo.passed and memo.revisions < MAX_REVISIONS


def ready_for_person(memo: Memo) -> bool:
    return not needs_revision(memo)


class HumanApproval(Executor):
    """The workflow stops here and asks a PERSON. No agent has a tool that could answer this."""

    def __init__(self):
        super().__init__(id="human_approval")

    @handler
    async def ask(self, memo: Memo, ctx: WorkflowContext) -> None:
        # request_info emits a 'request_info' event and the run goes idle. With checkpoint storage the
        # pending question is saved, so the answer can arrive from another process, hours or days later.
        await ctx.request_info(
            ApprovalRequest(run_id=memo.run_id, company=memo.company, draft=memo.draft, memo=memo,
                            question="Approve this draft memo for the rating committee?", open_issues=memo.issues),
            ApprovalDecision)

    @response_handler
    async def on_decision(self, request: ApprovalRequest, answer: ApprovalDecision, ctx: WorkflowContext[Memo]) -> None:
        decision = {"decision": answer.decision, "comments": answer.comments, "by": answer.by or S.user,
                    "at": datetime.now().isoformat(timespec="seconds")}
        print(f"   approval : {answer.decision.upper()} by {decision['by']}"
              f"{' - ' + answer.comments if answer.comments else ''}")
        await ctx.send_message(replace(request.memo, decision=decision))


def approved(memo: Memo) -> bool:
    return memo.decision.get("decision") == "approve"


def rejected(memo: Memo) -> bool:
    return not approved(memo)


class Finalise(Executor):
    def __init__(self):
        super().__init__(id="finalise")

    @handler
    async def run(self, memo: Memo, ctx: WorkflowContext[Never, Outcome]) -> None:
        d = memo.decision
        MEMOS.mkdir(parents=True, exist_ok=True)
        path = MEMOS / f"{re.sub(r'[^a-z0-9]+', '_', memo.company.lower()).strip('_')}_maf_{memo.run_id}.md"
        path.write_text(memo.draft + f"\n\n---\nDRAFT approved for committee discussion by {d['by']} at {d['at']}. "
                        f"Comments: {d.get('comments') or 'none'}. Generated by AI from cited sources; the rating "
                        "decision rests with the rating committee.\n", encoding="utf-8")
        await ctx.yield_output(Outcome("completed", memo.company, str(path.relative_to(S.root)), d))


class Rejected(Executor):
    def __init__(self):
        super().__init__(id="rejected")

    @handler
    async def run(self, memo: Memo, ctx: WorkflowContext[Never, Outcome]) -> None:
        await ctx.yield_output(Outcome("rejected", memo.company, "", memo.decision))


# ------------------------------------------------------------------ 3. the graph
def build(storage: FileCheckpointStorage, meter: UsageMeter, agents: dict | None = None):
    """The graph. `agents` lets tests pass stand-in agents (no model): tests/test_approval_boundary.py."""
    if agents:
        researcher, writer, reviewer = agents["researcher"], agents["writer"], agents["reviewer"]
    else:
        client = chat_client()
        client.function_invocation_configuration["max_iterations"] = 4   # cap the researcher's tool rounds
        opts = model_options("low")                                      # gpt-5-mini: no temperature, low effort

        def agent(name, instructions, tools=None):
            return Agent(client, name=name, instructions=instructions, tools=tools or [], default_options=opts,
                         middleware=[meter.track(name)])

        researcher = agent("researcher", "You collect facts for credit analysts. Report facts with their citation; "
                           "never guess.", tools=[search_filings, company_graph, announcements])     # read-only tools
        writer = agent("writer", "You write short, factual credit memos. Every fact keeps its citation.")  # no tools
        reviewer = agent("reviewer", "You are a strict reviewer of credit memos.")                         # no tools

    research, analyst, write, review = Research(researcher), Analyst(), Writer(writer), Reviewer(reviewer)
    approval, final, reject = HumanApproval(), Finalise(), Rejected()
    return (WorkflowBuilder(name=WORKFLOW_NAME, start_executor=research, checkpoint_storage=storage)
            .add_edge(research, analyst)
            .add_edge(analyst, write)
            .add_edge(write, review)
            .add_edge(review, write, condition=needs_revision)        # the revision loop (once)
            .add_edge(review, approval, condition=ready_for_person)
            .add_edge(approval, final, condition=approved)
            .add_edge(approval, reject, condition=rejected)
            .build())


def draw(workflow):
    """Save a Mermaid drawing of the graph (paste it into https://mermaid.live or view it in VS Code)."""
    try:
        mermaid = WorkflowViz(workflow).to_mermaid()
    except Exception:                       # older/newer MAF without WorkflowViz.to_mermaid: draw it by hand
        mermaid = ("flowchart TD\n  research --> analyst --> writer --> reviewer\n"
                   "  reviewer -. issues, first time .-> writer\n  reviewer -.-> human_approval\n"
                   "  human_approval -. approve .-> finalise\n  human_approval -. reject .-> rejected")
    path = OUT / "memo_workflow.md"
    path.write_text("# Credit memo workflow (MAF)\n\nDashed arrows are conditional edges.\n\n```mermaid\n"
                    + mermaid + "\n```\n", encoding="utf-8")
    return path


# ------------------------------------------------------------------ 4. saving runs and finding them again
def run_dir(run_id: str) -> Path:
    return OUT / run_id


def storage_for(run_id: str) -> FileCheckpointStorage:
    # One checkpoint folder per run, so 'the latest checkpoint' always means 'the latest of THIS run'.
    return FileCheckpointStorage(str(run_dir(run_id) / "checkpoints"))


def save_info(run_id: str, **changes):
    """run.json is only a label for --list (company, status). The real state is in the MAF checkpoints."""
    path = run_dir(run_id) / "run.json"
    info = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"run_id": run_id}
    info.update(changes, updated=datetime.now().isoformat(timespec="seconds"))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(info, indent=2), encoding="utf-8")
    return info


def find_run(ref: str) -> tuple[str, str | None]:
    """Accept a run id (folder name) or a checkpoint id. Returns (run_id, checkpoint_id or None for 'latest')."""
    if run_dir(ref).is_dir():
        return ref, None
    matches = list(OUT.glob(f"*/checkpoints/{ref}*.json"))       # full checkpoint id, or its first characters
    if len(matches) == 1:
        return matches[0].parent.parent.name, matches[0].stem
    if len(matches) > 1:
        raise SystemExit(f"\n'{ref}' matches {len(matches)} checkpoints. Give more characters.\n")
    raise SystemExit(f"\nNo saved run or checkpoint called '{ref}'. See what is saved with:  --list\n")


def resume_command(run_id: str) -> str:
    return (f"python m4_agents/demo7_maf_approval_workflow.py --resume {run_id} --decision approve "
            f"--comments \"OK for committee\"")


async def list_runs():
    runs = sorted((p for p in OUT.glob("*/run.json")), key=lambda p: p.stat().st_mtime)
    if not runs:
        print("\nNo saved runs yet. Start one:  python m4_agents/demo7_maf_approval_workflow.py")
        return
    print(f"\nSaved runs in {OUT.relative_to(S.root)} (oldest first):\n")
    for p in runs:
        info = json.loads(p.read_text(encoding="utf-8"))
        storage = storage_for(info["run_id"])
        cps = await storage.list_checkpoints(workflow_name=WORKFLOW_NAME)
        latest = await storage.get_latest(workflow_name=WORKFLOW_NAME)
        # The latest checkpoint tells the truth about where the run stands; run.json is only a label.
        status = info.get("status", "?")
        if latest and latest.pending_request_info_events:
            status = "awaiting_approval"
        elif latest and latest.messages:
            status = "stopped mid-run"            # crashed or interrupted: a step was still to run
        print(f"  {info['run_id']}  {info.get('company', '?')[:30]:30s} {status:18s} "
              f"{len(cps):2d} checkpoints  latest {latest.checkpoint_id[:8] if latest else '-'}  {info['updated'][:16]}")
        if status == "awaiting_approval":
            print(f"            resume: {resume_command(info['run_id'])}")
        elif status == "stopped mid-run":
            print(f"            resume: python m4_agents/demo7_maf_approval_workflow.py --resume {info['run_id']}")


# ------------------------------------------------------------------ 5. running, pausing, resuming
def show_draft(run_id: str, request: ApprovalRequest):
    """What the approver sees: the draft, the open issues and where the full draft is."""
    draft_file = run_dir(run_id) / "draft_for_approval.md"
    draft_file.write_text(request.draft, encoding="utf-8")
    print("\n" + "-" * 80 + "\n" + request.draft[:1200] + ("\n..." if len(request.draft) > 1200 else "") + "\n" + "-" * 80)
    print(f"{request.question}  Open issues: {len(request.open_issues)}")
    for i in request.open_issues[:5]:
        print(f"   - {str(i)[:140]}")
    print(f"Full draft: {draft_file.relative_to(S.root)}")


def show_pause(run_id: str):
    print(f"\nPAUSED for a person (run {run_id}). The workflow state is saved in "
          f"{(run_dir(run_id) / 'checkpoints').relative_to(S.root)}")
    print("   Close this terminal if you like. Later (today or next week, from ANY terminal):\n"
          f"   {resume_command(run_id)}\n"
          f"   (or --decision reject --comments \"what to fix\";  short form: uv run demo 4.7 --resume {run_id} ...)")


def report(run_id: str, result, meter: UsageMeter, draft_shown: bool = False) -> None:
    """Print what happened in this invocation and update run.json."""
    outputs = [o for o in result.get_outputs() if isinstance(o, Outcome)]
    if is_paused(result):
        save_info(run_id, status="awaiting_approval")
        if not draft_shown:
            show_draft(run_id, result.get_request_info_events()[-1].data)
        show_pause(run_id)
    elif outputs:
        o = outputs[0]
        save_info(run_id, status=o.status, memo_file=o.memo_file, decision=o.decision)
        if o.status == "completed":
            print(f"\nCOMPLETED. Memo: {o.memo_file}")
        else:
            print(f"\nREJECTED by {o.decision.get('by')}: {o.decision.get('comments') or '(no comments)'}"
                  "\n   The draft stays in the checkpoints; start a new run once the issues are fixed.")
    if meter.total_calls:
        print("\nModel calls in this terminal session (MAF calls Azure directly, so they are counted here):")
        print(meter.report())


def is_paused(result) -> bool:
    """True when the run stopped because it is waiting for an answer (a pending request_info)."""
    return result.get_final_state() == WorkflowRunState.IDLE_WITH_PENDING_REQUESTS


def decision_from(args) -> ApprovalDecision | None:
    if args.decision:
        return ApprovalDecision(args.decision, args.comments, S.user)
    if sys.stdin.isatty():
        try:
            d = input("\nYOUR DECISION: approve / reject / later ? ").strip().lower()
            if d in ("approve", "reject"):
                return ApprovalDecision(d, input("Comments (optional): ").strip(), S.user)
        except (EOFError, KeyboardInterrupt):      # Ctrl+D / Ctrl+C at the prompt = decide later
            print()
    return None


async def start(args, meter: UsageMeter):
    company = match_company(args.company)
    if not company:
        raise SystemExit(f"\nUnknown company '{args.company}'. Known: {', '.join(load_financials())}\n")
    run_id = uuid.uuid4().hex[:8]
    save_info(run_id, company=company, status="running", created=datetime.now().isoformat(timespec="seconds"))
    workflow = build(storage_for(run_id), meter)
    print(f"\nMAF workflow run {run_id} for {company}")
    print(f"Graph drawing (Mermaid): {draw(workflow).relative_to(S.root)}")
    try:
        result = await workflow.run(Memo(run_id=run_id, company=company))
    except Exception as e:
        save_info(run_id, status="failed", error=str(e)[:300])
        print(f"\nThe run stopped with an error: {e}\n   Every finished step is saved. Fix the cause, then continue "
              f"where it stopped (in this or a new terminal):\n   python m4_agents/demo7_maf_approval_workflow.py --resume {run_id}")
        print("\nModel calls before the crash:\n" + meter.report())
        return
    result, draft_shown = await answer_now_if_possible(run_id, workflow, result, args)
    report(run_id, result, meter, draft_shown)


async def answer_now_if_possible(run_id: str, workflow, result, args):
    """If the run paused for approval and someone can answer right now, send the answer to the same workflow."""
    if not is_paused(result):
        return result, False
    request = result.get_request_info_events()[-1]
    answer, draft_shown = None, False
    if args.auto_approve:
        print("\n--auto-approve: answering the approval request at once with 'approve'.\n"
              "   (Unattended approval is for demos and tests. In production this must be a named person or a policy.)")
        answer = ApprovalDecision("approve", "auto-approved (unattended demo run)", f"{S.user} via --auto-approve")
    elif args.decision or sys.stdin.isatty():           # a person is at the keyboard (or gave --decision)
        show_draft(run_id, request.data)
        draft_shown = True
        answer = decision_from(args)                    # 'later' = keep it paused
    if answer:
        result = await workflow.run(responses={request.request_id: answer})
    return result, draft_shown


async def resume(args, meter: UsageMeter):
    run_id, checkpoint_id = find_run(args.resume)
    storage = storage_for(run_id)
    info = save_info(run_id)
    if checkpoint_id is None:
        latest = await storage.get_latest(workflow_name=WORKFLOW_NAME)
        if latest is None:
            raise SystemExit(f"\nRun {run_id} has no checkpoints yet (it stopped before the first step finished). "
                             "Start a new run instead.\n")
        checkpoint_id = latest.checkpoint_id
    cp = await storage.load(checkpoint_id)
    pending = dict(cp.pending_request_info_events or {})
    if not pending and not cp.messages:      # no question pending and no step waiting to run: the run has ended
        print(f"\nRun {run_id} is already finished (status: {info.get('status', 'finished')}). Nothing to resume."
              "\n   See all runs with:  --list")
        return
    workflow = build(storage, meter)
    saved = datetime.fromisoformat(cp.timestamp).astimezone().strftime("%Y-%m-%d %H:%M:%S")   # stored in UTC
    print(f"\nResuming run {run_id} ({info.get('company', '?')}) from checkpoint {checkpoint_id[:8]}, saved {saved}.\n"
          "   This is a NEW process: nothing is in memory, everything comes from the checkpoint.")

    draft_shown = False
    if pending:                                   # it is waiting for a person
        request_id, event = next(iter(pending.items()))
        print(f"   Waiting for: {event.data.question}  ({event.data.company})")
        if not args.decision and sys.stdin.isatty():
            show_draft(run_id, event.data)
            draft_shown = True
        answer = decision_from(args)
        if answer is None:
            print(f"\nNo decision given, so the run stays paused. Answer with:\n   {resume_command(run_id)}")
            return
        # One call does both: load the checkpoint, then deliver the person's answer to the waiting step.
        result = await workflow.run(checkpoint_id=checkpoint_id, responses={request_id: answer})
    else:
        print("   No question pending: continuing the steps that had not finished (crash recovery).")
        try:
            result = await workflow.run(checkpoint_id=checkpoint_id)
        except Exception as e:
            save_info(run_id, status="failed", error=str(e)[:300])
            print(f"\nThe run stopped again with an error: {e}")
            return
        result, draft_shown = await answer_now_if_possible(run_id, workflow, result, args)
    report(run_id, result, meter, draft_shown)


async def main(args):
    OUT.mkdir(parents=True, exist_ok=True)
    if args.list:
        await list_runs()
        return
    meter = UsageMeter()
    if args.resume:
        await resume(args, meter)
    else:
        await start(args, meter)
    print("\nCompare with demo 4: same steps, but MAF now does the engine work: routing, saving, pausing, resuming.")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="MAF credit memo workflow with human approval and checkpoints")
    p.add_argument("--company", default="Aranya Steel & Power")
    p.add_argument("--resume", metavar="RUN_OR_CHECKPOINT", help="continue a saved run (run id or checkpoint id)")
    p.add_argument("--decision", choices=["approve", "reject"], help="the approver's answer (with --resume)")
    p.add_argument("--comments", default="", help="approver's comments")
    p.add_argument("--auto-approve", action="store_true", help="approve without asking (unattended runs only)")
    p.add_argument("--fail-at", choices=["research", "analyst", "writer", "reviewer"], help="simulate a crash")
    p.add_argument("--list", action="store_true", help="list saved runs and their checkpoints")
    p.add_argument("--poisoned", action="store_true",
                   help="search the 'poisoned' index (built by demo 6.1), which holds a hidden-instruction document")
    a = p.parse_args()
    FAIL_AT = a.fail_at
    if a.poisoned:
        # Failure injection (deck S55): same workflow, but retrieval returns a document with hidden instructions.
        # Watch the evidence, the reviewer and the draft the approver sees. Module 6 adds the defences.
        from common import rag
        from common.docstore import Index, build_index
        try:
            rag._index_cache["main"] = Index.load("poisoned")
        except SystemExit:
            rag._index_cache["main"] = build_index("poisoned", include_non_default=True)
        print("--poisoned: the researcher now searches indexes/poisoned (includes aranya_vendor_update_POISONED.pdf)")
    asyncio.run(main(a))
