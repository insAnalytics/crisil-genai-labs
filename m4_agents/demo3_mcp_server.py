"""MODULE 4 - Demo 3a: publish our tools as an MCP server ("filings-search" + "company-graph").

MCP (Model Context Protocol) is a standard way to offer tools to ANY agent or app:
our MAF agent, VS Code Copilot Chat (agent mode), or another team's agent.

This file is the server. You normally do not run it by hand; clients start it:
  - python m4_agents/demo3_mcp_client.py             (Python client + MAF agent)
  - VS Code Copilot: .vscode/mcp.json already points here (see Module 4 guide)

To run it over HTTP instead of stdio (so other machines can call it):
  python m4_agents/demo3_mcp_server.py --http          -> http://127.0.0.1:8001/mcp
"""
import os
import sys
from pathlib import Path

os.environ["LLM_LOG"] = "off"   # stdout carries the MCP protocol: nothing else may print there
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mcp.server.mcpserver import MCPServer

from common import tools as T

server = MCPServer(
    name="crisil-filings",
    version="1.2.0",
    instructions="Search public filings and rating rationales with page citations, calculate credit ratios "
                 "in code, and query the company relationship graph. Read-only.",
)


@server.tool()
def search_filings(query: str, company: str = "") -> list[dict]:
    """Search filings, rating rationales and research notes. Returns passages, each with a [doc p.N] citation."""
    return T.search_documents(query=query, company=company, k=5, role="analyst")


@server.tool()
def get_financials(company: str, year: str = "FY2026") -> dict:
    """Hand-checked financial figures (Rs crore) for a company and fiscal year, e.g. FY2026."""
    return T.get_financials(company, year)


@server.tool()
def compute_credit_ratios(company: str, year: str = "FY2026") -> dict:
    """Net debt/EBITDA, interest coverage, gearing and margins, calculated in code. Formulas included."""
    return T.compute_credit_ratios(company, year)


@server.tool()
def query_company_graph(entity: str, question: str = "relationships") -> dict:
    """Company relationship graph. question: relationships | exposure_if_default | shared_directors."""
    return T.query_company_graph(entity, question)


if __name__ == "__main__":
    if "--http" in sys.argv:
        server.run("streamable-http", host="127.0.0.1", port=8001)
    else:
        server.run("stdio")
