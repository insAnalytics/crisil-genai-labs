"""Very small tracing library.

Every step (span) and every model call is written as one JSON line to runs/traces.jsonl.
Module 7 turns this file into a dashboard. The same idea scales up to OpenTelemetry,
Azure Monitor or Langfuse: only the place you write to changes.
"""
import contextvars
import json
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone

from .config import get_settings

_ctx = contextvars.ContextVar("trace_ctx", default=None)
_lock = threading.Lock()


def _new_id() -> str:
    return uuid.uuid4().hex[:16]


def trace_file():
    return get_settings().runs_dir / "traces.jsonl"


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def write(record: dict) -> None:
    record.setdefault("ts", now_iso())
    line = json.dumps(record, default=str, ensure_ascii=False)
    with _lock:
        with open(trace_file(), "a", encoding="utf-8") as f:
            f.write(line + "\n")


def current() -> dict | None:
    return _ctx.get()


def current_tags() -> dict:
    c = _ctx.get()
    return dict(c["tags"]) if c else {}


@contextmanager
def span(name: str, **attrs):
    """Group the work inside the 'with' block under one named step.

    Any tags=dict(...) you pass are inherited by nested spans and model calls,
    so cost can later be attributed to a feature, team or user.
    """
    parent = _ctx.get()
    tags = {**(parent["tags"] if parent else {}), **attrs.pop("tags", {})}
    ctx = {
        "trace_id": parent["trace_id"] if parent else _new_id(),
        "span_id": _new_id(),
        "parent_id": parent["span_id"] if parent else None,
        "tags": tags,
    }
    token = _ctx.set(ctx)
    start, t0 = now_iso(), time.perf_counter()
    status, error = "ok", None
    try:
        yield ctx
    except Exception as e:
        status, error = "error", f"{type(e).__name__}: {e}"
        raise
    finally:
        _ctx.reset(token)
        write({
            "kind": "span",
            "name": name,
            "trace_id": ctx["trace_id"],
            "span_id": ctx["span_id"],
            "parent_id": ctx["parent_id"],
            "start": start,
            "duration_ms": round((time.perf_counter() - t0) * 1000, 1),
            "status": status,
            "error": error,
            "tags": tags,
            "attrs": attrs,
        })


def read_traces(kind: str | None = None) -> list[dict]:
    path = trace_file()
    if not path.exists():
        return []
    rows = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    r = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if kind is None or r.get("kind") == kind:
                    rows.append(r)
    return rows
