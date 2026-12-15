"""Helpers for the Microsoft Agent Framework (MAF) demos.

MAF packages used: agent-framework-core, agent-framework-openai (and -orchestrations for workflows).
Version tested: agent-framework-core 1.27.0. MAF changes quickly: if an import fails after an
upgrade, pin the versions in requirements.txt.
"""
from typing import Annotated

from pydantic import Field

from common import tools as T
from common.config import require_azure


def chat_client():
    """A MAF chat client pointing at the same Azure OpenAI deployment as the gateway."""
    from agent_framework.openai import OpenAIChatCompletionClient
    s = require_azure()
    if s.use_v1:     # AZURE_OPENAI_API_VERSION=v1: the /openai/v1/ endpoint, no api-version
        kwargs = dict(model=s.chat_deployment, base_url=s.v1_url(s.endpoint))
    else:
        kwargs = dict(model=s.chat_deployment, azure_endpoint=s.endpoint, api_version=s.effective_api_version)
    if s.auth_mode == "entra":
        from azure.identity import DefaultAzureCredential
        kwargs["credential"] = DefaultAzureCredential()
    else:
        kwargs["api_key"] = s.api_key
    client = OpenAIChatCompletionClient(**kwargs)
    # The OpenAI SDK waits up to 10 minutes for an answer by default (and retries twice), so one stuck call can
    # freeze a demo for half an hour. Use the gateway's limits instead: LLM_TIMEOUT_SECONDS and LLM_MAX_RETRIES.
    if hasattr(client, "client") and hasattr(client.client, "with_options"):
        client.client = client.client.with_options(timeout=s.timeout_s, max_retries=s.max_retries)
    return client


# Thin wrappers: the model sees ONLY these parameters. Note there is no 'role' parameter:
# an agent must never be able to choose its own access level (see Module 6).
def search_filings(query: Annotated[str, Field(description="What to look for")],
                   company: Annotated[str, Field(description="Optional company name")] = "") -> list[dict]:
    """Search filings, rating rationales and research notes. Returns passages with citations."""
    return T.search_documents(query=query, company=company, k=5, role="analyst")


def credit_ratios(company: Annotated[str, Field(description="Company name")],
                  year: Annotated[str, Field(description="Fiscal year, e.g. FY2026")] = "FY2026") -> dict:
    """Calculate leverage and coverage ratios in code from hand-checked figures."""
    return T.compute_credit_ratios(company, year)


def company_graph(entity: Annotated[str, Field(description="Company or person")],
                  question: Annotated[str, Field(description="relationships | exposure_if_default | shared_directors")] = "relationships") -> dict:
    """Query the company relationship graph."""
    return T.query_company_graph(entity, question)


def announcements(company: Annotated[str, Field(description="Company name, optional")] = "",
                  since: Annotated[str, Field(description="YYYY-MM-DD, optional")] = "") -> list[dict]:
    """Recent exchange filings, press releases and news."""
    return T.get_announcements(company, since)


def usage_line(response) -> str:
    u = getattr(response, "usage_details", None)
    if not u:
        return "usage: (not reported)"
    get = u.get if isinstance(u, dict) else (lambda k, d=None: getattr(u, k, d))
    return f"usage: input={get('input_token_count')} output={get('output_token_count')} total={get('total_token_count')}"


def model_options(effort: str = "low") -> dict:
    """Default options for a MAF agent, fitted to the class model.

    gpt-5-mini is a reasoning model: it accepts only temperature 1 and no max_tokens. So we send NO
    temperature at all, and for a reasoning model we send reasoning_effort (minimal | low | medium | high)
    to keep calls quick and cheap. AZURE_OPENAI_REASONING_EFFORT in .env overrides the value here.
    A classic model (gpt-4o-mini) would reject reasoning_effort, so it gets no options.
    """
    s = require_azure()
    if not s.is_reasoning(s.chat_deployment):
        return {}
    return {"reasoning_effort": s.reasoning_effort or effort}


class UsageMeter:
    """Counts model calls and tokens per agent.

    MAF calls Azure directly (not through our gateway), so nothing lands in runs/traces.jsonl.
    This meter is MAF 'chat middleware': it sits between an agent and the model and sees every call.
    Usage:  meter = UsageMeter();  Agent(..., middleware=[meter.track("writer")]);  meter.report()
    """

    def __init__(self):
        self.calls: dict[str, int] = {}
        self.tokens: dict[str, list[int]] = {}       # name -> [input, output]

    def _add(self, name: str, response) -> None:
        u = getattr(response, "usage_details", None) or {}
        get = u.get if isinstance(u, dict) else (lambda k, d=None: getattr(u, k, d))
        t = self.tokens.setdefault(name, [0, 0])
        t[0] += get("input_token_count") or 0
        t[1] += get("output_token_count") or 0

    def track(self, name: str):
        from agent_framework import chat_middleware

        @chat_middleware
        async def _meter(context, call_next):
            self.calls[name] = self.calls.get(name, 0) + 1
            await call_next()
            if context.stream:          # streamed answers: read the usage once the stream has finished
                context.stream_result_hooks.append(lambda resp: self._add(name, resp))
            elif context.result is not None:
                self._add(name, context.result)
        return _meter

    @property
    def total_calls(self) -> int:
        return sum(self.calls.values())

    def report(self) -> str:
        lines = [f"   {'agent':24s} {'model calls':>11s} {'tokens in':>10s} {'tokens out':>10s}"]
        for name, n in self.calls.items():
            i, o = self.tokens.get(name, [0, 0])
            lines.append(f"   {name:24s} {n:>11d} {i:>10d} {o:>10d}")
        ti = sum(t[0] for t in self.tokens.values())
        to = sum(t[1] for t in self.tokens.values())
        lines.append(f"   {'TOTAL':24s} {self.total_calls:>11d} {ti:>10d} {to:>10d}")
        return "\n".join(lines)
