"""The five platform registries (models, prompts, tools, agents, datasets) plus the capability catalogue.

The registries start as YAML files in Git (m1_architecture/registry/*.yaml), the deck's "start as YAML in Git".
Each kind of entry has a Pydantic model, so a typo or a missing owner fails validation in the release check
(m8_platform/demo2_release_check.py) before the pull request that publishes it can merge.

Who reads it:
  Demo 1.1  (m1_architecture/demo1_platform_registry.py)   prints and validates it
  Platform API  GET /v1/catalog and GET /v1/catalog/{kind}/{name}   (m8_platform/service/app.py)
  Gateway   gw.run_prompt("credit-snapshot@1.0.0", {...})   loads a prompt by name@version
  Demo 4.9  finds the credit-memo agent's A2A endpoint here

Usage:
    from common.registry import load_registry
    reg = load_registry()
    print(reg.problems())                      # [] = valid
    card = reg.get("agents", "credit-memo-agent")
    msgs = reg.prompt("credit-snapshot@1.0.0").messages(company="Aranya Steel")
"""
import json
import string
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from .config import ROOT

REGISTRY_DIR = ROOT / "m1_architecture" / "registry"
CAPABILITIES_FILE = ROOT / "m8_platform" / "catalog" / "capabilities.json"
KINDS = ("models", "prompts", "tools", "agents", "datasets", "capabilities")

# The teams that may own an entry. t1..t4 are the four course teams (capstone: four teams, one platform).
TEAMS = ("t1", "t2", "t3", "t4", "trainer")
Team = Literal["t1", "t2", "t3", "t4", "trainer"]
SEMVER = r"^\d+\.\d+\.\d+$"
NAME = r"^[a-z][a-z0-9-]{1,48}$"


def semver_key(version: str) -> tuple[int, ...]:
    return tuple(int(x) for x in version.split("."))


# ----------------------------------------------------------------------------- entry kinds
class Entry(BaseModel):
    """What every registry entry has: a name, a version, an owner team and a status."""
    model_config = ConfigDict(extra="forbid")
    name: str = Field(pattern=NAME)
    version: str = Field(pattern=SEMVER)
    owner: Team
    description: str = Field(min_length=10)
    tags: list[str] = []
    status: Literal["draft", "active", "deprecated", "retired"] = "active"

    @property
    def ref(self) -> str:
        return f"{self.name}@{self.version}"


class ModelEntry(Entry):
    """Model registry: which models exist, for which data, until when."""
    provider: Literal["azure-openai", "foundry", "self-hosted"]
    kind: Literal["chat", "embedding"]
    deployment_env: str = Field(description="the .env variable that holds the deployment name")
    default_deployment: str
    reasoning: bool = False
    data_classes: list[Literal["public", "internal", "confidential", "restricted"]]
    retirement: str | None = Field(default=None, description="planned retirement date (YYYY-MM-DD)")


class PromptEntry(Entry):
    """Prompt registry: a prompt is code. It has a version, an owner and a golden set that tests it."""
    task: str = Field(description="gateway route (common/gateway_config.json) the prompt runs on")
    system: str
    user: str = Field(description="template; {placeholders} are filled from 'variables'")
    variables: list[str] = []
    dataset: str | None = Field(default=None, description="golden set that tests this prompt, name@version")

    @model_validator(mode="after")
    def placeholders_match_variables(self):
        used = {f for text in (self.system, self.user) for _, f, _, _ in string.Formatter().parse(text) if f}
        if used != set(self.variables):
            raise ValueError(f"placeholders {sorted(used)} do not match variables {sorted(self.variables)}")
        return self

    def messages(self, **values) -> list[dict]:
        missing = [v for v in self.variables if v not in values]
        if missing:
            raise ValueError(f"prompt {self.ref} needs variables: {', '.join(missing)}")
        return [{"role": "system", "content": self.system.format(**values)},
                {"role": "user", "content": self.user.format(**values)}]


class ToolSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    description: str
    access: Literal["read", "write"]
    risk: Literal["low", "medium", "high"]


