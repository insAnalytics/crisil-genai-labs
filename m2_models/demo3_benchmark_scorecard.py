"""MODULE 2 - Demo 3: benchmark configurations and write a model selection scorecard.

The lab has one chat model, so we benchmark CONFIGURATIONS of it (output method and context size).
On Crisil's tenant, pass more deployments to compare models too:
    python m2_models/demo3_benchmark_scorecard.py --deployments gpt-5-mini,gpt-4.1-mini

Measures for each configuration: field accuracy, KEY-field accuracy (FY2026 revenue, EBITDA, total debt: the
numbers a credit analyst cannot get wrong), valid output rate, tokens, mean and p95 latency, cost.
Benchmarks need repeats: gpt-5-mini runs at temperature 1, so one run per configuration can mislead.

Run:  python m2_models/demo3_benchmark_scorecard.py
      python m2_models/demo3_benchmark_scorecard.py --repeats 2     (each document twice: 24 calls instead of 12)
      python m2_models/demo3_benchmark_scorecard.py --configs C --efforts minimal,low,high --repeats 2
            (Lab 2 part 1: the reasoning effort as the TIER, one configuration, 18 calls)
"""
import argparse
import json
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from common.config import get_settings
from common.docstore import parse_pdf
from common.llm import get_gateway
from common.ratios import load_financials
from m2_models.schemas import EXTRACTION_PROMPT, FIELDS, FinancialExtract, score_extract

parser = argparse.ArgumentParser()
parser.add_argument("--deployments", default="", help="comma-separated chat deployment names to compare")
parser.add_argument("--repeats", type=int, default=1, help="run every document N times (the deck asks for 2)")
parser.add_argument("--efforts", default="minimal", help="comma-separated reasoning efforts to compare as tiers")
parser.add_argument("--configs", default="A,B,C,D", help="which configurations to run, e.g. C or C,D")
args = parser.parse_args()

gw = get_gateway()
s = get_settings()
deployments = [d.strip() for d in args.deployments.split(",") if d.strip()] or [s.chat_deployment]
DOCS = s.data_dir / "docs"
TARGETS = [("Aranya Steel & Power Limited", "aranya_annual_report_fy26.pdf", 2),
           ("Nirmaan Highways Limited", "nirmaan_annual_report_fy26.pdf", 2),
           ("Sudhan Housing Finance Limited", "sudhan_hfc_annual_report_fy26.pdf", 1)]
JSON_INSTRUCTIONS = ('Reply only with JSON like {"company": "...", "unit": "Rs crore", "years": '
                     '[{"year": "FY2026", ' + ", ".join(f'"{f}": number or null' for f in FIELDS) + "}]}")


def page_inputs(filename, page_no):
    page = parse_pdf(DOCS / filename)[page_no - 1]
    tables = "\n\n".join(t["caption"] + "\n" + t["markdown"] for t in page["tables"])
    return {"full_page": page["text"] + "\n\n" + tables, "table_only": tables}


def run_free_text(company, text):
    """Config A: ask in prose, then parse numbers with regex (fragile on purpose)."""
    reply = gw.text(EXTRACTION_PROMPT.format(company=company, text=text) +
                    "\nAnswer as lines like 'FY2026 ebitda: 1090'.", task="bench")
    years = {}
    for y, field, val in re.findall(r"(FY\d{4})\s+(\w+)\s*[:=]\s*([\d,\.]+)", reply):
        years.setdefault(y, {"year": y})[field.lower()] = float(val.replace(",", ""))
    return {"years": list(years.values())}


def run_json_mode(company, text):
    """Config B: JSON mode. Valid JSON is guaranteed, the field names are not."""
    resp = gw.chat([{"role": "user", "content": EXTRACTION_PROMPT.format(company=company, text=text) + "\n" + JSON_INSTRUCTIONS}],
                   task="bench", response_format={"type": "json_object"})
    return json.loads(resp.choices[0].message.content)


def run_schema(company, text):
    """Config C/D: structured outputs. Shape is guaranteed by the schema."""
    obj, _ = gw.parse([{"role": "user", "content": EXTRACTION_PROMPT.format(company=company, text=text)}],
                      FinancialExtract, task="bench")
    return obj.model_dump()


KEY_FIELDS = ("revenue", "ebitda", "total_debt")      # FY2026 only: the figures that must never be wrong


