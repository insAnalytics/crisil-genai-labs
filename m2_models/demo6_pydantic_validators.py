"""MODULE 2 - Demo 6: Pydantic validators and the "re-ask" loop.

Demo 2 showed that a schema fixes the SHAPE of the model's answer. A schema cannot know that EBITDA must
be smaller than revenue, or that a quoted sentence must really be in the document. Pydantic validators can:
they are ordinary Python checks that run every time data enters the class.

  Part A  Validators catch bad data (no model call): wrong year format, EBITDA > revenue, a ratio that does
          not match its own inputs, a quote that is not in the source.
  Part B  The re-ask loop: extract with the model, validate, and if validation fails send the exact error
          messages back to the model and ask again (at most --retries times).

Two classes:
  SnapshotDraft      what we ask the model for (plain types, so it works as a structured-output schema)
  CreditSnapshot     the same fields PLUS the business rules (validators). Only this one goes downstream.

Run:  python m2_models/demo6_pydantic_validators.py
      python m2_models/demo6_pydantic_validators.py --show-reask     (guarantee one re-ask, for teaching)
      python m2_models/demo6_pydantic_validators.py --retries 0      (see what happens without re-asking)
"""
import argparse
import re
import sys
from pathlib import Path
from typing import Literal

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pydantic import BaseModel, Field, ValidationError, ValidationInfo, field_validator, model_validator

from common.config import get_settings
from common.llm import get_gateway

p = argparse.ArgumentParser()
p.add_argument("--retries", type=int, default=2, help="how many times to re-ask after a validation error")
p.add_argument("--show-reask", action="store_true",
               help="plant a mistake in the first answer for Aranya, so the re-ask loop is always visible in class")
args = p.parse_args()


# ------------------------------------------------------------------ the schema the model fills in
class SnapshotDraft(BaseModel):
    company: str
    applicable: bool = Field(description="false if the company does not report revenue and EBITDA "
                                         "(for example a bank or housing finance company)")
    year: str = Field(description="Fiscal year, written exactly like FY2026")
    revenue: float | None = Field(description="Revenue from operations, Rs crore (null if not reported)")
    ebitda: float | None = Field(description="EBITDA, Rs crore (null if not reported)")
    total_debt: float | None = Field(description="Total debt / total borrowings, Rs crore")
    cash: float | None = Field(description="Cash and bank balances, Rs crore (null if not reported)")
    net_debt_to_ebitda: float | None = Field(description="(total_debt - cash) / ebitda, rounded to 2 decimals")
    trend: Literal["improving", "stable", "deteriorating"] = Field(description="Credit trend versus last year")
    evidence: str = Field(description="One sentence copied WORD FOR WORD from the text that supports the trend")


