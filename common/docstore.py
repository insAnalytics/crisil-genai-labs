"""Document ingestion and a small hybrid search index.

Pipeline:  PDF -> pages -> text chunks + table chunks -> embeddings -> index on disk

The index is stored in indexes/<name>/ as three plain files, so learners can open them:
  chunks.jsonl     one chunk per line, with its metadata
  embeddings.npy   one vector per chunk
  manifest.json    which documents (and which version of each file) are in the index

In production the same design maps to Azure AI Search (hybrid search + semantic ranker);
here everything runs locally so it works inside the lab's limits.
"""
import hashlib
import json
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

import numpy as np
import pdfplumber
from rank_bm25 import BM25Okapi

from .config import get_settings

DOCS_DIR = get_settings().data_dir / "docs"
NOISE_LINES = re.compile(r"^(Page \d+|FICTIONAL TRAINING DOCUMENT.*)$")


@dataclass
class Chunk:
    id: str
    doc_id: str
    page: int
    kind: str                 # "text" or "table"
    text: str                 # what the model reads
    title: str = ""
    company: str = ""
    doc_type: str = ""
    date: str = ""
    sector: str = ""
    allowed_roles: list = field(default_factory=list)

    @property
    def source(self) -> str:
        return f"{self.doc_id} p.{self.page}"

    def embed_text(self) -> str:
        # "Contextual chunk header": the title and page travel with the text into the embedding
        return f"{self.title} | {self.doc_type} | page {self.page}\n{self.text}"


# ----------------------------------------------------------------------------- parsing
def load_catalog() -> dict:
    path = DOCS_DIR / "catalog.json"
    return json.loads(path.read_text(encoding="utf-8"))["documents"]


def file_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


def table_to_markdown(rows: list[list]) -> str:
    rows = [[(c or "").replace("\n", " ").strip() for c in r] for r in rows if any(r)]
    if not rows:
        return ""
    head, body = rows[0], rows[1:]
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    lines += ["| " + " | ".join(r) + " |" for r in body]
    return "\n".join(lines)


def parse_pdf(path: Path) -> list[dict]:
    """Return one dict per page: {'page', 'text', 'tables': [{'caption', 'markdown'}]}.

    Tables are cut out of the page text and kept whole, so a row of numbers is never split
    across two chunks.
    """
    pages = []
    with pdfplumber.open(str(path)) as pdf:
        for no, page in enumerate(pdf.pages, start=1):
            tables, text_page = [], page
            for t in page.find_tables():
                above = page.within_bbox((0, max(0, t.bbox[1] - 28), page.width, t.bbox[1])).extract_text() or ""
                caption = above.strip().splitlines()[-1] if above.strip() else "Table"
                md = table_to_markdown(t.extract())
                if md:
                    tables.append({"caption": caption, "markdown": md})
                text_page = text_page.outside_bbox(t.bbox)
            text = text_page.extract_text() or ""
            lines = [ln for ln in text.splitlines() if not NOISE_LINES.match(ln.strip())]
            pages.append({"page": no, "text": "\n".join(lines).strip(), "tables": tables})
    return pages


def parse_text_file(path: Path) -> list[dict]:
    """Plain .txt / .md files: page breaks are marked with a line '---page---'."""
    parts = path.read_text(encoding="utf-8").split("---page---")
    return [{"page": i, "text": p.strip(), "tables": []} for i, p in enumerate(parts, start=1)]


def parse_document(path: Path) -> list[dict]:
    return parse_pdf(path) if path.suffix.lower() == ".pdf" else parse_text_file(path)


def chunk_page_text(text: str, max_chars: int = 900, overlap_lines: int = 2) -> list[str]:
    """Pack whole lines into chunks of about max_chars, repeating the last lines as overlap."""
    lines = [ln for ln in text.splitlines() if ln.strip()]
    chunks, current = [], []
    for line in lines:
        if current and sum(len(x) + 1 for x in current) + len(line) > max_chars:
            chunks.append("\n".join(current))
            current = current[-overlap_lines:] if overlap_lines else []
        current.append(line)
    if current:
        chunks.append("\n".join(current))
    return chunks


