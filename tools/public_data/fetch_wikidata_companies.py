"""Fetch a listed company's corporate relationships from Wikidata and write them as our graph JSON.

Use case 3 (Corporate Relationship Knowledge Graph). One SPARQL query to https://query.wikidata.org/sparql
(plus one to find the company if you give a name instead of a Q-id) returns: parent, owners, subsidiaries,
industry, country, chairperson, board members, chief executive, stock exchange and ticker, ISIN, LEI.

    python tools/public_data/fetch_wikidata_companies.py --name "Tata Steel"
    python tools/public_data/fetch_wikidata_companies.py --qid Q2373391 --merge-into indexes/graph.json

Output (default data/public/wikidata/<name>.json, plus a .cypher file for Neo4j) has the same shape as
data/graph/reference_graph.json: {"nodes": [...], "edges": [...]}, with the relation names of our ontology:
    HOLDS_STAKE_IN  parent or owner -> company
    DIRECTOR_OF     chairperson or board member -> company
    EXECUTIVE_OF    chief executive -> company (not a director by itself; an extra relation type, see Lab 3b)
Industry, country, exchange, ticker, ISIN and LEI are stored on the company node (identifiers for entity resolution).
Every edge has "evidence": "wikidata:<Q-id>#<property>", so graph answers can be cited.

Use it in the course:
  - Neo4j: paste the .cypher file into Neo4j Browser, or merge into indexes/graph.json and run demo 3.10
  - merge into the graph the demos use:  --merge-into indexes/graph.json  (a backup is written first; if the file
    does not exist yet, the reference graph is the starting point). Then e.g.
        uv run demo 3.10 --company "Tata Steel" --defaulter "<one of its subsidiaries>"
    To undo, restore indexes/graph.json.bak (or delete indexes/graph.json to fall back to the reference graph).

Wikidata is crowd-sourced (CC0): good for structure and identifiers, but check figures and dates against
annual reports and MCA filings before using them in credit work. Wikidata asks automated clients to send a
descriptive User-Agent; set WIKIDATA_CONTACT (a URL or e-mail of your team) to add a contact to it.
The query service allows about one query at a time per client: do not loop over hundreds of companies quickly.
"""
import argparse
import json
import os
import re
import shutil
import sys
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
SPARQL = "https://query.wikidata.org/sparql"
OUT_DIR = ROOT / "data" / "public" / "wikidata"


def user_agent() -> str:
    contact = os.getenv("WIKIDATA_CONTACT", "").strip() or "set WIKIDATA_CONTACT"
    return f"CrisilGenAICourseLab/1.0 (training; contact: {contact}) python-requests"


def run_query(query: str, timeout: int) -> list[dict]:
    r = requests.get(SPARQL, params={"query": query, "format": "json"}, timeout=timeout,
                     headers={"User-Agent": user_agent(), "Accept": "application/sparql-results+json"})
    if r.status_code == 429:
        sys.exit("Wikidata says: too many requests (HTTP 429). Wait a minute and try again.")
    r.raise_for_status()
    return [{k: v["value"] for k, v in row.items()} for row in r.json()["results"]["bindings"]]


def qid(uri: str) -> str:
    return uri.rsplit("/", 1)[-1]


FIND = """
SELECT ?item ?itemLabel ?itemDescription ?listed WHERE {
  SERVICE wikibase:mwapi {
    bd:serviceParam wikibase:api "EntitySearch"; wikibase:endpoint "www.wikidata.org";
                    mwapi:search "%s"; mwapi:language "en".
    ?item wikibase:apiOutputItem mwapi:item. ?rank wikibase:apiOrdinal true.
  }
  BIND(EXISTS { ?item wdt:P414 ?exchange } AS ?listed)
  SERVICE wikibase:label { bd:serviceParam wikibase:language "en,mul".  }
} ORDER BY DESC(?listed) ?rank LIMIT 5
"""

