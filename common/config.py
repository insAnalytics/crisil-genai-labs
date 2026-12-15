"""Settings, read from the .env file in the repository root.

Every key is described in .env.example. Nothing secret is ever hard-coded.
"""
import getpass
import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env", override=False)

PLACEHOLDER_MARKERS = ("<", "your-", "xxxx", "changeme")

# Reasoning models (gpt-5-mini, o-series) need API features added in late 2024: max_completion_tokens,
# reasoning_effort and structured outputs. Older api-versions in .env are replaced by this one (see effective_api_version).
API_VERSION_FALLBACK = "2025-04-01-preview"
API_VERSION_MIN_DATE = "2024-12-01"
REASONING_PREFIXES = ("gpt-5", "o1", "o3", "o4")


def _env(name: str, default: str | None = None) -> str | None:
    value = os.getenv(name, default)
    if value is not None:
        value = value.strip().strip('"').strip("'")
    return value or default


def _is_placeholder(value: str | None) -> bool:
    return not value or any(m in value.lower() for m in PLACEHOLDER_MARKERS)


def _chat_deployment() -> str:
    """AZURE_OPENAI_MODEL (the name in the trainer's .env) or AZURE_OPENAI_CHAT_DEPLOYMENT (older name)."""
    for name in ("AZURE_OPENAI_CHAT_DEPLOYMENT", "AZURE_OPENAI_MODEL"):
        v = _env(name)
        if not _is_placeholder(v):
            return v
    return "gpt-5-mini"


def is_reasoning_name(deployment: str) -> bool:
    """True when the deployment name looks like a reasoning model (gpt-5-mini, o3-mini ...)."""
    d = (deployment or "").lower()
    return d.startswith(REASONING_PREFIXES) or "gpt-5" in d


