"""Download a company's latest 10-K (or another form) from SEC EDGAR, the official US filings system.

Use case 2 (Financial Document Intelligence), for global examples. Uses only the official SEC endpoints:
    https://www.sec.gov/files/company_tickers.json            ticker -> CIK
    https://data.sec.gov/submissions/CIK##########.json       the company's recent filings
    https://www.sec.gov/Archives/edgar/data/<cik>/<accession>/<primary document>

The SEC requires every automated client to identify itself with a User-Agent that includes contact details,
and allows at most 10 requests per second (https://www.sec.gov/os/accessing-edgar-data). Set it first:
    export SEC_USER_AGENT="Your Team Name your.email@yourcompany.com"          (macOS / Linux)
    $env:SEC_USER_AGENT = "Your Team Name your.email@yourcompany.com"          (Windows PowerShell)
The script refuses to run without it. This script makes 3 requests (2 with --cik), spaced out.

    python tools/public_data/fetch_sec_edgar.py --ticker MSFT
    python tools/public_data/fetch_sec_edgar.py --ticker MSFT --form 10-Q --sections
    python tools/public_data/fetch_sec_edgar.py --cik 789019 --form 10-K

Saves to data/public/edgar/ (not committed to git):
    <TICKER>_<form>_<filing date>.htm     the filing as published
    <TICKER>_<form>_<filing date>.json    metadata (company, CIK, accession number, URL)
    with --text:      ... .txt  the whole filing as plain text
    with --sections:  ... _sections.txt  only Item 1A (Risk Factors) and Item 7 (MD&A) of a 10-K, or
                      Part I Item 2 (MD&A) and Part II Item 1A of a 10-Q, separated by '---page---'

To ask questions about it in the course: copy the _sections.txt file into data/docs/, add a catalog entry
(see data/PUBLIC_DATA_SOURCES.md) and run  uv run demo 3.1  (a whole 10-K is several hundred chunks; the
sections file is much smaller and is what use case 2 needs).
"""
import argparse
import html
import json
import os
import re
import sys
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = ROOT / "data" / "public" / "edgar"
TICKERS = "https://www.sec.gov/files/company_tickers.json"
SUBMISSIONS = "https://data.sec.gov/submissions/CIK{cik:010d}.json"
ARCHIVE = "https://www.sec.gov/Archives/edgar/data/{cik}/{acc}/{doc}"
PAUSE = 0.5          # seconds between requests: far below the SEC's limit of 10 per second


def user_agent() -> str:
    ua = os.getenv("SEC_USER_AGENT", "").strip()
    if not ua or "@" not in ua:
        sys.exit("SEC EDGAR requires a User-Agent with contact details, for example\n"
                 '    export SEC_USER_AGENT="Your Team Name your.email@yourcompany.com"\n'
                 "Set SEC_USER_AGENT (with an e-mail address) and run again. "
                 "See https://www.sec.gov/os/accessing-edgar-data")
    return ua


def get(url: str, ua: str, timeout: int) -> requests.Response:
    r = requests.get(url, headers={"User-Agent": ua, "Accept-Encoding": "gzip, deflate"}, timeout=timeout)
    if r.status_code == 403:
        sys.exit(f"SEC refused the request (HTTP 403) for {url}. Check SEC_USER_AGENT (name and e-mail) "
                 "and that you are not sending too many requests.")
    r.raise_for_status()
    time.sleep(PAUSE)
    return r


def find_cik(ticker: str, ua: str, timeout: int) -> tuple[int, str]:
    data = get(TICKERS, ua, timeout).json()
    for row in data.values():
        if row["ticker"].upper() == ticker.upper():
            return int(row["cik_str"]), row["title"]
    sys.exit(f"Ticker '{ticker}' not found in {TICKERS}. Try --cik.")


def latest_filing(cik: int, form: str, ua: str, timeout: int) -> dict:
    sub = get(SUBMISSIONS.format(cik=cik), ua, timeout).json()
    recent = sub["filings"]["recent"]
    for i, f in enumerate(recent["form"]):
        if f == form:
            return {"company": sub["name"], "cik": cik, "tickers": sub.get("tickers", []), "form": f,
                    "filing_date": recent["filingDate"][i], "report_date": recent["reportDate"][i],
                    "accession": recent["accessionNumber"][i], "primary_document": recent["primaryDocument"][i]}
    forms = sorted(set(recent["form"]))
    sys.exit(f"No '{form}' among {sub['name']}'s recent filings. Forms available: {', '.join(forms[:30])}")