def document_files(include_non_default: bool = False) -> list[tuple[str, Path, dict]]:
    """Find documents listed in catalog.json. Files not in the catalog get default metadata."""
    catalog = load_catalog()
    files = []
    for path in sorted(DOCS_DIR.iterdir()):
        if path.suffix.lower() not in (".pdf", ".txt", ".md") or path.name.lower() == "readme.md":
            continue
        meta = catalog.get(path.stem, {"title": path.stem, "allowed_roles": ["analyst", "rating_committee"],
                                       "default_index": True})
        if meta.get("default_index", True) or include_non_default:
            files.append((path.stem, path, meta))
    return files


def chunks_for_document(doc_id: str, path: Path, meta: dict, max_chars: int = 900) -> list[Chunk]:
    common = dict(doc_id=doc_id, title=meta.get("title", doc_id), company=meta.get("company", ""),
                  doc_type=meta.get("doc_type", ""), date=meta.get("date", ""), sector=meta.get("sector", ""),
                  allowed_roles=meta.get("allowed_roles", ["analyst"]))
    out = []
    for p in parse_document(path):
        for i, piece in enumerate(chunk_page_text(p["text"], max_chars=max_chars)):
            out.append(Chunk(id=f"{doc_id}#p{p['page']}#t{i}", page=p["page"], kind="text", text=piece, **common))
        for j, t in enumerate(p["tables"]):
            out.append(Chunk(id=f"{doc_id}#p{p['page']}#tab{j}", page=p["page"], kind="table",
                             text=f"{t['caption']}\n{t['markdown']}", **common))
    return out


# ----------------------------------------------------------------------------- search index
_NUM_COMMA = re.compile(r"(?<=\d),(?=\d)")
_TOKEN = re.compile(r"[a-z0-9]+(?:\.[0-9]+)?")


def tokenize(text: str) -> list[str]:
    return _TOKEN.findall(_NUM_COMMA.sub("", text.lower()))


class Index:
    def __init__(self, chunks: list[Chunk], vectors: np.ndarray, manifest: dict):
        self.chunks = chunks
        self.vectors = vectors.astype(np.float32)
        self.manifest = manifest
        self.bm25 = BM25Okapi([tokenize(c.embed_text()) for c in chunks]) if chunks else None

    # -- persistence
    @staticmethod
    def folder(name: str) -> Path:
        return get_settings().index_dir / name

    def save(self, name: str) -> Path:
        d = self.folder(name)
        (d / "history").mkdir(parents=True, exist_ok=True)
        with open(d / "chunks.jsonl", "w", encoding="utf-8") as f:
            for c in self.chunks:
                f.write(json.dumps(asdict(c), ensure_ascii=False) + "\n")
        np.save(d / "embeddings.npy", self.vectors)
        (d / "manifest.json").write_text(json.dumps(self.manifest, indent=2), encoding="utf-8")
        stamp = self.manifest["created"].replace(":", "").replace("-", "")
        (d / "history" / f"manifest_{stamp}.json").write_text(json.dumps(self.manifest, indent=2), encoding="utf-8")
        return d

    @classmethod
    def load(cls, name: str = "main") -> "Index":
        d = cls.folder(name)
        if not (d / "manifest.json").exists():
            raise SystemExit(f"\nNo index called '{name}' yet. Run first:  python m3_rag/demo1_ingest.py\n")
        with open(d / "chunks.jsonl", encoding="utf-8") as f:
            chunks = [Chunk(**json.loads(line)) for line in f if line.strip()]
        vectors = np.load(d / "embeddings.npy")
        manifest = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
        return cls(chunks, vectors, manifest)

    # -- search
    def _allowed(self, role: str | None, filters: dict | None) -> np.ndarray:
        mask = np.ones(len(self.chunks), dtype=bool)
        for i, c in enumerate(self.chunks):
            if role and role not in c.allowed_roles:
                mask[i] = False                       # permission filter BEFORE ranking
            if filters:
                for k, v in filters.items():
                    if v and str(getattr(c, k, "")).lower() != str(v).lower():
                        mask[i] = False
        return mask

    def search(self, query: str, k: int = 5, mode: str = "hybrid", role: str | None = "analyst",
               filters: dict | None = None, query_vector=None, embed_fn=None) -> list[dict]:
        """mode = 'keyword' (BM25), 'vector' (embeddings) or 'hybrid' (both, merged with RRF)."""
        if not self.chunks:
            return []
        mask = self._allowed(role, filters)
        ranked: dict[str, list[int]] = {}
        if mode in ("keyword", "hybrid"):
            scores = np.array(self.bm25.get_scores(tokenize(query)))
            scores[~mask] = -np.inf
            ranked["keyword"] = [i for i in np.argsort(-scores) if np.isfinite(scores[i])][: max(k * 4, 20)]
            kw_scores = scores
        if mode in ("vector", "hybrid"):
            if query_vector is None:
                if embed_fn is None:
                    from .llm import get_gateway
                    embed_fn = get_gateway().embed
                query_vector = embed_fn([query])[0]
            q = np.asarray(query_vector, dtype=np.float32)
            q = q / (np.linalg.norm(q) + 1e-9)
            sims = self.vectors @ q
            sims[~mask] = -np.inf
            ranked["vector"] = [i for i in np.argsort(-sims) if np.isfinite(sims[i])][: max(k * 4, 20)]
            vec_scores = sims

        if mode == "hybrid":
            # Reciprocal Rank Fusion: score = sum over lists of 1 / (60 + rank)
            fused: dict[int, float] = {}
            for lst in ranked.values():
                for rank, i in enumerate(lst):
                    fused[i] = fused.get(i, 0.0) + 1.0 / (60 + rank + 1)
            order = sorted(fused, key=lambda i: -fused[i])[:k]
            score_of = fused
        else:
            order = ranked[mode][:k]
            score_of = kw_scores if mode == "keyword" else vec_scores

        hits = []
        for i in order:
            c = self.chunks[i]
            hits.append({"chunk": c, "source": c.source, "score": float(score_of[i]),
                         "keyword_rank": ranked.get("keyword", []).index(i) + 1 if i in ranked.get("keyword", []) else None,
                         "vector_rank": ranked.get("vector", []).index(i) + 1 if i in ranked.get("vector", []) else None})
        return hits


