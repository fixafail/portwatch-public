"""Proof tests for portwatch/judge.py: two blind answers, proof by quote, doubt favours the build."""
import unittest

from portwatch import judge
from portwatch.judge import ACTIVE, CLEAR, HELD_BACK, MENU_SWITCH, OPT_IN, UNCLEAR, UNPROVEN, UPPER_LIMIT, Opinion

WINDOW = 'if ASYNC_PSO.get() { return; } // drop the draw\n'
SHOWN = WINDOW + 'let ASYNC_PSO = flag("LARP_ASYNC", true);\nmenu.toggle("Async shaders", &ASYNC_PSO);\n'


def ans(**kw):
    return {"id": "L0", "verdict": "deviation", "category": "P1", "impact_units": 1, "is_switch": False,
            "switch_default_on": None, "default_evidence": None, "menu_switch": False, "menu_evidence": None,
            "upper_limit": False, "disables_safety_check": False, "quote": "if ASYNC_PSO.get() { return; }", "reason": "r",
            "technical_note": "t", "needs": [], **kw}


def state(**kw):
    return judge.opinion(ans(**kw), WINDOW, SHOWN).state


class TestOneAnswer(unittest.TestCase):
    def test_claim_needs_a_real_quote(self):
        self.assertEqual(state(), ACTIVE)
        self.assertEqual(state(quote="if ASYNC_PSO.set() { return; }"), UNPROVEN)
        self.assertEqual(state(quote="ASYNC"), UNPROVEN)

    def test_default_state_needs_its_own_proof(self):
        on = 'flag("LARP_ASYNC", true)'
        self.assertEqual(state(is_switch=True, switch_default_on=True, default_evidence=on), ACTIVE)
        self.assertEqual(state(is_switch=True, switch_default_on=False, default_evidence=on), OPT_IN)
        for bad in (None, 'flag("LARP_ASYNC", false)'):
            self.assertEqual(state(is_switch=True, switch_default_on=True, default_evidence=bad), UNPROVEN)
            self.assertEqual(state(is_switch=True, switch_default_on=False, default_evidence=bad), UNPROVEN)
        self.assertEqual(state(is_switch=True, switch_default_on=None), UNPROVEN)  # unknown is not opt-in

    def test_menu_exemption_needs_proof(self):
        kw = dict(is_switch=True, switch_default_on=True, default_evidence='flag("LARP_ASYNC", true)', menu_switch=True)
        self.assertEqual(state(menu_evidence='menu.toggle("Async shaders"', **kw), MENU_SWITCH)
        self.assertEqual(state(menu_evidence='menu.toggle("Something else"', **kw), UNPROVEN)

    def test_dec049_cap_of_a_top_level_costs_nothing_but_only_as_p3_and_with_a_quote(self):
        self.assertEqual(state(category="P3", upper_limit=True), UPPER_LIMIT)
        self.assertEqual(state(category="P1", upper_limit=True), ACTIVE)
        self.assertEqual(state(category="P3", upper_limit=True, disables_safety_check=True), ACTIVE)
        self.assertEqual(state(category="P3", upper_limit=True, quote="not in the code"), UNPROVEN)
        self.assertEqual(state(category="P3", upper_limit=True, is_switch=True, switch_default_on=None), UNPROVEN)

    def test_safety_check_off_is_p1_even_if_the_ai_calls_it_harmless(self):
        o = judge.opinion(ans(verdict="not_deviation", category=None, disables_safety_check=True), WINDOW, SHOWN)
        self.assertEqual((o.state, o.category), (ACTIVE, "P1"))

    def test_contradicting_answer_is_not_repaired(self):
        self.assertEqual(state(verdict="menu_bias", category="P1"), UNPROVEN)
        self.assertEqual(state(verdict="deviation", category=None), UNCLEAR)

    def test_clear_and_unclear(self):
        self.assertEqual(state(verdict="not_deviation", category=None), CLEAR)
        self.assertEqual(state(verdict="unclear", category=None), UNCLEAR)


class TestTwoAnswers(unittest.TestCase):
    def test_result_table(self):
        P1, B1 = Opinion(ACTIVE, "engine", "P1", 2), Opinion(ACTIVE, "menu_bias", "B1")
        cases = [
            (P1, P1, ACTIVE), (P1, Opinion(CLEAR), HELD_BACK), (P1, Opinion(UNCLEAR), HELD_BACK),
            (P1, Opinion(UNPROVEN, "engine", "P1"), HELD_BACK), (P1, Opinion(OPT_IN, "engine", "P1"), HELD_BACK),
            (P1, Opinion(MENU_SWITCH, "engine", "P1"), MENU_SWITCH), (P1, B1, HELD_BACK),
            (Opinion(ACTIVE, "engine", "P3"), Opinion(UPPER_LIMIT, "engine", "P3"), UPPER_LIMIT),
            (Opinion(OPT_IN, "engine", "P3"), Opinion(UPPER_LIMIT, "engine", "P3"), HELD_BACK),
            (B1, B1, ACTIVE), (B1, Opinion(ACTIVE, "menu_bias", "B2"), HELD_BACK),
            (Opinion(CLEAR), Opinion(CLEAR), CLEAR), (Opinion(CLEAR), Opinion(UNCLEAR), UNCLEAR),
            (Opinion(CLEAR), Opinion(UNPROVEN, "engine", "P1"), UNCLEAR),
        ]
        for a, b, expected in cases:
            for x, y in ((a, b), (b, a)):  # the order of the AIs must never matter
                self.assertEqual(judge.combine(x, y).state, expected, (x, y))

    def test_disputed_category_and_scope_resolve_to_the_cheaper_one(self):
        a, b = Opinion(ACTIVE, "engine", "P1", 3), Opinion(ACTIVE, "engine", "P3", 1)
        for x, y in ((a, b), (b, a)):
            v = judge.combine(x, y)
            self.assertEqual((v.state, v.category, v.units), (ACTIVE, "P3", 1))
            self.assertIn("lower penalty", v.note)


class TestGroups(unittest.TestCase):
    def test_findings_are_separate_only_if_both_ais_say_so(self):
        ids = ["a", "b", "c", "d"]
        self.assertEqual(len(set(judge.merge_groups(ids, [["a"], ["b"]], [["a"], ["b"]]).values())), 4)
        g = judge.merge_groups(ids, [["a", "b"], ["c"], ["d"]], [["a"], ["b", "c"], ["d"]])
        self.assertEqual((g["a"], g["b"], g["c"], g["d"]), ("a", "a", "a", "d"))
        self.assertEqual(judge.merge_groups(ids, [["x", "a"]]), {i: i for i in ids})  # invented ids ignored


if __name__ == "__main__":
    unittest.main()
