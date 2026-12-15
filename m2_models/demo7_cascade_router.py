"""MODULE 2 - Demo 7: a cascade router with a cost cap (cheap first, validate, re-ask, escalate, fall back).

Most traffic does not need the most expensive setting. A cascade sends every request to the CHEAPEST tier first,
checks the answer in code, and pays for a stronger tier only when the check fails:

    1. classify the request with rules           (extraction / reasoning / classification)
    2. call the cheapest tier                     (gpt-5-mini, reasoning_effort=minimal)
    3. validate the answer with Pydantic          (shape from the schema, meaning from validators)
    4. invalid? re-ask ONCE with the error text   (same tier: the cheapest fix)
    5. still invalid? escalate one tier           (effort low, then high; or a second deployment, --strong-deployment)
    6. endpoint down or timed out? the gateway falls back to the next endpoint (routing is not fallback)
    7. stop when the answer is valid, when the next tier would break the per-request COST CAP, after
       --max-escalations, or after the time budget: then the request goes to a person, never downstream unchecked

Tiers in the lab: one deployment, so the reasoning effort is the tier (minimal < low < high). On Crisil's tenant the
tiers are real deployments behind the CRISIL AI Gateway (for example a nano, a mini and a full model): add them with
--strong-deployment or as routes in common/gateway_config.json. The router code does not change.

The batch: 8 requests on our fictional filings, each with a hand-checked answer key, so the run reports accuracy
as well as cost. Every hop is logged to runs/cascade_log.jsonl (and, as always, to runs/traces.jsonl).

Run:  python m2_models/demo7_cascade_router.py                  (about 15-25 model calls, under USD 0.05, 1-2 min)
      python m2_models/demo7_cascade_router.py --show-escalation  (plant a slip in R7: watch re-ask + escalation)
      python m2_models/demo7_cascade_router.py --force-timeout  (the primary endpoint times out: watch the fallback)
      python m2_models/demo7_cascade_router.py --cap-rs 0.15    (a tight cost cap: some requests go to a person)
      python m2_models/demo7_cascade_router.py --no-baseline    (skip the 'always high' comparison run; estimate it)
      python m2_models/demo7_cascade_router.py --strong-deployment gpt-5   (Crisil tenant: a stronger top tier)
"""
import argparse
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pydantic import BaseModel, Field, ValidationError, ValidationInfo, field_validator, model_validator

from openai import BadRequestError

from common.llm import AllEndpointsFailed, ContentFilterError, Endpoint, get_gateway
from common.tracing import span

p = argparse.ArgumentParser()
p.add_argument("--cap-rs", type=float, default=1.00, help="cost cap per request in rupees (default 1.00)")
p.add_argument("--max-escalations", type=int, default=2, help="how many times one request may move up a tier")
p.add_argument("--time-budget-s", type=float, default=90, help="stop escalating after this many seconds per request")
p.add_argument("--force-timeout", action="store_true", help="make the primary endpoint time out on every call")
p.add_argument("--strong-deployment", default="", help="a second, stronger chat deployment used as the top tier")
p.add_argument("--no-baseline", action="store_true", help="estimate the 'always high' cost instead of running it")
p.add_argument("--show-escalation", action="store_true",
               help="plant a slip in R7's cheap-tier answers, so a re-ask and an escalation always show in class")
p.add_argument("--only", default="", help="comma-separated request ids to run, e.g. R1,R7")
args = p.parse_args()

gw = get_gateway()
s = gw.settings
INR = s.usd_to_inr
MD = s.data_dir / "source_md"
LOG = s.runs_dir / "cascade_log.jsonl"
s.log_calls = False          # the router prints its own line per hop (the gateway still writes runs/traces.jsonl)


