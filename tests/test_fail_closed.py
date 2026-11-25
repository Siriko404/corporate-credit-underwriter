import json
import sys
import unittest
from unittest.mock import patch

from tests import _pipe

_TOOLS = str(_pipe._ROOT / "skills" / "credit-review" / "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import common
import fetch
import render_review
from tests import _evidence

INPUT_CHANGED = "input changed after FETCH"


class _FailingClient:
    def get(self, url):
        raise fetch.sec.FetchError("SEC request failed")

    def get_json(self, url):
        raise fetch.sec.FetchError("SEC request failed")


class _BrokenJsonClient:
    def get_json(self, url):
        return b"not json"

    def get(self, url):
        return b"not json"


class FailClosedTest(unittest.TestCase):
    def setUp(self):
        self.pipe = _pipe.Pipeline()

    def tearDown(self):
        self.pipe.close()

    def test_fail_closed(self):
        results = {}

        self.pipe.stale_outputs()
        env = {"SEC_CONTACT": "Test Person test@contact.invalid"}
        code, out, err = self.pipe.do_fetch(
            env=env, now=self.pipe.now, argv=["KOP"],
            client_factory=lambda contact: _FailingClient(),
        )
        results["fetch_http_500"] = code
        self.assertEqual(code, 1, (out, err))
        self.assertEqual((self.pipe.run / "FAILED.md").read_text().splitlines()[0], "step: fetch")
        self.assertEqual(self.pipe.output_count(), 0)

        self.pipe.stale_outputs()
        code, out, err = self.pipe.do_fetch(
            env=env, argv=["KOP"], client_factory=lambda contact: _BrokenJsonClient(),
        )
        results["fetch_parse_error"] = code
        self.assertEqual(code, 1, (out, err))
        self.assertEqual((self.pipe.run / "FAILED.md").read_text().splitlines()[0], "step: fetch")
        self.assertEqual(self.pipe.output_count(), 0)

        self.pipe.do_fetch()
        (self.pipe.run / "rows.json").write_text("{not json", encoding="utf-8")
        self.pipe.stale_outputs()
        code, out, err = self.pipe.do_check()
        results["malformed_rows"] = code
        self.assertEqual(code, 1, (out, err))
        self.assertEqual((self.pipe.run / "FAILED.md").read_text().splitlines()[0], "step: check")
        self.assertEqual(self.pipe.output_count(), 0)

        self.pipe.do_fetch()
        self.pipe.copy_rows()
        self.pipe.stale_outputs()
        code, out, err = self.pipe.do_finish()
        results["missing_checked"] = code
        self.assertEqual(code, 1, (out, err))
        self.assertEqual((self.pipe.run / "FAILED.md").read_text().splitlines()[0], "step: finish")
        self.assertEqual(self.pipe.output_count(), 0)

        self.pipe.do_fetch()
        self.pipe.copy_rows()
        self.pipe.do_check()
        self.pipe.stale_outputs()
        with patch.object(render_review, "render", side_effect=lambda ctx, led: render_review.render(ctx, led) + "\n99 uncited\n"):
            code, out, err = self.pipe.do_finish()
        results["audit_failure"] = code
        self.assertEqual(code, 1, (out, err))
        self.assertEqual((self.pipe.run / "FAILED.md").read_text().splitlines()[0], "step: finish")
        self.assertEqual(self.pipe.output_count(), 0)

        self.pipe.do_fetch()
        self.pipe.copy_rows()
        self.pipe.do_check()
        self.pipe.stale_outputs()
        with patch.object(render_review, "render", side_effect=RuntimeError("boom")):
            code, out, err = self.pipe.do_finish()
        results["unhandled_exception"] = code
        self.assertEqual(code, 1, (out, err))
        self.assertEqual((self.pipe.run / "FAILED.md").read_text().splitlines()[0], "step: finish")
        self.assertEqual(self.pipe.output_count(), 0)

        _evidence.write("vrd03_fail_closed.json", {"exit_codes": results})
        self.assertTrue(set(results.values()) == {1})

    def test_tamper_after_fetch_fails_closed(self):
        cases = {
            "debt_text": self._tamper_debt_text,
            "debt_facts": self._tamper_debt_facts,
            "swapped_10k": self._tamper_swapped_10k,
            "deleted_covenants": self._tamper_deleted_covenants,
        }
        outcomes = {}
        for name, tamper in cases.items():
            with self.subTest(case=name):
                self.pipe.do_fetch()
                self.pipe.copy_rows()
                self.assertEqual(self.pipe.do_check()[0], 0)
                self.pipe.stale_outputs()
                tamper()
                code, out, err = self.pipe.do_finish()
                outcomes[name] = code
                self.assertEqual(code, 1, (out, err))
                lines = (self.pipe.run / "FAILED.md").read_text().splitlines()
                self.assertEqual(lines[0], "step: finish")
                self.assertEqual(lines[1], f"reason: {INPUT_CHANGED}")
                self.assertEqual(self.pipe.output_count(), 0)
                runs = self.pipe.project / "credit-review" / "runs"
                self.assertFalse(runs.exists() and list(runs.iterdir()))
        _evidence.write("vrd03_tamper.json", outcomes)

    def _tamper_debt_text(self):
        for path in list((self.pipe.run / "src").glob("*.htm")) + [self.pipe.run / "passages.json"]:
            path.write_bytes(path.read_bytes().replace(b"928.3", b"1113.9"))

    def _tamper_debt_facts(self):
        facts = self.pipe.read_json("facts.json")
        for row in facts["rows"]:
            if row.get("line") in ("debt_current", "debt_noncurrent"):
                row["value"] = row["value"] * 1.2
        common.write_json(self.pipe.run / "facts.json", facts)

    def _tamper_swapped_10k(self):
        src = self.pipe.run / "src"
        latest = next(p for p in src.glob("*.htm") if "000012" in p.name)
        prior = next(p for p in src.glob("*.htm") if "028542" in p.name)
        latest.write_bytes(prior.read_bytes())

    def _tamper_deleted_covenants(self):
        data = json.loads((self.pipe.run / "passages.json").read_text(encoding="utf-8"))
        passages = data.get("passages", data)
        data["passages"] = [p for p in passages if p.get("id") not in ("P26", "P27")]
        common.write_json(self.pipe.run / "passages.json", data)

    def test_genuine_variance_flagged(self):
        lease_tags = {
            "FinanceLeaseLiability", "FinanceLeaseLiabilityCurrent",
            "FinanceLeaseLiabilityNoncurrent", "OperatingLeaseLiability",
            "OperatingLeaseLiabilityCurrent", "OperatingLeaseLiabilityNoncurrent",
            "OtherLongTermDebt", "OtherLongTermDebtCurrent", "OtherLongTermDebtNoncurrent",
        }
        facts_path = self.pipe.kop / "companyfacts.json"
        facts = json.loads(facts_path.read_text(encoding="utf-8"))
        for taxonomy in facts.get("facts", {}).values():
            for tag, node in taxonomy.items():
                if tag in ("LongTermDebtCurrent", "LongTermDebtNoncurrent"):
                    for entry in node.get("units", {}).get("USD", []):
                        entry["val"] = round(entry["val"] * 1.02, 2)
                if tag == "Assets":
                    for entry in node.get("units", {}).get("USD", []):
                        if entry.get("end") == "2025-12-31":
                            entry["val"] = round(entry["val"] * 1.0025, 2)
                if tag in lease_tags:
                    node["units"] = {}
        common.write_json(facts_path, facts)
        self._rewrite_sums()
        code, out, err = self.pipe.full()
        self.assertEqual(code, 0, (out, err))
        review = (self.pipe.run / "review_KOP.md").read_text(encoding="utf-8")
        checks = review.split("## 2. Facility & Debt Checks", 1)[1].split("## 3.", 1)[0]
        self.assertIn("| carrying tie | FAIL |", checks)
        policy = review.split("## 8. Policy Check", 1)[1].split("## 9.", 1)[0]
        self.assertIn("not met (identity check unverifiable)", policy)
        self.assertTrue((self.pipe.run / "review_KOP.md").is_file())
        _evidence.write("o8_genuine_variance.json", {"exit_code": code})

    def _rewrite_sums(self):
        import hashlib
        import os
        cache = self.pipe.cache
        paths = [p for p in self.pipe.kop.rglob("*") if p.is_file()]
        lines = []
        for path in sorted(paths):
            rel = os.path.relpath(path, cache).replace(os.sep, "/")
            lines.append(f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {rel}\n")
        meta = cache / "KOP.json"
        lines.insert(0, f"{hashlib.sha256(meta.read_bytes()).hexdigest()}  KOP.json\n")
        (cache / "SHA256SUMS").write_text("".join(lines), encoding="utf-8", newline="\n")


if __name__ == "__main__":
    unittest.main()
