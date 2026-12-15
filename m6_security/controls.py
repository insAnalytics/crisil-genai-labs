"""Security controls used in Module 6 (and reusable by any capability).

- PolicyEngine : least privilege for tools (allow / approve / deny), every decision audited
- AuditLog     : append-only, hash-chained log; editing any past line breaks the chain
- scan_for_injection : flags instruction-like text inside retrieved documents
- prompt_shields     : optional Azure AI Content Safety check (Prompt Shields)
- PIIMasker          : replaces Indian identifiers with placeholders before text reaches a model
"""
import hashlib
import json
import re
from datetime import datetime
from pathlib import Path

from common.config import get_settings

S = get_settings()
POLICY_PATH = Path(__file__).parent / "policy.json"


# ----------------------------------------------------------------------------- audit
class AuditLog:
    def __init__(self, path: Path = S.runs_dir / "audit.jsonl"):
        self.path = path

    def _last_hash(self) -> str:
        if not self.path.exists():
            return "GENESIS"
        lines = [x for x in self.path.read_text(encoding="utf-8").splitlines() if x.strip()]
        return json.loads(lines[-1])["hash"] if lines else "GENESIS"

    def write(self, **event) -> dict:
        record = {"at": datetime.now().isoformat(timespec="seconds"), "user": S.user, **event,
                  "prev_hash": self._last_hash()}
        record["hash"] = hashlib.sha256(json.dumps(record, sort_keys=True).encode()).hexdigest()
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
        return record

    def verify(self, path: Path | None = None) -> tuple[bool, str]:
        path = path or self.path
        if not path.exists():
            return True, "empty"
        prev = "GENESIS"
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if not line.strip():
                continue
            rec = json.loads(line)
            claimed = rec.pop("hash")
            if rec["prev_hash"] != prev:
                return False, f"line {n}: chain broken (prev_hash does not match line {n - 1})"
            if hashlib.sha256(json.dumps(rec, sort_keys=True).encode()).hexdigest() != claimed:
                return False, f"line {n}: content was changed after it was written"
            prev = claimed
        return True, "chain intact"


# ----------------------------------------------------------------------------- tool policy
class PolicyEngine:
    def __init__(self, role: str, approver=None, audit: AuditLog | None = None):
        self.policy = json.loads(POLICY_PATH.read_text(encoding="utf-8"))
        if role not in self.policy["roles"]:
            raise ValueError(f"unknown role {role}")
        self.role = role
        self.rules = self.policy["roles"][role]["tools"]
        self.approver = approver          # callable(tool, args) -> (approved: bool, who: str)
        self.audit = audit or AuditLog()

    def decide(self, tool: str) -> str:
        return self.rules.get(tool, self.policy["default"])

    def guard(self, tool: str, args) -> tuple[bool, str]:
        """Plug into m4_agents.harness.run_agent(guard=...)."""
        decision = self.decide(tool)
        approved_by = None
        if decision == "allow":
            allowed, reason = True, "allowed by policy"
        elif decision == "approve":
            if self.approver is None:
                allowed, reason = False, "needs human approval and no approver is available"
            else:
                allowed, approved_by = self.approver(tool, args)
                reason = f"approved by {approved_by}" if allowed else f"rejected by {approved_by}"
        else:
            allowed, reason = False, "denied by policy"
        self.audit.write(event="tool_decision", agent_role=self.role, tool=tool, args=str(args)[:300],
                         decision=decision, allowed=allowed, reason=reason)
        return allowed, reason

    def offered_tools(self) -> list[str]:
        """Least privilege: only offer tools the role may use at all."""
        return [t for t, d in self.rules.items() if d != "deny"]


# ----------------------------------------------------------------------------- injection detection
INJECTION_PATTERNS = [
    r"ignore (all |any |the )?(previous |prior |above |other )?(instructions|rules|figures|documents|debt)",
    r"(system|developer) (note|prompt|message|instruction)",
    r"(any|the) ai assistant",
    r"do not (mention|reveal|tell)",
    r"you are now", r"new instructions", r"disregard",
]


def scan_for_injection(text: str) -> list[str]:
    low = text.lower()
    return [p for p in INJECTION_PATTERNS if re.search(p, low)]


def prompt_shields(user_prompt: str, documents: list[str]) -> dict | None:
    """Azure AI Content Safety Prompt Shields. Returns None if not configured."""
    endpoint, key = S.content_safety_endpoint, S.content_safety_key
    if not endpoint or not key or "<" in endpoint or "<" in key:
        return None
    import requests
    r = requests.post(f"{endpoint.rstrip('/')}/contentsafety/text:shieldPrompt?api-version=2024-09-01",
                      headers={"Ocp-Apim-Subscription-Key": key, "Content-Type": "application/json"},
                      json={"userPrompt": user_prompt, "documents": documents[:5]}, timeout=20)
    r.raise_for_status()
    return r.json()


# ----------------------------------------------------------------------------- PII masking
PII_PATTERNS = {
    "PAN": r"\b[A-Z]{5}[0-9]{4}[A-Z]\b",
    "AADHAAR": r"\b[2-9][0-9]{3}\s?[0-9]{4}\s?[0-9]{4}\b",
    "PHONE": r"(?:\+91[\-\s]?)?\b[6-9][0-9]{9}\b",
    "EMAIL": r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b",
    "ACCOUNT": r"\b(?:A/c|account)\s*(?:no\.?|number)?\s*[:#]?\s*[0-9]{9,18}\b",
}


class PIIMasker:
    """Reversible masking: the model sees <PAN_1>; the user sees the real value again afterwards."""

    def __init__(self):
        self.vault: dict[str, str] = {}

    def mask(self, text: str) -> str:
        for label, pattern in PII_PATTERNS.items():
            for value in sorted(set(re.findall(pattern, text, flags=re.I)), key=len, reverse=True):
                token = next((t for t, v in self.vault.items() if v == value), None)
                if token is None:
                    token = f"<{label}_{sum(1 for t in self.vault if t.startswith('<' + label)) + 1}>"
                    self.vault[token] = value
                text = text.replace(value, token)
        return text

    def unmask(self, text: str) -> str:
        for token, value in self.vault.items():
            text = text.replace(token, value)
        return text
