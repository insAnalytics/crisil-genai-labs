"""Credit ratios, calculated in plain Python.

Rule used throughout the course: the model finds and explains numbers,
but arithmetic is done in code, where it can be tested (see tests/test_ratios.py).
"""
import difflib
import json
from functools import lru_cache

from .config import get_settings


@lru_cache(maxsize=1)
def load_financials() -> dict:
    path = get_settings().data_dir / "structured" / "financials.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    return {k: v for k, v in data.items() if not k.startswith("_")}


def match_company(name: str) -> str | None:
    """Find the closest company name (handles 'Aranya', 'ASPL', 'aranya steel')."""
    companies = list(load_financials())
    aliases = {"aspl": "Aranya Steel & Power Limited", "nhl": "Nirmaan Highways Limited",
               "shfl": "Sudhan Housing Finance Limited", "sudhan hfc": "Sudhan Housing Finance Limited",
               "aranya steel": "Aranya Steel & Power Limited"}
    from .kg import normalise                      # drops 'Limited', 'Pvt' etc. before comparing
    key = (name or "").strip().lower()
    if key in aliases:
        return aliases[key]
    target = normalise(name or "")
    if not target:
        return None
    by_norm = {normalise(c): c for c in companies}
    for norm, c in by_norm.items():
        if target in norm or norm in target:
            return c
    # Strict fuzzy match for typos only: a wrong company's figures are worse than no figures
    best = difflib.get_close_matches(target, list(by_norm), n=1, cutoff=0.8)
    return by_norm[best[0]] if best else None


def normalise_year(year: str) -> str:
    y = str(year).upper().replace(" ", "").replace("-", "")
    if y.startswith("FY") and len(y) == 4:      # FY26 -> FY2026
        y = "FY20" + y[2:]
    if y.isdigit():                              # 2026 -> FY2026
        y = "FY" + y
    return y


def safe_div(a, b):
    if a is None or b in (None, 0):
        return None
    return round(a / b, 2)


def credit_ratios(f: dict) -> dict:
    """Compute standard ratios from one year of figures. Missing inputs give None."""
    ebitda, debt, cash = f.get("ebitda"), f.get("total_debt"), f.get("cash")
    net_debt = debt - cash if debt is not None and cash is not None else None
    out = {
        "net_debt": net_debt,
        "net_debt_to_ebitda": safe_div(net_debt, ebitda),
        "interest_coverage": safe_div(ebitda, f.get("finance_cost")),
        "gearing": safe_div(debt, f.get("net_worth")),
        "ebitda_margin_pct": round(100 * ebitda / f["revenue"], 1) if ebitda and f.get("revenue") else None,
    }
    if f.get("acceptances"):
        out["adjusted_net_debt_to_ebitda"] = safe_div(net_debt + f["acceptances"], ebitda)
    return out


FORMULAS = {
    "net_debt": "total_debt - cash",
    "net_debt_to_ebitda": "(total_debt - cash) / ebitda",
    "interest_coverage": "ebitda / finance_cost",
    "gearing": "total_debt / net_worth",
    "ebitda_margin_pct": "100 * ebitda / revenue",
    "adjusted_net_debt_to_ebitda": "(total_debt - cash + acceptances) / ebitda",
}
