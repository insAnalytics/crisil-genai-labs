"""Company relationship graph (knowledge graph) helpers, using networkx.

Node types : Company, Person, Lender
Edge types : HOLDS_STAKE_IN, GUARANTEES, LENDS_TO, DIRECTOR_OF
Every edge keeps 'evidence' (doc#page), so graph answers can be cited like RAG answers.

The graph is a plain JSON file. Exporting it to Neo4j is optional (see to_cypher()).
"""
import difflib
import json
import re
from pathlib import Path

import networkx as nx

from .config import get_settings

EXTRACTED = get_settings().index_dir / "graph.json"
REFERENCE = get_settings().data_dir / "graph" / "reference_graph.json"

# Edges that pass credit risk from the borrower (target) back to the source
EXPOSURE_RELATIONS = {"GUARANTEES": "guarantor", "LENDS_TO": "lender", "HOLDS_STAKE_IN": "shareholder"}

_SUFFIXES = re.compile(r"\b(limited|ltd|private|pvt|the|company|co)\b\.?", re.I)


# Words the model sometimes keeps in front of a name ("Our subsidiary Aranya Renewable Power Private Limited")
_PREFIXES = re.compile(r"^(our|its|their)\s+((wholly[- ]owned|step[- ]down|material)\s+)?(subsidiary|associate)\s+", re.I)


def clean_name(name: str) -> str:
    """The display name without a leading 'Our subsidiary ...' (kept if nothing else is left)."""
    return _PREFIXES.sub("", name.strip()) or name.strip()


def normalise(name: str) -> str:
    n = _PREFIXES.sub("", name.strip()) or name.strip()      # keep the name if nothing else is left
    n = _SUFFIXES.sub(" ", n.lower().replace("&", " and "))
    return re.sub(r"[^a-z0-9]+", " ", n).strip()


def from_json(data: dict) -> nx.MultiDiGraph:
    G = nx.MultiDiGraph()
    for n in data["nodes"]:
        G.add_node(n["id"], **{k: v for k, v in n.items() if k != "id"})
    for e in data["edges"]:
        G.add_edge(e["source"], e["target"], key=e["relation"],
                   **{k: v for k, v in e.items() if k not in ("source", "target")})
    return G


def to_json(G: nx.MultiDiGraph) -> dict:
    return {
        "nodes": [{"id": n, **d} for n, d in G.nodes(data=True)],
        "edges": [{"source": u, "target": v, **d} for u, v, d in G.edges(data=True)],
    }


def load_graph(prefer: str = "extracted") -> tuple[nx.MultiDiGraph, str]:
    """Load the graph built in Module 3 (indexes/graph.json); fall back to the reference graph."""
    path = EXTRACTED if prefer == "extracted" and EXTRACTED.exists() else REFERENCE
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return from_json(data), path.name


def save_graph(G: nx.MultiDiGraph, path: Path = EXTRACTED) -> Path:
    path.write_text(json.dumps(to_json(G), indent=2, ensure_ascii=False), encoding="utf-8")
    return path


def find_node(G: nx.MultiDiGraph, name: str) -> str | None:
    """Entity resolution: map 'Aranya Steel', 'ASPL' or a typo to the right node."""
    if name in G:
        return name
    target = normalise(name)
    by_norm = {normalise(n): n for n in G.nodes}
    if target in by_norm:
        return by_norm[target]
    for norm, node in by_norm.items():                    # 'aranya steel' inside 'aranya steel and power'
        if target and (target in norm or norm in target):
            return node
    acronyms = {}
    for n in G.nodes:                                      # ASPL, ARPPL, AGHL, NHL, SHFL
        words = [w for w in re.split(r"[^A-Za-z0-9]+", n) if w and w.lower() not in ("and", "of", "the")]
        full = "".join(w[0] for w in words).lower()
        acronyms.setdefault(full, n)
        acronyms.setdefault(full.rstrip("l"), n)           # without the 'L' of Limited
    key = re.sub(r"[^a-z0-9]", "", name.lower())
    if key in acronyms:
        return acronyms[key]
    best = difflib.get_close_matches(target, list(by_norm), n=1, cutoff=0.6)
    return by_norm[best[0]] if best else None


def describe(G: nx.MultiDiGraph, entity: str) -> list[str]:
    node = find_node(G, entity)
    if not node:
        return [f"No entity matching '{entity}' in the graph."]
    lines = []
    for u, v, d in G.out_edges(node, data=True):
        lines.append(f"{u} --{d['relation']}--> {v} ({d.get('detail', '')}) [{d.get('evidence', '')}]")
    for u, v, d in G.in_edges(node, data=True):
        lines.append(f"{u} --{d['relation']}--> {v} ({d.get('detail', '')}) [{d.get('evidence', '')}]")
    return lines


