"""The model gateway: the ONE place where this repository talks to Azure OpenAI.

What it does for every call:
  1. Picks settings for the task from common/gateway_config.json (routing)
  2. Fits the request to the model: gpt-5-mini is a REASONING model, so it gets max_completion_tokens
     (room for its hidden reasoning plus the answer), temperature 1 and a reasoning_effort, instead of
     max_tokens and the task's temperature. If the service still rejects a parameter, the gateway adapts
     and retries (and prints what it changed).
  3. Tries the primary endpoint, then the secondary one if the first fails (fallback)
  4. Logs tokens (including reasoning tokens), latency, cost and status to runs/traces.jsonl
  5. Optionally answers repeated identical prompts from a local cache (cost control)

Usage:
    from common.llm import get_gateway
    gw = get_gateway()
    reply = gw.text("Say hello", task="default")
"""
import hashlib
import json
import re
import sqlite3
import threading
import time
from dataclasses import dataclass
from functools import lru_cache

from openai import (
    APIConnectionError,
    APITimeoutError,
    AuthenticationError,
    AzureOpenAI,
    OpenAI,
    BadRequestError,
    InternalServerError,
    NotFoundError,
    PermissionDeniedError,
    RateLimitError,
)

from . import tracing
from .config import API_VERSION_FALLBACK, API_VERSION_MIN_DATE, ROOT, get_settings, require_azure

CONFIG_PATH = ROOT / "common" / "gateway_config.json"
FALLBACK_ERRORS = (
    APIConnectionError, APITimeoutError, RateLimitError, InternalServerError,
    AuthenticationError, NotFoundError, PermissionDeniedError,
)


class ContentFilterError(Exception):
    """Azure's content filter blocked the prompt or the answer."""


class AllEndpointsFailed(Exception):
    """Every endpoint in the route failed."""


class SimulatedOutage(APIConnectionError):
    def __init__(self, name):
        Exception.__init__(self, f"simulated outage of endpoint '{name}'")
        self.message = str(self)


# Extra completion tokens a reasoning model gets for its hidden reasoning, on top of the answer's budget.
# You pay only for the tokens actually used, so a generous reserve costs nothing extra.
REASONING_RESERVE = {"minimal": 512, "low": 2048, "medium": 6000, "high": 16000}
_NOTICES: set[str] = set()


def _notice(text: str):
    """Print a one-line explanation once per program run."""
    if text not in _NOTICES:
        _NOTICES.add(text)
        print(f"  [gateway] {text}")


@dataclass
class Endpoint:
    name: str
    client: AzureOpenAI
    chat_deployment: str
    embed_deployment: str | None
    url: str = ""
    api_key: str | None = None
    api_version: str = ""
    reasoning: bool = False                 # gpt-5-mini / o-series: max_completion_tokens, temperature 1
    unsupported: set = None                 # parameters this endpoint rejected; not sent again

    def __post_init__(self):
        self.unsupported = set(self.unsupported or ())


def _token_provider():
    # Keyless: uses your Azure CLI / VS Code sign-in. Needs the role
    # "Cognitive Services OpenAI User" on the resource.
    from azure.identity import DefaultAzureCredential, get_bearer_token_provider
    return get_bearer_token_provider(DefaultAzureCredential(), "https://cognitiveservices.azure.com/.default")


def _make_client(endpoint: str, api_key: str | None, s, api_version: str | None = None,
                 max_retries: int | None = None):
    """An SDK client for one endpoint.

    Classic Azure path (default): AzureOpenAI with an api-version, URL .../openai/deployments/<name>/...
    v1 path (AZURE_OPENAI_API_VERSION=v1): the plain OpenAI client on https://<resource>/openai/v1/, no api-version.
    Either way 'model' in each request is your DEPLOYMENT name.
    """
    retries = s.max_retries if max_retries is None else max_retries
    version = api_version or s.effective_api_version
    if version == "v1" or "/openai/v1" in (endpoint or ""):
        key = _token_provider() if s.auth_mode == "entra" else api_key
        return OpenAI(base_url=s.v1_url(endpoint), api_key=key, max_retries=retries, timeout=s.timeout_s)
    kwargs = dict(azure_endpoint=endpoint, api_version=version, max_retries=retries, timeout=s.timeout_s)
    if s.auth_mode == "entra":
        kwargs["azure_ad_token_provider"] = _token_provider()
    else:
        kwargs["api_key"] = api_key
    return AzureOpenAI(**kwargs)


