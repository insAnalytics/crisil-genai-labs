"""Read the official RBI and SEBI RSS feeds and write them in the early-warning feed format.

Use case 4 (Corporate Monitoring & Early Warning). The output has the same fields as
data/feeds/announcements.jsonl, so Module 4 demo 6 can read it:

    python tools/public_data/fetch_regulator_feeds.py --limit 5
    uv run demo 4.6 --feed data/feeds/public_announcements.jsonl

Official feeds used (listed on https://www.rbi.org.in/Scripts/rss.aspx and https://www.sebi.gov.in/rss.html):
    rbi-notifications   https://rbi.org.in/notifications_rss.xml   circulars, directions, notifications
    rbi-press           https://rbi.org.in/pressreleases_rss.xml   press releases
    rbi-publications    https://rbi.org.in/Publication_rss.xml     reports and publications (use case 5)
    sebi                https://www.sebi.gov.in/sebirss.xml        press releases, circulars, orders

Each item becomes one line:
    {"id": "RBI-N-13785", "date": "2026-12-10", "company": "Reserve Bank of India", "source": "regulator",
     "headline": "...", "text": "...", "scope": "market", "kind": "notification", "url": "https://..."}
"scope": "market" means no borrower we monitor is named; demo 4.6 then logs the item but skips the graph lookup,
the source rule and the cumulative points. With --watch NAME, items whose title or text mention NAME are tagged
with that company and "scope": "company"; a SEBI or RBI order on it gets "source": "regulator_order", which
demo 4.6 always escalates.

Be a good citizen: one request per feed, a pause between feeds, a descriptive User-Agent. RSS feeds are offered
for exactly this kind of reading. Do not use this to crawl the linked pages in bulk. Public data only.
"""
import argparse
import hashlib
import html
import json
import re
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUT = ROOT / "data" / "feeds" / "public_announcements.jsonl"
USER_AGENT = "CrisilGenAICourseLab/1.0 (training; public RSS reader)"
FEEDS = {
    "rbi-notifications": ("https://rbi.org.in/notifications_rss.xml", "Reserve Bank of India", "RBI-N", "notification"),
    "rbi-press": ("https://rbi.org.in/pressreleases_rss.xml", "Reserve Bank of India", "RBI-P", "press_release"),
    "rbi-publications": ("https://rbi.org.in/Publication_rss.xml", "Reserve Bank of India", "RBI-R", "publication"),
    "sebi": ("https://www.sebi.gov.in/sebirss.xml", "Securities and Exchange Board of India", "SEBI", None),
}
MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov",
                                      "dec"], start=1)}


def parse_date(text: str) -> str:
    """'Thu, 10 Dec 2026 18:00:00' (RBI) or '11 Dec, 2026 +0530' (SEBI) -> '2026-12-10'."""
    m = re.search(r"(\d{1,2})\s+([A-Za-z]{3})[a-z]*,?\s+(\d{4})", text or "")
    if not m or m.group(2).lower() not in MONTHS:
        return ""
    return f"{m.group(3)}-{MONTHS[m.group(2).lower()]:02d}-{int(m.group(1)):02d}"


def clean(text: str, limit: int = 900) -> str:
    """HTML description -> plain text of at most `limit` characters."""
    text = re.sub(r"<[^>]+>", " ", text or "")
    text = re.sub(r"\s+", " ", html.unescape(text)).strip()
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + " ..."


def fix_link(link: str) -> str:
    # Some SEBI items repeat the host: https://www.sebi.gov.in/https://www.sebi.gov.in/...
    link = (link or "").strip()
    i = link.rfind("https://")
    return link[i:] if i > 0 else link


def sebi_kind(link: str) -> str:
    for part, kind in (("/enforcement/orders/", "order"), ("/enforcement/recovery", "recovery_proceeding"),
                       ("/legal/circulars/", "circular"), ("/press-releases/", "press_release")):
        if part in link:
            return kind
    if "appeal" in link.lower():
        return "order"
    return "other"


def item_id(prefix: str, link: str, title: str) -> str:
    m = re.search(r"(?:Id|prid)=(\d+)", link, re.I) or re.search(r"_(\d+)\.html", link)
    if m:
        return f"{prefix}-{m.group(1)}"
    return f"{prefix}-{hashlib.sha1((link or title).encode()).hexdigest()[:10]}"   # stable across runs


