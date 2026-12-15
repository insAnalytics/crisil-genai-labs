"""Build the company relationship graph from documents with the model (used by demo 4).

Ontology (the agreed vocabulary of the graph):
  Entities : Company, Person, Lender
  Relations: HOLDS_STAKE_IN (shareholder -> company)
             GUARANTEES     (guarantor  -> company whose debt is guaranteed)
             LENDS_TO       (lender     -> borrower)
             DIRECTOR_OF    (person     -> company)
"""
import re
from typing import Literal

import networkx as nx
from pydantic import BaseModel, Field

from common import kg
from common.docstore import document_files, parse_document
from common.llm import get_gateway
from common.tracing import span


class Entity(BaseModel):
    name: str = Field(description="Full legal name, abbreviations expanded")
    type: Literal["Company", "Person", "Lender"]


class Relation(BaseModel):
    source: str
    target: str
    relation: Literal["HOLDS_STAKE_IN", "GUARANTEES", "LENDS_TO", "DIRECTOR_OF"]
    detail: str = Field(description="Short detail such as '74%', 'Rs 450 crore', 'independent director'")


class PageGraph(BaseModel):
    entities: list[Entity]
    relationships: list[Relation]


PROMPT = """Extract companies, people, lenders and their relationships from this page of a financial document.

Relations (direction matters):
- HOLDS_STAKE_IN: shareholder -> company it owns shares in (subsidiaries, promoters, investors). Put the % in detail.
- GUARANTEES: guarantor -> company whose debt is guaranteed. Put the amount in detail.
- LENDS_TO: lender -> borrower (banks, inter-corporate loans). Put the amount or role in detail.
- DIRECTOR_OF: person -> company where the person is on the board (chairman, MD, independent director).
  Do NOT use DIRECTOR_OF for officers who are not directors (e.g. a CFO).

Rules: use full legal names (write 'Aranya Steel & Power Limited', not 'ASPL' or 'the company').
Only extract relationships stated on this page between NAMED entities. Ignore rating agencies and regulators.
A Lender is a named bank, NBFC or company that lends money (e.g. 'Coastal Commercial Bank'). These are NOT
entities: debt instruments (debentures, NCDs, commercial paper, bonds, term loans), categories ('banks', 'HFCs',
'mutual funds'), refinance schemes, markets, sectors, and the issuer's own funding sources. A subsidiary or sister
company is a lender only if the page says it lends money to the other company.
Sector reports and market commentary usually state no company relationships: return nothing for them.
Document: {title}
Page {page}:
{text}"""

_ACRONYM = re.compile(r"([A-Z][A-Za-z&\-\. ]+?(?:Limited|Ltd|Private Limited))\s*\(([A-Z]{2,6})\)")


def merge_node(G: nx.MultiDiGraph, name: str, ntype: str, aliases: dict) -> str:
    """Entity resolution while building. Two names are the same entity if, after removing
    'Limited', 'Pvt' etc., they are equal or one (2+ words) is contained in the other.
    'ASPL' is first expanded using abbreviations learned from the text. The fuller name is kept."""
    name = kg.clean_name(aliases.get(name.strip(), name.strip()))
    target = kg.normalise(name)
    for node in list(G.nodes):
        norm = kg.normalise(node)
        same = norm == target or (min(len(norm.split()), len(target.split())) >= 2
                                  and (target in norm or norm in target))
        if same:
            if len(name) > len(node):
                nx.relabel_nodes(G, {node: name}, copy=False)
                return name
            return node
    G.add_node(name, type=ntype)
    return name


def extract_graph(verbose: bool = True) -> nx.MultiDiGraph:
    gw = get_gateway()
    G = nx.MultiDiGraph()
    aliases: dict[str, str] = {}
    with span("graph.extract", tags={"feature": "m3-graph"}):
        for doc_id, path, meta in document_files():
            if "analyst" not in meta.get("allowed_roles", []):
                continue
            for p in parse_document(path):
                text = p["text"] + "\n" + "\n".join(t["markdown"] for t in p["tables"])
                for full, short in _ACRONYM.findall(text):          # learn 'ASPL' -> full name
                    aliases[short] = full.strip()
                page_graph, _ = gw.parse(
                    [{"role": "user", "content": PROMPT.format(title=meta.get("title", doc_id), page=p["page"], text=text)}],
                    PageGraph, task="extraction")
                evidence = f"{doc_id}#{p['page']}"
                for e in page_graph.entities:
                    n = merge_node(G, e.name, e.type, aliases)
                    G.nodes[n]["type"] = e.type
                added = 0
                for r in page_graph.relationships:
                    u = merge_node(G, r.source, "Person" if r.relation == "DIRECTOR_OF" else "Company", aliases)
                    v = merge_node(G, r.target, "Company", aliases)
                    if u == v:
                        continue
                    if not G.has_edge(u, v, key=r.relation):
                        G.add_edge(u, v, key=r.relation, relation=r.relation, detail=r.detail, evidence=evidence)
                        added += 1
                if verbose:
                    print(f"  {evidence:34s} +{added} relationships (graph: {G.number_of_nodes()} nodes, {G.number_of_edges()} edges)")
    return G