def make_client(api_key: str | None = None, *, endpoint: str | None = None, max_retries: int | None = None):
    """A raw SDK client for demos that show the SDK without the gateway (same rules as the gateway's)."""
    s = get_settings()
    return _make_client(endpoint or s.endpoint, api_key if api_key is not None else s.api_key, s,
                        max_retries=max_retries)


class _Cache:
    """Exact-match cache in a local SQLite file (runs/llm_cache.sqlite)."""

    def __init__(self, path):
        self._lock = threading.Lock()
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        self._db.execute("CREATE TABLE IF NOT EXISTS cache (k TEXT PRIMARY KEY, v TEXT)")

    def get(self, key):
        with self._lock:
            row = self._db.execute("SELECT v FROM cache WHERE k=?", (key,)).fetchone()
        return row[0] if row else None

    def put(self, key, value):
        with self._lock:
            self._db.execute("INSERT OR REPLACE INTO cache VALUES (?, ?)", (key, value))
            self._db.commit()


class Gateway:
    def __init__(self, simulate_down: set[str] | None = None):
        s = require_azure()
        self.settings = s
        self.config = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        self.simulate_down = set(simulate_down or [])
        v = s.effective_api_version
        if s.api_version_replaced:
            _notice(f"AZURE_OPENAI_API_VERSION={s.api_version} is older than {API_VERSION_MIN_DATE}: "
                    f"using {v} (AZURE_OPENAI_API_VERSION_AUTO=on). Remove that line to send yours.")
        self.endpoints: dict[str, Endpoint] = {
            "primary": Endpoint("primary", _make_client(s.endpoint, s.api_key, s, v), s.chat_deployment,
                                s.embed_deployment, url=s.endpoint, api_key=s.api_key, api_version=v,
                                reasoning=s.is_reasoning(s.chat_deployment))
        }
        if s.has_secondary:
            self.endpoints["secondary"] = Endpoint(
                "secondary", _make_client(s.secondary_endpoint, s.secondary_api_key, s, v),
                s.secondary_chat_deployment, None, url=s.secondary_endpoint, api_key=s.secondary_api_key,
                api_version=v, reasoning=s.is_reasoning(s.secondary_chat_deployment))
        self._cache = _Cache(s.runs_dir / "llm_cache.sqlite")
        self.last: dict = {}

    # ------------------------------------------------------------------ helpers
    def route(self, task: str) -> dict:
        routes = self.config["routes"]
        return {**routes["default"], **routes.get(task, {})}

    def price(self, deployment: str) -> dict:
        prices = self.config["prices_usd_per_1m_tokens"]
        for name, p in prices.items():
            if not name.startswith("_") and name in deployment:
                return p
        return prices["_fallback"]

    # ------------------------------------------------------------------ fitting the request to the model
    def effort(self, task: str) -> str:
        """Reasoning effort for a task: .env override, else the route's value, else 'low'."""
        return self.settings.reasoning_effort or self.route(task).get("reasoning_effort") or "low"

    def sampling(self, ep: Endpoint, task: str, temperature=None, max_tokens=None, deployment=None) -> dict:
        """The sampling parameters to send to this endpoint for this task.

        Classic chat models (gpt-4o-mini): temperature + max_tokens from the route.
        Reasoning models (gpt-5-mini): temperature 1 (the only value they accept), max_completion_tokens =
        the answer's budget + a reserve for reasoning, and reasoning_effort (minimal/low/medium/high).
        """
        r = self.route(task)
        temp = r["temperature"] if temperature is None else temperature
        budget = r["max_tokens"] if max_tokens is None else max_tokens
        if deployment and deployment != ep.chat_deployment:      # a route that names another model
            reasoning = self.settings.is_reasoning(deployment)
        else:
            reasoning = ep.reasoning
        if not reasoning:
            out = {"temperature": temp, "max_tokens": budget}
        else:
            effort = self.effort(task)
            out = {"temperature": 1, "max_completion_tokens": budget + REASONING_RESERVE.get(effort, 2048),
                   "reasoning_effort": effort}
        return {k: v for k, v in out.items() if k not in ep.unsupported}

    def _adapt(self, ep: Endpoint, params: dict, error: str) -> str | None:
        """Change params so the service accepts them. Returns what was changed, or None if nothing applies."""
        e = error.lower()
        if re.search(r"api[ -]?version", e) and ep.api_version not in (API_VERSION_FALLBACK, "v1"):
            old = ep.api_version
            ep.api_version = API_VERSION_FALLBACK
            ep.client = _make_client(ep.url, ep.api_key, self.settings, API_VERSION_FALLBACK)
            return f"api-version {old} refused for this model; switched to {API_VERSION_FALLBACK}"
        if "max_tokens" in params and "max_completion_tokens" in e:
            ep.reasoning = True
            params["max_completion_tokens"] = params.pop("max_tokens") + REASONING_RESERVE["low"]
            return "this is a reasoning model: max_tokens -> max_completion_tokens"
        for name in ("temperature", "reasoning_effort", "top_p", "presence_penalty", "frequency_penalty", "seed"):
            if name in params and name in e and any(w in e for w in ("unsupported", "not support", "unrecognized",
                                                                       "invalid", "does not support")):
                ep.unsupported.add(name)
                params.pop(name)
                return f"parameter '{name}' not accepted by this deployment: no longer sent"
        return None

    def _create(self, ep: Endpoint, method: str, params: dict):
        """Call ep.client.chat.completions.<method>, adapting params to the model (max 4 adjustments)."""
        params = dict(params)
        for _ in range(4):
            try:
                return getattr(ep.client.chat.completions, method)(**params)
            except BadRequestError as e:
                change = self._adapt(ep, params, str(e))
                if not change:
                    raise
                _notice(f"{ep.name}: {change}")
        return getattr(ep.client.chat.completions, method)(**params)

    @staticmethod
    def reasoning_tokens(usage) -> int:
        d = getattr(usage, "completion_tokens_details", None) if usage else None
        return (getattr(d, "reasoning_tokens", 0) or 0) if d else 0

    def cost_usd(self, deployment: str, prompt_tokens: int, completion_tokens: int) -> float:
        p = self.price(deployment)
        return (prompt_tokens * p["input"] + completion_tokens * p["output"]) / 1_000_000

    def _log(self, **rec):
        ctx = tracing.current() or {}
        tags = {"team": self.settings.team, "user": self.settings.user,
                **tracing.current_tags(), **(rec.pop("tags", None) or {})}
        rec.update(kind="llm", trace_id=ctx.get("trace_id"), parent_id=ctx.get("span_id"), tags=tags)
        tracing.write(rec)
        self.last = rec
        if self.settings.log_calls:
            if rec["status"] == "ok":
                hit = " (cache hit)" if rec.get("cache_hit") else ""
                rt = f" (reasoning {rec['reasoning_tokens']})" if rec.get("reasoning_tokens") else ""
                print(f"  [gateway] {rec['endpoint']}/{rec['deployment']} task={rec['task']} "
                      f"tokens={rec['prompt_tokens']}+{rec['completion_tokens']}{rt} "
                      f"{rec['latency_ms']/1000:.2f}s ${rec['cost_usd']:.5f}{hit}")
            else:
                print(f"  [gateway] {rec['endpoint']} FAILED ({rec['status']}): {str(rec.get('error'))[:120]}")

    def _try_endpoints(self, task: str, names: list[str], call):
        errors = []
        for name in names:
            ep = self.endpoints.get(name)
            if ep is None:
                continue
            t0 = time.perf_counter()
            try:
                if name in self.simulate_down:
                    raise SimulatedOutage(name)
                return ep, call(ep), (time.perf_counter() - t0) * 1000
            except BadRequestError as e:
                if getattr(e, "code", None) == "content_filter" or "content_filter" in str(e):
                    self._log(operation="chat", task=task, endpoint=name, deployment=ep.chat_deployment,
                              status="content_filter", error=str(e)[:300], prompt_tokens=0,
                              completion_tokens=0, cost_usd=0.0, latency_ms=round((time.perf_counter() - t0) * 1000))
                    raise ContentFilterError("Azure content filter blocked this prompt.") from e
                raise
            except FALLBACK_ERRORS as e:
                errors.append(f"{name}: {type(e).__name__}")
                self._log(operation="chat", task=task, endpoint=name, deployment=ep.chat_deployment,
                          status=type(e).__name__, error=str(e)[:300], prompt_tokens=0,
                          completion_tokens=0, cost_usd=0.0, latency_ms=round((time.perf_counter() - t0) * 1000))
        raise AllEndpointsFailed("All endpoints failed: " + "; ".join(errors))

    # ------------------------------------------------------------------ chat
    def chat(self, messages: list[dict], *, task: str = "default", tools=None, tool_choice=None,
             response_format=None, temperature=None, max_tokens=None, tags=None, cache=None, **extra):
        """Send a chat request. Returns the OpenAI ChatCompletion object."""
        r = self.route(task)
        requested_temp = r["temperature"] if temperature is None else temperature
        params = dict(messages=messages, **extra)
        if tools:
            params["tools"] = tools
            if tool_choice:
                params["tool_choice"] = tool_choice
        if response_format:
            params["response_format"] = response_format

        # Cache only tasks that ask for repeatable answers (temperature 0 in the route), whatever the model.
        use_cache = (self.settings.cache_enabled if cache is None else cache) and requested_temp == 0
        key = None
        if use_cache:
            key = hashlib.sha256(json.dumps([r.get("model") or "chat", task, max_tokens, self.effort(task), params], sort_keys=True,
                                            default=str).encode()).hexdigest()
            hit = self._cache.get(key)
            if hit:
                from openai.types.chat import ChatCompletion
                resp = ChatCompletion.model_validate_json(hit)
                self._log(operation="chat", task=task, endpoint="cache", deployment=resp.model or "",
                          status="ok", cache_hit=True, prompt_tokens=0, completion_tokens=0,
                          cost_usd=0.0, latency_ms=0, finish_reason=resp.choices[0].finish_reason, tags=tags)
                return resp

        def call(ep: Endpoint):
            dep = r.get("model") or ep.chat_deployment
            p = {**params, **self.sampling(ep, task, temperature, max_tokens, deployment=dep)}
            resp = self._create(ep, "create", dict(model=dep, **p))
            if self._ran_out(resp) and "max_completion_tokens" in p:
                # A reasoning model spent the whole budget thinking and wrote nothing: retry once with more room.
                _notice(f"task={task}: the model used its whole token budget for reasoning and returned no text; "
                        "retrying with double the budget (raise max_tokens or lower reasoning_effort for this route)")
                p["max_completion_tokens"] *= 2
                resp = self._create(ep, "create", dict(model=dep, **p))
            return resp

        ep, resp, ms = self._try_endpoints(task, r["endpoints"], call)
        u = resp.usage
        dep = r.get("model") or ep.chat_deployment
        self._log(operation="chat", task=task, endpoint=ep.name, deployment=dep, model=resp.model,
                  status="ok", cache_hit=False, prompt_tokens=u.prompt_tokens if u else 0,
                  completion_tokens=u.completion_tokens if u else 0, reasoning_tokens=self.reasoning_tokens(u),
                  cost_usd=self.cost_usd(dep, u.prompt_tokens, u.completion_tokens) if u else 0.0,
                  latency_ms=round(ms), finish_reason=resp.choices[0].finish_reason, tags=tags)
        if resp.choices[0].finish_reason == "content_filter":
            raise ContentFilterError("Azure content filter blocked the model's answer.")
        if use_cache and key:
            self._cache.put(key, resp.model_dump_json())
        return resp

    @staticmethod
    def _ran_out(resp) -> bool:
        ch = resp.choices[0] if resp.choices else None
        return bool(ch and ch.finish_reason == "length" and not (ch.message.content or "").strip()
                    and not getattr(ch.message, "tool_calls", None))

    def text(self, prompt: str | list[dict], *, system: str | None = None, **kw) -> str:
        """Convenience: send a prompt (or messages) and return the reply text."""
        messages = prompt if isinstance(prompt, list) else [{"role": "user", "content": prompt}]
        if system:
            messages = [{"role": "system", "content": system}] + messages
        return self.chat(messages, **kw).choices[0].message.content or ""

    def run_prompt(self, ref: str, variables: dict | None = None, **kw):
        """Run a REGISTERED prompt by 'name@version' (m1_architecture/registry/prompts.yaml).

        The prompt's task (route) is used unless you pass task=...; the trace records tags.prompt = name@version,
        so cost and quality can be compared per prompt version. Returns the ChatCompletion, like chat().
        """
        from .registry import render_prompt
        p, messages = render_prompt(ref, **(variables or {}))
        tags = {"prompt": p.ref, **(kw.pop("tags", None) or {})}
        return self.chat(messages, task=kw.pop("task", p.task), tags=tags, **kw)

    def parse(self, messages: list[dict], schema, *, task: str = "extraction", tags=None, **kw):
        """Structured output: the reply is validated against a Pydantic class.

        Returns (parsed_object, completion).
        """
        r = self.route(task)
        temperature, max_tokens = kw.pop("temperature", None), kw.pop("max_tokens", None)
        params = dict(messages=messages, **kw)
        json_mode = {"used": False}

        def call(ep: Endpoint):
            dep = r.get("model") or ep.chat_deployment
            p = {**params, **self.sampling(ep, task, temperature, max_tokens, deployment=dep)}
            if "json_schema" not in ep.unsupported:
                try:
                    resp = self._create(ep, "parse", dict(model=dep, response_format=schema, **p))
                    if self._ran_out(resp) and "max_completion_tokens" in p:
                        _notice(f"task={task}: reasoning used the whole token budget; retrying with double the budget")
                        p["max_completion_tokens"] *= 2
                        resp = self._create(ep, "parse", dict(model=dep, response_format=schema, **p))
                    return resp
                except BadRequestError as e:
                    if not re.search(r"response_format|json_schema|structured", str(e), re.I):
                        raise
                    ep.unsupported.add("json_schema")
                    _notice(f"{ep.name}: structured outputs not available with this api-version/model; "
                            "using JSON mode and checking the reply with Pydantic instead")
            # Fallback: JSON mode + the schema in the instructions; validated with Pydantic below.
            json_mode["used"] = True
            hint = {"role": "system", "content": "Reply with one JSON object only, matching this JSON schema:\n"
                    + json.dumps(schema.model_json_schema())}
            return self._create(ep, "create", dict(model=dep, messages=[hint] + list(messages),
                                                   response_format={"type": "json_object"},
                                                   **{k: v for k, v in p.items() if k != "messages"}))

        ep, resp, ms = self._try_endpoints(task, r["endpoints"], call)
        u = resp.usage
        dep = r.get("model") or ep.chat_deployment
        self._log(operation="parse", task=task, endpoint=ep.name, deployment=dep, model=resp.model,
                  status="ok", cache_hit=False, prompt_tokens=u.prompt_tokens, completion_tokens=u.completion_tokens,
                  reasoning_tokens=self.reasoning_tokens(u),
                  cost_usd=self.cost_usd(dep, u.prompt_tokens, u.completion_tokens), latency_ms=round(ms),
                  finish_reason=resp.choices[0].finish_reason, tags=tags)
        msg = resp.choices[0].message
        if getattr(msg, "refusal", None):
            raise ValueError(f"Model refused: {msg.refusal}")
        parsed = schema.model_validate_json(msg.content or "{}") if json_mode["used"] else msg.parsed
        return parsed, resp

    # ------------------------------------------------------------------ embeddings
    def embed(self, texts: list[str], *, batch_size: int = 64, tags=None) -> list[list[float]]:
        """Embed a list of texts with the embedding deployment (primary endpoint only)."""
        ep = self.endpoints["primary"]
        out: list[list[float]] = []
        for i in range(0, len(texts), batch_size):
            batch = [t if t.strip() else " " for t in texts[i:i + batch_size]]
            t0 = time.perf_counter()
            try:
                resp = ep.client.embeddings.create(model=ep.embed_deployment, input=batch)
            except Exception as e:
                self._log(operation="embed", task="embedding", endpoint=ep.name, deployment=ep.embed_deployment,
                          status=type(e).__name__, error=str(e)[:300], prompt_tokens=0, completion_tokens=0,
                          cost_usd=0.0, latency_ms=round((time.perf_counter() - t0) * 1000), tags=tags)
                raise
            ms = (time.perf_counter() - t0) * 1000
            tokens = resp.usage.prompt_tokens if resp.usage else 0
            self._log(operation="embed", task="embedding", endpoint=ep.name, deployment=ep.embed_deployment,
                      status="ok", cache_hit=False, prompt_tokens=tokens, completion_tokens=0,
                      cost_usd=self.cost_usd(ep.embed_deployment, tokens, 0), latency_ms=round(ms),
                      n_inputs=len(batch), tags=tags)
            out.extend(d.embedding for d in sorted(resp.data, key=lambda d: d.index))
        return out


@lru_cache(maxsize=1)
def get_gateway() -> Gateway:
    """The shared gateway used by all demos."""
    return Gateway()
