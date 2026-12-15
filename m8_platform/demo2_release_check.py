"""MODULE 8 - Demo 2: is this repository ready to push (Azure Repos or GitHub) and ship as a container?

A release checklist, run as code. It reads the files a platform team cares about and reports PASS / FAIL:

  Secrets   .env and the platform keys (m8_platform/tenants.json) are git-ignored and docker-ignored; no API key
            is written in any file that would be committed; tenants.example.json holds placeholders only
  Registry  the five registries (m1_architecture/registry/*.yaml) and the capability catalogue are valid
            (Pydantic models in common/registry.py), with no duplicates or broken references; the cross-team
            policy (m8_platform/platform_policy.json) names only known agents, tools and teams; every team
            capability folder (m8_platform/capabilities/*) has a router and a valid catalogue entry.
            This is how publishing works: a pull request changes the registry, and this check must pass.
  Build     uv.lock matches pyproject.toml; the Dockerfile installs from the lock, runs as non-root, has a
            health check, copies no secrets
  CI        at least one complete CI setup: Azure DevOps (azure-pipelines.yml + azure-pipelines-eval.yml, Crisil's
            primary path) or GitHub Actions (.github/workflows/ci.yml + eval-gate.yml). Complete = the files are
            valid YAML, install with --locked, run the tests, build the image, gate on evaluation, and take the
            model key from pipeline secrets. Both are shown; one complete setup is enough to pass.
  Container (only if Docker is installed, with --docker) build the image, start it, call /health, stop it

No model calls. Run it before every `git push`; the CI pipeline runs the same checks again.

Run:  python m8_platform/demo2_release_check.py
      python m8_platform/demo2_release_check.py --docker      (also build and smoke-test the image)
"""
import argparse
import json
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
p = argparse.ArgumentParser()
p.add_argument("--docker", action="store_true", help="build and run the image (needs Docker Desktop)")
args = p.parse_args()

results: list[tuple[str, str, str]] = []


def check(area: str, name: str, ok: bool | None, detail: str = ""):
    status = "SKIP" if ok is None else "PASS" if ok else "FAIL"
    results.append((status, area, name))
    print(f"  {status:4}  {area:9} {name}{'  - ' + detail if detail else ''}")


def read(rel: str) -> str:
    f = ROOT / rel
    return f.read_text(encoding="utf-8", errors="ignore") if f.exists() else ""


def lines(rel: str) -> set[str]:
    return {x.strip() for x in read(rel).splitlines() if x.strip() and not x.startswith("#")}


print("\nRELEASE CHECK for", ROOT.name, "\n")

# ------------------------------------------------------------------ secrets
check("secrets", ".env is in .gitignore", ".env" in lines(".gitignore"))
check("secrets", ".env is in .dockerignore", ".env" in lines(".dockerignore"))
KEY_PATTERNS = {"Azure OpenAI key": r"(?i)(?:api[_-]?key|AZURE_[A-Z_]*KEY)['\"]?\s*[:=]\s*['\"]?(?:[0-9a-f]{32}|[0-9A-Za-z]{84})\b",
                "Azure Storage key": r"AccountKey=[A-Za-z0-9+/]{40,}={0,2}",
                "Google API key": r"AIza[0-9A-Za-z_\-]{30,}",
                "OpenAI-style key": r"\bsk-[A-Za-z0-9]{20,}", "Langfuse secret": r"\bsk-lf-[0-9a-f\-]{20,}",
                "LangSmith key": r"\blsv2_[a-z]{2}_[0-9a-f]{20,}", "private key block": r"-----BEGIN [A-Z ]*PRIVATE KEY-----"}
SKIP_DIRS = {".venv", "venv", "runs", "indexes", ".git", "__pycache__", ".adk", ".pytest_cache", "node_modules"}
IGNORED_SECRET_FILES = {".env", "tenants.json"}         # git-ignored on purpose (checked above and below)
found = []
for f in ROOT.rglob("*"):
    if not f.is_file() or f.name in IGNORED_SECRET_FILES or any(part in SKIP_DIRS for part in f.relative_to(ROOT).parts):
        continue
    if f.suffix.lower() in (".pdf", ".png", ".jpg", ".npy", ".parquet", ".sqlite", ".lock"):
        continue
    text = f.read_text(encoding="utf-8", errors="ignore")
    for label, pat in KEY_PATTERNS.items():
        if re.search(pat, text):
            found.append(f"{f.relative_to(ROOT)} ({label})")