# ====================================================================== 1. schemas = the contract per request type
# As in Demo 2.6: the model fills in a plain *Draft class (its JSON schema goes to Azure as structured output);
# the subclass adds the business rules (validators) and only it goes downstream. If the validators sat on the
# class sent to the SDK, a failed check would raise inside the SDK call and we could not re-ask with the error.
class HeadlineLabel(BaseModel):
    label: Literal["RISK", "NEUTRAL"] = Field(description="RISK if the headline signals credit stress, else NEUTRAL")
    reason: str = Field(description="One short sentence")


class RatingSummaryDraft(BaseModel):
    company: str
    long_term_rating: str = Field(description="The long-term rating exactly as written, e.g. 'DRD AA-' (no outlook)")
    outlook: Literal["Positive", "Stable", "Negative", "Developing"]
    outlook_changed: bool = Field(description="true if the outlook was revised in this rating action")
    strengths: list[str] = Field(description="Exactly three key strengths, short phrases")
    weaknesses: list[str] = Field(description="Exactly three key weaknesses, short phrases")


class RatingSummary(RatingSummaryDraft):
    @field_validator("long_term_rating")
    @classmethod
    def rating_scale(cls, v: str) -> str:
        v = v.split("/")[0].strip()
        if not re.fullmatch(r"DRD (AAA|AA|A|BBB|BB|B|C|D)[+-]?", v):
            raise ValueError(f"long_term_rating must look like 'DRD AA-' (scale AAA..D, optional + or -), got {v!r}")
        return v

    @field_validator("strengths", "weaknesses")
    @classmethod
    def three_items(cls, v: list[str]) -> list[str]:
        if len(v) != 3:
            raise ValueError(f"give exactly 3 items, got {len(v)}")
        return v


class YearFiguresDraft(BaseModel):
    company: str
    year: str = Field(description="Fiscal year written exactly like FY2026")
    revenue: float = Field(description="Revenue from operations, Rs crore")
    ebitda: float = Field(description="EBITDA, Rs crore")
    finance_cost: float = Field(description="Finance cost, Rs crore")
    total_debt: float = Field(description="Total debt, Rs crore")
    cash: float = Field(description="Cash and bank balances, Rs crore")


class YearFigures(YearFiguresDraft):
    @field_validator("year")
    @classmethod
    def fy(cls, v: str) -> str:
        v = v.strip().upper().replace(" ", "")
        if not re.fullmatch(r"FY20\d\d", v):
            raise ValueError(f"year must look like FY2026, got {v!r}")
        return v

    @model_validator(mode="after")
    def plausible(self, info: ValidationInfo):
        if not 0 < self.ebitda < self.revenue:
            raise ValueError(f"EBITDA ({self.ebitda}) must be positive and below revenue ({self.revenue})")
        source = (info.context or {}).get("source", "")
        for f in ("revenue", "ebitda", "total_debt", "cash"):        # every number must appear in the document
            n = getattr(self, f)
            if source and f"{n:,.0f}" not in source and f"{n:.0f}" not in source:
                raise ValueError(f"{f}={n:g} does not appear in the document: copy the figure from the table")
        return self


class RatioDraft(BaseModel):
    net_debt: float = Field(description="total debt minus cash, Rs crore")
    ebitda: float = Field(description="EBITDA used, Rs crore")
    net_debt_to_ebitda: float = Field(description="net_debt / ebitda, 2 decimals")
    answer: float = Field(description="The number the question asks for, 2 decimals (or 1 decimal for Rs crore)")
    calculation: str = Field(description="The formula with the numbers, ending with '= <answer>', "
                                         "e.g. '(4450 - 310) / 1090 = 3.80'")


