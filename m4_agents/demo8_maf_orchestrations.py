"""MODULE 4 - Demo 8: MAF orchestration patterns: concurrent and group chat (early-warning review).
(Use case 4: Corporate Monitoring & Early Warning, a second look at a borrower company)

Several agents, each a specialist with only the tools it needs, review the same company:
  announcement_monitor     tool: announcements   -> warning signals from filings and news
  credit_analyst           tool: credit_ratios   -> FY2025 vs FY2026 ratios (computed in code)
  group_exposure_analyst   tool: company_graph   -> group companies, guarantees, who is hit by a default
  committee_writer         no tools              -> a one-page early-warning note (no rating advice)

Pattern A - CONCURRENT (ConcurrentBuilder): fan out, then fan in.
                    +--> announcement_monitor   --+
    the company  ---+--> credit_analyst         --+--> committee aggregator (writer agent) --> note
                    +--> group_exposure_analyst --+
  The three specialists work at the same time on the same question; the aggregator combines them.

Pattern B - GROUP CHAT (GroupChatBuilder): a manager decides who speaks next.
    chair (manager) --picks--> a specialist --speaks--> chair --picks--> ... --> committee_writer --> stop
  Everyone sees the shared conversation, so a later speaker can build on (or question) an earlier one.
  The chair is an agent, but the RULES are code: every specialist is heard before the writer, no one speaks
  twice in a row, the last of MAX_ROUNDS turns (the termination limit) always goes to the writer, and the
  chat stops once the writer has written the note. (Without that last rule, a live test with gpt-5-mini kept
  asking the specialists for "one more clarification" until the limit, and no note was written.)

Which pattern when? (all five ship with MAF, in agent_framework.orchestrations)
  Sequential  steps in a fixed order, each builds on the last (demo 5: research -> analysis -> memo).
  Concurrent  independent views of the same input, in parallel, then combined (pattern A). Fast; no talk.
  Group chat  a discussion steered by a manager; agents react to each other (pattern B). More calls.
  Handoff     one agent passes the whole case to a better-suited agent (a help desk routing a query).
  Magentic    a planning manager makes and revises a plan for an open-ended task. Most flexible, most
              calls and least predictable: keep it for research-style problems, not regulated workflows.
  For a fixed, auditable process with approvals, draw your own graph instead (demo 7).

Run:  python m4_agents/demo8_maf_orchestrations.py                         (both patterns, Aranya Steel)
      python m4_agents/demo8_maf_orchestrations.py --pattern concurrent
      python m4_agents/demo8_maf_orchestrations.py --pattern groupchat --company "Sudhan Housing Finance"
      Short form: uv run demo 4.8 [options]
"""
import argparse
import asyncio
import logging
import re
import sys
import time
from pathlib import Path
from typing import Literal, Never

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent_framework import Agent, AgentExecutorResponse, Executor, WorkflowContext, handler
from agent_framework.orchestrations import ConcurrentBuilder, GroupChatBuilder, GroupChatState
from pydantic import BaseModel, Field

from common.config import get_settings
from common.ratios import load_financials, match_company
from m4_agents.maf_common import UsageMeter, announcements, chat_client, company_graph, credit_ratios, model_options

S = get_settings()
OUT = S.runs_dir / "maf_orchestrations"
MAX_ROUNDS = 6               # group chat termination limit: never more than 6 turns, whatever the chair says
SPECIALISTS = ["announcement_monitor", "credit_analyst", "group_exposure_analyst"]
WRITER = "committee_writer"
for _name in ("agent_framework", "agent_framework_orchestrations"):   # hide framework notices; we print our own
    logging.getLogger(_name).setLevel(logging.ERROR)

NOTE_FORMAT = ("Write the early-warning note in Markdown, under 300 words: 1. Summary (3 lines), 2. Signals by "
               "severity (High / Medium / Low, each with its source), 3. Numbers to watch, 4. Suggested next steps "
               "for the analyst. Keep citations. Do not recommend a rating: the committee decides.")


# ------------------------------------------------------------------ the agents (least privilege)
def make_agents(client, meter: UsageMeter) -> dict[str, Agent]:
    """Fresh agents for each pattern. Each gets ONLY the tool it needs, and no tool can write or approve."""
    client.function_invocation_configuration["max_iterations"] = 3    # at most 3 model round trips per answer
    opts = model_options("low")      # gpt-5-mini: no temperature, low reasoning effort

    def agent(name, instructions, tools=None):
        return Agent(client, name=name, instructions=instructions, tools=tools or [], default_options=opts,
                     middleware=[meter.track(name)])       # the meter counts this agent's model calls

    return {
        "announcement_monitor": agent(
            "announcement_monitor", "You watch exchange filings and news for a credit rating agency. Call the "
            "announcements tool for the company, then list the early-warning signals (pledges, auditor or management "
            "changes, delays, results) in 3-5 bullets with date and source. Facts only; never guess.",
            tools=[announcements]),
        "credit_analyst": agent(
            "credit_analyst", "You are a senior credit analyst. Call credit_ratios for FY2025 and FY2026 and explain "
            "the trend in 3 bullets. Never do arithmetic yourself: use the computed values exactly.",
            tools=[credit_ratios]),
        "group_exposure_analyst": agent(
            "group_exposure_analyst", "You map group exposure. Call company_graph (question 'exposure_if_default' "
            "or 'relationships') and say in 3 bullets which group companies, guarantees or shared directors "
            "matter for this borrower.",
            tools=[company_graph]),
        WRITER: agent(
            WRITER, "You write short, factual early-warning notes for a rating committee. Every fact keeps its "
            "source. You never recommend a rating."),
    }


