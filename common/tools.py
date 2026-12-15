"""Tools that agents may call. Each tool is a normal Python function plus a JSON schema.

The same functions are used by:
  - the hand-written agent loop (Module 4, demo 1)
  - Microsoft Agent Framework agents (Module 4, demos 2 and 5)
  - the MCP server, so VS Code Copilot or any MCP client can call them (Module 4, demo 3)
  - the policy layer that decides who may call what (Module 6, demo 3)
"""
import json

from . import kg
from .config import get_settings
from .ratios import FORMULAS, credit_ratios, load_financials, match_company, normalise_year


# ----------------------------------------------------------------------------- read-only tools
def search_documents(query: str, company: str = "", k: int = 5, role: str = "analyst") -> list[dict]:
    """Search filings, rating rationales and research notes. Returns passages with their citation."""
    from .rag import get_index
    filters = {"company": match_company(company)} if company and match_company(company) else None
    hits = get_index().search(query, k=k, mode="hybrid", role=role, filters=filters)
    return [{"cite": f"[{h['chunk'].doc_id} p.{h['chunk'].page}]", "text": h["chunk"].text} for h in hits]


def get_financials(company: str, year: str = "FY2026") -> dict:
    """Return hand-checked financial figures (Rs crore) for a company and fiscal year."""
    name = match_company(company)
    if not name:
        return {"error": f"Unknown company '{company}'. Known: {list(load_financials())}"}
    years = load_financials()[name]
    y = normalise_year(year)
    if y not in years:
        return {"error": f"No data for {y}. Available years: {list(years)}"}
    return {"company": name, "year": y, "unit": "Rs crore", **years[y]}


def compute_credit_ratios(company: str, year: str = "FY2026") -> dict:
    """Calculate leverage and coverage ratios IN CODE from the hand-checked figures."""
    f = get_financials(company, year)
    if "error" in f:
        return f
    ratios = credit_ratios(f)
    return {"company": f["company"], "year": f["year"], "ratios": ratios,
            "formulas": {k: FORMULAS[k] for k in ratios if k in FORMULAS}}


def query_company_graph(entity: str, question: str = "relationships") -> dict:
    """Ask the company relationship graph. question = 'relationships', 'exposure_if_default' or 'shared_directors'."""
    G, source = kg.load_graph()
    node = kg.find_node(G, entity)
    if not node:
        return {"error": f"'{entity}' is not in the graph."}
    if question == "exposure_if_default":
        result = kg.exposure_if_default(G, node)
    elif question == "shared_directors":
        result = kg.shared_directors(G, node)
    else:
        result = kg.describe(G, node)
    return {"entity": node, "question": question, "graph": source, "result": result}


def get_announcements(company: str = "", since: str = "") -> list[dict]:
    """Return exchange filings, press releases and news items, newest last. since = 'YYYY-MM-DD'."""
    path = get_settings().data_dir / "feeds" / "announcements.jsonl"
    items = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if company:
        G, _ = kg.load_graph()
        target = kg.find_node(G, company) or company
        items = [a for a in items if (kg.find_node(G, a["company"]) or a["company"]) == target]
    if since:
        items = [a for a in items if a["date"] >= since]
    return items


# ----------------------------------------------------------------------------- tools with side effects
# These exist so Module 6 can show least privilege and approvals. They never touch a real system.
def send_alert(recipient: str, subject: str, body: str) -> dict:
    """Send an alert to an analyst (simulated: written to runs/outbox.jsonl)."""
    rec = {"to": recipient, "subject": subject, "body": body}
    with open(get_settings().runs_dir / "outbox.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(rec) + "\n")
    return {"status": "sent (simulated)", **rec}


def publish_rating(company: str, rating: str) -> dict:
    """Publish a credit rating. Agents must NEVER be allowed to call this (see Module 6 policy)."""
    return {"status": "this call should have been blocked by policy", "company": company, "rating": rating}


# ----------------------------------------------------------------------------- schemas for function calling
def _schema(name, description, properties, required):
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": properties, "required": required, "additionalProperties": False}}}


TOOL_SCHEMAS = {
    "search_documents": _schema(
        "search_documents", search_documents.__doc__,
        {"query": {"type": "string", "description": "What to look for"},
         "company": {"type": "string", "description": "Optional company name to restrict the search"},
         "k": {"type": "integer", "description": "Number of passages (default 5)"}},
        ["query"]),
    "get_financials": _schema(
        "get_financials", get_financials.__doc__,
        {"company": {"type": "string"}, "year": {"type": "string", "description": "e.g. FY2026"}},
        ["company"]),
    "compute_credit_ratios": _schema(
        "compute_credit_ratios", compute_credit_ratios.__doc__,
        {"company": {"type": "string"}, "year": {"type": "string", "description": "e.g. FY2026"}},
        ["company"]),
    "query_company_graph": _schema(
        "query_company_graph", query_company_graph.__doc__,
        {"entity": {"type": "string"},
         "question": {"type": "string", "enum": ["relationships", "exposure_if_default", "shared_directors"]}},
        ["entity", "question"]),
    "get_announcements": _schema(
        "get_announcements", get_announcements.__doc__,
        {"company": {"type": "string"}, "since": {"type": "string", "description": "YYYY-MM-DD"}},
        []),
    "send_alert": _schema(
        "send_alert", send_alert.__doc__,
        {"recipient": {"type": "string"}, "subject": {"type": "string"}, "body": {"type": "string"}},
        ["recipient", "subject", "body"]),
    "publish_rating": _schema(
        "publish_rating", publish_rating.__doc__,
        {"company": {"type": "string"}, "rating": {"type": "string"}},
        ["company", "rating"]),
}

FUNCTIONS = {
    "search_documents": search_documents,
    "get_financials": get_financials,
    "compute_credit_ratios": compute_credit_ratios,
    "query_company_graph": query_company_graph,
    "get_announcements": get_announcements,
    "send_alert": send_alert,
    "publish_rating": publish_rating,
}

READ_ONLY_TOOLS = ["search_documents", "get_financials", "compute_credit_ratios",
                   "query_company_graph", "get_announcements"]


def schemas(names: list[str]) -> list[dict]:
    return [TOOL_SCHEMAS[n] for n in names]


def run_tool(name: str, arguments: dict | str) -> str:
    """Run a tool and always return a string (errors are returned, not raised, so the agent can recover)."""
    try:
        args = json.loads(arguments) if isinstance(arguments, str) else (arguments or {})
        if name not in FUNCTIONS:
            return json.dumps({"error": f"unknown tool {name}"})
        result = FUNCTIONS[name](**args)
        return json.dumps(result, ensure_ascii=False, default=str)[:6000]
    except Exception as e:
        return json.dumps({"error": f"{type(e).__name__}: {e}"})
