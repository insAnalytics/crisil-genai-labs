"""MODULE 2 - Demo 1: one model call, taken apart.

Shows: messages and roles, tokens and cost, reasoning tokens, temperature vs reasoning effort,
streaming (time to first token), and how much the system prompt changes the answer.

gpt-5-mini is a REASONING model: before answering it "thinks" in hidden reasoning tokens. You do not see
them, but you pay for them as output tokens. It accepts only temperature 1, so the knob you turn instead
is reasoning_effort (minimal, low, medium, high). The gateway sets both for you (common/gateway_config.json).

Run:  python m2_models/demo1_first_call_and_tokens.py
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from common.llm import get_gateway

gw = get_gateway()
s = gw.settings
QUESTION = "In two sentences, what are the main credit risks for an Indian steel producer expanding capacity with debt?"

print("\nSTEP 1 - A single call. Look at what comes back besides the text.")
resp = gw.chat([{"role": "user", "content": QUESTION}], task="default")
u = resp.usage
print("Reply      :", resp.choices[0].message.content)
print("Model      :", resp.model, "| finish_reason:", resp.choices[0].finish_reason)
print(f"Tokens     : {u.prompt_tokens} in + {u.completion_tokens} out = {u.total_tokens}")
if gw.last.get("reasoning_tokens"):
    print(f"             of the {u.completion_tokens} output tokens, {gw.last['reasoning_tokens']} were hidden reasoning "
          "(billed as output, never shown)")
cost = gw.last["cost_usd"]
print(f"Cost       : ${cost:.6f}  (about Rs {cost * s.usd_to_inr:.4f}); per 1,000 such calls: Rs {cost * s.usd_to_inr * 1000:.2f}")

ONE_WORD = "Give one word that best describes steel sector credit risk today."
if gw.endpoints["primary"].reasoning:
    print("\nSTEP 2a - Temperature is fixed at 1 for gpt-5-mini. Same prompt three times:")
    for _ in range(3):
        print("   ->", gw.text(ONE_WORD, task="classification", max_tokens=10, cache=False).strip())  # no cache: real calls
    print("  The words may differ: temperature 1 means some variety. You get consistency in other ways:")
    print("  a schema with allowed values (Demo 2.2), clear instructions, a cache for repeats (Module 7),")
    print("  and evaluation on a golden set (Module 5). That is how real systems handle it anyway.")

    print("\nSTEP 2b - Reasoning effort: how long the model thinks before it answers.")
    SUM = ("Aranya's EBITDA is Rs 1,090 crore, finance costs Rs 410 crore, total debt Rs 4,450 crore and cash "
           "Rs 310 crore. Give net debt/EBITDA and interest cover to two decimals, one line each.")
    for effort in ("minimal", "low", "high"):
        gw.settings.reasoning_effort = effort            # same as AZURE_OPENAI_REASONING_EFFORT in .env
        t0 = time.perf_counter()
        txt = gw.text(SUM, task="default", max_tokens=120)
        print(f"  {effort:8s} reasoning tokens={gw.last.get('reasoning_tokens', 0):5d}  "
              f"time={time.perf_counter() - t0:5.2f}s  cost=${gw.last['cost_usd']:.5f}  -> {' | '.join(txt.strip().splitlines())[:120]}")
    gw.settings.reasoning_effort = ""                    # back to the per-task values in gateway_config.json
    print("  Expected: 3.80x and 2.66x. Did 'minimal' get both right? (In our test run it wrote 3.75.)")
    print("  More effort = more hidden tokens, more time, more cost. Use 'minimal' for copying facts out of a")
    print("  text, 'low' or higher when the model must calculate or reason. Decide with a golden set (Module 5).")
else:
    print("\nSTEP 2 - Temperature. Same prompt three times at 0.0, then at 1.0.")
    for temp in (0.0, 1.0):
        print(f"\n  temperature={temp}")
        for _ in range(3):
            print("   ->", gw.text(ONE_WORD, temperature=temp, max_tokens=5).strip())
    print("  Lesson: use 0 for extraction, classification and evaluation; a little higher for drafting.")

print("\nSTEP 3 - Streaming: the user sees words sooner, total time is similar.")
t0 = time.perf_counter()
first = None
endpoint = gw.endpoints["primary"]
stream = endpoint.client.chat.completions.create(
    model=endpoint.chat_deployment, stream=True, stream_options={"include_usage": True},
    messages=[{"role": "user", "content": QUESTION}],
    **gw.sampling(endpoint, "default", max_tokens=150))   # right parameters for this model (see the gateway)
print("  ", end="")
for chunk in stream:
    if chunk.choices and chunk.choices[0].delta.content:
        if first is None:
            first = time.perf_counter() - t0
        print(chunk.choices[0].delta.content, end="", flush=True)
total = time.perf_counter() - t0
print(f"\n  time to first token: {first or 0:.2f}s | total: {total:.2f}s")
print("  (This call bypassed the gateway on purpose, to show the raw SDK. It is not in runs/traces.jsonl,")
print("   but Azure still counts it: you will see it in the portal metrics. That is why a gateway matters.)")

print("\nSTEP 4 - The system prompt sets behaviour.")
systems = {
    "generic": "You are a helpful assistant.",
    "analyst": ("You are a credit analyst at a rating agency. Be factual and brief. "
                "Never invent figures. If you lack company-specific data, say what data you would need."),
}
q = "Is Aranya Steel & Power a good credit?"
for name, system in systems.items():
    print(f"\n  [{name}]")
    print("  ", gw.text(q, system=system, max_tokens=150).replace("\n", "\n   "))
print("\n  Lesson: without documents the model can only guess or refuse. Module 3 adds the documents.")
