import json
import sys
import unittest
from pathlib import Path

from tests import _pipe

_TOOLS = str(_pipe._ROOT / "skills" / "credit-review" / "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import downside  # noqa: E402
import render_review  # noqa: E402
from ledger import Ledger  # noqa: E402

_KOP_ROWS = _pipe._FIX / "KOP_ai" / "rows.json"


def covenant(name, ctype, level, reported=None, basis="earnings", **kw):
    row = {
        "kind": "covenant",
        "name": name,
        "type": ctype,
        "level": level,
        "basis": basis,
        "unit": "ratio",
    }
    if reported is not None:
        row["reported"] = reported
    row.update(kw)
    return row


class DownsideScaledTest(unittest.TestCase):
    def test_leverage_scales_and_flags_breach(self):
        row = downside.table(
            [covenant("lev", "maximum", "4.00", "3.00")], {},
        )[0]
        self.assertEqual(
            row["falls"], {"-10%": "3.33x", "-20%": "3.75x", "-30%": "4.29x"},
        )
        self.assertEqual(
            row.get("breach"),
            {"-10%": False, "-20%": False, "-30%": True},
        )

    def test_coverage_scales_and_flags_breach(self):
        row = downside.table(
            [covenant("cov", "minimum", "3.50", "4.00")], {},
        )[0]
        self.assertEqual(
            row["falls"], {"-10%": "3.60x", "-20%": "3.20x", "-30%": "2.80x"},
        )
        self.assertEqual(
            row.get("breach"),
            {"-10%": False, "-20%": True, "-30%": True},
        )

    def test_base_from_computed_ratio_when_not_reported(self):
        row = downside.table(
            [covenant("lev", "maximum", "4.00")],
            {"debt_to_ebitda": "3.00"},
        )[0]
        self.assertEqual(
            row["falls"], {"-10%": "3.33x", "-20%": "3.75x", "-30%": "4.29x"},
        )

    def test_non_ebitda_covenant_is_not_applicable(self):
        row = downside.table(
            [covenant("net worth", "maximum", "10.00", "7.65", basis="balance_sheet")],
            {},
        )[0]
        self.assertEqual(
            row["falls"],
            {fall: "not applicable (not EBITDA-based)" for fall in ("-10%", "-20%", "-30%")},
        )
        self.assertNotIn("not computed", str(row["falls"]))

    def test_missing_base_is_reported_per_row(self):
        row = downside.table(
            [covenant("lev", "maximum", "4.00")], {},
        )[0]
        self.assertEqual(
            row["falls"],
            {fall: "not computed (no reported or computed value)"
             for fall in ("-10%", "-20%", "-30%")},
        )

    def test_render_cites_scaled_figures_and_prints_breach(self):
        rows = downside.table(
            [covenant("lev", "maximum", "4.00", "3.00")], {},
        )
        led = Ledger()
        cells = render_review._downside_rows({"downside": rows}, led)[0]
        for fall, value in (("-10%", "3.33"), ("-20%", "3.75"), ("-30%", "4.29")):
            self.assertIn(f"{value}x [f:ds:lev:{fall}]", cells)
            self.assertTrue(
                any(entry[0] == f"[f:ds:lev:{fall}]" and entry[1] == f"{value}x"
                    for entry in led.entries),
            )
        self.assertIn("(no breach)", cells)
        self.assertIn("(breach)", cells)

    def test_kop_finish_prints_scaled_downside(self):
        pipe = _pipe.Pipeline()
        try:
            rows = json.loads(_KOP_ROWS.read_text(encoding="utf-8"))
            code, out, err = pipe.full(rows=rows)
            self.assertEqual(code, 0, (out, err))
            review = (pipe.run / "review_KOP.md").read_text(encoding="utf-8")
            self.assertIn("3.67x [f:ds:total net leverage ratio:-10%]", review)
            self.assertIn("4.71x [f:ds:total net leverage ratio:-30%]", review)
            self.assertIn("3.96x [f:ds:cash interest coverage ratio:-10%]", review)
            self.assertIn("3.08x [f:ds:cash interest coverage ratio:-30%]", review)
            self.assertIn("(no breach)", review)
        finally:
            pipe.close()


if __name__ == "__main__":
    unittest.main()
