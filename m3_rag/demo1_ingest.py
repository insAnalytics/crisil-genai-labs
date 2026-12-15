"""MODULE 3 - Demo 1: ingest documents into a searchable index.

STEP 1  Look at the document catalogue (metadata and who may read each file)
STEP 2  Parse one page: text and tables are separated, tables are kept whole
STEP 3  Chunk + embed everything into indexes/main (incremental: unchanged files are re-used)
STEP 4  Look at the manifest: the index's version record

Run:  python m3_rag/demo1_ingest.py            (incremental)
      python m3_rag/demo1_ingest.py --rebuild  (embed everything again)

To use your own public PDFs (annual reports from NSE/BSE, published rating rationales):
put them in data/docs/, add an entry in data/docs/catalog.json (optional), run this again.
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from common.docstore import DOCS_DIR, build_index, document_files, load_catalog, parse_pdf
from common.tracing import span

parser = argparse.ArgumentParser()
parser.add_argument("--rebuild", action="store_true", help="ignore the previous index and embed everything")
parser.add_argument("--max-chars", type=int, default=900, help="chunk size in characters")
args = parser.parse_args()

print("\nSTEP 1 - Document catalogue (data/docs/catalog.json)")
catalog = load_catalog()
for doc_id, path, meta in document_files():
    print(f"  {doc_id:36s} {meta.get('doc_type', ''):18s} roles={meta.get('allowed_roles')}")
skipped = [d for d, m in catalog.items() if not m.get("default_index", True)]
print(f"  (kept out of the main index: {skipped})")

print("\nSTEP 2 - Parse one page: annual report page 2 (text + a financial table)")
page = parse_pdf(DOCS_DIR / "aranya_annual_report_fy26.pdf")[1]
print("  --- text (first 300 characters) ---")
print("  " + page["text"][:300].replace("\n", "\n  "))
for t in page["tables"]:
    print(f"  --- table: '{t['caption']}' ---")
    print("  " + t["markdown"].replace("\n", "\n  ")[:700])

print(f"\nSTEP 3 - Chunk and embed (max {args.max_chars} characters per text chunk; tables stay whole)")
with span("ingest", tags={"feature": "m3-ingest"}):
    index = build_index("main", max_chars=args.max_chars, incremental=not args.rebuild)
print(f"  index has {len(index.chunks)} chunks, vectors of {index.vectors.shape[1]} numbers")

print("\nSTEP 4 - Manifest (indexes/main/manifest.json)")
print("  " + json.dumps({k: v for k, v in index.manifest.items() if k != "documents"}))
print("  Each document's file hash is stored, so the next run only re-embeds files that changed.")
print("  Try it: run this script again and watch every file say 'unchanged'.")
