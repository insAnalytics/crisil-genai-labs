"""MODULE 5 - Demo 3: score the extracted knowledge graph against the reference graph.

Precision = extracted edges that are correct; recall = reference edges that were found.
Reported per relation type, so you know WHERE extraction is weak (e.g. directors vs guarantees).

Run (after m3_rag/demo4_build_knowledge_graph.py):  python m5_eval/demo3_kg_extraction_eval.py
"""
import json
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from common import kg
from common.config import get_settings

S = get_settings()
if not kg.EXTRACTED.exists():
    raise SystemExit("No extracted graph yet. Run: python m3_rag/demo4_build_knowledge_graph.py")
R, _ = kg.load_graph(prefer="reference")
G = kg.from_json(json.loads(kg.EXTRACTED.read_text(encoding="utf-8")))


# Map every extracted node to a reference node where possible (entity resolution)
mapping = {n: kg.find_node(R, n) or n for n in G.nodes}
ref = {(u, v, d["relation"]) for u, v, d in R.edges(data=True)}
got = {(mapping[u], mapping[v], d["relation"]) for u, v, d in G.edges(data=True)}

by_rel = defaultdict(lambda: {"tp": 0, "fp": 0, "fn": 0})
for e in got:
    by_rel[e[2]]["tp" if e in ref else "fp"] += 1
for e in ref - got:
    by_rel[e[2]]["fn"] += 1

print("\n| Relation | Correct | Extra (not in reference) | Missed | Precision | Recall |")
print("|---|---|---|---|---|---|")
total = {"tp": 0, "fp": 0, "fn": 0}
for rel, c in sorted(by_rel.items()):
    for k in total:
        total[k] += c[k]
    p = c["tp"] / (c["tp"] + c["fp"]) if c["tp"] + c["fp"] else 0
    r = c["tp"] / (c["tp"] + c["fn"]) if c["tp"] + c["fn"] else 0
    print(f"| {rel} | {c['tp']} | {c['fp']} | {c['fn']} | {p:.2f} | {r:.2f} |")
P = total["tp"] / max(total["tp"] + total["fp"], 1)
Rc = total["tp"] / max(total["tp"] + total["fn"], 1)
print(f"| ALL | {total['tp']} | {total['fp']} | {total['fn']} | {P:.2f} | {Rc:.2f} |")
unmapped = [n for n, m in mapping.items() if m == n and n not in R]
print(f"\nExtracted entities with no match in the reference ({len(unmapped)}): {unmapped[:12]}")
(S.runs_dir / "eval").mkdir(parents=True, exist_ok=True)
(S.runs_dir / "eval" / "kg_eval.json").write_text(json.dumps({"precision": P, "recall": Rc, "by_relation": by_rel}, indent=2), encoding="utf-8")
print("Discuss: 'extra' edges are not always wrong. Who decides: the reference or the analyst?")
