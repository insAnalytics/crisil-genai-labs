"""MODULE 8 - The golden path: start a new platform capability from the template in one command.

    python m8_platform/new_capability.py --team t3 --name sector-brief

creates m8_platform/capabilities/t3_sector_brief/ from m8_platform/templates/new_capability/:

  router.py                      FastAPI router + Pydantic contract (a stub that answers, so others can build now)
  sdk_method.py                  the typed SDK method to paste into the SDK
  mcp_tool.py                    the same capability as an MCP tool (agents, VS Code Copilot)
  catalog_entry.json             the catalogue entry (owner, version, autonomy, release gate, eval scores)
  golden_set.jsonl               the first golden cases (Module 5 grows them)
  test_contract.py               contract tests, no model calls
  azure-pipelines.snippet.yml    the steps to add to the team's pipeline

The platform mounts router.py at POST /v1/t3/sector-brief at its next start: same keys, limits, traces and audit.
Publishing = a pull request with the folder (+ --register adds the entry to m8_platform/catalog/capabilities.json).
No model calls.

Options:  --register  also add the catalogue entry (status draft); on an existing folder it only does that
          --force     overwrite an existing folder (your edits are lost)
          --out DIR   write somewhere else (the platform mounts only m8_platform/capabilities/)
"""
import argparse
import json
import re
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from common.registry import CAPABILITIES_FILE, NAME, TEAMS

TEMPLATE = ROOT / "m8_platform" / "templates" / "new_capability"
DEFAULT_OUT = ROOT / "m8_platform" / "capabilities"


def fill(text: str, values: dict) -> str:
    return re.sub(r"\{\{(\w+)\}\}", lambda m: values[m.group(1)], text)


def create(team: str, name: str, out: Path = DEFAULT_OUT, force: bool = False) -> Path:
    if team not in TEAMS:
        raise SystemExit(f"--team must be one of {', '.join(TEAMS)}")
    if not re.match(NAME, name):
        raise SystemExit("--name: lower case letters, digits and '-', starting with a letter (e.g. sector-brief)")
    snake = name.replace("-", "_")
    values = {"team": team, "name": name, "name_snake": snake, "folder": f"{team}_{snake}",
              "Name": "".join(w.capitalize() for w in name.split("-")), "date": date.today().isoformat()}
    target = out / values["folder"]
    if target.exists() and not force:
        raise FileExistsError(target)
    target.mkdir(parents=True, exist_ok=True)
    for tmpl in sorted(TEMPLATE.glob("*.tmpl")):
        (target / tmpl.name.removesuffix(".tmpl")).write_text(fill(tmpl.read_text(encoding="utf-8"), values),
                                                              encoding="utf-8")
    return target


def register(target: Path) -> str:
    entry = json.loads((target / "catalog_entry.json").read_text(encoding="utf-8"))
    data = json.loads(CAPABILITIES_FILE.read_text(encoding="utf-8"))
    if any(c["name"] == entry["name"] for c in data["capabilities"]):
        return f"{entry['name']} is already in {CAPABILITIES_FILE.name}: left unchanged"
    data["capabilities"].append(entry)
    CAPABILITIES_FILE.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return f"added {entry['name']}@{entry['version']} (draft) to {CAPABILITIES_FILE.relative_to(ROOT)}"


def main():
    p = argparse.ArgumentParser(description="Create a new platform capability from the golden-path template.")
    p.add_argument("--team", required=True, help="owner team: t1, t2, t3 or t4")
    p.add_argument("--name", required=True, help="capability name, e.g. sector-brief")
    p.add_argument("--out", type=Path, default=DEFAULT_OUT)
    p.add_argument("--force", action="store_true")
    p.add_argument("--register", action="store_true", help="add the catalogue entry to capabilities.json")
    a = p.parse_args()
    try:
        target = create(a.team, a.name, a.out.resolve(), a.force)
        created = True
    except FileExistsError as e:
        if not a.register:
            raise SystemExit(f"{e} exists. Use --register to publish its catalogue entry, or --force to overwrite it.")
        target, created = Path(str(e)), False
    rel = target.relative_to(ROOT) if target.is_relative_to(ROOT) else target
    if created:
        print(f"\nCreated {rel}/")
        for f in sorted(target.iterdir()):
            print(f"   {f.name}")
    if a.register:
        print("\n" + register(target))
    print(f"""
Next (the 15-minute path, details in m8_platform/DEVELOPER_GUIDE.md):
  1. pytest -q {rel}
     (the contract tests pass on the stub)
  2. restart the platform: POST /v1/{a.team}/{a.name} appears in /docs (key, limits, trace and audit included)
  3. fill purpose, data and tags in catalog_entry.json; then run the same command with --register
  4. python m8_platform/demo2_release_check.py   (registry and catalogue entries valid)
  5. open a pull request; another team calls it:  client.call_capability("{a.team}", "{a.name}", company=...)""")


if __name__ == "__main__":
    main()