FACTS = """
SELECT ?rel ?other ?otherLabel ?value ?isHuman ?cLabel ?cDescription WHERE {
  VALUES ?c { wd:%s }
  {
          { ?c wdt:P749 ?other . BIND("parent" AS ?rel) }
    UNION { ?c wdt:P127 ?other . BIND("owned_by" AS ?rel) OPTIONAL { ?other wdt:P31 wd:Q5 . BIND(true AS ?isHuman) } }
    UNION { ?c wdt:P355 ?other . BIND("subsidiary" AS ?rel) }
    UNION { ?other wdt:P749 ?c . BIND("subsidiary" AS ?rel) }
    UNION { ?c wdt:P488 ?other . BIND("chairperson" AS ?rel) }
    UNION { ?c wdt:P3320 ?other . BIND("board member" AS ?rel) }
    UNION { ?c wdt:P169 ?other . BIND("chief executive officer" AS ?rel) }
    UNION { ?c wdt:P452 ?other . BIND("industry" AS ?rel) }
    UNION { ?c wdt:P17 ?other . BIND("country" AS ?rel) }
    UNION { ?c p:P414 ?st . ?st ps:P414 ?other . OPTIONAL { ?st pq:P249 ?value } BIND("exchange" AS ?rel) }
    UNION { ?c wdt:P946 ?value . BIND("isin" AS ?rel) }
    UNION { ?c wdt:P1278 ?value . BIND("lei" AS ?rel) }
    UNION { ?c wdt:P856 ?value . BIND("website" AS ?rel) }
  }
  SERVICE wikibase:label { bd:serviceParam wikibase:language "en,mul".  }
} LIMIT 500
"""

PROPERTY = {"parent": "P749", "owned_by": "P127", "subsidiary": "P355/P749", "chairperson": "P488",
            "board member": "P3320", "chief executive officer": "P169"}


def find_company(name: str, timeout: int) -> str:
    safe = re.sub(r'["\\\n]', " ", name)
    rows = run_query(FIND % safe, timeout)
    if not rows:
        sys.exit(f"No Wikidata item found for '{name}'. Try another spelling or pass --qid.")
    print("Candidates (listed companies first):")
    for r in rows:
        print(f"  {qid(r['item']):11s} {r.get('itemLabel', ''):40s} {r.get('itemDescription', '')[:60]}"
              f"{'  [listed]' if r.get('listed') == 'true' else ''}")
    chosen = qid(rows[0]["item"])
    print(f"Using {chosen}. If that is the wrong one, run again with --qid.\n")
    return chosen


def build_graph(company_qid: str, rows: list[dict]) -> dict:
    if not rows:
        sys.exit(f"Wikidata returned no facts for {company_qid}. Is it a company item?")
    name = rows[0].get("cLabel") or company_qid
    company = {"id": name, "type": "Company", "qid": company_qid, "source": "wikidata",
               "description": rows[0].get("cDescription", "")}
    nodes, edges, attrs = {name: company}, [], {}

    def node(r, default_type="Company"):
        label = r.get("otherLabel") or qid(r["other"])
        ntype = "Person" if r.get("isHuman") == "true" else default_type
        nodes.setdefault(label, {"id": label, "type": ntype, "qid": qid(r["other"]), "source": "wikidata"})
        return label

    for r in rows:
        rel = r["rel"]
        ev = f"wikidata:{company_qid}#{PROPERTY.get(rel, '')}"
        if rel in ("parent", "owned_by"):
            edges.append({"source": node(r), "target": name, "relation": "HOLDS_STAKE_IN",
                          "detail": "parent organisation" if rel == "parent" else "owner", "evidence": ev})
        elif rel == "subsidiary":
            edges.append({"source": name, "target": node(r), "relation": "HOLDS_STAKE_IN",
                          "detail": "subsidiary", "evidence": ev})
        elif rel in ("chairperson", "board member"):
            edges.append({"source": node(r, "Person"), "target": name, "relation": "DIRECTOR_OF",
                          "detail": rel, "evidence": ev})
        elif rel == "chief executive officer":
            edges.append({"source": node(r, "Person"), "target": name, "relation": "EXECUTIVE_OF",
                          "detail": rel, "evidence": ev})
        elif rel in ("industry", "country"):
            attrs.setdefault(rel, set()).add(r.get("otherLabel", ""))
        elif rel == "exchange":
            attrs.setdefault("listed_on", set()).add(r.get("otherLabel", "") + (f" ({r['value']})" if r.get("value") else ""))
        else:
            attrs.setdefault(rel, set()).add(r.get("value", ""))
    for k, v in attrs.items():
        company[k] = "; ".join(sorted(x for x in v if x))
    company["sector"] = company.get("industry", "")
    seen, unique = set(), []
    for e in edges:                                       # P355 and P749 can both state the same subsidiary
        key = (e["source"], e["target"], e["relation"])
        if key not in seen:
            seen.add(key)
            unique.append(e)
    return {"_about": f"From Wikidata (CC0) for {name} ({company_qid}), written by "
                      "tools/public_data/fetch_wikidata_companies.py. Check against annual reports and MCA data.",
            "nodes": list(nodes.values()), "edges": unique}


