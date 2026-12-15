"""A minimal agent harness, written out in full so you can see what agent frameworks do for you.

An agent = a model + tools + a loop:
    ask the model -> it asks for a tool -> run the tool -> give it the result -> ask again
    ... until it answers, or we hit the step limit.

The harness, not the model, is responsible for: the step limit, tool errors, which tools are
offered (least privilege), checking every call against policy, and recording the trajectory.
"""
import json
import time

from common.llm import get_gateway
from common.tools import READ_ONLY_TOOLS, run_tool, schemas
from common.tracing import span, write

SYSTEM = """You are a credit research agent supporting analysts.
- Use the tools to find facts. Never invent figures.
- Ratios must come from compute_credit_ratios, never from your own arithmetic.
- Cite document passages as they appear in tool results, e.g. [aranya_annual_report_fy26 p.2].
- If a tool fails, try another way or explain what you could not get.
- You draft and explain. You never make or publish rating decisions."""


def run_agent(task: str, tools: list[str] = READ_ONLY_TOOLS, max_steps: int = 6, system: str = SYSTEM,
              guard=None, fail_tools: set[str] | None = None, verbose: bool = True) -> dict:
    """Run the loop. Returns {'answer', 'steps', 'tool_calls', 'stopped_reason'}.

    guard(name, args) -> (allowed: bool, reason: str)   optional policy check (Module 6)
    fail_tools = {"search_documents"}                     make a tool fail, to test recovery
    """
    gw = get_gateway()
    messages = [{"role": "system", "content": system}, {"role": "user", "content": task}]
    tool_calls_log = []
    with span("agent.run", task=task[:200], tools=tools):
        for step in range(1, max_steps + 1):
            resp = gw.chat(messages, task="agent", tools=schemas(tools))
            msg = resp.choices[0].message
            if not msg.tool_calls:
                if verbose:
                    print(f"  step {step}: FINAL ANSWER")
                return {"answer": msg.content or "", "steps": step, "tool_calls": tool_calls_log,
                        "stopped_reason": "answered"}
            messages.append(msg.model_dump(exclude_none=True))
            for tc in msg.tool_calls:
                name, raw_args = tc.function.name, tc.function.arguments
                t0 = time.perf_counter()
                if fail_tools and name in fail_tools:
                    result, status = json.dumps({"error": f"{name} is temporarily unavailable (injected failure)"}), "injected_failure"
                elif guard and not (decision := guard(name, raw_args))[0]:
                    result, status = json.dumps({"error": f"blocked by policy: {decision[1]}"}), "blocked"
                elif name not in tools:
                    result, status = json.dumps({"error": f"tool {name} is not available to this agent"}), "not_offered"
                else:
                    result = run_tool(name, raw_args)
                    status = "error" if result.startswith('{"error"') else "ok"
                ms = round((time.perf_counter() - t0) * 1000)
                tool_calls_log.append({"step": step, "tool": name, "args": raw_args, "status": status})
                write({"kind": "tool", "tool": name, "args": raw_args, "status": status, "latency_ms": ms})
                if verbose:
                    print(f"  step {step}: TOOL {name}({raw_args}) -> {status}, {len(result)} chars")
                messages.append({"role": "tool", "tool_call_id": tc.id, "content": result})
    return {"answer": "Stopped: step limit reached before an answer.", "steps": max_steps,
            "tool_calls": tool_calls_log, "stopped_reason": "max_steps"}