class ToolServerEntry(Entry):
    """Tool registry: MCP servers (or plain Python tools) and the risk level of each tool."""
    interface: Literal["mcp", "python", "rest"]
    transports: list[Literal["stdio", "streamable-http"]] = []
    url: str | None = None
    command: str | None = None
    tools: list[ToolSpec] = Field(min_length=1)


class Skill(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=NAME)
    name: str
    description: str
    access: Literal["read", "write"] = "read"
    tags: list[str] = []
    examples: list[str] = []


class EvalScores(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dataset: str | None = Field(default=None, description="golden set, name@version")
    scores: dict[str, float] = {}
    measured: str | None = Field(default=None, description="date of the run that produced the scores")


class AgentCardEntry(Entry):
    """Agent registry: an agent card (what it does, where it lives, how autonomous it is, how good it is)."""
    purpose: str
    protocol: Literal["a2a", "rest", "python"]
    endpoint: str
    autonomy: Literal["suggest", "draft-only", "act-with-approval", "act"]
    skills: list[Skill] = Field(min_length=1)
    prompt: str | None = Field(default=None, description="prompt it runs on, name@version")
    tools: list[str] = Field(default=[], description="tool servers it may use (tools registry names)")
    eval: EvalScores = EvalScores()


class DatasetEntry(Entry):
    """Dataset registry: golden sets, indexes and feeds, with a version, so an eval run can say what it used."""
    kind: Literal["golden-set", "index", "graph", "feed"]
    path: str = Field(description="path from the crisil-genai-labs folder")
    used_by: list[str] = []


class CapabilityEntry(BaseModel):
    """Capability catalogue (m8_platform/catalog/capabilities.json): what other teams can call."""
    model_config = ConfigDict(extra="allow")
    name: str = Field(pattern=NAME)
    version: str = Field(pattern=SEMVER)
    owner: Team
    interface: str
    entrypoint: str
    purpose: str
    autonomy: str
    release_gate: str
    tags: list[str] = []
    status: str = "active"
    eval_scores: dict[str, float] = {}

    @property
    def ref(self) -> str:
        return f"{self.name}@{self.version}"

    @property
    def description(self) -> str:
        return self.purpose


MODELS_BY_KIND = {"models": ModelEntry, "prompts": PromptEntry, "tools": ToolServerEntry,
                  "agents": AgentCardEntry, "datasets": DatasetEntry, "capabilities": CapabilityEntry}


# ----------------------------------------------------------------------------- the registry
class Registry:
    def __init__(self, entries: dict[str, list], errors: list[str] | None = None):
        self.entries = entries                  # kind -> list of entries (Pydantic objects)
        self.errors = list(errors or [])        # entries that failed validation

    # ------------------------------------------------------------------ lookup
    def all(self, kind: str) -> list:
        if kind not in KINDS:
            raise KeyError(f"unknown kind '{kind}'; use one of {', '.join(KINDS)}")
        return self.entries.get(kind, [])

    def get(self, kind: str, name: str, version: str | None = None):
        """One entry; the newest version unless a version is given. None if not found."""
        found = [e for e in self.all(kind) if e.name == name and (version is None or e.version == version)]
        return max(found, key=lambda e: semver_key(e.version)) if found else None

    def prompt(self, ref: str) -> PromptEntry:
        """A prompt by 'name@version' (or 'name' for the newest active version)."""
        name, _, version = ref.partition("@")
        if version:
            p = self.get("prompts", name, version)
        else:                                 # no version: the newest ACTIVE one (drafts must be asked for by version)
            active = [e for e in self.all("prompts") if e.name == name and e.status == "active"]
            p = max(active, key=lambda e: semver_key(e.version)) if active else None
        if p is None:
            raise KeyError(f"prompt '{ref}' is not in the registry (m1_architecture/registry/prompts.yaml)")
        return p

    def search(self, kind: str | None = None, tag: str | None = None, owner: str | None = None,
               q: str | None = None) -> list[dict]:
        """Catalogue search: a short summary per entry, filtered by kind, tag, owner and free text."""
        out = []
        for k in ([kind] if kind else KINDS):
            for e in self.all(k):
                tags = set(e.tags) | {t for s in getattr(e, "skills", []) for t in s.tags}
                text = f"{e.name} {e.description} {' '.join(tags)}".lower()
                if tag and tag not in tags:
                    continue
                if owner and e.owner != owner:
                    continue
                if q and q.lower() not in text:
                    continue
                out.append({"kind": k, "name": e.name, "version": e.version, "ref": e.ref, "owner": e.owner,
                            "status": e.status, "tags": sorted(tags), "description": e.description})
        return out

    # ------------------------------------------------------------------ checks across entries
    def problems(self) -> list[str]:
        """Everything a reviewer would reject: invalid entries, duplicates, broken references."""
        out = list(self.errors)
        for kind in KINDS:
            refs = [e.ref for e in self.all(kind)]
            out += [f"{kind}: {r} is listed twice" for r in sorted({r for r in refs if refs.count(r) > 1})]
        prompts = {p.ref for p in self.all("prompts")}
        datasets = {d.ref for d in self.all("datasets")}
        tools = {t.name for t in self.all("tools")}
        routes = set(json.loads((ROOT / "common" / "gateway_config.json").read_text(encoding="utf-8"))["routes"])
        for p in self.all("prompts"):
            if p.task not in routes:
                out.append(f"prompts: {p.ref} uses task '{p.task}', which is not a gateway route")
            if p.dataset and p.dataset not in datasets:
                out.append(f"prompts: {p.ref} names dataset {p.dataset}, which is not registered")
        for a in self.all("agents"):
            if a.prompt and a.prompt not in prompts:
                out.append(f"agents: {a.ref} names prompt {a.prompt}, which is not registered")
            out += [f"agents: {a.ref} names tool server '{t}', which is not registered" for t in a.tools if t not in tools]
            if a.eval.dataset and a.eval.dataset not in datasets:
                out.append(f"agents: {a.ref} names dataset {a.eval.dataset}, which is not registered")
        for d in self.all("datasets"):
            if d.status == "active" and d.kind != "index" and not (ROOT / d.path).exists():
                out.append(f"datasets: {d.ref} points to {d.path}, which does not exist")
        for t in self.all("tools"):
            if "streamable-http" in t.transports and not t.url:
                out.append(f"tools: {t.ref} offers streamable-http but has no url")
        return out


def _read(path: Path):
    if path.suffix == ".json":
        return json.loads(path.read_text(encoding="utf-8"))
    import yaml                               # PyYAML (core set: the API reads the registry too)
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def load_registry(folder: Path = REGISTRY_DIR, capabilities_file: Path = CAPABILITIES_FILE) -> Registry:
    """Read every registry file and validate each entry. Invalid entries are kept out and listed in .errors."""
    entries: dict[str, list] = {k: [] for k in KINDS}
    errors: list[str] = []
    sources = [(k, folder / f"{k}.yaml") for k in KINDS if k != "capabilities"]
    sources.append(("capabilities", capabilities_file))
    for kind, path in sources:
        if not path.exists():
            errors.append(f"{kind}: file {path.name} is missing")
            continue
        try:
            data = _read(path) or {}
        except Exception as e:                # broken YAML / JSON
            errors.append(f"{kind}: {path.name} cannot be read ({type(e).__name__}: {str(e)[:120]})")
            continue
        items = data.get("capabilities" if kind == "capabilities" else "entries") or []
        for i, item in enumerate(items):
            try:
                entries[kind].append(MODELS_BY_KIND[kind].model_validate(item))
            except ValidationError as e:
                first = e.errors()[0]
                where = ".".join(str(x) for x in first["loc"]) or "entry"
                errors.append(f"{kind}: entry {i + 1} ({item.get('name', '?')}) - {where}: {first['msg']}")
    return Registry(entries, errors)


@lru_cache(maxsize=1)
def get_registry() -> Registry:
    """The registry, read once per process (restart the API after a registry pull request merges)."""
    return load_registry()


def render_prompt(ref: str, **values) -> tuple[PromptEntry, list[dict]]:
    """(prompt entry, chat messages) for a registered prompt."""
    p = get_registry().prompt(ref)
    return p, p.messages(**values)
