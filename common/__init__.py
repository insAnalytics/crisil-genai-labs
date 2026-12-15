"""Shared building blocks used by every demo in this repository.

config     - reads .env
llm        - the model gateway (routing, fallback, cost log, cache)
tracing    - writes every LLM call and step to runs/traces.jsonl
docstore   - PDF parsing, chunking, hybrid search index
rag        - answer questions with citations
kg         - company relationship graph helpers
ratios     - credit ratios, calculated in code
tools      - the tools agents are allowed to call
"""
import sys

# Make printing of Rs, arrows etc. safe on Windows consoles.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")
    except Exception:
        pass
