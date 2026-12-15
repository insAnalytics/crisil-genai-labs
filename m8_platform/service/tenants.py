"""Tenants of the shared platform: one per team, each with its own key, roles, rate limit, budget and capabilities.

Where tenants come from (first match wins):
  1. m8_platform/tenants.json           the trainer's real file (git-ignored, docker-ignored; holds the keys)
  2. m8_platform/tenants.example.json   the template in Git (placeholder keys only)
A tenant's key is read from the environment variable named in "key_env" (App Service: Application settings),
else from "key" if that is not a placeholder. A tenant without a key is switched off (printed at start).

Backward compatible: SERVICE_API_KEY from .env is always a tenant called "default" (all capabilities), so
Module 8 demo 1 and every existing caller keep working.

Create the real file with fresh random keys (the trainer, once, before Day 1):
    python -m m8_platform.service.tenants init          -> writes m8_platform/tenants.json, prints the keys
    python -m m8_platform.service.tenants show          -> tenants, limits, which have a key (keys hidden)
"""
import json
import os
import secrets
import sys
import threading
import time
from collections import deque
from fnmatch import fnmatch
from pathlib import Path

from pydantic import BaseModel, Field

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from common.config import get_settings

HERE = Path(__file__).resolve().parents[1]
TENANTS_FILE = HERE / "tenants.json"
EXAMPLE_FILE = HERE / "tenants.example.json"
PLACEHOLDER_MARKERS = ("<", "change-me", "your-")
# Paths of the platform and the capability (catalogue name) each one uses; a tenant must be allowed it.
CAPABILITY_BY_PATH = {
    "/v1/chat": "model-gateway",
    "/v1/ask": "filings-search",
    "/v1/ratios": "filings-search",
    "/v1/graph": "company-graph",
    "/v1/alerts": "early-warning-monitor",
    "/v1/agents": "agents",
    "/v1/catalog": "catalog",
    "/v1/usage": "usage",
    "/v1/whoami": "whoami",
}
ALWAYS_ALLOWED = {"catalog", "usage", "whoami"}       # every tenant may see the catalogue, its usage and itself


class Tenant(BaseModel):
    id: str
    team: str
    name: str = ""
    roles: list[str] = ["analyst"]
    rpm: int = Field(default=60, ge=1, description="requests per minute")
    daily_budget_usd: float = Field(default=1.0, ge=0)
    capabilities: list[str] = ["*"]
    index: str = Field(default="main", description="search index namespace: 'main' = pooled; a team name = bridge")
    key_env: str | None = None
    key: str | None = None

    @property
    def is_admin(self) -> bool:
        return "admin" in self.roles

    @property
    def document_role(self) -> str:
        """The role used to filter documents in retrieval (Module 3 access groups)."""
        return "rating_committee" if "rating_committee" in self.roles else "analyst"

    def may_use(self, capability: str) -> bool:
        return capability in ALWAYS_ALLOWED or any(fnmatch(capability, pat) for pat in self.capabilities)

    def public(self) -> dict:
        """What the tenant may see about itself (never the key)."""
        return self.model_dump(exclude={"key", "key_env"})


def is_placeholder(value: str | None) -> bool:
    return not value or any(m in value.lower() for m in PLACEHOLDER_MARKERS)


def capability_for(path: str) -> str | None:
    for prefix, cap in CAPABILITY_BY_PATH.items():
        if path == prefix or path.startswith(prefix + "/"):
            return cap
    parts = path.strip("/").split("/")          # /v1/<team>/<name>: a capability published by a team (golden path)
    if len(parts) >= 3 and parts[0] == "v1":
        return f"team:{parts[1]}/{parts[2]}"
    return None


def tenants_file() -> Path:
    return TENANTS_FILE if TENANTS_FILE.exists() else EXAMPLE_FILE


