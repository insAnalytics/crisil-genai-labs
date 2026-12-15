"""MODULE 7 - Demo 6: LLM observability with Langfuse.

Langfuse (open source, MIT; cloud or self-hosted) is built for LLM apps: every request becomes a TRACE of
nested OBSERVATIONS (retriever, generation, guardrail, tool ...), with model, tokens and cost per generation,
and SCORES attached to the trace (from evaluators or from users pressing thumbs up/down).
It is built on OpenTelemetry, so it fits next to demo 5.

What this demo records for three questions:
  credit-qa (trace, tagged with user, team and session)
    retrieve           (retriever)   which passages were found
    answer             (generation)  model, tokens, cost in USD, latency
  scores: key_facts (0-1) from the golden set, cited (0/1)
PII is masked BEFORE anything leaves the process (mask= uses Module 6's masker).

Three modes, chosen from .env (common/langfuse_setup.py; the first line printed says which one is used):
  local        no LANGFUSE_PUBLIC_KEY / LANGFUSE_SECRET_KEY: the same SDK calls, kept in memory on this laptop;
               the observations are printed here. Nothing is sent to Langfuse.
  self-hosted  keys + LANGFUSE_BASE_URL=http://localhost:3000 (Langfuse in Docker on your laptop, Crisil's
               preferred set-up) or the URL of the trainer's shared server.
               See 00_Start_Here/08_Tools_Deployment_and_Docker.md
  cloud        keys only (https://cloud.langfuse.com)
In the server modes the trace links are printed. Module 5 demo 6 writes its evaluation runs to the same Langfuse.

Run:  python m7_ops/demo6_langfuse.py
"""
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from langfuse import observe, propagate_attributes

from common.config import get_settings
from common.evaluation import key_fact_coverage, load_golden
from common.langfuse_setup import start_langfuse
from common.llm import get_gateway
from common.rag import generate, get_index
from m6_security.controls import PIIMasker

S = get_settings()
masker = PIIMasker()


def mask(data, **kwargs):
    """Langfuse calls this on every input/output before export: no PAN, Aadhaar, phone or e-mail leaves."""
    if isinstance(data, str):
        return masker.mask(data)
    if isinstance(data, dict):
        return {k: mask(v) for k, v in data.items()}
    if isinstance(data, (list, tuple)):
        return [mask(v) for v in data]
    return data


langfuse, local, lf_mode = start_langfuse(mask=mask)  # local mode: spans stay in memory (the exporter `local`)
online = lf_mode.online
local_scores: list[tuple] = []


def score(name: str, value: float, comment: str = ""):
    """Online: a score on the current trace (sent to Langfuse). Local: kept here and printed."""
    if online:
        langfuse.score_current_trace(name=name, value=value, comment=comment or None)
    else:
        local_scores.append((name, value))


@observe(name="retrieve", as_type="retriever")
def retrieve(question: str, role: str) -> tuple[list[dict], list[dict]]:
    hits = get_index().search(question, k=6, mode="hybrid", role=role)
    return [{"source": h["source"], "score": round(h["score"], 4)} for h in hits], hits


@observe(name="answer", as_type="generation", capture_input=False)
def answer(question: str, hits: list[dict]) -> dict:
    out = generate(question, hits)
    last = get_gateway().last                       # the gateway's record of this call: model, tokens, cost
    langfuse.update_current_generation(
        input=question, output=out["answer"], model=last.get("deployment"),
        usage_details={"input": last.get("prompt_tokens", 0), "output": last.get("completion_tokens", 0)},
        cost_details={"total": float(last.get("cost_usd") or 0.0)},
        model_parameters={"task": "rag"})
    return out


@observe(name="credit-qa")
def credit_qa(item: dict) -> str:
    found, hits = retrieve(item["question"], item.get("role", "analyst"))
    out = answer(item["question"], hits)
    if item.get("key_facts"):
        score("key_facts", key_fact_coverage(out["answer"], item["key_facts"]), "share of golden key facts present")
    score("cited", float(bool(out["citations"])))
    return out["answer"], langfuse.get_current_trace_id()


session = f"demo-{uuid.uuid4().hex[:6]}"
items = [g for g in load_golden() if g["id"] in ("Q01", "Q09", "Q15")]
items[0] = {**items[0], "question": "Client PAN ABCDE1234F asks: " + items[0]["question"]}   # PII on purpose
print(f"\n{lf_mode.describe()}")
trace_ids = []
for it in items:
    with propagate_attributes(user_id=S.user, session_id=session, tags=[S.team, "credit-qa"],
                              metadata={"golden_id": it["id"]}):
        text, tid = credit_qa(it)
    trace_ids.append(tid)
    print(f"\n{it['id']}: {it['question'][:90]}\n   -> {text[:120]!r}")
langfuse.flush()

if online:
    print("\nOpen the traces (Tracing > Traces; filter by session or user):")
    for it, tid in zip(items, trace_ids):
        print(f"   {it['id']}: {langfuse.get_trace_url(trace_id=tid)}")
    print(f"   session id: {session}  user: {S.user}  tags: {S.team}, credit-qa")
    print(f"   Langfuse web address: {lf_mode.base_url}")
else:
    print("\nWHAT LANGFUSE RECORDED (observations, as they would appear in the Langfuse UI)")
    for sp in sorted(local.get_finished_spans(), key=lambda s: s.start_time):
        a = dict(sp.attributes or {})
        kind = a.get("langfuse.observation.type", "span")
        ms = (sp.end_time - sp.start_time) / 1e6
        extra = []
        if a.get("langfuse.observation.model.name"):
            extra.append(f"model={a['langfuse.observation.model.name']}")
        for k in ("langfuse.observation.usage_details", "langfuse.observation.cost_details"):
            if a.get(k):
                extra.append(f"{k.split('.')[-1]}={a[k]}")
        inp = str(a.get("langfuse.observation.input", ""))
        if "PAN" in inp and kind != "span":
            extra.append(f"input={inp[:70]}...")
        print(f"   {kind:11} {sp.name:12} {ms:7.0f} ms  {'  '.join(extra)}")
    print("   scores (online, these are attached to each trace): "
          + ", ".join(f"{n}={v:g}" for n, v in local_scores))
    print(f"   Langfuse network requests attempted: {len(lf_mode.blocked)} (local mode refuses them all)")
print("\nWhat to notice:")
print("  - The SDK is a few decorators. The trace shows WHERE time and money went for each request.")
print("  - Tags, user and session make cost per team / per user a filter, not a spreadsheet job.")
print("  - Scores on traces connect quality to cost: Module 5 evaluators can write here automatically.")
print("  - The PAN in Q01 was masked before export: check the input above (or in the Langfuse UI).")
