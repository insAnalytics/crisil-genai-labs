"""Call a team's agent over A2A (Agent2Agent protocol), from the platform.

A2A on the wire is small: the agent card is a JSON file at /.well-known/agent-card.json, and a call is one
JSON-RPC 2.0 request with method "SendMessage" and the header "A2A-Version: 1.0". The answer is a Task whose
status and artifacts carry the agent's reply. We write it out with httpx here so you can see exactly that, and
so the platform image needs no extra package. In an agent, use the official client instead:
agent_framework.a2a.A2AAgent (package agent-framework-a2a), as m4_agents/demo9_a2a_agents.py does.

Identity: the platform calls with ITS OWN key and says on whose behalf (x-on-behalf-of: <team>, x-user: <user>).
The agent trusts x-on-behalf-of only from the platform's identity. On Crisil's tenant this is the Entra ID
on-behalf-of (OBO) token exchange: the agent receives a token that names both the platform and the user.
"""
import uuid

import httpx


class A2ACallError(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status, self.detail = status, detail


def _texts(parts) -> list[str]:
    return [p["text"] for p in parts or [] if isinstance(p, dict) and p.get("text")]


def reply_text(result: dict) -> str:
    """The agent's answer from a SendMessage result (a Task, or a direct Message)."""
    if "message" in result:
        return "\n".join(_texts(result["message"].get("parts")))
    task = result.get("task", result)
    texts = []
    for a in task.get("artifacts") or []:
        texts += _texts(a.get("parts"))
    if not texts:
        texts = _texts(((task.get("status") or {}).get("message") or {}).get("parts"))
    if not texts:
        for m in task.get("history") or []:
            if m.get("role") in ("ROLE_AGENT", "agent"):
                texts += _texts(m.get("parts"))
    return "\n".join(texts)


def send_message(endpoint: str, text: str, *, api_key: str, on_behalf_of: str, user: str = "",
                 skill: str = "", request_id: str = "", timeout: float = 180) -> dict:
    """Send one message to an A2A agent and wait for the finished task. Returns {text, state, task_id}."""
    body = {"jsonrpc": "2.0", "id": request_id or uuid.uuid4().hex[:12], "method": "SendMessage",
            "params": {"message": {"messageId": uuid.uuid4().hex, "role": "ROLE_USER", "parts": [{"text": text}]}}}
    headers = {"A2A-Version": "1.0", "x-api-key": api_key, "x-on-behalf-of": on_behalf_of, "x-user": user,
               "x-a2a-skill": skill, "x-request-id": request_id}
    try:
        r = httpx.post(endpoint, json=body, headers=headers, timeout=timeout)
    except httpx.HTTPError as e:
        raise A2ACallError(502, f"agent endpoint {endpoint} not reachable ({type(e).__name__}). "
                                "Is the owning team's agent running?") from e
    if r.status_code >= 400:
        try:
            detail = r.json().get("detail") or r.text[:300]
        except ValueError:
            detail = r.text[:300]
        raise A2ACallError(r.status_code, f"agent refused the call: {detail}")
    data = r.json()
    if "error" in data:
        raise A2ACallError(502, f"agent returned an A2A error: {data['error'].get('message')}")
    result = data.get("result") or {}
    task = result.get("task", {})
    state = (task.get("status") or {}).get("state", "TASK_STATE_COMPLETED" if "message" in result else "?")
    if state == "TASK_STATE_FAILED":
        raise A2ACallError(502, f"agent task failed: {reply_text(result)[:300]}")
    return {"text": reply_text(result), "state": state, "task_id": task.get("id")}
