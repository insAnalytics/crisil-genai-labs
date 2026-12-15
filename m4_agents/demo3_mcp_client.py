"""MODULE 4 - Demo 3b: use the MCP server from a plain client and from a MAF agent.

STEP 1  Start the server, list its tools (discovery)
STEP 2  Call a tool directly (no model involved)
STEP 3  Give the whole server to a MAF agent: it discovers and uses the tools itself

Run:  python m4_agents/demo3_mcp_client.py
"""
import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

SERVER = str(ROOT / "m4_agents" / "demo3_mcp_server.py")


async def raw_client():
    params = StdioServerParameters(command=sys.executable, args=[SERVER], cwd=str(ROOT))
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            print("\nSTEP 1 - Tools offered by the server:")
            for t in (await session.list_tools()).tools:
                print(f"  {t.name:24s} {t.description[:80]}")
            print("\nSTEP 2 - Call compute_credit_ratios directly:")
            result = await session.call_tool("compute_credit_ratios", {"company": "Nirmaan Highways", "year": "FY2026"})
            text = result.content[0].text if result.content else str(result)
            print("  " + json.dumps(json.loads(text), indent=1)[:500].replace("\n", "\n  "))


async def maf_agent():
    from agent_framework import Agent, MCPStdioTool

    from m4_agents.maf_common import chat_client
    print("\nSTEP 3 - A MAF agent that only knows the MCP server's address:")
    async with MCPStdioTool(name="crisil-filings", command=sys.executable, args=[SERVER]) as mcp_tools:
        agent = Agent(chat_client(), name="MCPResearcher", tools=mcp_tools,
                      instructions="Answer credit questions using the crisil-filings tools. Cite sources.")
        r = await agent.run("Compare the leverage of Aranya Steel and Nirmaan Highways in FY2026 using ratios.")
        print(r.text)


if __name__ == "__main__":
    asyncio.run(raw_client())
    asyncio.run(maf_agent())
    print("\nNext: open VS Code Copilot Chat in Agent mode, enable the 'crisil-filings' MCP server")
    print("(.vscode/mcp.json) and ask: 'Using crisil-filings, what guarantees has Aranya Steel given?'")
