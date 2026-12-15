"""Pydantic schemas shared by the Module 2 demos.

A schema is a contract: the model must return exactly these fields and types.
It guarantees the SHAPE of the answer, not that the numbers are right, so we still
compare against hand-checked figures.
"""
from pydantic import BaseModel, Field


class YearFigures(BaseModel):
    year: str = Field(description="Fiscal year as FY2024, FY2025 or FY2026")
    revenue: float | None = Field(description="Revenue from operations, Rs crore")
    ebitda: float | None = Field(description="EBITDA, Rs crore")
    finance_cost: float | None = Field(description="Finance cost / interest, Rs crore")
    pat: float | None = Field(description="Profit after tax, Rs crore")
    total_debt: float | None = Field(description="Total debt or total borrowings, Rs crore")
    cash: float | None = Field(description="Cash and bank balances, Rs crore")
    net_worth: float | None = Field(description="Net worth, Rs crore")


class FinancialExtract(BaseModel):
    company: str
    unit: str = Field(description="Unit of the figures, e.g. Rs crore")
    years: list[YearFigures]


FIELDS = ["revenue", "ebitda", "finance_cost", "pat", "total_debt", "cash", "net_worth"]

EXTRACTION_PROMPT = """Extract the financial figures for every fiscal year shown in the text below.
Use null when a figure is not shown. Copy numbers exactly; remove thousands separators.
Company: {company}

TEXT:
{text}"""


def score_extract(extract: dict, truth_by_year: dict) -> tuple[int, int, list[str]]:
    """Compare extracted figures with the answer key. Returns (correct, total, mistakes)."""
    correct, total, mistakes = 0, 0, []
    by_year = {y["year"].upper().replace(" ", ""): y for y in extract.get("years", [])}
    for year, truth in truth_by_year.items():
        got = by_year.get(year, {})
        for f in FIELDS:
            if truth.get(f) is None:
                continue
            total += 1
            value = got.get(f)
            if value is not None and abs(float(value) - truth[f]) <= max(0.5, 0.005 * abs(truth[f])):
                correct += 1
            else:
                mistakes.append(f"{year} {f}: expected {truth[f]}, got {value}")
    return correct, total, mistakes