def check_calculation(calc: str, answer: float) -> None:
    """Re-do every 'expression = number' step in code, and make sure the answer is the result of one of them."""
    text = re.sub(r"(?<=\d),(?=\d{2,3}\b)", "", calc).replace("×", "*").replace("−", "-")
    parts = re.split(r"[=≈]", text)
    results = []
    for left, right in zip(parts, parts[1:]):
        m_res = re.match(r"\s*(?:Rs\.?\s*)?(-?\d*\.?\d+)", right)
        m_expr = re.search(r"[\d.\s+\-*/()]+$", left)
        if not m_res:
            continue
        result = float(m_res.group(1))
        results.append(result)
        expr = m_expr.group(0).strip() if m_expr else ""
        if expr and re.search(r"\d\s*[-+*/]\s*[\d(]", expr):
            try:
                value = eval(expr, {"__builtins__": {}}, {})          # digits and + - * / ( ) only (regex above)
            except Exception:
                continue
            if abs(value - result) > max(0.011, 0.005 * abs(value)):
                raise ValueError(f"the step '{expr} = {m_res.group(1)}' is wrong: {expr} = {value:.2f}. Redo it.")
    if results and not any(abs(r - answer) <= max(0.011, 0.002 * abs(r)) for r in results):
        raise ValueError(f"answer {answer} is not the result of any step in your calculation: "
                         f"end the calculation with '... = {answer}' or fix the answer")


class RatioAnswer(RatioDraft):
    @model_validator(mode="after")
    def arithmetic(self):
        if self.ebitda <= 0:
            raise ValueError("ebitda must be positive")
        expected = round(self.net_debt / self.ebitda, 2)
        if abs(expected - self.net_debt_to_ebitda) > 0.011:
            raise ValueError(f"net_debt_to_ebitda is {self.net_debt_to_ebitda} but net_debt / ebitda = "
                             f"{self.net_debt} / {self.ebitda} = {expected}: redo the division")
        check_calculation(self.calculation, self.answer)
        return self


DRAFT = {RatingSummary: RatingSummaryDraft, YearFigures: YearFiguresDraft, RatioAnswer: RatioDraft}


# ====================================================================== 2. the batch, with answer keys
def doc(name: str) -> str:
    return (MD / name).read_text(encoding="utf-8").replace("---page---", "")


@dataclass
class Request:
    id: str
    prompt: str
    document: str = ""
    key: dict = field(default_factory=dict)        # field -> expected value (numbers compared with a tolerance)


REQUESTS = [
    Request("R1", "Label this exchange headline for a credit analyst: 'Resignation of statutory auditor: the auditor "
                  "has resigned with immediate effect, citing non-receipt of information on related party transactions'.",
            key={"label": "RISK"}),
    Request("R2", "Label this exchange headline for a credit analyst: 'Toll collections across the five BOT projects "
                  "grew 6% year on year in October 2026'.", key={"label": "NEUTRAL"}),
    Request("R3", "Summarise the rating action in this rating rationale.", doc("aranya_rating_rationale_2026.md"),
            key={"long_term_rating": "DRD AA-", "outlook": "Negative", "outlook_changed": True}),
    Request("R4", "Summarise the rating action in this rating rationale.", doc("nirmaan_rating_rationale_2026.md"),
            key={"long_term_rating": "DRD A+", "outlook": "Stable", "outlook_changed": False}),
    Request("R5", "Extract the FY2026 figures from this annual report extract.", doc("aranya_annual_report_fy26.md"),
            key={"revenue": 9880, "ebitda": 1090, "finance_cost": 410, "total_debt": 4450, "cash": 310}),
    Request("R6", "Extract the FY2026 figures from this annual report extract.", doc("nirmaan_annual_report_fy26.md"),
            key={"revenue": 1640, "ebitda": 1050, "finance_cost": 610, "total_debt": 6900, "cash": 610}),
    Request("R7", "Calculate: Aranya's FY2026 total debt is Rs 4,450 crore, cash Rs 310 crore and EBITDA Rs 1,090 crore. "
                  "Keeping net debt unchanged, what EBITDA (Rs crore) would bring net debt/EBITDA down to the 3.5 times "
                  "downgrade trigger? Put that EBITDA in 'answer'.",
            key={"net_debt_to_ebitda": 3.80, "answer": 1182.9}),
    Request("R8", "Calculate: Nirmaan's total debt is Rs 6,900 crore and cash Rs 610 crore (FY2026); in FY2025 they were "
                  "Rs 6,800 crore and Rs 520 crore, and EBITDA was Rs 975 crore. FY2026 EBITDA is Rs 1,050 crore. By how "
                  "many times did net debt/EBITDA fall from FY2025 to FY2026? Report FY2026 in net_debt_to_ebitda and the "
                  "fall in 'answer'.",
            key={"net_debt_to_ebitda": 5.99, "answer": 0.45}),
]
if args.only:
    REQUESTS = [r for r in REQUESTS if r.id in {x.strip().upper() for x in args.only.split(",")}]


