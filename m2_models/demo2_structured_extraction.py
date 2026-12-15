"""MODULE 2 - Demo 2: structured output for financial extraction (Use case 2: Financial Document Intelligence).

Pulls the financial highlights table out of three annual reports into a strict schema,
then checks every number against the hand-checked answer key.

Run:  python m2_models/demo2_structured_extraction.py
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from common.config import get_settings
from common.docstore import parse_pdf
from common.llm import get_gateway
from common.ratios import load_financials
from m2_models.schemas import EXTRACTION_PROMPT, FinancialExtract, score_extract

gw = get_gateway()
DOCS = get_settings().data_dir / "docs"
TARGETS = [  # (company, file, page with the financial table)
    ("Aranya Steel & Power Limited", "aranya_annual_report_fy26.pdf", 2),
    ("Nirmaan Highways Limited", "nirmaan_annual_report_fy26.pdf", 2),
    ("Sudhan Housing Finance Limited", "sudhan_hfc_annual_report_fy26.pdf", 1),
]

print("\nSchema the model must follow (generated from the Pydantic class):")
print(json.dumps(FinancialExtract.model_json_schema()["$defs"]["YearFigures"]["properties"], indent=1)[:600], "...\n")

grand_ok = grand_total = 0
for company, filename, page_no in TARGETS:
    page = parse_pdf(DOCS / filename)[page_no - 1]
    text = page["text"] + "\n\n" + "\n\n".join(t["caption"] + "\n" + t["markdown"] for t in page["tables"])
    print(f"=== {company} ({filename}, page {page_no}) ===")
    extract, _ = gw.parse([{"role": "user", "content": EXTRACTION_PROMPT.format(company=company, text=text)}],
                          FinancialExtract, task="extraction")
    data = extract.model_dump()
    for y in data["years"]:
        print("  ", {k: v for k, v in y.items() if v is not None})
    ok, total, mistakes = score_extract(data, load_financials()[company])
    grand_ok, grand_total = grand_ok + ok, grand_total + total
    print(f"  Field accuracy: {ok}/{total}")
    for m in mistakes:
        print("   MISMATCH:", m)
    print()

print(f"OVERALL field accuracy: {grand_ok}/{grand_total} = {100 * grand_ok / max(grand_total, 1):.1f}%")
print("Discuss: Sudhan reports 'total borrowings', not 'total debt'. Did the model map it? Should it?")
print("Lesson: the schema guarantees shape; only a check against known answers proves the numbers.")
