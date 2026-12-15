"""MODULE 4 - Demo 2: the same agent with Microsoft Agent Framework (MAF).

Compare with demo 1: the loop, tool-schema generation and message history are now done by MAF.
A session keeps memory across turns (short-term memory).

Run:  python m4_agents/demo2_maf_agent.py
"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent_framework import Agent

from m4_agents.harness import SYSTEM
from m4_agents.maf_common import chat_client, company_graph, credit_ratios, search_filings, usage_line


async def main():
    agent = Agent(chat_client(), instructions=SYSTEM, name="CreditResearcher",
                  tools=[search_filings, credit_ratios, company_graph])

    print("\nSTEP 1 - One question, tools chosen by the agent")
    r = await agent.run("What are Aranya Steel & Power's FY2026 net debt to EBITDA and interest coverage?")
    print(r.text)
    print(usage_line(r))

    print("\nSTEP 2 - A session remembers earlier turns (in the second question, 'it' refers back)")
    session = agent.create_session()
    for q in ["Which company has Aranya Steel guaranteed debt for, and how much?",
              "Is it commissioned yet, and what happens to Aranya if it defaults?"]:
        print(f"\nUSER: {q}")
        r = await agent.run(q, session=session)
        print("AGENT:", r.text)

    print("\nSTEP 3 - Streaming the answer as it is generated")
    async for update in agent.run("In two sentences, summarise Nirmaan Highways' credit profile.", stream=True):
        if update.text:
            print(update.text, end="", flush=True)
    print("\n\nNote: MAF calls go straight to Azure, not through our gateway, so they are not in runs/traces.jsonl.")
    print("They do appear in the Azure portal metrics. On Crisil's tenant, enable MAF's OpenTelemetry export instead.")


if __name__ == "__main__":
    asyncio.run(main())