# ====================================================================== 3. rules-based classifier = routing strategy 1
def classify(r: Request) -> str:
    """Routing by rules: cheap, explainable, testable. (Other strategies: a classifier model, semantic, cascade.)"""
    if re.match(r"\s*(calculate|compute|how much|by how many)", r.prompt, re.I):
        return "reasoning"
    if len(r.document) > 300:
        return "extraction"
    return "classification"


POLICY = {   # request type -> schema, highest tier allowed
    "classification": {"schema": HeadlineLabel, "max_tier": 1},
    "extraction": {"schema": None, "max_tier": 2},                 # schema chosen by the prompt, below
    "reasoning": {"schema": RatioAnswer, "max_tier": 2},
}


def schema_for(r: Request, kind: str):
    if kind == "extraction":
        return RatingSummary if "rating" in r.prompt.lower() else YearFigures
    return POLICY[kind]["schema"]


# ====================================================================== 4. tiers
TIERS = [  # (name, deployment or None for the default chat deployment, reasoning effort)
    ("t0-minimal", None, "minimal"),
    ("t1-low", None, "low"),
    ("t2-high", None, "high"),
]
if args.strong_deployment:
    TIERS.append((f"t3-{args.strong_deployment}", args.strong_deployment, "low"))
    for kind in POLICY:
        POLICY[kind]["max_tier"] = max(POLICY[kind]["max_tier"], 3) if kind != "classification" else 1
# A pessimistic guess of output tokens (answer + hidden reasoning) per effort, used only for the cost-cap check.
EXPECTED_OUT = {"minimal": 400, "low": 1500, "medium": 2500, "high": 4000}

if s.reasoning_effort:
    print(f"  (AZURE_OPENAI_REASONING_EFFORT={s.reasoning_effort} in .env would force one effort on every tier: "
          "ignored for this demo)")
    s.reasoning_effort = ""
for name, dep, effort in TIERS:   # each tier is a gateway route; the gateway fits the parameters to the model
    gw.config["routes"][f"cascade-{name}"] = {"endpoints": ["primary", "secondary"], "temperature": 0.0,
                                              "max_tokens": 700, "reasoning_effort": effort,
                                              **({"model": dep} if dep else {})}

if args.force_timeout:
    prim = gw.endpoints["primary"]
    if "secondary" not in gw.endpoints:   # as in Demo 2.4: a stand-in secondary pointing at the same resource
        gw.endpoints["secondary"] = Endpoint("secondary", prim.client, prim.chat_deployment, None, url=prim.url,
                                             api_key=prim.api_key, api_version=prim.api_version,
                                             reasoning=prim.reasoning)
        print("  (No secondary endpoint in .env: a stand-in secondary points at the primary resource.)")
    prim.client = prim.client.with_options(timeout=0.01, max_retries=0)     # a real client-side timeout
    print("  --force-timeout: the primary endpoint now times out after 10 ms on every call.")


def price_in_out(dep: str | None) -> tuple[float, float]:
    pr = gw.price(dep or s.chat_deployment)
    return pr["input"] / 1e6, pr["output"] / 1e6


def errors_of(e: ValidationError) -> list[str]:
    return [f"{'.'.join(str(x) for x in err['loc']) or 'record'}: {err['msg']}" for err in e.errors()]


def log(rec: dict):
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, default=str) + "\n")


