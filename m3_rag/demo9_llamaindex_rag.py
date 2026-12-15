"""MODULE 3 - Demo 9: the same RAG assistant, built with LlamaIndex.

Demos 1-3 built retrieval-augmented generation by hand, so you can see every step. LlamaIndex is a popular
open-source framework that packages those steps: documents -> nodes -> index -> retriever -> query engine.
Here we rebuild our assistant with it and compare the two on the golden questions.

What we reuse, so nothing is paid for twice:
  - the chunks and vectors from demo 1 (indexes/main): LlamaIndex accepts nodes that already have embeddings
  - our model gateway, through common/adapters.py, so LlamaIndex calls are paced, logged and costed like ours
What we keep from Module 3 and Module 6:
  - permission filtering: nodes carry allowed_roles and the retriever filters BEFORE ranking
  - the citation format [doc p.N] and the "Not found" rule (our system prompt goes into LlamaIndex's template)

Run:  python m3_rag/demo9_llamaindex_rag.py
      python m3_rag/demo9_llamaindex_rag.py --question "What guarantee has Aranya given for ARPPL?"
      python m3_rag/demo9_llamaindex_rag.py --role analyst --k 4
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from llama_index.core import PromptTemplate, Settings, VectorStoreIndex
from llama_index.core.query_engine import RetrieverQueryEngine
from llama_index.core.schema import MetadataMode, TextNode
from llama_index.core.vector_stores import FilterOperator, MetadataFilter, MetadataFilters

from common.adapters import llamaindex_embedding, llamaindex_llm
from common.docstore import Index
from common.evaluation import is_refusal, key_fact_coverage, load_golden
from common.rag import NOT_FOUND, SYSTEM_PROMPT, answer as our_answer, parse_citations

p = argparse.ArgumentParser()
p.add_argument("--question", default=None, help="ask one question instead of the comparison")
p.add_argument("--role", default="analyst", help="analyst or rating_committee (permission filter)")
p.add_argument("--k", type=int, default=6)
p.add_argument("--ids", default="Q02,Q07,Q13,Q15,Q17",
               help="golden questions to compare (one of each type: multi-page, multi-doc, multi-hop, "
                    "unanswerable, restricted)")
args = p.parse_args()

# 1. Tell LlamaIndex to use our gateway for both the LLM and the embeddings
Settings.llm = llamaindex_llm(task="rag")
Settings.embed_model = llamaindex_embedding()

# 2. Turn our chunks into LlamaIndex nodes. The vectors from demo 1 come along, so nothing is re-embedded.
ours = Index.load("main")
nodes = []
for c, vec in zip(ours.chunks, ours.vectors):
    nodes.append(TextNode(
        id_=c.id, text=c.text, embedding=vec.tolist(),
        metadata={"cite": f"[{c.doc_id} p.{c.page}]", "doc_id": c.doc_id, "page": c.page, "title": c.title,
                  "allowed_roles": list(c.allowed_roles)},
        excluded_llm_metadata_keys=["doc_id", "page", "allowed_roles"],     # the model sees cite + title + text
        excluded_embed_metadata_keys=["cite", "doc_id", "page", "allowed_roles"]))
index = VectorStoreIndex(nodes)
print(f"\nLlamaIndex VectorStoreIndex built from {len(nodes)} existing nodes (0 new embedding calls).")

# 3. A retriever that filters by role first (permission-aware retrieval), then a query engine with our rules
QA = PromptTemplate(SYSTEM_PROMPT + "\n\nSources (each starts with its cite tag):\n{context_str}\n\n"
                    "Question: {query_str}\nAnswer:")
_engines = {}


def engine_for(role: str):
    """One query engine per role. The metadata filter runs inside the vector store, before ranking."""
    if role not in _engines:
        only_allowed = MetadataFilters(filters=[MetadataFilter(key="allowed_roles", value=role,
                                                               operator=FilterOperator.CONTAINS)])
        retriever = index.as_retriever(similarity_top_k=args.k, filters=only_allowed)
        _engines[role] = RetrieverQueryEngine.from_args(retriever, text_qa_template=QA, response_mode="compact")
    return _engines[role]


def ask(question: str, role: str = args.role):
    resp = engine_for(role).query(question)
    text = str(resp).strip() or NOT_FOUND
    return text, resp.source_nodes


if args.question:
    text, src = ask(args.question)
    print(f"\nQ: {args.question}\n\nA: {text}\n\nRetrieved nodes (role={args.role}):")
    for n in src:
        print(f"  {n.score:.3f}  {n.node.metadata['cite']:38} {n.node.get_content(MetadataMode.NONE)[:70]!r}")
    sys.exit(0)

# 4. Side by side on golden questions: our hand-built pipeline vs LlamaIndex
wanted = [x.strip() for x in args.ids.split(",")]
golden = sorted((g for g in load_golden() if g["id"] in wanted), key=lambda g: wanted.index(g["id"]))
print(f"\nComparing on {len(golden)} golden questions. Score = key facts found in the answer; for unanswerable and"
      f"\nrestricted questions the correct behaviour is to refuse.\n")
rows = []
for g in golden:
    role = g.get("role", "analyst")              # each golden question says who is asking
    li_text, li_src = ask(g["question"], role)
    ours_out = our_answer(g["question"], role=role, k=args.k)
    if g.get("key_facts"):
        li_kf = key_fact_coverage(li_text, g["key_facts"])
        our_kf = key_fact_coverage(ours_out["answer"], g["key_facts"])
    else:                                       # unanswerable / restricted: the right answer is a refusal
        li_kf, our_kf = is_refusal(li_text), is_refusal(ours_out["answer"])
    rows.append((g["id"], g["type"], our_kf, li_kf))
    print(f"{g['id']} ({g['type']}, asked by {role}) {g['question']}")
    print(f"   ours       : {ours_out['answer'][:160]!r}")
    print(f"   LlamaIndex : {li_text[:160]!r}")
    print(f"   LlamaIndex retrieved: {', '.join(n.node.metadata['cite'] for n in li_src[:4])}")
    print(f"   citations in LlamaIndex answer: {parse_citations(li_text) or 'none'}\n")


def fmt(x):
    return "refused" if x is True else "answered!" if x is False else f"{x:.0%}"


print(f"{'id':5} {'type':16} {'ours (hybrid)':>16} {'LlamaIndex (vector)':>22}")
for qid, typ, a, b in rows:
    print(f"{qid:5} {typ:16} {fmt(a):>16} {fmt(b):>22}")
print("\nWhat to notice:")
print("  - Same chunks, same model, same prompt: differences come from retrieval (ours fuses BM25 keyword search")
print("    with vectors; this LlamaIndex retriever is vector-only). LlamaIndex can do fusion too (QueryFusionRetriever).")
print("  - A framework saves code, but you still own the permission filter, the prompt rules and the evaluation.")
print("  - Every LlamaIndex call went through our gateway: see runs/traces.jsonl or python m7_ops/demo1_trace_dashboard.py")
