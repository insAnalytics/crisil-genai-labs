"""MODULE 4 - Demo 6: Corporate Monitoring & Early Warning agent (Use case 4).

Each run:
  1. reads announcements it has not seen before (state kept in runs/ewa_state.json)
  2. the model classifies each one: category, severity, credit impact (structured output)
  3. the company graph finds who else is affected (a subsidiary's problem reaches its guarantor)
  4. code, not the model, applies the escalation rules (see ESCALATION below)
  5. alerts go to runs/alerts.jsonl; escalations also go to the (simulated) outbox and wait for an
     analyst to acknowledge them
  6. a digest is written to runs/early_warning_digest.md

Run:  python m4_agents/demo6_early_warning_agent.py            (process new items)
      python m4_agents/demo6_early_warning_agent.py --reset    (forget state, process everything again)
      python m4_agents/demo6_early_warning_agent.py --ack <alert_id>
      python m4_agents/demo6_early_warning_agent.py --feed data/feeds/public_announcements.jsonl
                (read another feed file in the same format, e.g. real RBI/SEBI items written by
                 tools/public_data/fetch_regulator_feeds.py; the default is data/feeds/announcements.jsonl)

Feed items may carry "scope": "market" (a regulator's circular or press release that names no borrower we
monitor). Those are classified and logged, but they skip the graph lookup, the source rule and the cumulative
points, which only make sense for a monitored company.
"""
import argparse
import json
import sys
import uuid
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Literal

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pydantic import BaseModel, Field

from common import kg
from common.config import get_settings
from common.llm import get_gateway
from common.tools import get_announcements, send_alert
from common.tracing import span

S = get_settings()
STATE = S.runs_dir / "ewa_state.json"
ALERTS = S.runs_dir / "alerts.jsonl"
DIGEST = S.runs_dir / "early_warning_digest.md"

# Escalation policy: written in code so it is reviewable, testable and identical every run.
ESCALATION = {
    "severity_levels": ["high", "critical"],
    "always_escalate_categories": ["auditor_or_management_change", "promoter_pledge", "debt_servicing"],
    "always_escalate_sources": ["regulator_order"],   # an enforcement order (SEBI, RBI) on a monitored company
    "cumulative_points": {"low": 0, "medium": 1, "high": 3, "critical": 5},
    "cumulative_threshold": 6,          # several medium/high events on one company -> escalate
}


class Assessment(BaseModel):
    category: Literal["financial_results", "auditor_or_management_change", "promoter_pledge", "project_delay",
                      "operational_disruption", "debt_servicing", "rating_or_regulatory", "fund_raising",
                      "business_win", "routine"]
    severity: Literal["low", "medium", "high", "critical"]
    credit_impact: str = Field(description="One sentence: why this matters (or not) for credit quality")


def classify(item: dict) -> Assessment:
    a, _ = get_gateway().parse([
        {"role": "system", "content": "You are an early-warning analyst at a rating agency. Classify the announcement. "
                                      "Severity: critical = possible default or fraud signal; high = likely to weaken credit "
                                      "metrics or governance; medium = worth watching; low = routine or positive."},
        {"role": "user", "content": f"Company: {item['company']}\nDate: {item['date']}\nSource: {item['source']}\n"
                                    f"Headline: {item['headline']}\nText: {item['text']}"}], Assessment, task="classification")
    return a


def is_monitored(item: dict) -> bool:
    """False for market-wide items (scope 'market'): no borrower of ours is named."""
    return item.get("scope", "company") == "company"


def should_escalate(item: dict, category: str, severity: str) -> bool:
    """The escalation rules for one item (the cumulative rule is applied per company in main())."""
    return (severity in ESCALATION["severity_levels"]
            or category in ESCALATION["always_escalate_categories"]
            or (is_monitored(item) and item["source"] in ESCALATION["always_escalate_sources"]))


# Which company graph the alerts use. Default: the reviewed reference graph. The graph extracted by the model in
# Module 3 (Demo 3.4) still has errors (Module 5, Demo 3 scores them); alerts should only use a graph that passed
# that check. --graph extracted shows what happens when they do not.
GRAPH = "reference"


def affected_entities(company: str) -> list[str]:
    G, _ = kg.load_graph(prefer=GRAPH)
    node = kg.find_node(G, company)
    if not node:
        return []
    return [f"{x['entity']} ({x['role']}, hop {x['hop']})" for x in kg.exposure_if_default(G, node, max_hops=2)
            if x["role"] != "sister company (common shareholder)" or x["hop"] <= 2]


REQUIRED_FIELDS = ("id", "date", "company", "source", "headline", "text")


def read_feed(path: str | None) -> list[dict]:
    """The default feed through the agent tool, or another JSONL file in the same format (--feed)."""
    if not path:
        return get_announcements()
    p = Path(path)
    if not p.is_absolute() and not p.exists():
        p = S.data_dir.parent / path                      # relative to the crisil-genai-labs folder
    if not p.exists():
        sys.exit(f"Feed file not found: {path}")
    items = [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]
    bad = [i.get("id", "?") for i in items if any(k not in i for k in REQUIRED_FIELDS)]
    if bad:
        sys.exit(f"{p.name}: items {bad[:5]} lack one of the fields {REQUIRED_FIELDS}")
    print(f"Feed: {p}")
    return sorted(items, key=lambda i: i["date"])