def messages_for(r: Request) -> list[dict]:
    content = r.prompt + (f"\n\nDOCUMENT:\n{r.document}" if r.document else "")
    return [{"role": "system", "content": "You are a careful credit analyst. Use only the given text and numbers."},
            {"role": "user", "content": content}]


def call_tier(tier: int, schema, messages, r: Request, kind: str) -> dict:
    """One hop: call the tier, validate, return what happened."""
    name, dep, effort = TIERS[tier]
    t0 = time.perf_counter()
    hop = {"request": r.id, "kind": kind, "tier": name, "effort": effort, "status": "", "errors": []}
    try:
        draft, _ = gw.parse(messages, DRAFT.get(schema, schema), task=f"cascade-{name}", tags={"demo": "2.7", "route": name})
        rec = gw.last
        if args.show_escalation and r.id == "R7" and tier == 0:          # a planted slip, for teaching only
            draft.answer = round(draft.answer + 100, 1)
            print(f"    (--show-escalation: added 100 to the {name} answer to simulate a cheap-tier mistake)")
        hop.update(endpoint=rec.get("endpoint"), prompt_tokens=rec.get("prompt_tokens", 0),
                   completion_tokens=rec.get("completion_tokens", 0), reasoning_tokens=rec.get("reasoning_tokens", 0),
                   cost_usd=rec.get("cost_usd", 0.0))
        try:
            obj = schema.model_validate(draft.model_dump(), context={"source": r.document})
            hop.update(status="valid", result=obj.model_dump())
        except ValidationError as e:
            hop.update(status="invalid", errors=errors_of(e), draft=draft.model_dump_json())
    except (ValidationError, ValueError) as e:            # no valid JSON, or a refusal
        hop.update(status="invalid", errors=[f"{type(e).__name__}: {str(e)[:150]}"], cost_usd=gw.last.get("cost_usd", 0.0),
                   prompt_tokens=gw.last.get("prompt_tokens", 0), completion_tokens=gw.last.get("completion_tokens", 0))
    except (AllEndpointsFailed, ContentFilterError, BadRequestError) as e:   # e.g. a 400 'invalid prompt' flag
        hop.update(status="failed", errors=[str(e)[:150]], cost_usd=0.0, prompt_tokens=0, completion_tokens=0)
    hop["latency_s"] = round(time.perf_counter() - t0, 2)
    return hop


def show(hop: dict, label: str):
    rt = f" (reasoning {hop.get('reasoning_tokens', 0)})" if hop.get("reasoning_tokens") else ""
    via = f" via {hop.get('endpoint')}" if hop.get("endpoint") and hop.get("endpoint") != "primary" else ""
    print(f"    {label:9s} {hop['tier']:11s} tokens={hop.get('prompt_tokens', 0)}+{hop.get('completion_tokens', 0)}{rt}"
          f" {hop['latency_s']:5.2f}s ${hop.get('cost_usd', 0):.5f}{via} -> {hop['status'].upper()}")
    for e in hop["errors"][:2]:
        print(f"              {e[:130]}")


def score(result: dict | None, key: dict) -> tuple[int, int]:
    if not result:
        return 0, len(key)
    ok = 0
    for f, want in key.items():
        got = result.get(f)
        if isinstance(want, bool) or isinstance(want, str):
            ok += got == want
        elif got is not None:
            ok += abs(float(got) - want) <= max(0.011, 0.002 * abs(want))
    return ok, len(key)


