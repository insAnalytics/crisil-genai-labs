"""MODULE 7 - Demo 2: cut cost and latency with caching.

1. Exact cache (built into the gateway): identical prompt for a repeatable task (temperature 0 in the route) -> stored answer, zero tokens
2. Semantic cache: a DIFFERENT wording of the same question -> reuse if the embeddings are very close

Risk to discuss: a semantic cache can return a stale or subtly wrong answer ("FY2025" vs "FY2026"
look similar). Set the threshold high, cache only stable content, and expire entries when documents change.

Run:  python m7_ops/demo2_caching.py
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np

from common.llm import get_gateway
from common.rag import answer
from common.tracing import span

gw = get_gateway()

print("\nSTEP 1 - Exact cache: ask the same question twice with cache on")
q = [{"role": "user", "content": "In one sentence, what does net debt to EBITDA measure?"}]
for attempt in (1, 2):
    t0 = time.perf_counter()
    r = gw.chat(q, task="classification", cache=True)
    print(f"  attempt {attempt}: {time.perf_counter() - t0:.2f}s, cache_hit={gw.last.get('cache_hit')}, "
          f"cost=${gw.last['cost_usd']:.6f}")


class SemanticCache:
    def __init__(self, threshold=0.93):
        self.threshold, self.keys, self.values = threshold, [], []

    def lookup(self, question):
        v = np.asarray(gw.embed([question])[0], dtype=np.float32)
        v /= np.linalg.norm(v) + 1e-9
        if self.keys:
            sims = np.vstack(self.keys) @ v
            i = int(np.argmax(sims))
            if sims[i] >= self.threshold:
                return self.values[i], float(sims[i]), v
            return None, float(sims[i]), v
        return None, 0.0, v

    def store(self, vec, value):
        self.keys.append(vec)
        self.values.append(value)


print("\nSTEP 2 - Semantic cache in front of the RAG assistant (threshold 0.93)")
cache = SemanticCache()
questions = [
    "What corporate guarantee has Aranya Steel given?",
    "Which company's loan is guaranteed by Aranya Steel, and for how much?",     # same meaning
    "What corporate guarantee has Nirmaan Highways given?",                       # different company!
]
with span("demo.semantic_cache", tags={"feature": "m7-cache"}):
    for question in questions:
        t0 = time.perf_counter()
        hit, sim, vec = cache.lookup(question)
        if hit:
            print(f"\n  Q: {question}\n  CACHE HIT (similarity {sim:.3f}) in {time.perf_counter() - t0:.2f}s -> {hit[:120]}")
            continue
        out = answer(question)
        cache.store(vec, out["answer"])
        print(f"\n  Q: {question}\n  computed (best similarity {sim:.3f}) in {time.perf_counter() - t0:.2f}s -> {out['answer'][:120]}")
print("\nCheck the third question: if it was a cache hit, the threshold is too low (wrong company!).")
print("An embedding call costs about 1/50th of a chat call, so a semantic cache pays off only on real repeats.")
