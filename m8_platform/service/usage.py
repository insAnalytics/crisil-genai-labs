"""Usage per team, read from the traces (runs/traces.jsonl): cost, model calls, requests, p95 latency, 429s.

The same file Module 7 turns into a dashboard. The platform reads it incrementally (only the new lines since the
last read), so a budget check costs almost nothing. Cost per team comes from the model-call records, whose
tags.team the platform sets for every request (chargeback: the caller pays, also for the agents it calls).
Only records tagged platform=true count, so demos run on the same machine outside the platform do not.

On Crisil's tenant the same numbers come from Application Insights / Langfuse with the same team tags.
"""
import json
import threading
from collections import defaultdict, deque
from pathlib import Path

from common import tracing


def p95(values) -> float | None:
    v = sorted(values)
    return round(v[min(len(v) - 1, int(round(0.95 * (len(v) - 1))))], 1) if v else None


class UsageLedger:
    def __init__(self, path_fn=tracing.trace_file, keep_latencies: int = 2000):
        self.path_fn = path_fn
        self.keep = keep_latencies
        self._lock = threading.Lock()
        self._path: Path | None = None
        self._reset()

    def _reset(self):
        self._offset = 0
        self.cost_by_day = defaultdict(float)         # (team, 'YYYY-MM-DD') -> USD
        self.cost_total = defaultdict(float)          # team -> USD
        self.llm_calls = defaultdict(int)             # team -> model calls
        self.requests = defaultdict(int)              # team -> platform requests
        self.limited = defaultdict(int)               # team -> requests answered 429
        self.by_capability = defaultdict(float)       # (team, capability) -> USD
        self.latencies = defaultdict(lambda: deque(maxlen=self.keep))   # team -> request ms

    def refresh(self) -> None:
        """Read the lines added to the trace file since the last call."""
        path = self.path_fn()
        with self._lock:
            if path != self._path:
                self._reset()
                self._path = path
            if not path.exists():
                return
            if path.stat().st_size < self._offset:      # file was deleted and started again
                self._reset()
                self._path = path
            with open(path, "rb") as f:
                f.seek(self._offset)
                data = f.read()
            end = data.rfind(b"\n") + 1                  # only complete lines; the rest is read next time
            self._offset += end
            for line in data[:end].splitlines():
                try:
                    self._add(json.loads(line))
                except (json.JSONDecodeError, UnicodeDecodeError):
                    continue

    def _add(self, r: dict) -> None:
        tags = r.get("tags") or {}
        team = tags.get("team")
        if not team or not tags.get("platform"):     # only calls made through the platform count
            return
        if r.get("kind") == "llm" and r.get("status") == "ok":
            cost = float(r.get("cost_usd") or 0)
            self.cost_by_day[(team, str(r.get("ts", ""))[:10])] += cost
            self.cost_total[team] += cost
            self.llm_calls[team] += 1
            self.by_capability[(team, tags.get("capability", "?"))] += cost
        elif r.get("kind") == "span" and r.get("name") == "api.request":
            self.requests[team] += 1
            if tags.get("status_code") == 429:
                self.limited[team] += 1
            else:
                self.latencies[team].append(float(r.get("duration_ms") or 0))

    # ------------------------------------------------------------------ queries
    def spent_today(self, team: str) -> float:
        self.refresh()
        return self.cost_by_day.get((team, tracing.now_iso()[:10]), 0.0)

    def summary(self, team: str) -> dict:
        self.refresh()
        caps = {c: round(v, 6) for (t, c), v in self.by_capability.items() if t == team}
        return {"team": team, "cost_today_usd": round(self.cost_by_day.get((team, tracing.now_iso()[:10]), 0.0), 6),
                "cost_total_usd": round(self.cost_total.get(team, 0.0), 6), "model_calls": self.llm_calls.get(team, 0),
                "requests": self.requests.get(team, 0), "rate_or_budget_429": self.limited.get(team, 0),
                "p95_ms": p95(self.latencies.get(team, [])), "cost_by_capability_usd": caps}

    def teams(self) -> list[str]:
        self.refresh()
        return sorted((set(self.cost_total) | set(self.requests)) - {"anonymous"})