def html_to_text(raw: str) -> str:
    raw = re.sub(r"(?is)<(script|style|head).*?</\1>", " ", raw)
    raw = re.sub(r"(?is)<ix:header>.*?</ix:header>", " ", raw)            # inline XBRL facts block
    raw = re.sub(r"(?i)<br\s*/?>|</(p|div|tr|li|h[1-6]|table)>", "\n", raw)
    raw = re.sub(r"(?i)</t[dh]>", " | ", raw)
    # inline tags vanish without a space, so a word split across two styled spans stays one word
    raw = re.sub(r"(?i)</?(span|a|b|i|u|em|strong|font|sup|sub|small|ix:[a-z]+)\b[^>]*>", "", raw)
    text = html.unescape(re.sub(r"<[^>]+>", " ", raw)).replace("\xa0", " ")
    lines = [re.sub(r"[ \t]+", " ", ln).strip(" |") for ln in text.splitlines()]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(ln for ln in lines if ln.strip())).strip()


def section(text: str, start: str, end: str) -> str:
    """The longest span from a heading matching `start` to the next heading matching `end`
    (the longest, so the table of contents at the top is skipped)."""
    best = ""
    for m in re.finditer(start, text, re.I | re.M):
        e = re.compile(end, re.I | re.M).search(text, m.end())
        span = text[m.start(): e.start() if e else len(text)]
        if len(span) > len(best):
            best = span
    return best.strip()


SECTIONS = {
    "10-K": [("Item 1A. Risk Factors", r"^\s*item\s*1a\b", r"^\s*item\s*(1b|1c|2)\b"),
             ("Item 7. Management's Discussion and Analysis", r"^\s*item\s*7\b", r"^\s*item\s*(7a|8)\b")],
    "10-Q": [("Part I, Item 2. Management's Discussion and Analysis", r"^\s*item\s*2\b", r"^\s*item\s*(3|4)\b"),
             ("Part II, Item 1A. Risk Factors", r"^\s*item\s*1a\b", r"^\s*item\s*(2|5|6)\b")],
}


def main() -> None:
    p = argparse.ArgumentParser(description="Download a company's latest 10-K (or another form) from SEC EDGAR. "
                                            "Needs SEC_USER_AGENT='Name email@domain' in the environment.",
                                epilog="Example: SEC_USER_AGENT='Team A team.a@example.com' "
                                       "python tools/public_data/fetch_sec_edgar.py --ticker MSFT --sections")
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--ticker", help="US ticker, e.g. MSFT")
    g.add_argument("--cik", type=int, help="SEC Central Index Key, e.g. 789019")
    p.add_argument("--form", default="10-K", help="form type (default 10-K; also 10-Q, 20-F, 8-K, ...)")
    p.add_argument("--text", action="store_true", help="also save the whole filing as plain text")
    p.add_argument("--sections", action="store_true", help="also save Risk Factors and MD&A as plain text (10-K, 10-Q)")
    p.add_argument("--out-dir", default=str(OUT_DIR), help="where to save (default data/public/edgar)")
    p.add_argument("--timeout", type=int, default=60)
    a = p.parse_args()

    ua = user_agent()
    cik, title = (a.cik, "") if a.cik else find_cik(a.ticker, ua, a.timeout)
    f = latest_filing(cik, a.form.upper(), ua, a.timeout)
    url = ARCHIVE.format(cik=cik, acc=f["accession"].replace("-", ""), doc=f["primary_document"])
    print(f"{f['company']} (CIK {cik}): {f['form']} filed {f['filing_date']} for period {f['report_date']}")
    print(f"  {url}")
    raw = get(url, ua, a.timeout).text

    out_dir = Path(a.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    name = (a.ticker or (f["tickers"][0] if f["tickers"] else f"CIK{cik}")).upper()
    stem = out_dir / f"{name}_{f['form'].replace('/', '-')}_{f['filing_date']}"
    stem.with_suffix(".htm").write_text(raw, encoding="utf-8")
    stem.with_suffix(".json").write_text(json.dumps({**f, "url": url}, indent=2), encoding="utf-8")
    print(f"Saved {stem.with_suffix('.htm')} ({len(raw) / 1e6:.1f} MB) and its .json metadata")

    if a.text or a.sections:
        text = html_to_text(raw)
        if a.text:
            stem.with_suffix(".txt").write_text(text, encoding="utf-8")
            print(f"Saved {stem.with_suffix('.txt')} ({len(text):,} characters)")
        if a.sections:
            parts = []
            for heading, start, end in SECTIONS.get(f["form"], []):
                body = section(text, start, end)
                print(f"  {heading}: {len(body):,} characters" + ("" if body else "  (not found)"))
                if body:
                    parts.append(f"# {f['company']} - {f['form']} {f['report_date']} - {heading}\n\n{body}")
            if parts:
                path = Path(f"{stem}_sections.txt")
                path.write_text("\n\n---page---\n\n".join(parts), encoding="utf-8")
                print(f"Saved {path}")
            else:
                print("  No sections found (only 10-K and 10-Q are supported, and layouts vary). Use --text.")
    print("\nNext: copy a .txt file into data/docs/, add a catalog entry, run: uv run demo 3.1")


if __name__ == "__main__":
    main()
