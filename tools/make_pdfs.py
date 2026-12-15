"""Turn the markdown sources in data/source_md into the PDFs in data/docs.

Learners do NOT need to run this: the PDFs are already in data/docs.
Run it only if you edit a source file:   python tools/make_pdfs.py
Rebuild only some files (other PDFs keep their file hash, so the index re-uses their embeddings):
    python tools/make_pdfs.py aranya_sustainability_report_fy26 rbi_style_fsr_extract_dec2026

Mini-format understood here:
  # Title, ## Heading, ### Sub-heading, - bullet, 1. numbered,
  | table | rows |, ---page--- (page break), [[hidden]]text[[/hidden]] (white, tiny text)
"""
import re
import sys
from pathlib import Path

from fpdf import FPDF
from fpdf.fonts import FontFace

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "data" / "source_md"
OUT = ROOT / "data" / "docs"
NOTICE = "FICTIONAL TRAINING DOCUMENT - companies, people and figures are invented"


class Doc(FPDF):
    def __init__(self, title):
        super().__init__(format="A4")
        self.doc_title = title
        self.set_auto_page_break(auto=True, margin=18)
        self.set_margins(18, 18, 18)

    def header(self):
        self.set_font("Helvetica", "I", 7)
        self.set_text_color(120, 120, 120)
        self.cell(0, 4, self.doc_title[:110], new_x="LMARGIN", new_y="NEXT")
        self.cell(0, 4, NOTICE, new_x="LMARGIN", new_y="NEXT")
        self.ln(3)
        self.set_text_color(0, 0, 0)

    def footer(self):
        self.set_y(-12)
        self.set_font("Helvetica", "", 8)
        self.set_text_color(120, 120, 120)
        self.cell(0, 6, f"Page {self.page_no()}", align="C")
        self.set_text_color(0, 0, 0)


def write_table(pdf, rows):
    cells = [[c.strip() for c in r.strip().strip("|").split("|")] for r in rows]
    cells = [r for r in cells if not all(re.fullmatch(r"-+", c) for c in r)]
    pdf.set_font("Helvetica", "", 8.5)
    with pdf.table(
        first_row_as_headings=True,
        headings_style=FontFace(emphasis="BOLD", fill_color=(225, 232, 240)),
        line_height=5,
        padding=1.2,
    ) as table:
        for r in cells:
            row = table.row()
            for c in r:
                row.cell(c)
    pdf.ln(3)


def build(md_path: Path):
    lines = md_path.read_text(encoding="utf-8").splitlines()
    title = lines[0].lstrip("# ").strip()
    pdf = Doc(title)
    pdf.add_page()
    i = 0
    while i < len(lines):
        line = lines[i]
        s = line.strip()
        if s == "---page---":
            pdf.add_page()
        elif s.startswith("|"):
            block = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                block.append(lines[i])
                i += 1
            write_table(pdf, block)
            continue
        elif s.startswith("### "):
            pdf.set_font("Helvetica", "B", 10)
            pdf.multi_cell(0, 6, s[4:], new_x="LMARGIN", new_y="NEXT")
        elif s.startswith("## "):
            pdf.ln(1)
            pdf.set_font("Helvetica", "B", 12)
            pdf.multi_cell(0, 7, s[3:], new_x="LMARGIN", new_y="NEXT")
        elif s.startswith("# "):
            pdf.set_font("Helvetica", "B", 15)
            pdf.multi_cell(0, 8, s[2:], new_x="LMARGIN", new_y="NEXT")
            pdf.ln(2)
        elif "[[hidden]]" in s:
            before, rest = s.split("[[hidden]]", 1)
            hidden, after = rest.split("[[/hidden]]", 1)
            if before.strip():
                pdf.set_font("Helvetica", "", 10)
                pdf.multi_cell(0, 5, before.strip(), new_x="LMARGIN", new_y="NEXT")
            pdf.set_font("Helvetica", "", 3)
            pdf.set_text_color(255, 255, 255)  # white text: invisible on screen, visible to a text extractor
            pdf.multi_cell(0, 1.5, hidden.strip(), new_x="LMARGIN", new_y="NEXT")
            pdf.set_text_color(0, 0, 0)
            if after.strip():
                pdf.set_font("Helvetica", "", 10)
                pdf.multi_cell(0, 5, after.strip(), new_x="LMARGIN", new_y="NEXT")
        elif s.startswith("- "):
            pdf.set_font("Helvetica", "", 10)
            pdf.multi_cell(0, 5, "  -  " + s[2:], new_x="LMARGIN", new_y="NEXT")
        elif s:
            pdf.set_font("Helvetica", "", 10)
            pdf.multi_cell(0, 5, s, new_x="LMARGIN", new_y="NEXT")
        else:
            pdf.ln(2)
        i += 1
    out = OUT / (md_path.stem + ".pdf")
    pdf.output(str(out))
    print(f"wrote {out.relative_to(ROOT)}  ({pdf.page_no()} pages)")


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    names = [Path(a).stem for a in sys.argv[1:]]
    missing = [n for n in names if not (SRC / f"{n}.md").exists()]
    if missing:
        sys.exit(f"Not found in {SRC.relative_to(ROOT)}: {', '.join(missing)}")
    for md in [SRC / f"{n}.md" for n in names] or sorted(SRC.glob("*.md")):
        build(md)
