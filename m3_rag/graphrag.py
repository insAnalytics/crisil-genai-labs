"""GraphRAG: answer questions using the graph AND the text it came from.

Local search (multi-hop questions about specific entities):
  1. the model reads the question and picks the entity and the graph query to run
  2. the graph returns paths, each edge carrying its evidence page
  3. those evidence pages are pulled from the text index
  4. the model answers from graph facts + evidence text, with citations

Global search (questions about the whole portfolio), the idea behind Microsoft GraphRAG:
  1. split the graph into communities (clusters of closely connected entities)
  2. summarise each community
  3. answer from the community summaries (map-reduce)
"""
import re
from typing import Literal

from pydantic import BaseModel

from common import kg
from common.llm import get_gateway
from common.rag import SYSTEM_PROMPT, get_index, parse_citations
from common.tracing import span


class GraphPlan(BaseModel):
    entity: str
    query: Literal["exposure_if_default", "shared_directors", "relationships"]


def plan(question: str) -> GraphPlan:
    p, _ = get_gateway().parse(
        [{"role": "user", "content":
          "Pick the company or person the question is about, and the graph query that answers it:\n"
          "- exposure_if_default: who is affected if this entity defaults or is stressed\n"
          "- shared_directors: which companies share board members with this company\n"
          "- relationships: everything directly connected to this entity\n\n"
          f"Question: {question}"}], GraphPlan, task="classification")
    return p


def evidence_chunks(evidence: list[str], role: str = "analyst", limit: int = 6) -> list[dict]:
    """Fetch the text chunks for evidence pages like 'doc#3' from the index (respecting role)."""
    index = get_index()
    hits, seen = [], set()
    for ev in evidence:
        if not ev or ev in seen:
            continue
        seen.add(ev)
        doc, page = ev.split("#")
        for c in index.chunks:
            if c.doc_id == doc and str(c.page) == page and role in c.allowed_roles:
                hits.append({"chunk": c, "source": c.source, "score": 1.0})
    return hits[: limit * 2]


def local_search(question: str, role: str = "analyst") -> dict:
    gw = get_gateway()
    G, graph_name = kg.load_graph()
    with span("graphrag.local", question=question[:200]):
        p = plan(question)
        node = kg.find_node(G, p.entity)
        if p.query == "exposure_if_default":
            items = kg.exposure_if_default(G, node or p.entity)
            facts = [f"{x['entity']} (hop {x['hop']}, {x['role']}): " + " ; ".join(x["path"]) for x in items]
        elif p.query == "shared_directors":
            items = kg.shared_directors(G, node or p.entity)
            facts = [f"{x['person']} is a director of both {node} and {x['other_company']} {x['evidence']}" for x in items]
        else:
            facts = kg.describe(G, node or p.entity)
        evidence = sorted({e for f in facts for e in re.findall(r"([A-Za-z0-9_]+#\d+)", f)})
        hits = evidence_chunks(evidence, role)
        sources = "\n\n".join(f"<source cite=\"[{h['chunk'].doc_id} p.{h['chunk'].page}]\">\n{h['chunk'].text}\n</source>" for h in hits)
        graph_facts = "\n".join(f"- {f}" for f in facts) or "- (no matching relationships in the graph)"
        user = (f"Graph facts (each edge ends with its evidence as [doc#page]; cite it as [doc p.page]):\n{graph_facts}\n\n"
                f"Sources:\n{sources}\n\nQuestion: {question}")
        resp = gw.chat([{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": user}], task="rag")
        text = resp.choices[0].message.content or ""
    return {"answer": text, "citations": parse_citations(text), "plan": p.model_dump(), "graph": graph_name,
            "graph_facts": facts, "sources_given": [h["source"] for h in hits], "hits": hits}


def global_search(question: str) -> dict:
    gw = get_gateway()
    G, _ = kg.load_graph()
    summaries = []
    with span("graphrag.global", question=question[:200]):
        for i, members in enumerate(kg.communities(G)):
            sub = G.subgraph(members)
            if sub.number_of_edges() == 0:
                continue
            edges = "\n".join(f"{u} --{d['relation']}--> {v} ({d.get('detail', '')})" for u, v, d in sub.edges(data=True))
            s = gw.text(f"Summarise the credit-relevant structure of this group of related entities in 3 sentences "
                        f"(ownership, guarantees, lending, shared directors):\n{edges}", task="writing", max_tokens=200)
            summaries.append(f"Community {i + 1} ({', '.join(sorted(members))[:200]}):\n{s}")
        answer = gw.text("Community summaries:\n\n" + "\n\n".join(summaries) +
                         f"\n\nUsing only these summaries, answer: {question}", task="writing")
    return {"answer": answer, "community_summaries": summaries}