# ------------------------------------------------------------------ the same fields + business rules
def _squash(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


class CreditSnapshot(SnapshotDraft):
    @field_validator("year")
    @classmethod
    def year_format(cls, v: str) -> str:
        v = v.strip().upper().replace(" ", "")
        if not re.fullmatch(r"FY20\d\d", v):
            raise ValueError(f"year must look like FY2026, got {v!r}")
        return v

    @field_validator("revenue", "ebitda", "total_debt", "cash")
    @classmethod
    def not_negative(cls, v: float | None) -> float | None:
        if v is not None and v < 0:
            raise ValueError("must not be negative")
        return v

    @model_validator(mode="after")
    def numbers_agree(self, info: ValidationInfo):
        source = (info.context or {}).get("source")      # the document text, passed in at validation time
        if source is not None and _squash(self.evidence) not in _squash(source):
            raise ValueError("evidence is not a word-for-word quote from the text: copy one sentence exactly")
        if not self.applicable:                          # an honest "this template does not fit": no numbers needed
            return self
        missing = [f for f in ("revenue", "ebitda", "total_debt", "cash", "net_debt_to_ebitda") if getattr(self, f) is None]
        if missing:
            raise ValueError(f"applicable is true but {', '.join(missing)} is missing")
        if self.ebitda <= 0:
            raise ValueError("EBITDA must be positive when applicable is true (a zero usually means 'not reported')")
        if self.ebitda > self.revenue:
            raise ValueError(f"EBITDA ({self.ebitda}) cannot be larger than revenue ({self.revenue})")
        if self.ebitda > 0:
            expected = round((self.total_debt - self.cash) / self.ebitda, 2)
            if abs(expected - self.net_debt_to_ebitda) > 0.05:
                raise ValueError(f"net_debt_to_ebitda is {self.net_debt_to_ebitda} but (total_debt - cash) / ebitda "
                                 f"= ({self.total_debt} - {self.cash}) / {self.ebitda} = {expected}")
        return self


def show_errors(e: ValidationError) -> list[str]:
    return [f"{'.'.join(str(x) for x in err['loc']) or 'record'}: {err['msg']}" for err in e.errors()]


# ------------------------------------------------------------------ Part A: validators, no model
print("\nPART A - validators catch bad data (no model call)\n")
GOOD = dict(company="Aranya Steel & Power Limited", applicable=True, year="FY2026", revenue=9880, ebitda=1090, total_debt=4450,
            cash=310, net_debt_to_ebitda=3.8, trend="deteriorating",
            evidence="Revenue rose to Rs 9,880 crore, but EBITDA fell to Rs 1,090 crore from Rs 1,245 crore.")
SOURCE_SNIPPET = ("Revenue rose to Rs 9,880 crore, but EBITDA fell to Rs 1,090 crore from Rs 1,245 crore. "
                  "We continued our 1.5 MTPA brownfield expansion.")
cases = [
    ("a correct record", {}),
    ("year written as '2026'", {"year": "2026"}),
    ("EBITDA typed with an extra zero", {"ebitda": 10900, "net_debt_to_ebitda": 0.38}),
    ("ratio does not match its inputs", {"net_debt_to_ebitda": 2.1}),
    ("trend outside the allowed words", {"trend": "worse"}),
    ("evidence paraphrased, not quoted", {"evidence": "EBITDA declined meaningfully during the year."}),
    ("EBITDA 0 for a lender (an invented number)", {"ebitda": 0, "net_debt_to_ebitda": 0}),
    ("lender marked 'not applicable'", {"applicable": False, "revenue": None, "ebitda": None, "cash": None,
                                        "net_debt_to_ebitda": None}),
]
for name, change in cases:
    try:
        CreditSnapshot.model_validate({**GOOD, **change}, context={"source": SOURCE_SNIPPET})
        print(f"  ACCEPTED  {name}")
    except ValidationError as e:
        print(f"  REJECTED  {name}")
        for line in show_errors(e):
            print(f"              {line[:150]}")

# ------------------------------------------------------------------ Part B: extract, validate, re-ask
print(f"\nPART B - extract with the model, validate, re-ask on error (up to {args.retries} re-asks)\n")
gw = get_gateway()
MD = get_settings().data_dir / "source_md"
TARGETS = [("Aranya Steel & Power Limited", "aranya_annual_report_fy26.md"),
           ("Nirmaan Highways Limited", "nirmaan_annual_report_fy26.md"),
           ("Sudhan Housing Finance Limited", "sudhan_hfc_annual_report_fy26.md")]
PROMPT = """From the annual report below, fill in the FY2026 credit snapshot for {company}.
Compute net_debt_to_ebitda = (total_debt - cash) / ebitda and round it to 2 decimals.
For 'evidence', copy ONE sentence from the text exactly as written.

TEXT:
{text}"""

summary = []
for company, fname in TARGETS:
    text = (MD / fname).read_text(encoding="utf-8").replace("---page---", "")
    messages = [{"role": "user", "content": PROMPT.format(company=company, text=text)}]
    print(f"  {company}")
    result, attempt = None, 0
    while attempt <= args.retries:
        attempt += 1
        try:
            draft, _ = gw.parse(messages, SnapshotDraft, task="extraction", tags={"demo": "2.6"})
        except Exception as e:                       # the model could not even produce the shape
            print(f"    attempt {attempt}: no valid JSON ({type(e).__name__}); asking again")
            continue
        if args.show_reask and attempt == 1 and company.startswith("Aranya") and draft.net_debt_to_ebitda:
            draft.net_debt_to_ebitda = round(draft.net_debt_to_ebitda + 1.0, 2)     # a planted arithmetic slip
            print("    (--show-reask: added 1.0 to the model's ratio to simulate a mistake)")
        try:
            result = CreditSnapshot.model_validate(draft.model_dump(), context={"source": text})
            what = (f"net debt/EBITDA {result.net_debt_to_ebitda}x" if result.applicable
                    else "template does not apply (no EBITDA): use the lender scorecard instead")
            print(f"    attempt {attempt}: VALID  {what}, trend {result.trend}")
            print(f"               evidence: \"{result.evidence[:110]}\"")
            break
        except ValidationError as e:
            errors = show_errors(e)
            print(f"    attempt {attempt}: INVALID")
            for line in errors:
                print(f"               {line[:140]}")
            # The re-ask: show the model its own answer and exactly what was wrong with it
            messages += [{"role": "assistant", "content": draft.model_dump_json()},
                         {"role": "user", "content": "Your answer failed these checks:\n- " + "\n- ".join(errors)
                          + "\nFix only what is wrong and answer again in the same format."}]
    summary.append((company, attempt if result else None))
    if result is None:
        print("    gave up: send this document to a person (never pass unvalidated data downstream)")

print("\nSUMMARY")
for company, n in summary:
    print(f"  {company:34} {'valid after ' + str(n) + ' attempt(s)' if n else 'NOT valid: routed to a person'}")
print("\nWhat to notice:")
print("  - The schema fixed the shape; the validators fixed the meaning (arithmetic, allowed words, real quotes).")
print("  - Sudhan is a housing finance company: it has no EBITDA. Without the 'applicable' field a model invents")
print("    zeros to fill the form. Always give the model an honest way to say 'this does not apply'.")
print("  - The re-ask message is built from the validator's own error text, so the model knows exactly what to fix.")
print("  - Libraries such as Instructor wrap this same loop; here it is 15 lines you can read.")