def fetch(feed: str, timeout: int) -> list[dict]:
    url, publisher, prefix, kind = FEEDS[feed]
    r = requests.get(url, headers={"User-Agent": USER_AGENT, "Accept": "application/rss+xml, text/xml"},
                     timeout=timeout)
    r.raise_for_status()
    root = ET.fromstring(r.content.lstrip(b"\xef\xbb\xbf"))
    out = []
    for it in root.findall("./channel/item"):
        title = clean(it.findtext("title"), 300)
        link = fix_link(it.findtext("link"))
        k = kind or sebi_kind(link)
        desc = clean(it.findtext("description"))
        text = desc if desc and desc != title else title
        out.append({"id": item_id(prefix, link, title), "date": parse_date(it.findtext("pubDate")),
                    "company": publisher, "source": "regulator", "headline": title,
                    "text": f"{text} (Public item from the {publisher} RSS feed; read the full text at the link.)",
                    "scope": "market", "kind": k, "url": link})
    return out


def tag_watchlist(item: dict, watch: list[str]) -> dict:
    hay = f"{item['headline']} {item['text']}".lower()
    for name in watch:
        if name.lower() in hay:
            item.update(company=name, scope="company")
            if item["kind"] == "order":
                item["source"] = "regulator_order"
            break
    return item


def main() -> None:
    p = argparse.ArgumentParser(description="Fetch the official RBI and SEBI RSS feeds into the early-warning "
                                            "feed format (data/feeds/announcements.jsonl fields).",
                                formatter_class=argparse.RawDescriptionHelpFormatter,
                                epilog="Example: python tools/public_data/fetch_regulator_feeds.py --feeds "
                                       "rbi-notifications sebi --limit 5 --watch \"housing finance\"")
    p.add_argument("--feeds", nargs="+", choices=list(FEEDS), default=["rbi-notifications", "sebi"],
                   help="which feeds to read (default: rbi-notifications sebi)")
    p.add_argument("--limit", type=int, default=10, help="newest N items per feed (default 10; each item costs one "
                                                         "model call in demo 4.6)")
    p.add_argument("--kinds", nargs="+", help="keep only these kinds, e.g. notification circular order press_release")
    p.add_argument("--grep", help="keep only items whose title or text contains this text (case-insensitive)")
    p.add_argument("--watch", action="append", default=[], help="a company name to tag (repeatable)")
    p.add_argument("--out", default=str(DEFAULT_OUT), help=f"output JSONL (default: {DEFAULT_OUT.relative_to(ROOT)})")
    p.add_argument("--append", action="store_true", help="add new ids to the output file instead of replacing it")
    p.add_argument("--timeout", type=int, default=30)
    a = p.parse_args()

    items = []
    for n, feed in enumerate(a.feeds):
        if n:
            time.sleep(2)                                   # be gentle: one request per feed, spaced out
        try:
            got = fetch(feed, a.timeout)
        except (requests.RequestException, ET.ParseError) as e:
            print(f"  {feed:18s} FAILED: {type(e).__name__}: {e}", file=sys.stderr)
            continue
        if a.kinds:
            got = [i for i in got if i["kind"] in a.kinds]
        if a.grep:
            got = [i for i in got if a.grep.lower() in (i["headline"] + " " + i["text"]).lower()]
        got = got[: a.limit]
        print(f"  {feed:18s} {len(got)} item(s)  ({FEEDS[feed][0]})")
        items += [tag_watchlist(i, a.watch) for i in got]
    if not items:
        sys.exit("No items written (feeds unreachable, or filters removed everything).")

    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    existing = []
    if a.append and out.exists():
        existing = [json.loads(x) for x in out.read_text(encoding="utf-8").splitlines() if x.strip()]
    seen = {i["id"] for i in existing}
    merged = existing + [i for i in items if i["id"] not in seen]
    merged.sort(key=lambda i: i["date"])
    out.write_text("".join(json.dumps(i, ensure_ascii=False) + "\n" for i in merged), encoding="utf-8")
    print(f"\nWrote {len(merged)} item(s) to {out}")
    for i in items[:5]:
        print(f"  {i['date']} {i['id']:12s} {i['kind']:14s} {i['headline'][:70]}")
    rel = out.relative_to(ROOT) if out.is_relative_to(ROOT) else out
    print(f"\nNext: uv run demo 4.6 --feed {rel}   (one model call per new item)")


if __name__ == "__main__":
    main()