def short(text: str, n: int = 260) -> str:
    t = " ".join((text or "").split())
    return t if len(t) <= n else t[:n].rsplit(" ", 1)[0] + " ..."


def save(name: str, company: str, body: str) -> Path:
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / f"{name}_{re.sub(r'[^a-z0-9]+', '_', company.lower()).strip('_')}.md"
    path.write_text(body, encoding="utf-8")
    return path


# ------------------------------------------------------------------ pattern A: concurrent
class CommitteeAggregator(Executor):
    """Fan-in step: receives every specialist's answer at once and asks the writer to combine them."""

    def __init__(self, writer: Agent, company: str):
        super().__init__(id="committee_aggregator")
        self.writer, self.company = writer, company

    @handler
    async def combine(self, results: list[AgentExecutorResponse], ctx: WorkflowContext[Never, dict]) -> None:
        findings = {r.executor_id: r.agent_response.text for r in results}
        brief = "\n\n".join(f"FROM {who.upper()}:\n{text}" for who, text in findings.items())
        note = await self.writer.run(f"Company: {self.company}\n\n{brief}\n\n{NOTE_FORMAT}")
        await ctx.yield_output({"findings": findings, "note": note.text})


async def run_concurrent(company: str, meter: UsageMeter) -> Path:
    print("\n" + "=" * 80 + "\nPATTERN A - CONCURRENT: three specialists in parallel, then one combined note\n" + "=" * 80)
    agents = make_agents(chat_client(), meter)
    workflow = (ConcurrentBuilder(participants=[agents[n] for n in SPECIALISTS])
                .with_aggregator(CommitteeAggregator(agents[WRITER], company))
                .build())
    t0 = time.perf_counter()
    result = await workflow.run(f"Early-warning review of {company}. Look only at your own area.")
    secs = time.perf_counter() - t0
    out = result.get_outputs()[0]
    print("\nWho did what:")
    for who, text in out["findings"].items():
        print(f"  [{who}] {short(text)}")
    print(f"  [{WRITER}] combined the three into the note below ({secs:.1f} s for the whole pattern)")
    print("\n--- early-warning note ---\n" + out["note"])
    body = (f"# Early-warning note: {company} (concurrent pattern)\n\n{out['note']}\n\n## Specialist findings\n\n"
            + "\n\n".join(f"### {who}\n\n{text}" for who, text in out["findings"].items()))
    return save("concurrent", company, body)


# ------------------------------------------------------------------ pattern B: group chat with a chair
class NextSpeaker(BaseModel):
    """The chair's decision. Literal = the model can only name a real participant (structured output)."""
    next_speaker: Literal["committee_writer", "announcement_monitor", "credit_analyst", "group_exposure_analyst"]
    reason: str = Field(description="One short sentence: why this participant now")


class Chair:
    """The group chat manager: an agent proposes the next speaker, code enforces the house rules."""

    def __init__(self, agent: Agent):
        self.agent = agent
        self.log: list[str] = []

    async def select(self, state: GroupChatState) -> str:
        spoken = [m.author_name for m in state.conversation if m.author_name in state.participants]
        transcript = "\n".join(f"{m.author_name or m.role}: {short(m.text, 400)}" for m in state.conversation)
        turns_left = MAX_ROUNDS - state.current_round
        r = await self.agent.run(
            f"You chair an early-warning review. Participants: {', '.join(state.participants)}.\n"
            f"Conversation so far:\n{transcript}\n\nTurns left, including this one: {turns_left}. Who should speak "
            f"next? Pick a specialist only if their view is missing or a specific question is still open. As soon as "
            f"each specialist has spoken once and the picture is clear, choose {WRITER} to write the note.",
            options={"response_format": NextSpeaker})
        valid = isinstance(r.value, NextSpeaker)
        proposed = r.value.next_speaker if valid else WRITER
        reason = r.value.reason if valid else "no valid answer from the chair"
        choice, rule = apply_house_rules(proposed, spoken, last_turn=turns_left <= 1)
        self.log.append(f"round {state.current_round + 1}: chair chose {proposed} ({short(reason, 80)})"
                        + (f"; {rule}" if rule else ""))
        print(f"   {self.log[-1]}")
        return choice


