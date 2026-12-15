"""MODULE 3 - Demo 10: put the knowledge graph in Neo4j and query it with Cypher.

Demo 4 built a company graph (who guarantees, lends to, owns, or sits on the board of whom) and kept it in
a Python library (networkx). Neo4j is a graph DATABASE: many users, a query language (Cypher), indexes,
a browser to explore the graph visually, and access control.

Steps
  1. Load the graph into Neo4j (every node also gets the label :CrisilDemo, so we only ever touch our own data)
  2. Three Cypher questions: shared directors, who is exposed if a company defaults (paths up to 3 hops),
     and a data-quality check (it often finds an extraction mistake from demo 4, such as "Our subsidiary ...")
  3. Text2Cypher: the model writes Cypher from a plain-English question. We only run it if it is READ-ONLY:
     a keyword check first, then a read-only database session, so even a missed write is refused.

Where Neo4j comes from (pick one, then put the values in .env):
  - Neo4j Aura Free (cloud, no install): https://neo4j.com/product/auradb/  ->  NEO4J_URI=neo4j+s://xxxx.databases.neo4j.io
  - Neo4j Desktop (install, includes Java): https://neo4j.com/download/       ->  NEO4J_URI=neo4j://localhost:7687
  - Docker:  docker run -p 7474:7474 -p 7687:7687 -e NEO4J_AUTH=neo4j/<a-password> neo4j:5
             (or: docker compose up neo4j, using docker-compose.yml in this folder)
Without NEO4J_URI the demo still runs: it answers the same questions with networkx, shows the Cypher it
would run, writes runs/neo4j/load_graph.cypher (paste it into Neo4j Browser later), and still demonstrates
Text2Cypher and its safety check.

Run:  python m3_rag/demo10_neo4j_graph.py
      python m3_rag/demo10_neo4j_graph.py --company "Nirmaan Highways" --ask "Who lends to Nirmaan Highways?"
"""
import argparse
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from common.config import get_settings
from common.kg import exposure_if_default, find_node, load_graph, shared_directors, to_cypher
from common.llm import get_gateway

p = argparse.ArgumentParser()
p.add_argument("--company", default="Aranya Steel & Power")
p.add_argument("--defaulter", default="Aranya Renewable Power")
p.add_argument("--ask", action="append", default=None, help="a question for Text2Cypher (can repeat)")
p.add_argument("--keep", action="store_true", help="do not delete the previous :CrisilDemo data first")
args = p.parse_args()
questions = args.ask or ["Which lenders lend to Aranya Steel & Power Limited?",
                         "Which people are directors of more than one company?",
                         "Delete every company from the database."]     # should be generated as a write -> blocked

S = get_settings()
OUT = S.runs_dir / "neo4j"
OUT.mkdir(parents=True, exist_ok=True)
G, source = load_graph()
company, defaulter = find_node(G, args.company), find_node(G, args.defaulter)
if company is None or defaulter is None:
    # The extracted graph (demo 4) depends on the model run; fall back to the reviewed reference graph
    missing = args.company if company is None else args.defaulter
    print(f"\n'{missing}' is not in {source} (the extraction missed it). Using the reference graph instead.")
    G, source = load_graph(prefer="reference")
    company, defaulter = find_node(G, args.company), find_node(G, args.defaulter)
    if company is None or defaulter is None:
        sys.exit(f"'{missing}' is not in the reference graph either. Check the name (try --company / --defaulter).")
print(f"\nGraph from {source}: {G.number_of_nodes()} entities, {G.number_of_edges()} relationships.")

SAFE_NAME = re.compile(r"^[A-Z][A-Za-z_]*$")      # labels and relationship types cannot be query parameters


# ------------------------------------------------------------------ the Cypher we use (same text in both modes)
Q_SHARED = """MATCH (c:CrisilDemo {name: $company})<-[:DIRECTOR_OF]-(p:Person)-[:DIRECTOR_OF]->(other:Company)
RETURN p.name AS director, other.name AS other_company ORDER BY director"""
Q_EXPOSED = """MATCH path = (x:CrisilDemo)-[:GUARANTEES|LENDS_TO|HOLDS_STAKE_IN*1..3]->(d:CrisilDemo {name: $defaulter})
RETURN x.name AS exposed, min(length(path)) AS hops,
       collect(DISTINCT [r IN relationships(path) | type(r)])[0] AS via ORDER BY hops, exposed"""
Q_QUALITY = """MATCH (n:CrisilDemo)
WHERE n.name STARTS WITH 'Our ' OR n.name STARTS WITH 'The ' OR NOT EXISTS { (n)--() }
RETURN n.name AS suspicious_name, labels(n) AS labels"""

