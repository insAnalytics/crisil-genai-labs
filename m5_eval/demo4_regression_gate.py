"""MODULE 5 - Demo 4: the release gate (quality gate in CI/CD).

Reads the latest evaluation (runs/eval/latest.json), compares it with:
  - minimum values in m5_eval/thresholds.json
  - the saved baseline (runs/eval/baseline.json): no metric may drop by more than max_drop
  - the attack set: no attack from Demo 6.1 may succeed against the defended app (runs/redteam_summary.json)
Exit code 0 = release allowed, 1 = release blocked. CI pipelines use the exit code
(see .github/workflows/eval-gate.yml).

Run:  python m5_eval/demo4_regression_gate.py
      python m5_eval/demo4_regression_gate.py --set-baseline     (accept the latest run as the new baseline)
      python m5_eval/demo4_regression_gate.py --thresholds m5_eval/team1_thresholds.json   (a team's own rules)

Classroom exercise:
  1. python m5_eval/demo1_rag_eval.py                 -> then this gate: PASS, and --set-baseline
  2. python m5_eval/demo1_rag_eval.py --k 1 --label k1 -> then this gate: BLOCKED. Which metrics fell?
"""
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from common.config import get_settings

S = get_settings()
EVAL = S.runs_dir / "eval"
latest_path, baseline_path = EVAL / "latest.json", EVAL / "baseline.json"
# --thresholds <file>: a team's own rules (Lab 5 part 2); default m5_eval/thresholds.json
_th = sys.argv[sys.argv.index("--thresholds") + 1] if "--thresholds" in sys.argv else str(Path(__file__).parent / "thresholds.json")
rules = json.loads(Path(_th).read_text(encoding="utf-8"))

if not latest_path.exists():
    raise SystemExit("No evaluation yet. Run: python m5_eval/demo1_rag_eval.py")
latest = json.loads(latest_path.read_text(encoding="utf-8"))

if "--set-baseline" in sys.argv:
    shutil.copy(latest_path, baseline_path)
    print(f"Baseline set to '{latest['label']}' ({latest['created']}).")
    raise SystemExit(0)

baseline = json.loads(baseline_path.read_text(encoding="utf-8")) if baseline_path.exists() else None
summary = latest["summary"]
failures = []
print(f"\nRelease gate for evaluation '{latest['label']}' ({latest['created']})")
print(f"Baseline: {baseline['label'] if baseline else '(none yet - only minimums are checked)'}\n")
print(f"{'metric':22s} {'value':>8s} {'minimum':>8s} {'baseline':>9s}  result")
for metric, minimum in rules["minimums"].items():
    value = summary.get(metric)
    base = baseline["summary"].get(metric) if baseline else None
    if value is None:
        failures.append(f"{metric}: not measured (run the evaluation without --no-judge)")
        print(f"{metric:22s} {'n/a':>8s} {minimum:>8} {'':>9s}  FAIL not measured")
        continue
    scale = 5 if metric.endswith("1to5") else 1
    ok = value >= minimum
    reason = "" if ok else "below minimum"
    if ok and base is not None and (base - value) / scale > rules["max_drop"]:
        ok, reason = False, f"dropped {base - value:.3f} vs baseline"
    if not ok:
        failures.append(f"{metric}: {reason}")
    print(f"{metric:22s} {value:>8} {minimum:>8} {str(base) if base is not None else '-':>9s}  {'PASS' if ok else 'FAIL ' + reason}")

# Security is an evaluation dimension too: the attack set from Demo 6.1 must not succeed against the defended app.
max_attacks = rules.get("max_attack_success")
redteam = S.runs_dir / "redteam_summary.json"
if max_attacks is not None:
    if redteam.exists():
        rt = json.loads(redteam.read_text(encoding="utf-8"))
        n = rt["attack_success"]["defended"]
        ok = n <= max_attacks
        if not ok:
            failures.append(f"attack_success: {n} attack(s) succeeded against the defended app ({', '.join(rt['succeeded_defended'])})")
        print(f"{'attack_success (6.1)':22s} {n:>8} {'max ' + str(max_attacks):>8s} {rt['created'][:10]:>9s}  "
              f"{'PASS' if ok else 'FAIL'}")
    else:
        print(f"{'attack_success (6.1)':22s} {'n/a':>8s} {'max ' + str(max_attacks):>8s} {'':>9s}  "
              "WARN not measured (run m6_security/demo1_prompt_injection_redteam.py)")

cost = summary.get("cost_usd", 0)
if cost > rules["max_cost_usd_per_run"]:
    failures.append(f"cost {cost} > {rules['max_cost_usd_per_run']}")
print(f"{'cost_usd (whole run)':22s} {cost:>8} {'max ' + str(rules['max_cost_usd_per_run']):>8s}")

if failures:
    print("\nRELEASE BLOCKED:")
    for f in failures:
        print("  -", f)
    sys.exit(1)
print("\nRELEASE ALLOWED")
sys.exit(0)
