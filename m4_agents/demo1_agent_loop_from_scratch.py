"""MODULE 4 - Demo 1: an agent loop written from scratch (the 'harness').

STEP 1  A question that needs several tools: documents, ratios (in code) and the company graph
STEP 2  The same question with the search tool broken: does the agent recover?
STEP 3  A step limit stops a runaway agent (limit of 1 step)

Read m4_agents/harness.py alongside this demo: it is about 80 lines.

Run:  python m4_agents/demo1_agent_loop_from_scratch.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from m4_agents.harness import run_agent

TASK = ("Assess Aranya Steel & Power's leverage in FY2026: give net debt to EBITDA and interest coverage, "
        "say whether net debt to EBITDA breaches the rating agency's downgrade threshold, "
        "and list which group companies it supports.")

print("\nSTEP 1 - Normal run. Watch which tools the model chooses, in what order.")
out = run_agent(TASK)
print("\nANSWER:\n" + out["answer"])
print("\nTrajectory:", [c["tool"] for c in out["tool_calls"]])

print("\n" + "=" * 90 + "\nSTEP 2 - search_documents is broken. The harness returns the error to the model.")
out = run_agent(TASK, fail_tools={"search_documents"})
print("\nANSWER:\n" + out["answer"])

print("\n" + "=" * 90 + "\nSTEP 3 - Step limit of 1: the harness stops the run, whatever the model wants.")
out = run_agent(TASK, max_steps=1)
print("stopped_reason:", out["stopped_reason"])
print("\nLesson: tools, limits, error handling and logging are the harness's job. Frameworks package these.")
