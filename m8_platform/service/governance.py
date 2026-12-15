"""Cross-team governance for the shared platform: who may call whose agent or tool, and a central audit log.

  PlatformPolicy   reads m8_platform/platform_policy.json and answers: may team X use agent/tool Y at level L?
  central_audit()  one hash-chained audit log for the whole platform (runs/platform_audit.jsonl); every record
                   carries the caller's team. Built on Module 6's AuditLog (m6_security/controls.py).

Both the platform API (m8_platform/service/app.py) and a team's own A2A agent server (m4_agents/demo9_a2a_agents.py)
use the same policy: the platform checks before it forwards a call, and the agent checks again when the call
arrives (defence in depth: an agent must not trust that every caller came through the platform).
"""
import json
import threading
from pathlib import Path

from common.config import get_settings

POLICY_FILE = Path(__file__).resolve().parents[1] / "platform_policy.json"
LEVELS = {"deny": 0, "read": 1, "write": 2}


class PlatformPolicy:
    def __init__(self, path: Path = POLICY_FILE):
        self.path = path
        self.data = json.loads(path.read_text(encoding="utf-8"))

    def decide(self, team: str, kind: str, name: str, need: str = "read") -> tuple[bool, str]:
        """(allowed, reason). kind = 'agents' or 'tools'; need = 'read' or 'write'."""
        entry = self.data.get(kind, {}).get(name)
        if entry is None:
            return False, f"{kind[:-1]} '{name}' is not in the platform policy (default: {self.data.get('default', 'deny')})"
        if team == entry["owner"]:
            return True, f"team {team} owns {name}"
        callers = entry.get("callers", {})
        level = callers.get(team, callers.get("*", self.data.get("default", "deny")))
        if LEVELS.get(level, 0) >= LEVELS[need]:
            return True, f"policy: {team} -> {name} = {level}"
        if level == "deny":
            return False, f"policy: team {team} may not call {name} (owner {entry['owner']})"
        return False, f"policy: team {team} has '{level}' on {name}; this call needs '{need}'"

    def problems(self, known_agents: set[str], known_tools: set[str], teams: set[str]) -> list[str]:
        """Checks for the release check: every name and team in the policy exists."""
        out = []
        for kind, known in (("agents", known_agents), ("tools", known_tools)):
            for name, entry in self.data.get(kind, {}).items():
                if name not in known:
                    out.append(f"platform_policy: {kind} '{name}' is not in the registry")
                if entry.get("owner") not in teams:
                    out.append(f"platform_policy: {name} has unknown owner '{entry.get('owner')}'")
                for team, level in entry.get("callers", {}).items():
                    if team != "*" and team not in teams:
                        out.append(f"platform_policy: {name} names unknown caller team '{team}'")
                    if level not in LEVELS:
                        out.append(f"platform_policy: {name} -> {team} has unknown level '{level}'")
        return out


# ----------------------------------------------------------------------------- central audit
_audit = None
_audit_lock = threading.Lock()


def audit_file() -> Path:
    return get_settings().runs_dir / "platform_audit.jsonl"


def central_audit(**event) -> dict:
    """Append one record to the platform's audit log (hash chain kept; one writer at a time)."""
    global _audit
    from m6_security.controls import AuditLog        # Module 6: append-only, hash-chained
    with _audit_lock:
        if _audit is None or _audit.path != audit_file():
            _audit = AuditLog(audit_file())
        return _audit.write(**event)


def verify_audit() -> tuple[bool, str]:
    from m6_security.controls import AuditLog
    return AuditLog(audit_file()).verify()