def apply_house_rules(proposed: str, spoken: list[str], last_turn: bool = False) -> tuple[str, str]:
    """House rules (code, not prompt): every specialist is heard before the writer, no one speaks twice in a
    row, and the last turn goes to the writer so the meeting always ends with a note. A model can be talked
    into skipping a step or chatting on; code cannot. Returns (speaker, rule applied or '')."""
    unheard = [p for p in SPECIALISTS if p not in spoken]
    if last_turn and proposed != WRITER:
        return WRITER, f"rule: last turn goes to the writer -> {WRITER}"
    if unheard and (proposed == WRITER or proposed in spoken):
        return unheard[0], f"rule: specialists first -> {unheard[0]}"
    if spoken and proposed == spoken[-1]:
        return WRITER, f"rule: no one speaks twice in a row -> {WRITER}"
    return proposed, ""


def writer_has_spoken(conversation) -> bool:
    """Termination condition: stop as soon as the committee writer has delivered the note."""
    return any(m.author_name == WRITER for m in conversation)


async def run_groupchat(company: str, meter: UsageMeter) -> Path:
    print("\n" + "=" * 80 + "\nPATTERN B - GROUP CHAT: a chair (manager) picks who speaks next\n" + "=" * 80)
    client = chat_client()
    agents = make_agents(client, meter)
    chair = Chair(Agent(client, name="chair", default_options=model_options("minimal"),
                        instructions="You run a meeting. You decide who speaks; you never write the analysis.",
                        middleware=[meter.track("chair")]))
    transcript = []

    def stop_when_done(conversation) -> bool:
        transcript[:] = conversation              # keep the latest full conversation for printing
        return writer_has_spoken(conversation)

    workflow = GroupChatBuilder(participants=[agents[n] for n in SPECIALISTS + [WRITER]],
                                selection_func=chair.select,
                                termination_condition=stop_when_done,
                                max_rounds=MAX_ROUNDS).build()
    t0 = time.perf_counter()
    await workflow.run(f"Early-warning review of {company}. Specialists: give your view in your own area, "
                       f"building on what was said. {WRITER}: when asked, {NOTE_FORMAT}")
    secs = time.perf_counter() - t0
    turns = [m for m in transcript if m.author_name in agents]
    print(f"\nWho did what ({len(turns)} turns, {secs:.1f} s):")
    for m in turns:
        print(f"  [{m.author_name}] {short(m.text)}")
    note = next((m.text for m in reversed(turns) if m.author_name == WRITER), "")
    if note:
        print("\n--- early-warning note ---\n" + note)
    else:
        print(f"\nStopped by the round limit ({MAX_ROUNDS}) before the writer spoke: no note. "
              "This is the safety net doing its job; raise MAX_ROUNDS or tighten the chair's instructions.")
    body = (f"# Early-warning note: {company} (group chat pattern)\n\n{note or '(no note: round limit reached)'}"
            "\n\n## Chair decisions\n\n" + "\n".join(f"- {x}" for x in chair.log) + "\n\n## Conversation\n\n"
            + "\n\n".join(f"**{m.author_name}**: {m.text}" for m in turns))
    return save("groupchat", company, body)


# ------------------------------------------------------------------ main
async def main(args):
    company = match_company(args.company)
    if not company:
        raise SystemExit(f"\nUnknown company '{args.company}'. Known: {', '.join(load_financials())}\n")
    print(f"\nMAF orchestration patterns for {company} (early warning, Use case 4)")
    saved = []
    for name, fn in (("concurrent", run_concurrent), ("groupchat", run_groupchat)):
        if args.pattern in (name, "all"):
            meter = UsageMeter()
            try:
                path = await fn(company, meter)
            except Exception as e:      # e.g. the endpoint is unreachable or the quota is used up
                print(f"\nThe {name} pattern stopped with an error: {type(e).__name__}: {short(str(e), 300)}\n"
                      "   Check .env and the endpoint with: uv run demo check")
                raise SystemExit(1)
            print(f"\nModel calls and tokens, {name} pattern (MAF calls Azure directly, so they are counted here):")
            print(meter.report())
            print(f"Saved {path.relative_to(S.root)}")
            saved.append((name, meter.total_calls))
    if len(saved) > 1:
        print("\nCompare: " + " vs ".join(f"{n} {c} model calls" for n, c in saved) + ". Concurrent is quicker and "
              "cheaper; group chat lets agents react to each other, at the cost of manager calls.")
    print("\nWhat to notice:")
    print("  - Same specialists, same tools, two different ways of working together: the pattern is a choice.")
    print("  - Each agent has one read-only tool; the writer has none; nobody can publish or approve.")
    print("  - The group chat always ends: the house rules and the round limit are code, not prompts.")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="MAF multi-agent orchestration patterns (concurrent, group chat)")
    p.add_argument("--pattern", choices=["concurrent", "groupchat", "all"], default="all")
    p.add_argument("--company", default="Aranya Steel & Power")
    asyncio.run(main(p.parse_args()))
