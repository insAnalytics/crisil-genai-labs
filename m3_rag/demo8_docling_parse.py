# /// script
# requires-python = ">=3.11,<3.14"
# dependencies = ["docling>=2.158", "pdfplumber==0.11.11"]
# ///
"""MODULE 3 - Demo 8: parse filings with Docling and compare with pdfplumber.

Demo 1 parses PDFs with pdfplumber: fast and simple, but it sees characters and lines, not a document.
Docling (open source, from IBM Research, now an LF AI project) runs layout and table-structure models, so
it knows what is a heading, a paragraph, a table cell or a page header, and exports clean Markdown.

  1. Parse one filing with both tools; compare time, tables found, and what the text looks like
  2. Export Docling's Markdown and JSON (runs/docling/)
  3. Chunk with Docling's HybridChunker: chunks follow headings and never cut a table in half

This demo has its OWN Python environment (Docling brings PyTorch, about 1.5 GB), so the main project stays
small. `uv run demo 3.8` (or `uv run m3_rag/demo8_docling_parse.py`) builds it the first time: allow 2-5
minutes and a good connection. The first parse also downloads Docling's layout models (about 200 MB) from
Hugging Face into your user cache. No model API calls: this demo is free.

Run:  uv run m3_rag/demo8_docling_parse.py
      uv run m3_rag/demo8_docling_parse.py --file nirmaan_annual_report_fy26.pdf
      uv run m3_rag/demo8_docling_parse.py --all          (every filing; prints a table)
"""
import argparse
import json
import re
import time
import warnings
from pathlib import Path

warnings.filterwarnings("ignore")

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "data" / "docs"
OUT = ROOT / "runs" / "docling"

p = argparse.ArgumentParser()
p.add_argument("--file", default="aranya_annual_report_fy26.pdf")
p.add_argument("--all", action="store_true", help="parse every PDF in data/docs")
p.add_argument("--ocr", action="store_true", help="also run OCR (only needed for scanned PDFs; slower)")
args = p.parse_args()


def with_pdfplumber(path: Path) -> dict:
    import pdfplumber
    t0 = time.perf_counter()
    pages, tables = [], 0
    with pdfplumber.open(path) as pdf:
        for page in pdf.pages:
            pages.append(page.extract_text() or "")
            tables += len(page.extract_tables())
    return {"seconds": time.perf_counter() - t0, "tables": tables, "text": "\n\n".join(pages)}


def make_converter():
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import PdfPipelineOptions
    from docling.document_converter import DocumentConverter, PdfFormatOption
    opts = PdfPipelineOptions(do_ocr=args.ocr, do_table_structure=True)    # our PDFs are digital: OCR not needed
    return DocumentConverter(format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=opts)})


def with_docling(converter, path: Path) -> dict:
    t0 = time.perf_counter()
    doc = converter.convert(path).document
    seconds = time.perf_counter() - t0
    labels = {}
    for item, _level in doc.iterate_items():
        label = str(getattr(item, "label", type(item).__name__)).split(".")[-1]
        labels[label] = labels.get(label, 0) + 1
    return {"seconds": seconds, "tables": len(doc.tables), "doc": doc, "labels": labels,
            "markdown": doc.export_to_markdown()}


print("\nLoading Docling (the first run downloads its layout models; later runs are quick) ...")
converter = make_converter()
files = sorted(DOCS.glob("*.pdf")) if args.all else [DOCS / args.file]
OUT.mkdir(parents=True, exist_ok=True)
rows = []
for path in files:
    a, b = with_pdfplumber(path), with_docling(converter, path)
    (OUT / f"{path.stem}.md").write_text(b["markdown"], encoding="utf-8")
    (OUT / f"{path.stem}.json").write_text(json.dumps(b["doc"].export_to_dict(), indent=1), encoding="utf-8")
    rows.append((path.name, a, b))

if args.all:
    print(f"\n{'file':40} {'pdfplumber s':>12} {'tables':>6} {'docling s':>10} {'tables':>6}")
    for name, a, b in rows:
        print(f"{name:40} {a['seconds']:12.2f} {a['tables']:6} {b['seconds']:10.2f} {b['tables']:6}")
    print(f"\nMarkdown and JSON for every file: {OUT.relative_to(ROOT)}/")
else:
    name, a, b = rows[0]
    print(f"\nFILE: {name}")
    print(f"  pdfplumber : {a['seconds']:.2f} s, {a['tables']} table(s) found")
    print(f"  Docling    : {b['seconds']:.2f} s, {b['tables']} table(s) found")
    print(f"  Docling labelled the parts: {', '.join(f'{k} x{v}' for k, v in sorted(b['labels'].items()))}")

    print("\n1) THE SAME TABLE, AS EACH TOOL SEES IT")
    m = re.search(r"Revenue from operations.*?\n(?:.*\n){0,4}", a["text"])
    print("  pdfplumber page text (the table is just lines of words and numbers):")
    for line in (m.group(0) if m else a["text"][:300]).splitlines()[:5]:
        print(f"    {line}")
    if b["tables"]:
        df = b["doc"].tables[0].export_to_dataframe(doc=b["doc"])
        print(f"\n  Docling table 1 as a DataFrame ({df.shape[0]} rows x {df.shape[1]} columns): cells keep their row/column")
        print("    " + df.head(5).to_string(index=False).replace("\n", "\n    "))

    print("\n2) DOCLING MARKDOWN (first lines; headings are real headings)")
    for line in [x for x in b["markdown"].splitlines() if x.strip()][:12]:
        print(f"    {line[:110]}")
    print(f"  Full output: {OUT.relative_to(ROOT)}/{Path(name).stem}.md and .json")

    print("\n3) STRUCTURE-AWARE CHUNKING (HybridChunker)")
    from docling.chunking import HybridChunker
    chunker = HybridChunker()          # uses a small tokenizer (downloaded once) to keep chunks under a size
    chunks = list(chunker.chunk(dl_doc=b["doc"]))
    print(f"  {len(chunks)} chunks. Each carries the headings it sits under, so 'EBITDA 1,090' keeps its context:")
    for c in chunks[:4]:
        heads = " > ".join(c.meta.headings or []) or "(no heading)"
        text = " ".join(chunker.contextualize(chunk=c).split())
        print(f"    [{heads}]  {text[:110]}...")

print("\nWhat to notice:")
print("  - pdfplumber is faster and needs nothing extra: fine for clean, digital PDFs like ours.")
print("  - Docling understands layout: headings, reading order, tables with real cells, page headers it can drop.")
print("    It pays off on real filings: multi-column pages, merged table cells, scanned annexures (add --ocr).")
print("  - Swap it into demo 1 by replacing parse_pdf(); keep the rest of the pipeline (and re-run Module 5 evals).")