def key_field_score(result: dict, truth_by_year: dict) -> tuple[int, int]:
    truth = {"FY2026": {f: v for f, v in truth_by_year.get("FY2026", {}).items() if f in KEY_FIELDS}}
    c, t, _ = score_extract(result, truth)
    return c, t


def p95(values: list[float]) -> float:
    v = sorted(values)
    return v[min(len(v) - 1, int(round(0.95 * (len(v) - 1))))] if v else 0.0


CONFIGS = [("A free text + regex", run_free_text, "full_page"),
           ("B JSON mode", run_json_mode, "full_page"),
           ("C schema, full page", run_schema, "full_page"),
           ("D schema, table only", run_schema, "table_only")]

rows = []
inputs = {f: page_inputs(f, p) for _, f, p in TARGETS}
efforts = [e.strip() for e in args.efforts.split(",") if e.strip()]
chosen = [c for c in CONFIGS if c[0][0] in {x.strip().upper() for x in args.configs.split(",")}]
if s.reasoning_effort:
    print(f"(AZURE_OPENAI_REASONING_EFFORT={s.reasoning_effort} in .env is ignored here: --efforts sets the effort)")
    s.reasoning_effort = ""
for dep, effort, (label, fn, ctx) in [(d, e, c) for d in deployments for e in efforts for c in chosen]:
    # temperature 0 applies to classic models; reasoning models (gpt-5-mini) get temperature 1 + reasoning_effort
    gw.config["routes"]["bench"] = {"temperature": 0.0, "max_tokens": 700, "reasoning_effort": effort, "model": dep}
    ok = total = valid = tokens = key_ok = key_total = 0
    cost, latencies = 0.0, []
    runs = [(c, f) for c, f, _ in TARGETS for _ in range(max(1, args.repeats))]
    for company, filename in runs:
        t0 = time.perf_counter()
        try:
            result = fn(company, inputs[filename][ctx])
            valid += 1
        except Exception as e:
            print(f"  {label}: invalid output ({type(e).__name__})")
            result = {"years": []}
        latencies.append(time.perf_counter() - t0)
        tokens += gw.last.get("prompt_tokens", 0) + gw.last.get("completion_tokens", 0)
        cost += gw.last.get("cost_usd", 0.0)
        c, t, _ = score_extract(result, load_financials()[company])
        ok, total = ok + c, total + t
        kc, kt = key_field_score(result, load_financials()[company])
        key_ok, key_total = key_ok + kc, key_total + kt
    n = len(runs)
    rows.append({"deployment": dep if len(efforts) == 1 else f"{dep} @ {effort}", "config": label, "accuracy": 100 * ok / max(total, 1),
                 "key_accuracy": 100 * key_ok / max(key_total, 1),
                 "valid": f"{valid}/{n}", "tokens_per_doc": tokens / n,
                 "latency_s": sum(latencies) / n, "p95_s": p95(latencies),
                 "cost_rs_per_1000_docs": cost / n * 1000 * s.usd_to_inr})

header = ("| Deployment | Configuration | Field accuracy | Key-field accuracy | Valid outputs | Tokens/doc | "
          "Mean latency (s) | p95 latency (s) | Cost per 1,000 docs (Rs) |")
lines = [header, "|---|---|---|---|---|---|---|---|---|"]
for r in rows:
    lines.append(f"| {r['deployment']} | {r['config']} | {r['accuracy']:.0f}% | {r['key_accuracy']:.0f}% | {r['valid']} | "
                 f"{r['tokens_per_doc']:.0f} | {r['latency_s']:.2f} | {r['p95_s']:.2f} | {r['cost_rs_per_1000_docs']:.2f} |")
table = "\n".join(lines)
print("\n" + table)
out = s.runs_dir / "model_scorecard.md"
out.write_text("# Model selection scorecard\n\n" + table +
               f"\n\nRuns per configuration: {len(TARGETS)} documents x {max(1, args.repeats)} repeat(s). "
               "Key fields: FY2026 " + ", ".join(KEY_FIELDS) + ".\n"
               "Decision rule: choose the cheapest configuration that meets the bar (e.g. 100% key-field accuracy, "
               "100% valid outputs, p95 latency under your SLO).\n",
               encoding="utf-8")
print(f"\nScorecard written to {out}")
print("Discuss: which configuration would you route 'extraction' to, and why? What would change your mind?")
