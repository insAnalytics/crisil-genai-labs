"""Langfuse set-up shared by Module 5 demo 6 (evaluation) and Module 7 demo 6 (tracing).

Langfuse is open source (MIT licence). Its Python SDK is built on OpenTelemetry: every observation
(span, retriever, generation, evaluator) is an OpenTelemetry span with Langfuse attributes.

Three modes, chosen from .env:
  local        no LANGFUSE_PUBLIC_KEY / LANGFUSE_SECRET_KEY. The SDK records the same observations, but they
               stay in memory in this process and the demo prints them. The client gets placeholder keys and an
               HTTP client that refuses every request, so nothing can be sent. Use this for confidential data.
  self-hosted  keys + LANGFUSE_BASE_URL=http://localhost:3000 (Langfuse in Docker on your laptop,
               see 00_Start_Here/08_Tools_Deployment_and_Docker.md) or the URL of the trainer's shared server.
  cloud        keys and no LANGFUSE_BASE_URL (https://cloud.langfuse.com), or a Langfuse Cloud region URL.

Where the keys come from: Langfuse UI > your project > Settings > API Keys > Create new API keys.
If a server is configured but cannot be reached (or refuses the keys), the demo says why and runs in local mode.

    from common.langfuse_setup import start_langfuse
    langfuse, local_spans, lf_mode = start_langfuse()
    print(lf_mode.describe())
"""
import os
from dataclasses import dataclass, field

import httpx
from langfuse import Langfuse
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

CLOUD_URL = "https://cloud.langfuse.com"


def _env(name: str) -> str:
    v = (os.getenv(name) or "").strip()
    return "" if "<" in v else v          # ignore placeholders such as <your-key> from .env.example


@dataclass
class LangfuseMode:
    mode: str                              # "local", "self-hosted" or "cloud"
    base_url: str = ""
    note: str = ""                         # why we fell back to local mode, if we did
    blocked: list = field(default_factory=list)   # local mode: requests the SDK tried to send (should stay empty)

    @property
    def online(self) -> bool:
        return self.mode != "local"

    def describe(self) -> str:
        if self.mode == "cloud":
            return f"Langfuse mode: CLOUD - sending to {self.base_url} (open it in your browser to see the results)"
        if self.mode == "self-hosted":
            return f"Langfuse mode: SELF-HOSTED - sending to {self.base_url} (open it in your browser to see the results)"
        return ("Langfuse mode: LOCAL - no Langfuse server is used; observations stay in this process and are "
                "printed here. Only the model calls go out (to Azure OpenAI).")


def server_settings() -> tuple[str, str, str]:
    """(public_key, secret_key, base_url) from the environment; keys are '' when not set."""
    base = _env("LANGFUSE_BASE_URL") or _env("LANGFUSE_HOST") or CLOUD_URL
    return _env("LANGFUSE_PUBLIC_KEY"), _env("LANGFUSE_SECRET_KEY"), base.rstrip("/")


def check_server(base_url: str, public_key: str, secret_key: str, timeout: float = 5.0) -> str | None:
    """Ask the server which project the keys belong to. Returns None if fine, else a plain-English problem."""
    try:
        r = httpx.get(f"{base_url}/api/public/projects", auth=(public_key, secret_key), timeout=timeout)
    except httpx.HTTPError as e:
        hint = " Is the Langfuse container running? (docker ps)" if "localhost" in base_url or "127.0.0.1" in base_url else ""
        return f"cannot reach {base_url} ({type(e).__name__}).{hint}"
    if r.status_code in (401, 403):
        return (f"{base_url} refused the keys (HTTP {r.status_code}). Copy LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY "
                "from the same project on this server.")
    if r.status_code != 200:
        return f"{base_url} answered HTTP {r.status_code}; is LANGFUSE_BASE_URL the Langfuse web address?"
    return None


def start_langfuse(mask=None, environment: str = "training", release: str = "course-1.0"):
    """Create the Langfuse client for the current mode.

    Returns (langfuse_client, local_exporter_or_None, LangfuseMode).
    In local mode the exporter holds the finished observations (OpenTelemetry spans) in memory.
    """
    pk, sk, base = server_settings()
    note = ""
    if pk and sk:
        problem = check_server(base, pk, sk)
        if problem is None:
            mode = LangfuseMode("cloud" if "cloud.langfuse.com" in base else "self-hosted", base_url=base)
            client = Langfuse(public_key=pk, secret_key=sk, base_url=base, environment=environment,
                              release=release, mask=mask)
            return client, None, mode
        note = f"Langfuse keys are set but {problem} Running in LOCAL mode instead."
        print(f"\n  [langfuse] {note}")

    mode = LangfuseMode("local", note=note)

    def refuse(request: httpx.Request) -> httpx.Response:
        mode.blocked.append(f"{request.method} {request.url}")
        raise httpx.ConnectError("Langfuse local mode: network access is switched off", request=request)

    exporter = InMemorySpanExporter()               # spans stay in this process
    client = Langfuse(public_key="pk-lf-local", secret_key="sk-lf-local",
                      base_url="http://127.0.0.1:9",  # an address nothing listens on, in case anything bypassed the client below
                      httpx_client=httpx.Client(transport=httpx.MockTransport(refuse)),
                      span_exporter=exporter, environment=environment, release=release, mask=mask)
    return client, exporter, mode