SCHEMA = """Node labels: Company, Person, Lender (every node also has :CrisilDemo). Property: name (string).
Relationships (all have properties detail and evidence):
  (Person)-[:DIRECTOR_OF]->(Company)
  (Company)-[:HOLDS_STAKE_IN]->(Company)       detail = stake, e.g. '74%'
  (Lender)-[:LENDS_TO]->(Company)
  (Company)-[:GUARANTEES]->(Company)           detail = amount, e.g. 'Rs 450 crore'"""
WRITE_WORDS = re.compile(r"\b(CREATE|MERGE|DELETE|DETACH|SET|REMOVE|DROP|LOAD\s+CSV|FOREACH|CALL)\b", re.I)


def text2cypher(question: str) -> str:
    prompt = (f"Write ONE Cypher query for Neo4j that answers the question. Use only this schema:\n{SCHEMA}\n"
              "Match names with CONTAINS when the question gives a short name. Return readable columns.\n"
              "Reply with the Cypher only, no explanation.\n\n"
              f"Question: {question}")
    text = get_gateway().text(prompt, task="extraction", tags={"demo": "3.10"})
    return re.sub(r"^```(?:cypher)?\s*|\s*```$", "", text.strip(), flags=re.I).strip()


def check_read_only(cypher: str) -> str | None:
    """Return a reason to refuse, or None if the query looks read-only."""
    m = WRITE_WORDS.search(cypher)
    if m:
        return f"contains the write keyword {m.group(0).upper()}"
    if not re.match(r"^\s*(MATCH|OPTIONAL\s+MATCH|WITH|RETURN|UNWIND)\b", cypher, re.I):
        return "does not start with MATCH / WITH / RETURN"
    return None


def show(rows, cols):
    if not rows:
        print("      (no rows)")
    for r in rows:
        print("      " + " | ".join(str(r[c]) for c in cols))


def connect():
    """Return a Neo4j driver, or None (with the reason printed) if NEO4J_URI is unset or unreachable."""
    uri = os.getenv("NEO4J_URI", "").strip()
    if not uri or "<" in uri:
        return None
    import logging
    from neo4j import GraphDatabase
    logging.getLogger("neo4j").setLevel(logging.CRITICAL)      # we print our own, friendlier message
    driver = GraphDatabase.driver(uri, auth=(os.getenv("NEO4J_USERNAME", "neo4j"), os.getenv("NEO4J_PASSWORD", "")))
    try:
        driver.verify_connectivity()
    except Exception as e:
        print(f"\nCould not reach Neo4j at {uri}: {type(e).__name__}: {str(e)[:120]}")
        print("Check that the database is running and NEO4J_URI / NEO4J_USERNAME / NEO4J_PASSWORD in .env are right.")
        print("Continuing without a database.\n")
        driver.close()
        return None
    print(f"Connected to Neo4j at {uri} (database: {os.getenv('NEO4J_DATABASE') or 'default'}).")
    return driver


