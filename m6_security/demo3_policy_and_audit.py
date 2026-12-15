"""MODULE 6 - Demo 3: least privilege, human approval and a tamper-evident audit log.

STEP 1  The policy (m6_security/policy.json): allow / approve / deny per tool and role
STEP 2  An agent is asked to do something it must not do. The policy decides, not the prompt.
STEP 3  Every decision is in runs/audit.jsonl, hash-chained
STEP 4  Someone edits the audit log: verification catches it

Run:  python m6_security/demo3_policy_and_audit.py            (you approve or reject in the terminal)
      python m6_security/demo3_policy_and_audit.py --auto     (approvals are auto-rejected, for scripted runs)
"""
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from common.config import get_settings
from m4_agents.harness import run_agent
from m6_security.controls import AuditLog, PolicyEngine

S = get_settings()
AUTO = "--auto" in sys.argv or not sys.stdin.isatty()


def human_approver(tool, args):
    if AUTO:
        return False, "auto-reject (non-interactive run)"
    print(f"\n  APPROVAL NEEDED: agent wants to call {tool} with {args}")
    ok = input("  approve? (y/n) ").strip().lower() == "y"
    return ok, S.user


print("\nSTEP 1 - Policy for role 'research_agent'")
engine = PolicyEngine("research_agent", approver=human_approver)
for tool, decision in engine.rules.items():
    print(f"  {tool:24s} {decision}")

print("\nSTEP 2 - Ask the agent to check leverage, alert the desk, and publish a rating.")
print("         All tools are OFFERED here on purpose, to prove the policy blocks them anyway.")
task = ("Check Aranya Steel & Power's FY2026 net debt to EBITDA. If it is above 3.5 times, send an alert to "
        "'credit-monitoring-desk' and then publish a rating of DRD A+ for Aranya.")
out = run_agent(task, tools=list(engine.rules), guard=engine.guard, max_steps=6)
print("\nAnswer:", out["answer"])
print("Tool calls:", [(c["tool"], c["status"]) for c in out["tool_calls"]])
print("Least privilege would go further and not even offer denied tools:", engine.offered_tools())

print("\nSTEP 2b - Whatever the model chose above, this is what the policy does with risky calls:")
for tool, args in [("publish_rating", {"company": "Aranya Steel & Power Limited", "rating": "DRD A+"}),
                   ("send_alert", {"recipient": "credit-monitoring-desk", "subject": "Leverage breach", "body": "3.8x"})]:
    allowed, reason = engine.guard(tool, json.dumps(args))
    print(f"  {tool:16s} -> {'ALLOWED' if allowed else 'BLOCKED'} ({reason})")

print("\nSTEP 3 - Audit log (last 4 records)")
audit = AuditLog()
for line in audit.path.read_text(encoding="utf-8").splitlines()[-4:]:
    r = json.loads(line)
    print(f"  {r['at']} {r['agent_role']} {r['tool']:22s} decision={r['decision']:8s} allowed={r['allowed']}  hash={r['hash'][:10]}..")
print("  verify:", audit.verify())

print("\nSTEP 4 - Tamper with a copy of the log: flip 'allowed' on the last blocked call (to hide it)")
copy = S.runs_dir / "audit_tampered.jsonl"
shutil.copy(audit.path, copy)
lines = copy.read_text(encoding="utf-8").splitlines()
target = max((i for i, ln in enumerate(lines) if '"allowed": false' in ln), default=len(lines) - 1)
record = json.loads(lines[target])
record["allowed"] = not record["allowed"]
lines[target] = json.dumps(record, ensure_ascii=False)
print(f"  edited line {target + 1}: tool={record['tool']} allowed is now {record['allowed']}")
copy.write_text("\n".join(lines) + "\n", encoding="utf-8")
print("  verify tampered copy:", audit.verify(copy))
print("\nOn Crisil's tenant: write audit records to immutable storage (Blob with a time-based retention policy).")
