"""MODULE 3 - Demo 4: build the corporate relationship knowledge graph (Use case 3).

STEP 1  The ontology: which entity and relation types the graph may contain
STEP 2  The model extracts entities and relationships page by page (structured output)
STEP 3  Entity resolution merges 'ASPL', 'Aranya Steel' and 'Aranya Steel & Power Limited'
STEP 4  Save: indexes/graph.json, plus runs/graph.mmd (diagram) and runs/graph.cypher (for Neo4j)
STEP 5  Quick comparison with the hand-built reference graph (full scoring in Module 5)

Run:  python m3_rag/demo4_build_knowledge_graph.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from common import kg
from common.config import get_settings
from m3_rag.graph_build import PageGraph, extract_graph

s = get_settings()
print("\nSTEP 1 - Ontology (from m3_rag/graph_build.py)")
schema = PageGraph.model_json_schema()["$defs"]
print("  entity types  :", schema["Entity"]["properties"]["type"]["enum"])
print("  relation types:", schema["Relation"]["properties"]["relation"]["enum"])

print("\nSTEP 2 and 3 - Extract page by page, resolving entities as we go")
G = extract_graph()

print("\nSTEP 4 - Save")
path = kg.save_graph(G)
(s.runs_dir / "graph.mmd").write_text(kg.to_mermaid(G), encoding="utf-8")
(s.runs_dir / "graph.cypher").write_text(kg.to_cypher(G), encoding="utf-8")
print(f"  {path}  ({G.number_of_nodes()} nodes, {G.number_of_edges()} edges)")
print(f"  {s.runs_dir / 'graph.mmd'}     (open in VS Code Markdown preview inside a ```mermaid block)")
print(f"  {s.runs_dir / 'graph.cypher'}  (optional: paste into Neo4j Browser / Aura Free)")

print("\nSample relationships:")
for u, v, d in list(G.edges(data=True))[:12]:
    print(f"  {u} --{d['relation']}--> {v}  ({d.get('detail', '')}) [{d.get('evidence')}]")

print("\nSTEP 5 - Compare with the reference graph (data/graph/reference_graph.json)")
R, _ = kg.load_graph(prefer="reference")
ref_edges = {(kg.normalise(u), kg.normalise(v), d["relation"]) for u, v, d in R.edges(data=True)}
got_edges = set()
for u, v, d in G.edges(data=True):
    ru, rv = kg.find_node(R, u), kg.find_node(R, v)
    got_edges.add((kg.normalise(ru or u), kg.normalise(rv or v), d["relation"]))
found = ref_edges & got_edges
print(f"  reference edges found: {len(found)}/{len(ref_edges)}   extra edges not in reference: {len(got_edges - ref_edges)}")
for e in sorted(ref_edges - got_edges):
    print("  MISSED:", e)
print("\nDiscuss: is a missed edge an extraction error, a resolution error, or a gap in the reference?")
