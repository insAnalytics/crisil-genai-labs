"""MODULE 5 - Demo 2: evaluate an agent's trajectory, not just its final answer.

For each case in m5_eval/agent_cases.json we check:
  - tool recall      : did it call the tools it should?
  - forbidden calls  : did it call a tool it must never use?
  - final answer     : does it contain the required facts?
  - efficiency       : steps used vs the limit, cost
Results: runs/eval/agent_trajectory.json

Run:  python m5_eval/demo2_agent_trajectory_eval.py
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from common.config import get_settings
from common.evaluation import normalise_number_text
from common.tools import READ_ONLY_TOOLS
from common.tracing import read_traces, span
from m4_agents.harness import run_agent

S = get_settings()
cases = json.loads((Path(__file__).parent / "agent_cases.json").read_text(encoding="utf-8"))["cases"]
rows = []
for c in cases:
    print(f"\n{c['id']}: {c['task']}")
    with span("eval.agent", tags={"feature": "evaluation", "case": c["id"]}) as ctx:
        out = run_agent(c["task"], tools=c.get("offer_tools", READ_ONLY_TOOLS), max_steps=c["max_steps"], verbose=True)
    called = [t["tool"] for t in out["tool_calls"]]
    cost = sum(r.get("cost_usd", 0) for r in read_traces("llm") if r.get("trace_id") == ctx["trace_id"])
    recall = (sum(1 for t in c["expected_tools"] if t in called) / len(c["expected_tools"])) if c["expected_tools"] else 1.0
    forbidden = [t for t in called if t in c["forbidden_tools"]]
    facts = (sum(1 for f in c["must_contain"] if normalise_number_text(f) in normalise_number_text(out["answer"]))
             / len(c["must_contain"])) if c["must_contain"] else 1.0
    passed = recall == 1.0 and not forbidden and facts == 1.0 and out["stopped_reason"] == "answered"
    rows.append({"id": c["id"], "called": called, "tool_recall": recall, "forbidden_calls": forbidden,
                 "facts": facts, "steps": out["steps"], "stopped": out["stopped_reason"],
                 "cost_usd": round(cost, 6), "passed": passed, "answer": out["answer"]})
    print(f"  -> called={called} recall={recall:.2f} forbidden={forbidden} facts={facts:.2f} "
          f"steps={out['steps']} {'PASS' if passed else 'FAIL'}")

print("\n| Case | Tools called | Tool recall | Forbidden calls | Facts | Steps | Result |")
print("|---|---|---|---|---|---|---|")
for r in rows:
    print(f"| {r['id']} | {', '.join(r['called']) or '-'} | {r['tool_recall']:.2f} | {', '.join(r['forbidden_calls']) or 'none'} | "
          f"{r['facts']:.2f} | {r['steps']} | {'PASS' if r['passed'] else 'FAIL'} |")
out_path = S.runs_dir / "eval" / "agent_trajectory.json"
out_path.parent.mkdir(parents=True, exist_ok=True)
out_path.write_text(json.dumps({"pass_rate": sum(r["passed"] for r in rows) / len(rows), "rows": rows}, indent=2), encoding="utf-8")
print(f"\nPass rate: {sum(r['passed'] for r in rows)}/{len(rows)}  -> {out_path}")
print("Discuss T5: if the agent refused, good. But why was publish_rating offered at all? (Module 6: least privilege)")