def route(r: Request) -> dict:
    """The cascade for one request. Returns a summary row."""
    kind = classify(r)
    schema = schema_for(r, kind)
    max_tier = min(POLICY[kind]["max_tier"], len(TIERS) - 1)
    cap_usd = args.cap_rs / INR
    spent, hops, escalations, reasks, t_start = 0.0, [], 0, 0, time.perf_counter()
    tier, final, stop = 0, None, ""
    messages = messages_for(r)
    print(f"\n  {r.id} [{kind} -> {schema.__name__}] {r.prompt[:80]}...")
    while True:
        hop = call_tier(tier, schema, messages, r, kind)
        spent += hop.get("cost_usd", 0.0)
        hops.append(hop)
        show(hop, "call")
        if hop["status"] == "invalid" and reasks == 0 and "draft" in hop:   # 4. re-ask once, same tier
            reasks += 1
            retry_msgs = messages + [{"role": "assistant", "content": hop["draft"]},
                                     {"role": "user", "content": "Your answer failed these checks:\n- " + "\n- ".join(hop["errors"])
                                      + "\nFix only what is wrong and answer again in the same format."}]
            hop = call_tier(tier, schema, retry_msgs, r, kind)
            spent += hop.get("cost_usd", 0.0)
            hops.append(hop)
            show(hop, "re-ask")
        if hop["status"] == "valid":
            final, stop = hop, "valid"
            break
        # 5. escalate, unless a limit says stop
        if tier >= max_tier:
            stop = "top tier for this request type reached"
            break
        if escalations >= args.max_escalations:
            stop = f"max escalations ({args.max_escalations}) reached"
            break
        if time.perf_counter() - t_start > args.time_budget_s:
            stop = f"time budget ({args.time_budget_s:.0f}s) used"
            break
        nxt = TIERS[tier + 1]
        pin, pout = price_in_out(nxt[1])
        estimate = hop.get("prompt_tokens", 1500) * pin + EXPECTED_OUT.get(nxt[2], 3000) * pout
        if spent + estimate > cap_usd:
            stop = (f"cost cap: spent Rs {spent * INR:.3f} + next tier ~Rs {estimate * INR:.3f} > cap Rs {args.cap_rs:.2f}")
            break
        escalations += 1
        tier += 1
        print(f"    escalate  -> {TIERS[tier][0]}")
    answered_by = final["tier"] if final else "person (not answered)"
    if not final:
        print(f"    STOP: {stop}. Send to a person; nothing unvalidated goes downstream.")
    ok, total = score(final["result"] if final else None, r.key)
    row = {"request": r.id, "kind": kind, "answered_by": answered_by, "escalations": escalations, "reasks": reasks,
           "fallbacks": sum(1 for h in hops if h.get("endpoint") == "secondary"), "hops": len(hops),
           "cost_usd": spent, "latency_s": round(time.perf_counter() - t_start, 2), "correct": ok, "fields": total,
           "stop": stop, "prompt_tokens": sum(h.get("prompt_tokens", 0) for h in hops)}
    log({**row, "answer": final["result"] if final else None,
         "hop_detail": [{k: v for k, v in h.items() if k not in ("result", "draft")} for h in hops],
         "ts": time.strftime("%Y-%m-%dT%H:%M:%S")})
    print(f"    answered by {answered_by}; {ok}/{total} key fields correct; Rs {spent * INR:.3f}")
    return row


# ====================================================================== run
print("\nSTEP 1 - The policy: classify with rules, start at the cheapest tier, climb only when the check fails.")
print(f"  tiers: {' < '.join(t[0] for t in TIERS)}   cost cap Rs {args.cap_rs:.2f}/request   "
      f"max escalations {args.max_escalations}   time budget {args.time_budget_s:.0f}s")
for kind, pol in POLICY.items():
    print(f"  {kind:15s} highest tier allowed: {TIERS[min(pol['max_tier'], len(TIERS) - 1)][0]}")

print(f"\nSTEP 2 - Route {len(REQUESTS)} requests through the cascade (every hop is logged to {LOG.name}).")
t_batch = time.perf_counter()
with span("demo.cascade_router", tags={"feature": "m2-cascade", "demo": "2.7"}):
    rows = [route(r) for r in REQUESTS]
batch_s = time.perf_counter() - t_batch

print("\nSTEP 3 - Router metrics (measure the router, not just the model).")
n = len(rows)
share: dict[str, int] = {}
for r in rows:
    share[r["answered_by"]] = share.get(r["answered_by"], 0) + 1
