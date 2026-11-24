"""Synthetic section-5.1 fixtures. Numbers are made up; no borrower text lives here."""
from decimal import Decimal


def f(amount, unit="USD"):
    return {"amount": Decimal(str(amount)), "unit": unit}


def row(line, amount, unit="USD"):
    return {"line": line, "amount": Decimal(str(amount)), "unit": unit}


def kop_facts():
    return {
        "2025": {
            "total_assets": f(10000, "millions"),
            "total_liabilities": f(6000, "millions"),
            "total_equity": f(3900, "millions"),
            "nci": f(100, "millions"),
            "disc_ops": f(0, "millions"),
            "revenue": f(5000, "millions"),
            "pretax_income": f(450, "millions"),
            "income_tax": f(50, "millions"),
            "net_income": f(400, "millions"),
        }
    }


def nci_bridge_facts():
    facts = kop_facts()
    facts["2025"]["total_equity"] = f(3750, "millions")
    facts["2025"]["nci"] = f(200, "millions")
    facts["2025"]["disc_ops"] = f(50, "millions")
    facts["2025"]["net_income"] = f(450, "millions")
    return facts


def base_debt_facts():
    return {
        "2025": {
            "debt_current": f(100, "millions"),
            "debt_noncurrent": f(895, "millions"),
        }
    }


def base_kept():
    return [
        row("total_debt", 1000, "millions"),
        row("issuance_costs", 5, "millions"),
        row("maturity", 400, "millions"),
        row("maturity", 600, "millions"),
    ]