def merge_into(graph: dict, target: Path) -> None:
    from common import kg
    if target.exists():
        shutil.copy(target, target.with_suffix(target.suffix + ".bak"))
        base = json.loads(target.read_text(encoding="utf-8"))
        print(f"Backup: {target.with_suffix(target.suffix + '.bak')}")
    else:
        base = json.loads(kg.REFERENCE.read_text(encoding="utf-8"))
        print(f"{target} did not exist: starting from the reference graph")
    ids = {n["id"] for n in base["nodes"]}
    base["nodes"] += [n for n in graph["nodes"] if n["id"] not in ids]
    have = {(e["source"], e["target"], e["relation"]) for e in base["edges"]}
    base["edges"] += [e for e in graph["edges"] if (e["source"], e["target"], e["relation"]) not in have]
    target.write_text(json.dumps(base, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Merged into {target}: {len(base['nodes'])} nodes, {len(base['edges'])} edges")


def main() -> None:
    p = argparse.ArgumentParser(description="Wikidata -> company relationship graph in our graph JSON format "
                                            "(nodes/edges like data/graph/reference_graph.json).",
                                epilog='Example: python tools/public_data/fetch_wikidata_companies.py --name "Tata Steel"')
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--name", help="company name to search for (listed companies are preferred)")
    g.add_argument("--qid", help="Wikidata item id, e.g. Q2373391")
    p.add_argument("--out", help="output JSON (default: data/public/wikidata/<name>.json)")
    p.add_argument("--merge-into", help="also merge the result into this graph JSON, e.g. indexes/graph.json")
    p.add_argument("--timeout", type=int, default=60)
    a = p.parse_args()

    company_qid = a.qid.strip().upper() if a.qid else find_company(a.name, a.timeout)
    if not re.fullmatch(r"Q\d+", company_qid):
        sys.exit(f"Not a Wikidata item id: {company_qid}")
    graph = build_graph(company_qid, run_query(FACTS % company_qid, a.timeout))
    c = graph["nodes"][0]
    print(f"{c['id']} ({company_qid}): {c.get('description', '')}")
    for k in ("industry", "country", "listed_on", "isin", "lei", "website"):
        if c.get(k):
            print(f"  {k:10s} {c[k][:110]}")
    print(f"  {len(graph['nodes'])} nodes, {len(graph['edges'])} edges")
    for e in graph["edges"][:12]:
        print(f"    {e['source']} --{e['relation']}--> {e['target']} ({e['detail']})")

    slug = re.sub(r"[^a-z0-9]+", "_", c["id"].lower()).strip("_") or company_qid
    out = Path(a.out) if a.out else OUT_DIR / f"{slug}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(graph, indent=2, ensure_ascii=False), encoding="utf-8")
    from common import kg
    out.with_suffix(".cypher").write_text(kg.to_cypher(kg.from_json(graph)), encoding="utf-8")
    print(f"\nWrote {out} and {out.with_suffix('.cypher').name} (paste into Neo4j Browser)")
    if a.merge_into:
        target = Path(a.merge_into)
        merge_into(graph, target if target.is_absolute() else ROOT / target)


if __name__ == "__main__":
    main()