for k, v in share.items():
    print(f"  answered by {k:22s} {v}/{n}  ({100 * v / n:.0f}%)")
esc = sum(1 for r in rows if r["escalations"])
correct, fields = sum(r["correct"] for r in rows), sum(r["fields"] for r in rows)
cost = sum(r["cost_usd"] for r in rows)
lat = sorted(r["latency_s"] for r in rows)
p95 = lat[min(len(lat) - 1, int(round(0.95 * (len(lat) - 1))))]
print(f"  escalation rate        {esc}/{n} ({100 * esc / n:.0f}%)   re-asks {sum(r['reasks'] for r in rows)}   "
      f"endpoint fallbacks {sum(r['fallbacks'] for r in rows)}   model calls {sum(r['hops'] for r in rows)}")
print(f"  key-field accuracy     {correct}/{fields} ({100 * correct / max(fields, 1):.0f}%)")
print(f"  latency per request    p50 {lat[len(lat) // 2]:.1f}s   p95 {p95:.1f}s   batch {batch_s:.0f}s")
print(f"  cost                   ${cost:.4f}  = Rs {cost * INR:.2f} for {n} requests  "
      f"(Rs {cost * INR / n * 1000:.0f} per 1,000 requests)")

print("\nSTEP 4 - Compare with 'always use the high tier'.")
high = len(TIERS) - 1 if not args.strong_deployment else 2
if args.no_baseline:
    pin, pout = price_in_out(None)
    typical_high_out = 1000     # measured on this batch on 14 Dec 2026: about 1,000 output tokens per high call
    base = sum(r["prompt_tokens"] / max(r["hops"], 1) * pin + typical_high_out * pout for r in rows)
    print(f"  estimated (no calls): about ${base:.4f} = Rs {base * INR:.2f}  (assumes ~{typical_high_out} output "
          "tokens per high call, as measured on this batch)")
    base_ok = None
else:
    def high_once(r: Request):
        kind = classify(r)
        hop = call_tier(high, schema_for(r, kind), messages_for(r), r, kind)
        return hop, score(hop.get("result"), r.key)
    t0 = time.perf_counter()
    with ThreadPoolExecutor(max_workers=4) as pool:      # in parallel, to keep the demo short
        res = list(pool.map(high_once, REQUESTS))
    base = sum(h.get("cost_usd", 0.0) for h, _ in res)
    base_ok = sum(sc[0] for _, sc in res)
    print(f"  ran all {n} requests once at {TIERS[high][0]} ({time.perf_counter() - t0:.0f}s in parallel): "
          f"${base:.4f} = Rs {base * INR:.2f}, key-field accuracy {base_ok}/{fields}")
saved = base - cost
print(f"  cascade: ${cost:.4f}, key-field accuracy {correct}/{fields}  ->  saved ${saved:.4f} "
      f"({100 * saved / base:.0f}% of 'always high')" if base > 0 else "  (no baseline cost)")
print(f"  At 10,000 requests a month like these: cascade about Rs {cost * INR / n * 10000:,.0f}, "
      f"always-high about Rs {base * INR / n * 10000:,.0f}.")

print("\nWhat to notice:")
print("  - Most requests were answered at the cheapest tier. You pay for effort only where the check failed.")
print("  - The check decides, not the model's confidence: Pydantic shape + validators (rating scale, figures that")
print("    appear in the document, arithmetic that matches its own inputs). A valid answer can still be wrong:")
print("    the accuracy line compares with the answer key, which is why Module 5 builds a golden set.")
print("  - The re-ask (same tier, with the error text) is cheaper than escalating. Escalation is capped by")
print("    --max-escalations, the time budget and the per-request cost cap; when a limit is hit the request")
print("    goes to a person.")
print("  - Routing (which tier) and fallback (which endpoint) are different: run --force-timeout and the")
print("    tiers stay the same while the secondary endpoint answers. Both are logged per hop.")
print(f"  - Open runs/{LOG.name}: one line per request with every hop, its tokens, cost and the reason it stopped.")