@dataclass
class Settings:
    # Primary Azure OpenAI / Foundry resource
    endpoint: str | None = field(default_factory=lambda: _env("AZURE_OPENAI_ENDPOINT"))
    api_key: str | None = field(default_factory=lambda: _env("AZURE_OPENAI_API_KEY"))
    api_version: str = field(default_factory=lambda: _env("AZURE_OPENAI_API_VERSION", API_VERSION_FALLBACK))
    # on = replace an api-version older than API_VERSION_MIN_DATE (see effective_api_version); off = use .env as is
    api_version_auto: bool = field(default_factory=lambda: _env("AZURE_OPENAI_API_VERSION_AUTO", "off").lower() != "off")
    chat_deployment: str = field(default_factory=_chat_deployment)
    # auto = decide from the deployment name (gpt-5*, o1/o3/o4 = reasoning model); on / off to force it
    reasoning_mode: str = field(default_factory=lambda: _env("AZURE_OPENAI_REASONING", "auto").lower())
    # minimal | low | medium | high. Empty = the value for each task in common/gateway_config.json
    reasoning_effort: str = field(default_factory=lambda: (_env("AZURE_OPENAI_REASONING_EFFORT", "") or "").lower())
    embed_deployment: str = field(default_factory=lambda: _env("AZURE_OPENAI_EMBEDDING_DEPLOYMENT", "text-embedding-3-small"))
    auth_mode: str = field(default_factory=lambda: _env("AZURE_AUTH_MODE", "key").lower())  # key | entra

    # Optional second resource in another region, used for fallback
    secondary_endpoint: str | None = field(default_factory=lambda: _env("AZURE_OPENAI_SECONDARY_ENDPOINT"))
    secondary_api_key: str | None = field(default_factory=lambda: _env("AZURE_OPENAI_SECONDARY_API_KEY"))
    secondary_chat_deployment: str = field(default_factory=lambda: _env("AZURE_OPENAI_SECONDARY_CHAT_DEPLOYMENT") or _chat_deployment())

    # Who is calling: used to attribute cost in traces
    team: str = field(default_factory=lambda: _env("APP_TEAM", "team1"))
    user: str = field(default_factory=lambda: _env("APP_USER", getpass.getuser()))

    # Behaviour
    log_calls: bool = field(default_factory=lambda: _env("LLM_LOG", "on").lower() != "off")
    cache_enabled: bool = field(default_factory=lambda: _env("LLM_CACHE", "off").lower() == "on")
    max_retries: int = field(default_factory=lambda: int(_env("LLM_MAX_RETRIES", "2")))
    timeout_s: float = field(default_factory=lambda: float(_env("LLM_TIMEOUT_SECONDS", "60")))
    usd_to_inr: float = field(default_factory=lambda: float(_env("USD_TO_INR", "90")))

    # Optional services
    key_vault_url: str | None = field(default_factory=lambda: _env("AZURE_KEY_VAULT_URL"))
    content_safety_endpoint: str | None = field(default_factory=lambda: _env("AZURE_CONTENT_SAFETY_ENDPOINT"))
    content_safety_key: str | None = field(default_factory=lambda: _env("AZURE_CONTENT_SAFETY_KEY"))
    service_api_key: str = field(default_factory=lambda: _env("SERVICE_API_KEY", "change-me-local-key"))

    # Folders
    root: Path = ROOT
    data_dir: Path = ROOT / "data"
    runs_dir: Path = ROOT / "runs"
    index_dir: Path = ROOT / "indexes"

    @property
    def effective_api_version(self) -> str:
        """The api-version every client in this repo uses.

        By default the .env value is sent unchanged. The lab resource accepts 2024-02-15-preview with
        max_completion_tokens, reasoning_effort, tools and structured outputs (checked 14 Dec 2026). If a
        resource ever rejects a request because of the api-version, the gateway switches to API_VERSION_FALLBACK
        on its own (common/llm.py). AZURE_OPENAI_API_VERSION_AUTO=on replaces versions dated before
        API_VERSION_MIN_DATE up front.
        """
        v = self.api_version or API_VERSION_FALLBACK
        if v.lower() == "v1":
            return "v1"
        if self.api_version_auto and v[:10] < API_VERSION_MIN_DATE and v[:2] == "20":
            return API_VERSION_FALLBACK
        return v

    @property
    def use_v1(self) -> bool:
        """AZURE_OPENAI_API_VERSION=v1: call the newer /openai/v1/ endpoint (no api-version) with the OpenAI client."""
        return (self.api_version or "").lower() == "v1" or "/openai/v1" in (self.endpoint or "")

    @staticmethod
    def v1_url(endpoint: str) -> str:
        e = (endpoint or "").rstrip("/")
        return (e if e.endswith("/openai/v1") else e.split("/openai")[0] + "/openai/v1") + "/"

    @property
    def api_version_replaced(self) -> bool:
        return self.effective_api_version != (self.api_version or API_VERSION_FALLBACK)

    def is_reasoning(self, deployment: str | None = None) -> bool:
        if self.reasoning_mode == "on":
            return True
        if self.reasoning_mode == "off":
            return False
        return is_reasoning_name(deployment or self.chat_deployment)

    @property
    def has_secondary(self) -> bool:
        return not _is_placeholder(self.secondary_endpoint) and (
            self.auth_mode == "entra" or not _is_placeholder(self.secondary_api_key)
        )

    def check(self) -> list[str]:
        """Return a list of problems with the configuration (empty list = fine)."""
        problems = []
        if _is_placeholder(self.endpoint):
            problems.append("AZURE_OPENAI_ENDPOINT is missing or still a placeholder.")
        elif not self.endpoint.startswith(("https://", "http://127.0.0.1", "http://localhost")):
            problems.append("AZURE_OPENAI_ENDPOINT must start with https://")
        if self.auth_mode == "key" and _is_placeholder(self.api_key):
            problems.append("AZURE_OPENAI_API_KEY is missing or still a placeholder.")
        if self.auth_mode not in ("key", "entra"):
            problems.append("AZURE_AUTH_MODE must be 'key' or 'entra'.")
        return problems


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    s = Settings()
    s.runs_dir.mkdir(exist_ok=True)
    s.index_dir.mkdir(exist_ok=True)
    return s


def require_azure() -> Settings:
    """Stop with a friendly message if .env is not filled in."""
    s = get_settings()
    problems = s.check()
    if problems:
        print("\nYour .env file is not ready:")
        for p in problems:
            print("  -", p)
        print("\nFix: copy .env.example to .env and fill in the values from the Azure portal")
        print("     (see GenAI_Mastery_Course/00_Start_Here/03_Azure_Setup_Step_by_Step.md).\n")
        raise SystemExit(1)
    return s
