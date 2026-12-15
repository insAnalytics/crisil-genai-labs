"""A tiny Python SDK for the shared platform API.

Other teams use this instead of writing HTTP calls themselves. The SDK hides URLs, headers,
retries and error handling, and pins the API major version it was written for.

    from m8_platform.sdk.crisil_genai_client import CrisilGenAIClient
    client = CrisilGenAIClient("http://127.0.0.1:8000", api_key="<your team's key>", user="priya")
    print(client.ask("What corporate guarantee has Aranya Steel given?").answer)
    print(client.whoami()["team"], client.catalog(kind="agents"))
    print(client.chat(prompt="platform-hello@1.0.0", variables={"team": "t1"})["text"])
    print(client.run_agent("credit-memo-agent", "Write a credit snapshot for Aranya Steel & Power.")["text"])
    print(client.call_capability("t3", "sector-brief", company="Aranya Steel & Power"))   # a team's capability

A 429 says why (rate limit or budget). The SDK waits and retries only when the platform says how long
(Retry-After of 10 seconds or less); a used-up budget is never retried.
"""
import time
from dataclasses import dataclass

import requests

SDK_VERSION = "1.1.0"
SUPPORTED_API_MAJOR = "1"


class CrisilGenAIError(Exception):
    def __init__(self, status: int, detail: str, request_id: str | None):
        super().__init__(f"HTTP {status}: {detail} (request id {request_id})")
        self.status, self.detail, self.request_id = status, detail, request_id


@dataclass
class Answer:
    answer: str
    citations: list[str]
    sources_retrieved: list[str]
    request_id: str | None = None


class CrisilGenAIClient:
    def __init__(self, base_url: str, api_key: str, timeout: float = 60, retries: int = 2, user: str = ""):
        self.base_url = base_url.rstrip("/")
        self.session = requests.Session()
        self.session.headers.update({"x-api-key": api_key, "user-agent": f"crisil-genai-sdk/{SDK_VERSION}"})
        if user:
            self.session.headers["x-user"] = user          # who in the team: traced and audited
        self.timeout, self.retries = timeout, retries

    def _call(self, method: str, path: str, **kw) -> tuple[dict, requests.Response]:
        for attempt in range(self.retries + 1):
            r = self.session.request(method, self.base_url + path, timeout=self.timeout, **kw)
            wait = r.headers.get("retry-after", "")
            if r.status_code == 429 and wait.isdigit() and int(wait) <= 10 and attempt < self.retries:
                time.sleep(int(wait))                 # rate limit with a short wait: try again
                continue
            if r.status_code in (502, 503, 504) and attempt < self.retries:
                time.sleep(2 ** attempt)
                continue
            api_version = r.headers.get("x-api-version", "")
            if api_version and not api_version.startswith(SUPPORTED_API_MAJOR + "."):
                raise CrisilGenAIError(r.status_code, f"API version {api_version} not supported by SDK {SDK_VERSION}",
                                       r.headers.get("x-request-id"))
            if r.status_code >= 400:
                try:
                    detail = r.json().get("detail")
                except ValueError:
                    detail = r.text[:200]
                raise CrisilGenAIError(r.status_code, str(detail), r.headers.get("x-request-id"))
            return r.json(), r
        raise CrisilGenAIError(503, "retries exhausted", None)

    def health(self) -> dict:
        return self._call("GET", "/health")[0]

    def ask(self, question: str, k: int = 6) -> Answer:
        data, r = self._call("POST", "/v1/ask", json={"question": question, "k": k})
        return Answer(data["answer"], data["citations"], data["sources_retrieved"], r.headers.get("x-request-id"))

    def ratios(self, company: str, year: str = "FY2026") -> dict:
        return self._call("POST", "/v1/ratios", json={"company": company, "year": year})[0]

    def graph(self, entity: str, question: str = "relationships") -> dict:
        return self._call("GET", f"/v1/graph/{requests.utils.quote(entity)}", params={"question": question})[0]

    def alerts(self) -> list[dict]:
        return self._call("GET", "/v1/alerts")[0]["alerts"]

    # ------------------------------------------------------------------ platform endpoints (API 1.1)
    def whoami(self) -> dict:
        return self._call("GET", "/v1/whoami")[0]

    def chat(self, messages: list[dict] | None = None, *, prompt: str | None = None, variables: dict | None = None,
             task: str | None = None, max_tokens: int | None = None) -> dict:
        """A model call through the platform gateway: messages, or a registered prompt 'name@version'."""
        body = {"messages": messages, "prompt": prompt, "variables": variables or {}, "task": task,
                "max_tokens": max_tokens}
        return self._call("POST", "/v1/chat", json={k: v for k, v in body.items() if v not in (None, {})})[0]

    def catalog(self, kind: str | None = None, tag: str | None = None, owner: str | None = None,
                q: str | None = None) -> list[dict]:
        params = {k: v for k, v in {"kind": kind, "tag": tag, "owner": owner, "q": q}.items() if v}
        return self._call("GET", "/v1/catalog", params=params)[0]["items"]

    def catalog_entry(self, kind: str, name: str, version: str | None = None) -> dict:
        return self._call("GET", f"/v1/catalog/{kind}/{name}", params={"version": version} if version else None)[0]

    def run_agent(self, name: str, text: str, skill: str | None = None) -> dict:
        """Call a team's agent through the platform (the platform policy decides; 403 if your team may not)."""
        return self._call("POST", f"/v1/agents/{name}/run", json={"input": text, "skill": skill})[0]

    def usage(self, team: str | None = None) -> dict:
        return self._call("GET", "/v1/usage", params={"team": team} if team else None)[0]

    def call_capability(self, team: str, name: str, **payload) -> dict:
        """Any capability a team published with the golden path: POST /v1/<team>/<name>."""
        return self._call("POST", f"/v1/{team}/{name}", json=payload)[0]
