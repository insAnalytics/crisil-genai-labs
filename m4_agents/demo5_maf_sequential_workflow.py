"""MODULE 4 - Demo 5: the memo pipeline as a Microsoft Agent Framework workflow.

Demo 4 wrote the workflow engine by hand. MAF provides the same building blocks:
  - SequentialBuilder: agents run in order and share the conversation
  - checkpoint storage: the workflow state is saved after each step (durable execution)
  - (also available: ConcurrentBuilder, GroupChatBuilder, HandoffBuilder, MagenticBuilder)

Run:  python m4_agents/demo5_maf_sequential_workflow.py
"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent_framework import Agent, FileCheckpointStorage
from agent_framework.orchestrations import SequentialBuilder

from common.config import get_settings
from m4_agents.maf_common import chat_client, company_graph, credit_ratios, search_filings

COMPANY = "Nirmaan Highways Limited"


async def main():
    client = chat_client()
    researcher = Agent(client, name="researcher", tools=[search_filings, company_graph],
                       instructions="Collect cited facts (bullets with [doc p.N]) about the company in the request: "
                                    "business, debt, guarantees, rating drivers.")
    analyst = Agent(client, name="analyst", tools=[credit_ratios],
                    instructions="Call credit_ratios for FY2025 and FY2026 and explain the trend in 3 bullets. "
                                 "Use the computed values exactly.")
    writer = Agent(client, name="writer",
                   instructions="Write a one-page credit memo draft in Markdown from the conversation so far. "
                                "Keep citations. Do not recommend a rating.")

    storage_dir = get_settings().runs_dir / "maf_checkpoints"
    storage_dir.mkdir(parents=True, exist_ok=True)
    workflow = SequentialBuilder(participants=[researcher, analyst, writer],
                                 checkpoint_storage=FileCheckpointStorage(str(storage_dir)),
                                 intermediate_output_from="all").build()   # show every agent's turn

    print(f"\nRunning researcher -> analyst -> writer for {COMPANY} ...")
    result = await workflow.run(f"Prepare a credit memo draft for {COMPANY}.")
    for response in result.get_intermediate_outputs() + result.get_outputs():
        for m in getattr(response, "messages", []):
            if m.text:
                print(f"\n===== {m.author_name or m.role} =====\n{m.text}")
    print(f"\nCheckpoints saved in {storage_dir} ({len(list(storage_dir.glob('*')))} files).")
    print("Compare with demo 4: same idea, less code; demo 4 shows what the framework does for you.")


if __name__ == "__main__":
    asyncio.run(main())