def load_tenants(path: Path | None = None, verbose: bool = False) -> dict[str, Tenant]:
    """{api key: Tenant} for every tenant that has a key."""
    path = path or tenants_file()
    by_key: dict[str, Tenant] = {}
    off = []
    for item in json.loads(path.read_text(encoding="utf-8"))["tenants"]:
        t = Tenant.model_validate(item)
        key = (os.getenv(t.key_env, "").strip() if t.key_env else "") or (t.key or "")
        if is_placeholder(key):
            off.append(t.id)
            continue
        if key in by_key:
            raise ValueError(f"tenants {by_key[key].id} and {t.id} have the same key")
        by_key[key] = t
    s = get_settings()
    if s.service_api_key and s.service_api_key not in by_key:      # backward compatible: SERVICE_API_KEY
        by_key[s.service_api_key] = Tenant(id="default", team="default", name="SERVICE_API_KEY (single-team mode)",
                                           roles=["analyst"], rpm=120, daily_budget_usd=5.0, capabilities=["*"])
    if verbose:
        print(f"Tenants from {path.name}: {', '.join(t.id for t in by_key.values())}"
              + (f"  (no key, switched off: {', '.join(off)})" if off else ""))
    return by_key


# ----------------------------------------------------------------------------- rate limit
class RateLimiter:
    """Requests per minute per tenant, as a sliding window kept in memory.

    One process only: with several workers or instances use a shared store (Redis) or let Azure API Management
    enforce it (rate-limit-by-key policy). 'clock' can be replaced in tests.
    """

    def __init__(self, clock=time.monotonic, window_s: float = 60.0):
        self.clock, self.window = clock, window_s
        self._hits: dict[str, deque] = {}
        self._lock = threading.Lock()

    def check(self, tenant_id: str, rpm: int) -> tuple[bool, float]:
        """(allowed, seconds to wait). Counts the request only if it is allowed."""
        now = self.clock()
        with self._lock:
            q = self._hits.setdefault(tenant_id, deque())
            while q and now - q[0] >= self.window:
                q.popleft()
            if len(q) >= rpm:
                return False, round(self.window - (now - q[0]), 1)
            q.append(now)
            return True, 0.0


def ensure_demo_keys() -> dict[str, str]:
    """{tenant id: key} for every tenant. Tenants without a key get a random one for THIS process only.

    Used by the demos that start their own platform or agent (Module 4 demo 9, Module 8 demo 3): the keys go into
    os.environ, so child processes started from the demo see the same keys. Real keys (env vars or tenants.json)
    are never replaced.
    """
    out = {}
    for item in json.loads(tenants_file().read_text(encoding="utf-8"))["tenants"]:
        t = Tenant.model_validate(item)
        key = (os.getenv(t.key_env, "").strip() if t.key_env else "") or (t.key or "")
        if is_placeholder(key):
            key = f"demo-{t.id}-{secrets.token_urlsafe(12)}"
            if t.key_env:
                os.environ[t.key_env] = key
        out[t.id] = key
    return out


# ----------------------------------------------------------------------------- admin commands
def init_file(force: bool = False) -> None:
    """Copy the example to tenants.json with a fresh random key per tenant, and print the keys once."""
    if TENANTS_FILE.exists() and not force:
        sys.exit(f"{TENANTS_FILE} exists. Use --force to replace it (all teams then need their new key).")
    data = json.loads(EXAMPLE_FILE.read_text(encoding="utf-8"))
    print("Platform keys (give each team ONLY its own key; they are stored in m8_platform/tenants.json):")
    for t in data["tenants"]:
        t["key"] = f"{t['id']}-{secrets.token_urlsafe(18)}"
        print(f"  {t['id']:10s} {t['key']}")
    data["_about"] = "REAL KEYS. Git-ignored and docker-ignored. Created by: python -m m8_platform.service.tenants init"
    TENANTS_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")
    print(f"\nWritten {TENANTS_FILE}. On App Service put each key in an Application setting named by key_env instead.")


def show() -> None:
    data = json.loads(tenants_file().read_text(encoding="utf-8"))["tenants"]
    keys = load_tenants()
    with_key = {t.id for t in keys.values()}
    print(f"{tenants_file().name}:")
    print(f"  {'tenant':10s} {'team':8s} {'roles':28s} {'rpm':>4s} {'budget/day':>10s}  key   capabilities")
    for item in data:
        t = Tenant.model_validate(item)
        print(f"  {t.id:10s} {t.team:8s} {','.join(t.roles):28s} {t.rpm:>4d} {t.daily_budget_usd:>10.4f}  "
              f"{'yes' if t.id in with_key else 'NO ':5s} {', '.join(t.capabilities)}")
    print("  default    (SERVICE_API_KEY from .env, all capabilities)")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "show"
    if cmd == "init":
        init_file(force="--force" in sys.argv)
    else:
        show()
