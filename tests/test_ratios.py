"""Unit tests for the parts that must be exact. No model calls: run anytime with  pytest -q"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from common.ratios import credit_ratios, match_company, normalise_year
from common.tools import compute_credit_ratios, get_financials


def test_aranya_fy2026_ratios_match_rating_rationale():
    r = compute_credit_ratios("Aranya Steel & Power Limited", "FY2026")["ratios"]
    assert r["net_debt_to_ebitda"] == 3.8          # rationale: 3.8 times
    assert r["interest_coverage"] == 2.66         # rationale: 2.7 times (rounded)
    assert r["adjusted_net_debt_to_ebitda"] == 4.28  # committee note: 4.3 times incl. acceptances


def test_fy2025_leverage():
    assert compute_credit_ratios("ASPL", "FY25")["ratios"]["net_debt_to_ebitda"] == 2.59


def test_missing_inputs_give_none_not_crash():
    assert credit_ratios({"revenue": 100})["net_debt_to_ebitda"] is None


def test_company_and_year_matching():
    assert match_company("aranya steel") == "Aranya Steel & Power Limited"
    assert match_company("SHFL") == "Sudhan Housing Finance Limited"
    assert normalise_year("2026") == "FY2026" and normalise_year("FY26") == "FY2026"


def test_unknown_company_returns_error():
    assert "error" in get_financials("Imaginary Widgets Limited", "FY2026")
    # A subsidiary must never receive its parent's figures
    assert match_company("Aranya Renewable Power Private Limited") is None