def main(reset=False, feed=None):
    print(f"Company graph for 'also affects': {kg.load_graph(prefer=GRAPH)[1]}")
    state = {"seen": []} if reset or not STATE.exists() else json.loads(STATE.read_text(encoding="utf-8"))
    new = [a for a in read_feed(feed) if a["id"] not in state["seen"]]
    print(f"\n{len(new)} new announcement(s) to process.")
    points = defaultdict(int)
    alerts = []
    with span("early_warning.run", tags={"feature": "early-warning"}):
        for item in new:
            a = classify(item)
            monitored = is_monitored(item)
            affected = affected_entities(item["company"]) if monitored else []
            if monitored:
                points[item["company"]] += ESCALATION["cumulative_points"][a.severity]
            escalate = should_escalate(item, a.category, a.severity)
            alert = {"alert_id": uuid.uuid4().hex[:6], "announcement": item["id"], "date": item["date"],
                     "company": item["company"], "source": item["source"], "headline": item["headline"],
                     **a.model_dump(),
                     "also_affects": affected, "escalated": escalate,
                     "status": "awaiting_ack" if escalate else "logged",
                     "created": datetime.now().isoformat(timespec="seconds")}
            alerts.append(alert)
            flag = "ESCALATE" if escalate else "log"
            print(f"  {item['date']} {item['company'][:30]:30s} {a.category:28s} {a.severity:8s} {flag}")
            if affected:
                print(f"      also affects: {'; '.join(affected[:4])}")
            state["seen"].append(item["id"])

        for company, pts in points.items():
            if pts >= ESCALATION["cumulative_threshold"]:
                alerts.append({"alert_id": uuid.uuid4().hex[:6], "announcement": "cumulative", "date": datetime.now().date().isoformat(),
                               "company": company, "headline": f"Cumulative signal: {pts} risk points this period",
                               "category": "cumulative", "severity": "high", "credit_impact": "Several adverse events together",
                               "also_affects": affected_entities(company), "escalated": True, "status": "awaiting_ack",
                               "created": datetime.now().isoformat(timespec="seconds")})
                print(f"  CUMULATIVE: {company} reached {pts} points (threshold {ESCALATION['cumulative_threshold']}) -> ESCALATE")

        for al in alerts:
            if al["escalated"]:
                send_alert("credit-monitoring-desk", f"[EWS] {al['company']}: {al['headline']}",
                           f"{al['credit_impact']} Also affects: {al['also_affects']}. Acknowledge: --ack {al['alert_id']}")
    with open(ALERTS, "a", encoding="utf-8") as f:
        for al in alerts:
            f.write(json.dumps(al, ensure_ascii=False) + "\n")
    STATE.write_text(json.dumps(state), encoding="utf-8")
    write_digest()


def load_alerts():
    if not ALERTS.exists():
        return []
    return [json.loads(x) for x in ALERTS.read_text(encoding="utf-8").splitlines() if x.strip()]


def write_digest():
    alerts = load_alerts()
    lines = ["# Early warning digest", "", f"Generated {datetime.now():%d %b %Y %H:%M}", "",
             "| Alert | Date | Company | Event | Severity | Status | Also affects |", "|---|---|---|---|---|---|---|"]
    for al in sorted(alerts, key=lambda x: (not x["escalated"], x["date"])):
        lines.append(f"| {al['alert_id']} | {al['date']} | {al['company']} | {al['headline']} | {al['severity']} | "
                     f"{al['status']} | {', '.join(al['also_affects'][:3])} |")
    DIGEST.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\nDigest: {DIGEST}\nAlerts: {ALERTS}\nOutbox (simulated emails): {S.runs_dir / 'outbox.jsonl'}")


def acknowledge(alert_id):
    alerts = load_alerts()
    for al in alerts:
        if al["alert_id"] == alert_id:
            al["status"] = f"acknowledged by {S.user} at {datetime.now():%Y-%m-%d %H:%M}"
    ALERTS.write_text("".join(json.dumps(a, ensure_ascii=False) + "\n" for a in alerts), encoding="utf-8")
    write_digest()


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--reset", action="store_true")
    p.add_argument("--ack")
    p.add_argument("--feed", help="another feed file in the same JSONL format (default: data/feeds/announcements.jsonl)")
    p.add_argument("--graph", choices=["reference", "extracted"], default="reference",
                   help="company graph for 'also affects': the reviewed reference graph (default) or the one Demo 3.4 "
                        "extracted (indexes/graph.json, unreviewed)")
    a = p.parse_args()
    GRAPH = a.graph
    if a.ack:
        acknowledge(a.ack)
    else:
        if a.reset:
            for f in (ALERTS, STATE):
                f.unlink(missing_ok=True)
        main(reset=a.reset, feed=a.feed)