check("secrets", "no keys written in files that would be committed", not found, ", ".join(found[:5]))
if shutil.which("git") and (ROOT / ".git").exists():
    tracked = subprocess.run(["git", "ls-files", ".env"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    check("secrets", ".env is not tracked by git", not tracked)
else:
    check("secrets", ".env is not tracked by git", None, "not a git repository yet")

check("secrets", "platform keys (m8_platform/tenants.json) are git- and docker-ignored",
      "m8_platform/tenants.json" in lines(".gitignore") and "m8_platform/tenants.json" in lines(".dockerignore"))
try:
    example = json.loads(read("m8_platform/tenants.example.json"))["tenants"]
    real_keys = [t["id"] for t in example if t.get("key") and "<" not in t["key"]]
    check("secrets", "tenants.example.json has placeholder keys only", not real_keys, ", ".join(real_keys))
except (ValueError, KeyError) as e:
    check("secrets", "tenants.example.json has placeholder keys only", False, f"cannot read it: {e}")

# ------------------------------------------------------------------ registry (publishing = a PR that passes this)
sys.path.insert(0, str(ROOT))
from common.registry import TEAMS, CapabilityEntry, load_registry  # noqa: E402
from m8_platform.service.governance import PlatformPolicy  # noqa: E402

reg = load_registry()
problems = reg.problems()
counts = ", ".join(f"{len(v)} {k}" for k, v in reg.entries.items())
check("registry", "registries and catalogue are valid (no bad entries, duplicates or broken refs)", not problems,
      "; ".join(problems[:3]) if problems else counts)
pol = PlatformPolicy().problems({a.name for a in reg.all("agents")}, {t.name for t in reg.all("tools")}, set(TEAMS))
check("registry", "platform_policy.json names only registered agents, tools and teams", not pol, "; ".join(pol[:3]))
bad = []
folders = sorted(p for p in (ROOT / "m8_platform" / "capabilities").glob("*/") if p.name != "__pycache__")
for folder in folders:
    try:
        CapabilityEntry.model_validate(json.loads((folder / "catalog_entry.json").read_text(encoding="utf-8")))
        if not (folder / "router.py").exists():
            bad.append(f"{folder.name}: no router.py")
    except Exception as e:                   # missing file, bad JSON or invalid entry
        bad.append(f"{folder.name}: {type(e).__name__}: {str(e).splitlines()[0][:100]}")
check("registry", "team capability folders have a router and a valid catalogue entry", not bad,
      "; ".join(bad[:3]) if bad else f"{len(folders)} folder(s)")

# ------------------------------------------------------------------ build
uv = shutil.which("uv")
if uv:
    r = subprocess.run([uv, "lock", "--check"], cwd=ROOT, capture_output=True, text=True)
    check("build", "uv.lock matches pyproject.toml", r.returncode == 0, (r.stderr or "").strip().splitlines()[-1:][0]
          if r.returncode else "")
else:
    check("build", "uv.lock matches pyproject.toml", None, "uv not on PATH")
df = read("m8_platform/deploy/Dockerfile")
check("build", "Dockerfile installs from the lock file (uv sync --locked)", "uv sync --locked" in df)
check("build", "Dockerfile runs as a non-root user", bool(re.search(r"^USER\s+(?!root)\S+", df, re.M)))
check("build", "Dockerfile has a HEALTHCHECK", "HEALTHCHECK" in df)
check("build", "Dockerfile does not copy everything or .env", not re.search(r"^COPY\s+(\.\s|\.env)", df, re.M))
check("build", "Dockerfile sets no secret values", not re.search(r"^ENV\s+.*(KEY|SECRET|PASSWORD)\s*=", df, re.M | re.I))

# ------------------------------------------------------------------ CI
try:
    import yaml                                    # PyYAML: installed with the course environment
except ImportError:                                # pragma: no cover - minimal installs only
    yaml = None


def well_formed(rel: str) -> bool | None:
    """True if the file is valid YAML with a mapping at the top; None if PyYAML is not installed."""
    if yaml is None:
        return None
    try:
        return isinstance(yaml.safe_load(read(rel)), dict)
    except yaml.YAMLError:
        return False


# For each CI system: its files (the first one must exist) and the rules a complete setup must meet.
CI_SYSTEMS = {
    "Azure DevOps": (["azure-pipelines.yml", "azure-pipelines-eval.yml"], lambda main, gate: [
        ("runs the unit tests", "pytest" in main),
        ("installs with uv sync --locked", "uv sync --locked" in main),
        ("builds the container image", "Docker@2" in main or "docker build" in main),
        ("runs the golden-set evaluation and the release gate",
         "demo1_rag_eval" in main + gate and "regression_gate" in main + gate),
        ("the model key comes from a secret pipeline variable, not the file",
         bool(re.search(r"AZURE_OPENAI_API_KEY:\s*\$\(AZURE_OPENAI_API_KEY\)", main + gate))),
    ]),
    "GitHub Actions": ([".github/workflows/ci.yml", ".github/workflows/eval-gate.yml"], lambda main, gate: [
        ("runs the unit tests", "pytest" in main),
        ("installs with uv sync --locked", "--locked" in main),
        ("builds the container image", "build-push-action" in main or "docker build" in main),
        ("runs the golden-set evaluation and the release gate", "demo1_rag_eval" in gate and "regression_gate" in gate),
        ("the model key comes from repository secrets, not the file",
         "secrets.AZURE_OPENAI_API_KEY" in gate or "secrets.GEMINI_API_KEY" in gate),
    ]),
}
complete, seen = [], []
for system, (files, rules) in CI_SYSTEMS.items():
    present = [f for f in files if (ROOT / f).exists()]
    if files[0] not in present:
        print(f"  {'':4}  {'ci':9} {system}: not set up ({files[0]} not found)")
        continue
    seen.append(system)
    results_ci = [(f"{f} is valid YAML", well_formed(f)) for f in present]
    results_ci += rules(read(files[0]), "".join(read(f) for f in files[1:]))
    missing = [name for name, ok in results_ci if ok is False]
    print(f"  {'':4}  {'ci':9} {system} ({', '.join(present)}): "
          + ("complete" if not missing else f"incomplete - {len(missing)} rule(s) not met"))
    for name, ok in results_ci:
        print(f"  {'':4}  {'':9}   {'ok ' if ok else '?? ' if ok is None else 'NO '} {name}")
    if not missing:
        complete.append(system)
check("ci", "a complete CI pipeline exists (Azure DevOps or GitHub Actions)", bool(complete),
      ("complete: " + ", ".join(complete)) if complete else "see the rules marked NO above" if seen
      else "no CI files: add azure-pipelines.yml (Azure DevOps) or .github/workflows/ (GitHub)")

# ------------------------------------------------------------------ container (optional)
docker = shutil.which("docker")
if not args.docker:
    check("container", "build and smoke-test the image", None, "add --docker to run it" if docker else "Docker not installed")
elif not docker:
    check("container", "build and smoke-test the image", None, "Docker not installed (Docker Desktop or Podman)")
else:
    tag = "crisil-genai-api:check"
    print("\n  building the image (first build: a few minutes) ...")
    b = subprocess.run([docker, "build", "-f", "m8_platform/deploy/Dockerfile", "-t", tag, "."], cwd=ROOT)
    check("container", "image builds", b.returncode == 0)
    if b.returncode == 0:
        env = ["--env-file", ".env"] if (ROOT / ".env").exists() else []
        cid = subprocess.run([docker, "run", "-d", "-p", "8077:8000", *env, tag], cwd=ROOT, capture_output=True,
                             text=True).stdout.strip()
        ok = False
        for _ in range(60):                   # first start builds the index (embedding calls)
            time.sleep(3)
            try:
                ok = urllib.request.urlopen("http://127.0.0.1:8077/health", timeout=3).status == 200
                break
            except Exception:
                pass
        check("container", "container answers /health", ok)
        user = subprocess.run([docker, "exec", cid, "whoami"], capture_output=True, text=True).stdout.strip()
        check("container", "container process is not root", user not in ("", "root"), f"user={user or '?'}")
        subprocess.run([docker, "rm", "-f", cid], capture_output=True)

fails = sum(1 for r in results if r[0] == "FAIL")
print(f"\n{len(results)} checks: {sum(r[0] == 'PASS' for r in results)} pass, {fails} fail, "
      f"{sum(r[0] == 'SKIP' for r in results)} skipped")
print("\nNext steps, once everything passes:")
print("  git init && git add . && git status          <- read the list: .env, runs/, indexes/, .venv/ must NOT appear")
print("  git commit -m \"Crisil GenAI capabilities v1.0.0\"")
print("  Azure DevOps (Crisil):  git remote add origin https://dev.azure.com/<org>/<project>/_git/<repo>")
print("                          git push -u origin --all")
print("                          then create pipelines from azure-pipelines.yml and azure-pipelines-eval.yml,")
print("                          with the model key in the variable group crisil-genai-eval (see DEPLOY.md)")
print("  GitHub (alternative):   gh repo create <org>/crisil-genai-labs --private --source . --push")
print("                          add the model key as a repository secret (Settings > Secrets and variables > Actions)")
sys.exit(1 if fails else 0)