def build_index(name: str = "main", include_non_default: bool = False, max_chars: int = 900,
                incremental: bool = True, embed_fn=None, verbose: bool = True) -> Index:
    """Parse, chunk and embed every document. With incremental=True only new or changed files
    are re-embedded (their hash is compared with the last manifest)."""
    if embed_fn is None:
        from .llm import get_gateway
        embed_fn = get_gateway().embed

    old = None
    if incremental and (Index.folder(name) / "manifest.json").exists():
        old = Index.load(name)
        if (old.manifest.get("max_chars") != max_chars
                or old.manifest.get("embedding_deployment") != get_settings().embed_deployment):
            old = None  # chunking or embedding model changed: rebuild everything
    old_hashes = old.manifest["documents"] if old else {}

    all_chunks, all_vectors, docs = [], [], {}
    for doc_id, path, meta in document_files(include_non_default):
        h = file_hash(path)
        docs[doc_id] = h
        if old and old_hashes.get(doc_id) == h:
            idx = [i for i, c in enumerate(old.chunks) if c.doc_id == doc_id]
            all_chunks += [old.chunks[i] for i in idx]
            all_vectors += [old.vectors[i] for i in idx]
            if verbose:
                print(f"  unchanged  {doc_id:38s} {len(idx):3d} chunks (re-used)")
            continue
        chunks = chunks_for_document(doc_id, path, meta, max_chars=max_chars)
        vecs = embed_fn([c.embed_text() for c in chunks]) if chunks else []
        all_chunks += chunks
        all_vectors += [np.asarray(v, dtype=np.float32) for v in vecs]
        if verbose:
            n_tab = sum(c.kind == "table" for c in chunks)
            print(f"  {'changed' if doc_id in old_hashes else 'new':9s}  {doc_id:38s} {len(chunks):3d} chunks ({n_tab} tables)")

    removed = sorted(set(old_hashes) - set(docs))
    if verbose and removed:
        print("  removed   ", ", ".join(removed))
    vectors = np.vstack(all_vectors) if all_vectors else np.zeros((0, 1536), dtype=np.float32)
    norms = np.linalg.norm(vectors, axis=1, keepdims=True) + 1e-9
    vectors = vectors / norms
    settings = get_settings()
    manifest = {"name": name, "created": datetime.now().isoformat(timespec="seconds"),
                "embedding_deployment": settings.embed_deployment, "max_chars": max_chars,
                "chunks": len(all_chunks), "documents": docs,
                "version": (old.manifest.get("version", 0) + 1) if old else 1}
    index = Index(all_chunks, vectors, manifest)
    index.save(name)
    return index