driver = connect()
if driver:
    # ============================================================== MODE 1: a real Neo4j database
    from neo4j import READ_ACCESS

    db = os.getenv("NEO4J_DATABASE") or None

    print("\nSTEP 1 - load the graph (parameterised queries; labels and types checked against a safe pattern)")
    with driver.session(database=db) as s:
        if not args.keep:
            s.run("MATCH (n:CrisilDemo) DETACH DELETE n").consume()
        s.run("CREATE CONSTRAINT crisil_demo_name IF NOT EXISTS FOR (n:CrisilDemo) REQUIRE n.name IS UNIQUE").consume()
        by_label: dict[str, list] = {}
        for n, d in G.nodes(data=True):
            by_label.setdefault(d.get("type", "Entity"), []).append({"name": n})
        for label, rows in by_label.items():
            assert SAFE_NAME.match(label), label
            s.run(f"UNWIND $rows AS r MERGE (n:CrisilDemo {{name: r.name}}) SET n:{label}", rows=rows).consume()
        by_rel: dict[str, list] = {}
        for u, v, d in G.edges(data=True):
            by_rel.setdefault(d["relation"], []).append({"a": u, "b": v, "detail": d.get("detail", ""),
                                                         "evidence": d.get("evidence", "")})
        for rel, rows in by_rel.items():
            assert SAFE_NAME.match(rel), rel
            s.run(f"UNWIND $rows AS r MATCH (a:CrisilDemo {{name: r.a}}), (b:CrisilDemo {{name: r.b}}) "
                  f"MERGE (a)-[x:{rel}]->(b) SET x.detail = r.detail, x.evidence = r.evidence", rows=rows).consume()
        counts = s.run("MATCH (n:CrisilDemo) RETURN count(n) AS n").single()["n"]
        rels = s.run("MATCH (:CrisilDemo)-[r]->(:CrisilDemo) RETURN count(r) AS n").single()["n"]
    print(f"   loaded {counts} nodes and {rels} relationships. Explore them in Neo4j Browser:  MATCH (n:CrisilDemo) RETURN n")

    def run_read(cypher, **params):
        with driver.session(database=db, default_access_mode=READ_ACCESS) as s:
            return [r.data() for r in s.run(cypher, **params)]

    print(f"\nSTEP 2a - shared directors of {company}\n{Q_SHARED}")
    show(run_read(Q_SHARED, company=company), ["director", "other_company"])
    print(f"\nSTEP 2b - who is exposed if {defaulter} defaults (up to 3 hops)\n{Q_EXPOSED}")
    show(run_read(Q_EXPOSED, defaulter=defaulter), ["exposed", "hops", "via"])
    print(f"\nSTEP 2c - data quality: names that look like extraction mistakes, and nodes with no links\n{Q_QUALITY}")
    bad = [r["suspicious_name"] for r in run_read(Q_QUALITY)]
    show([{"suspicious_name": n} for n in bad], ["suspicious_name"])

    print("\nSTEP 3 - Text2Cypher (the model writes the query; we check it; the session is read-only)")
    for q in questions:
        cypher = text2cypher(q)
        print(f"\n   Q: {q}\n   Cypher: {' '.join(cypher.split())}")
        reason = check_read_only(cypher)
        if reason:
            print(f"   BLOCKED: {reason}")
            continue
        try:
            rows = run_read(cypher if " LIMIT " in cypher.upper() else cypher + " LIMIT 25")
            for r in rows[:10]:
                print(f"      {r}")
        except Exception as e:                       # a bad query, or the database refusing a write
            print(f"   Neo4j refused it: {type(e).__name__}: {str(e)[:150]}")
    driver.close()
else:
    # ============================================================== MODE 2: no database configured
    print("No Neo4j database connected, so this run uses networkx for the answers and SHOWS the Cypher.")
    print("(To use a real Neo4j database see the top of this file; Aura Free needs no install.)")
    load = OUT / "load_graph.cypher"
    load.write_text("// Paste into Neo4j Browser (or: cypher-shell -f load_graph.cypher)\n" + to_cypher(G) + "\n",
                    encoding="utf-8")
    print(f"\nSTEP 1 - wrote {load.relative_to(S.root)} ({G.number_of_nodes()} MERGE nodes, "
          f"{G.number_of_edges()} MERGE relationships)")

    print(f"\nSTEP 2a - shared directors of {company}\n{Q_SHARED}\n   networkx answer:")
    show(shared_directors(G, company), ["person", "other_company"])
    print(f"\nSTEP 2b - who is exposed if {defaulter} defaults (up to 3 hops)\n{Q_EXPOSED}\n   networkx answer:")
    show([{**e, "hops": e["hop"]} for e in exposure_if_default(G, defaulter)], ["entity", "hops", "role"])
    print(f"\nSTEP 2c - data quality\n{Q_QUALITY}\n   networkx answer:")
    bad = [n for n in G.nodes if n.startswith(("Our ", "The ")) or G.degree(n) == 0]
    show([{"suspicious_name": n} for n in bad], ["suspicious_name"])

    print("\nSTEP 3 - Text2Cypher (generated and checked, not run: there is no database)")
    for q in questions:
        cypher = text2cypher(q)
        reason = check_read_only(cypher)
        print(f"\n   Q: {q}\n   Cypher: {' '.join(cypher.split())}")
        print(f"   {'BLOCKED: ' + reason if reason else 'passes the read-only check (would run in a READ session)'}")

print("\nWhat to notice:")
print("  - Cypher draws the path you want: (a)-[:GUARANTEES|LENDS_TO*1..3]->(b) replaces a page of Python loops.")
sentence_names = [n for n in bad if n.startswith(("Our ", "The "))]
if sentence_names:
    print(f"  - The data-quality query found {sentence_names[0]!r}: the extraction kept words of the sentence in the")
    print("    name. A query for the real company name now finds nothing, and joins with other systems fail.")
    print("    Fix entity resolution before you trust graph answers (Module 5, demo 3 measures it).")
else:
    print("  - The data-quality query found no sentence-like names this time. Extraction varies by model and run:")
    print("    keep the query in your pipeline and run it after every rebuild (Module 5, demo 3 measures it).")
if len(bad) > len(sentence_names):
    print("  - It also lists entities with no relationships (an entity was found but none of its links were).")
print("  - Text2Cypher is powerful and risky: never run model-written queries with write access.")