def exposure_if_default(G: nx.MultiDiGraph, entity: str, max_hops: int = 3) -> list[dict]:
    """Who loses if `entity` defaults? Walk backwards along guarantee, lending and ownership edges.

    Hop 1: direct guarantors, lenders and shareholders of the entity.
    Hop 2+: lenders and shareholders of those (they are exposed through them),
            plus companies that share a shareholder (group contagion).
    """
    start = find_node(G, entity)
    if not start:
        return []
    exposed, frontier, seen = [], [(start, [])], {start}
    for hop in range(1, max_hops + 1):
        nxt = []
        for node, path in frontier:
            links: dict[str, list] = {}                     # one entry per exposed entity, all its links
            for u, _, d in G.in_edges(node, data=True):
                if d["relation"] in EXPOSURE_RELATIONS and u not in seen:
                    links.setdefault(u, []).append(d)
            for u, ds in links.items():
                seen.add(u)
                steps = [f"{u} --{d['relation']}--> {node} ({d.get('detail', '')}) [{d.get('evidence', '')}]" for d in ds]
                roles = sorted({EXPOSURE_RELATIONS[d["relation"]] for d in ds})
                exposed.append({"entity": u, "hop": hop, "role": ", ".join(roles), "path": path + steps})
                nxt.append((u, path + steps))
        frontier = nxt
    # Group contagion: other companies owned by an exposed shareholder
    for item in list(exposed):
        if "shareholder" not in item["role"]:
            continue
        for _, v, d in G.out_edges(item["entity"], data=True):
            if d["relation"] == "HOLDS_STAKE_IN" and v not in seen:
                seen.add(v)
                step = f"{item['entity']} --HOLDS_STAKE_IN--> {v} ({d.get('detail', '')}) [{d.get('evidence', '')}]"
                exposed.append({"entity": v, "hop": item["hop"] + 1, "role": "sister company (common shareholder)",
                                "path": item["path"] + [step]})
    return exposed


def shared_directors(G: nx.MultiDiGraph, company: str) -> list[dict]:
    node = find_node(G, company)
    if not node:
        return []
    out = []
    for person, _, d in G.in_edges(node, data=True):
        if d["relation"] != "DIRECTOR_OF":
            continue
        for _, other, d2 in G.out_edges(person, data=True):
            if d2["relation"] == "DIRECTOR_OF" and other != node:
                out.append({"person": person, "other_company": other,
                            "evidence": [d.get("evidence"), d2.get("evidence")]})
    return out


def communities(G: nx.MultiDiGraph, seed: int = 7) -> list[set]:
    """Group closely connected entities (the idea behind GraphRAG 'community summaries')."""
    U = nx.Graph(G.to_undirected())
    return [set(c) for c in nx.community.louvain_communities(U, seed=seed)]


def to_cypher(G: nx.MultiDiGraph) -> str:
    """Cypher statements to load this graph into Neo4j (optional)."""
    def q(s):
        return str(s).replace("\\", "\\\\").replace("'", "\\'")
    lines = []
    for n, d in G.nodes(data=True):
        label = d.get("type", "Entity")
        lines.append(f"MERGE (:{label} {{name: '{q(n)}'}});")
    for u, v, d in G.edges(data=True):
        lines.append(f"MATCH (a {{name: '{q(u)}'}}), (b {{name: '{q(v)}'}}) "
                     f"MERGE (a)-[:{d['relation']} {{detail: '{q(d.get('detail', ''))}', evidence: '{q(d.get('evidence', ''))}'}}]->(b);")
    return "\n".join(lines)


def to_mermaid(G: nx.MultiDiGraph) -> str:
    """A Mermaid diagram (VS Code shows it with the Markdown Preview Mermaid extension)."""
    ids = {n: f"n{i}" for i, n in enumerate(G.nodes)}
    lines = ["graph LR"]
    for n, d in G.nodes(data=True):
        shape = ("([", "])") if d.get("type") == "Person" else ("[", "]")
        lines.append(f"  {ids[n]}{shape[0]}\"{n}\"{shape[1]}")
    for u, v, d in G.edges(data=True):
        lines.append(f"  {ids[u]} -- {d['relation']} --> {ids[v]}")
    return "\n".join(lines)
