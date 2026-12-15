"""`uv run demo ...`: run any course demo by its number, on Windows, macOS and Linux.

    uv run demo                 list everything you can run
    uv run demo 2.1             Module 2, demo 1 (options after the number are passed on: uv run demo 3.3 --chat)
    uv run demo check           Lab 0 setup check            uv run demo api      Module 8 API (Ctrl+C to stop)
    uv run demo test            unit tests                   uv run demo all      every demo (trainer smoke test)

Every demo runs from the crisil-genai-labs folder with this project's Python, so paths and .env work as in the guides.
Demos marked [own env] (3.8 Docling, 3.11 Microsoft GraphRAG) declare their packages at the top of the file
(PEP 723); uv builds a separate environment for them on first use, so the main project stays small.
You can also run a file directly:  uv run m2_models/demo1_first_call_and_tokens.py
"""
import os
import re
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODULES = {"1": "m1_architecture", "2": "m2_models", "3": "m3_rag", "4": "m4_agents",
           "5": "m5_eval", "6": "m6_security", "7": "m7_ops", "8": "m8_platform"}


def demos() -> dict[str, str]:
    """{'2.1': 'm2_models/demo1_first_call_and_tokens.py', ...} in course order."""
    out = {}
    for m, folder in MODULES.items():
        for f in sorted((ROOT / folder).glob("demo[0-9]*_*.py"), key=lambda p: int(p.name[4:].split("_")[0])):
            if f.name.endswith("_server.py"):          # the MCP server is started by demo 4.3, not run by hand
                continue
            out[f"{m}.{f.name[4:].split('_')[0]}"] = f"{folder}/{f.name}"
    return out


def own_env(rel: str) -> bool:
    """True if the file declares its own dependencies (a PEP 723 '# /// script' block)."""
    with open(ROOT / rel, encoding="utf-8") as f:
        return f.readline().startswith("# /// script")


def title(rel: str) -> str:
    text = (ROOT / rel).read_text(encoding="utf-8", errors="ignore")
    m = re.search(r"Demo \d+[^:\n]*: (.+)", text)
    t = m.group(1).split(" (")[0].strip().rstrip(".") if m else ""
    return t if len(t) <= 58 else t[:55].rsplit(" ", 1)[0] + " ..."


def show_list() -> None:
    print("Usage: uv run demo <id> [options]      e.g.  uv run demo 2.1     uv run demo 3.3 --chat\n")
    print(f"  {'check':<7} lab00_setup/check_setup.py")
    for k, v in demos().items():
        print(f"  {k:<7} {v:<44} {title(v)[:60]}{'  [own env]' if own_env(v) else ''}")
    for k, v in [("api", "the Module 8 API on port 8000 (start it before 8.1, in another terminal)"),
                 ("test", "unit tests (no model calls)"), ("all", "run_all_demos.py: every demo (see its header for time)")]:
        print(f"  {k:<7} {v}")


def script_cmd(rel: str, rest: list[str]) -> list[str]:
    """How to start a demo file: this project's Python, or `uv run --script` for files with their own env."""
    if not own_env(rel):
        return [sys.executable, rel, *rest]
    uv = os.environ.get("UV") or shutil.which("uv")
    if not uv:
        sys.exit(f"{rel} has its own environment and needs uv: https://docs.astral.sh/uv/getting-started/installation/")
    print(f"({rel} has its own environment: uv builds it on the first run only)", flush=True)
    return [uv, "run", "--script", "--python", f"{sys.version_info.major}.{sys.version_info.minor}", rel, *rest]


def run(cmd: list[str]) -> int:
    print(">>>", " ".join(cmd[1:] if cmd[0] == sys.executable else cmd), flush=True)
    try:
        return subprocess.call(cmd, cwd=ROOT)
    except KeyboardInterrupt:
        return 130


def main() -> None:
    args = sys.argv[1:]
    if not args or args[0] in ("-h", "--help", "list"):
        show_list()
        return
    if args[0] != "test" and not (ROOT / ".env").exists():
        sys.exit("No .env yet. Copy .env.example to .env and fill in your Azure OpenAI endpoint and key "
                 "(00_Start_Here/03_Azure_Setup_Step_by_Step.md, Part D).")
    what, rest, py = args[0], args[1:], sys.executable
    if what == "check":
        code = run([py, "lab00_setup/check_setup.py", *rest])
    elif what == "api":
        code = run([py, "-m", "uvicorn", "m8_platform.service.app:app", "--port", "8000", *rest])
    elif what == "test":
        code = run([py, "-m", "pytest", "-q", "tests", *rest])
    elif what == "all":
        code = run([py, "run_all_demos.py", *rest])
    elif what in demos():
        if what == "8.1":
            try:
                urllib.request.urlopen("http://127.0.0.1:8000/health", timeout=3)
            except Exception:
                sys.exit("Demo 8.1 needs the API running. In another terminal:  uv run demo api")
        code = run(script_cmd(demos()[what], rest))
    elif what.endswith(".py") and (ROOT / what).exists():
        code = run(script_cmd(what, rest))
    else:
        print(f"Unknown: {what}\n")
        show_list()
        code = 1
    sys.exit(code)


if __name__ == "__main__":
    main()
