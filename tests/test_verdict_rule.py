import sys
import unittest
from decimal import Decimal
from pathlib import Path

_TOOLS = str(Path(__file__).resolve().parents[1] / "skills" / "credit-review" / "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import verdict  # noqa: E402


def cov(name="leverage", ctype="maximum", level="4.75", reported="3.30", **kw):
    row = {
        "name": name,
        "kind": "covenant",
        "type": ctype,
        "level": level,
        "reported": reported,
    }
    row.update(kw)
    return row


def edge(ctype, headroom):
    if ctype == "maximum":
        return cov("lev", ctype, "10", str(Decimal(10) * (1 - Decimal(str(headroom)))))
    return cov("cov", ctype, str(Decimal(10) * (1 - Decimal(str(headroom)))), "10")


class HeadroomTest(unittest.TestCase):
    def test_headroom_guards(self):
        self.assertEqual(
            verdict.headroom(cov(ctype="maximum", level="0", reported="3.30")),
            "not computed",
        )
        self.assertEqual(
            verdict.headroom(cov(ctype="minimum", level="-1", reported="4.40")),
            "not computed",
        )
        self.assertEqual(
            verdict.headroom(cov(ctype="minimum", level="2", reported="0")),
            Decimal(-1),
        )
        self.assertEqual(
            verdict.headroom(cov(ctype="maximum", level="4.75", reported="3.30")),
            (Decimal("4.75") - Decimal("3.30")) / Decimal("4.75"),
        )
        self.assertEqual(
            verdict.headroom(cov(ctype="minimum", level="2.00", reported="4.40")),
            (Decimal("4.40") - Decimal("2.00")) / Decimal("4.40"),
        )
        self.assertEqual(
            verdict.headroom(cov(ctype="maximum", level="4.75", reported="-2.0")),
            Decimal(-1),
        )
        self.assertEqual(
            verdict.headroom(cov(ctype="maximum", level="4.75", reported="0")),
            Decimal(1),
        )


class FiveOutcomesTest(unittest.TestCase):
    def test_five_outcomes(self):
        cases = [
            ([{"kind": "event", "event": "payment_default", "name": "default"}],
             "exit or refer to workout", 1),
            ([cov(level="4.75", reported="4.5125")], "watch-list", 2),
            ([cov(level="4.75", reported="4.0375")], "renew with conditions", 3),
            ([], "incomplete (no recommendation)", 4),
            ([cov(level="4.75", reported="3.325")], "renew", 5),
        ]
        for kept, outcome, line in cases:
            with self.subTest(outcome=outcome):
                got = verdict.decide(kept)
                self.assertEqual(got["outcome"], outcome)
                self.assertEqual(got["rule_line"], line)


class PriorityTest(unittest.TestCase):
    def test_priorities(self):
        exit_row = {"kind": "event", "event": "going_concern_paragraph", "name": "gc"}
        low = cov("alpha", level="4.75", reported="4.5125")
        mid = cov("beta", level="4.75", reported="4.0375")
        high = cov("gamma", level="4.75", reported="3.325")
        cases = [
            ([exit_row], "exit or refer to workout", 1),
            ([low, mid], "watch-list", 2),
            ([mid, high], "renew with conditions", 3),
            ([exit_row, low], "exit or refer to workout", 1),
        ]
        for kept, outcome, line in cases:
            with self.subTest(line=line):
                got = verdict.decide(kept)
                self.assertEqual(got["outcome"], outcome)
                self.assertEqual(got["rule_line"], line)


class EdgeTest(unittest.TestCase):
    def test_edges(self):
        expected = [
            ("-0.0001", "watch-list", 2),
            ("0", "watch-list", 2),
            ("0.0999", "watch-list", 2),
            ("0.10", "renew with conditions", 3),
            ("0.1999", "renew with conditions", 3),
            ("0.20", "renew", 5),
        ]
        for ctype in ("maximum", "minimum"):
            for headroom, outcome, line in expected:
                with self.subTest(ctype=ctype, headroom=headroom):
                    got = verdict.decide([edge(ctype, headroom)])
                    self.assertEqual(got["outcome"], outcome)
                    self.assertEqual(got["rule_line"], line)


class ReliefTest(unittest.TestCase):
    def test_relief(self):
        current = cov(level="6.0", reported="3.0", facility="RCF")
        amendment = {"kind": "amendment", "name": "leverage", "facility": "RCF"}
        prior = cov(level="5.0", reported="4.0", facility="RCF", filing="prior")
        got = verdict.decide([current, amendment, prior])
        self.assertEqual(got["outcome"], "watch-list")
        self.assertEqual(got["rule_line"], 2)

        prior_far = cov(level="5.0", reported="3.999", facility="RCF", filing="prior")
        got_far = verdict.decide([current, amendment, prior_far])
        self.assertNotEqual(got_far["rule_line"], 2)


class UnreportedTest(unittest.TestCase):
    def test_unreported_level(self):
        row = cov(level="4.75", reported=None, reason=None)
        got = verdict.decide([row])
        self.assertEqual(got["rule_line"], 3)
        self.assertEqual(got["outcome"], "renew with conditions")


class BindingTest(unittest.TestCase):
    def test_binding_tie(self):
        alpha = cov("alpha", "maximum", "10", "5", facility="Z")
        beta = cov("beta", "minimum", "2", "4", facility="A")
        got = verdict.decide([alpha, beta])
        self.assertEqual(got["binding"]["name"], "alpha")

        first = cov("same", "maximum", "10", "5", facility="A")
        second = cov("same", "maximum", "10", "5", facility="B")
        got_facility = verdict.decide([first, second])
        self.assertEqual(got_facility["binding"]["facility"], "A")


def names(items):
    return [item["name"] for item in items]


class FccrOnlyTest(unittest.TestCase):
    def test_fccr_only(self):
        fccr = cov(
            "FCCR", "minimum", "1.10", "1.50",
            springing=True, trigger="yes", facility="RCF",
        )
        got = verdict.decide([fccr])
        self.assertEqual(got["binding"]["name"], "FCCR")
        self.assertEqual(names(got["tested"]), ["FCCR"])
        self.assertEqual(names(got["not_tested"]), [])


class SchemaNamesTest(unittest.TestCase):
    def test_event_type_field(self):
        got = verdict.decide([
            {"kind": "event", "event_type": "payment_default", "name": "notice"},
        ])
        self.assertEqual(got["rule_line"], 1)

    def test_trigger_met_field(self):
        fccr = cov(
            "FCCR", "minimum", "1.10", "1.50",
            springing=True, trigger_met="yes", trigger=None, facility="RCF",
        )
        got = verdict.decide([fccr])
        self.assertEqual(names(got["tested"]), ["FCCR"])
        self.assertEqual(got["binding"]["name"], "FCCR")

    def test_not_reported_reason_field(self):
        row = cov(
            "lev", "maximum", "4.75", None,
            not_reported_reason="the filing explains the missing ratio",
            reason=None,
        )
        got = verdict.decide([row])
        self.assertNotEqual(got["rule_line"], 3)
        self.assertEqual(names(got["not_tested"]), ["lev"])


class EventFieldTest(unittest.TestCase):
    def test_names_are_not_events(self):
        rows = [
            cov(name="covenant_breach", level="4.75", reported="3.30"),
            {"kind": "amendment", "name": "going_concern", "change": "extend maturity"},
        ]
        got = verdict.decide(rows)
        self.assertEqual(got["rule_line"], 5)


class WaiverReliefTest(unittest.TestCase):
    def test_waiver_of_breach_is_relief(self):
        rows = [
            cov("lev", level="6.0", reported="3.0"),
            {
                "kind": "amendment",
                "name": "lev",
                "change": "waiver of the covenant breach under the credit agreement",
            },
        ]
        got = verdict.decide(rows)
        self.assertEqual(got["rule_line"], 2)


class NegativeMaxTest(unittest.TestCase):
    def test_negative_max_breach(self):
        row = cov("lev", "maximum", "4.75", "-2.0")
        got = verdict.decide([row])
        self.assertEqual(got["outcome"], "watch-list")
        self.assertEqual(got["rule_line"], 2)


class ZeroMaxTest(unittest.TestCase):
    def test_zero_max_ok(self):
        row = cov("lev", "maximum", "4.75", "0")
        got = verdict.decide([row])
        self.assertEqual(got["binding"]["headroom"], Decimal(1))
        self.assertEqual(got["outcome"], "renew")
        self.assertEqual(got["rule_line"], 5)


class ReliefMatchTest(unittest.TestCase):
    def test_prior_match_rule(self):
        prior = cov(
            "Net Leverage Ratio", "maximum", "5.0", "4.0",
            facility=None, filing="prior",
        )
        matched = verdict.decide([
            cov("net leverage ratio", "maximum", "6.0", "3.0", facility=None),
            {"kind": "amendment", "name": "Net Leverage Ratio", "change": "increase the maximum"},
            prior,
        ])
        self.assertEqual(matched["rule_line"], 2)

        mismatched = verdict.decide([
            cov("net leverage ratio", "maximum", "6.0", "3.0", facility="Term Loan B"),
            {
                "kind": "amendment", "name": "Net Leverage Ratio",
                "facility": "Term Loan B", "change": "increase the maximum",
            },
            prior,
        ])
        self.assertNotEqual(mismatched["rule_line"], 2)


class NotComputedTest(unittest.TestCase):
    def test_not_computed_is_untested(self):
        got = verdict.decide([cov("lev", "maximum", "0", "3.30")])
        self.assertEqual(got["outcome"], "incomplete (no recommendation)")
        self.assertEqual(got["rule_line"], 4)
        self.assertEqual(names(got["not_tested"]), ["lev"])

        unreported = verdict.decide([
            cov("lev", "maximum", "4.75", None, not_reported_reason="not provided"),
        ])
        self.assertEqual(unreported["outcome"], "incomplete (no recommendation)")
        self.assertEqual(unreported["rule_line"], 4)


class Rule3ActiveTest(unittest.TestCase):
    def test_rule3_active(self):
        row = cov(
            "spring", "maximum", "4.75", None,
            springing=True, trigger_met="no",
        )
        got = verdict.decide([row])
        self.assertNotEqual(got["rule_line"], 3)
        self.assertEqual(got["rule_line"], 4)


class TieNullFacilityTest(unittest.TestCase):
    def test_tie_null_facility(self):
        rows = [
            cov("same", "maximum", "10", "5", facility="Term Loan"),
            cov("same", "maximum", "10", "5", facility=None),
        ]
        got = verdict.decide(rows)
        self.assertEqual(got["binding"]["name"], "same")
        self.assertIsNone(got["binding"]["facility"])


class TestedSchemaTest(unittest.TestCase):
    def test_tested_schema(self):
        got = verdict.decide([
            cov("lev", "maximum", "4.75", "3.30", facility="RCF"),
            cov("cov", "minimum", "0", "2.00", not_reported_reason="n/a"),
            cov("spring", "maximum", "4.75", None, springing=True, trigger="no"),
        ])
        keys = {"name", "facility", "headroom", "reason"}
        self.assertTrue(got["tested"])
        self.assertEqual(len(got["not_tested"]), 2)
        for item in got["tested"] + got["not_tested"]:
            self.assertEqual(set(item), keys)


if __name__ == "__main__":
    unittest.main()
