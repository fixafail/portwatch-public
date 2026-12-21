"""Proof tests for the Portwatch v2 Console Fidelity scoring engine (portwatch/score.py)."""
import unittest
from datetime import datetime, timedelta, timezone

from portwatch.score import (
    BIAS_FACTORS,
    CATEGORIES,
    MAX_MENU_BIAS,
    Deviation,
    compute_fidelity,
    grade_for,
    is_inactive,
    round_half_up,
)


class TestFidelityBudgets(unittest.TestCase):
    def test_category_budgets_sum_to_100(self):
        self.assertEqual(sum(c[2] for c in CATEGORIES), 100)
        self.assertEqual(MAX_MENU_BIAS, 30)

    def test_clean_build_scores_100_grade_a_plus(self):
        res = compute_fidelity([])
        self.assertEqual(res.fidelity_score, 100.0)
        self.assertEqual(res.grade, "A+")
        self.assertEqual(res.menu_bias, 0.0)
        self.assertEqual(res.active_deviations, 0)

    def test_single_finding_per_category_uses_base_penalty(self):
        for cid, _, _, base, _, _ in CATEGORIES:
            with self.subTest(cid):
                res = compute_fidelity([Deviation(cid, "engine")])
                self.assertEqual(res.fidelity_score, round_half_up(100.0 - base))
                self.assertEqual(res.active_deviations, 1)

    def test_multiple_findings_and_scope_step_up_to_budget_cap(self):
        # P2: budget 30, base 12, step 6 -> 1 unit=-12, 2 units=-18, 3 units=-24, 4+ units=-30 cap
        self.assertEqual(compute_fidelity([Deviation("P2", impact_units=1)]).fidelity_score, 88.0)
        self.assertEqual(compute_fidelity([Deviation("P2", impact_units=2)]).fidelity_score, 82.0)
        self.assertEqual(compute_fidelity([Deviation("P2", impact_units=3)]).fidelity_score, 76.0)
        # Massive spam in P2 still caps at -30, leaving 70.0 intact for other categories
        many_p2 = [Deviation("P2", impact_units=3) for _ in range(25)]
        res = compute_fidelity(many_p2)
        self.assertEqual(res.fidelity_score, 70.0)
        self.assertEqual(res.active_deviations, 25)

    def test_worst_case_across_all_categories_floors_at_zero(self):
        all_max = [Deviation(cid, "engine", impact_units=3) for cid, *_ in CATEGORIES for _ in range(3)]
        res = compute_fidelity(all_max)
        self.assertEqual(res.fidelity_score, 0.0)
        self.assertEqual(res.grade, "F")

    def test_breakdown_deductions_sum_to_score(self):
        devs = [
            Deviation("P1", impact_units=1),
            Deviation("P2", impact_units=3),
            Deviation("P3", impact_units=2),
            Deviation("P5", impact_units=1),
        ]
        res = compute_fidelity(devs)
        total_ded = sum(c.deducted for c in res.categories)
        self.assertAlmostEqual(100.0 - total_ded, res.fidelity_score, places=1)
        # P1:-14, P2:-24, P3:-12, P5:-2 => -52 => 48.0 (Grade D)
        self.assertEqual(res.fidelity_score, 48.0)
        self.assertEqual(res.grade, "D")


class TestTwoPillarFairness(unittest.TestCase):
    def test_menu_bias_never_deducts_from_fidelity_score(self):
        bias = [Deviation(bid, "menu_bias") for bid, *_ in BIAS_FACTORS]
        res = compute_fidelity(bias)
        self.assertEqual(res.fidelity_score, 100.0)
        self.assertEqual(res.grade, "A+")
        self.assertEqual(res.menu_bias, 30.0)
        self.assertEqual(res.active_deviations, 0)

    def test_menu_bias_deduplicated_by_code(self):
        # Two launchers both setting Series S (B1) still count B1 once (+10)
        res = compute_fidelity([
            Deviation("B1", "menu_bias"),
            Deviation("B1", "menu_bias"),
            Deviation("B2", "menu_bias"),
        ])
        self.assertEqual(res.menu_bias, 18.0)
        b1 = next(b for b in res.bias_factors if b.code == "B1")
        self.assertEqual((b1.active, b1.count), (True, 2))

    def test_opt_in_and_menu_switches_cost_zero(self):
        res = compute_fidelity([
            Deviation("P1", state="opt_in"),
            Deviation("B3", "menu_bias", state="opt_in"),
            Deviation("P1", state="menu_switch"),
            Deviation("P3", state="upper_limit"),
            Deviation("P2", state="possible", impact_units=3),
        ])
        self.assertEqual((res.fidelity_score, res.menu_bias), (100.0, 0.0))
        self.assertEqual((res.opt_in_controls, res.menu_switches, res.upper_limits), (2, 1, 1))

    def test_one_shortcut_counts_once_however_many_code_sites(self):
        one = compute_fidelity([Deviation("P1", impact_units=2, group="async")])
        four = compute_fidelity([Deviation("P1", impact_units=2, group="async")]
                                + [Deviation("P1", impact_units=1, group="async")] * 3)
        self.assertEqual((one.fidelity_score, one.active_deviations), (79.0, 1))
        self.assertEqual((four.fidelity_score, four.active_deviations), (79.0, 1))
        two = compute_fidelity([Deviation("P1", group="async"), Deviation("P1", group="watchdog")])
        self.assertEqual((two.fidelity_score, two.active_deviations), (79.0, 2))

    def test_shortcut_across_categories_counts_in_the_most_severe_one(self):
        res = compute_fidelity([Deviation("P5", group="x"), Deviation("P1", group="x")])
        self.assertEqual((res.fidelity_score, res.active_deviations), (86.0, 1))

    def test_removed_finding_goes_to_hall_of_fixes_with_zero_penalty(self):
        res = compute_fidelity([Deviation("P1", state="fixed")])
        self.assertEqual((res.fidelity_score, res.fixed_deviations, res.active_deviations), (100.0, 1, 0))

    def test_inherited_counts_fully_and_splits_own_vs_inherited(self):
        res = compute_fidelity([
            Deviation("P2", "engine", inherited=False),
            Deviation("P2", "engine", inherited=True),
        ])
        self.assertEqual(res.fidelity_score, 82.0)  # 100 - (12 + 6)
        self.assertEqual((res.own_deviations, res.inherited_deviations), (1, 1))
        p2 = next(c for c in res.categories if c.category == "P2")
        self.assertEqual((p2.own_count, p2.inherited_count), (1, 1))

    def test_held_back_findings_cost_nothing(self):
        res = compute_fidelity([
            Deviation("P1", state="held_back"),
            Deviation("B1", "menu_bias", state="held_back"),
            Deviation("P3"),
        ])
        self.assertEqual((res.fidelity_score, res.menu_bias, res.held_back), (92.0, 0.0, 2))


class TestGradesAndHelpers(unittest.TestCase):
    def test_grade_boundaries(self):
        cases = [(100.0, "A+"), (95.0, "A+"), (94.9, "A"), (90.0, "A"),
                 (80.0, "B"), (65.0, "C"), (45.0, "D"), (44.9, "F"), (0.0, "F")]
        for sc, expected in cases:
            self.assertEqual(grade_for(sc)[0], expected, sc)

    def test_round_half_up(self):
        self.assertEqual(round_half_up(6.25), 6.3)
        self.assertEqual(round_half_up(94.95), 95.0)

    def test_anf11_inactive_after_30_days(self):
        now = datetime(2026, 12, 21, tzinfo=timezone.utc)
        self.assertTrue(is_inactive(now - timedelta(days=31), now))
        self.assertFalse(is_inactive(now - timedelta(days=29), now))

    def test_unknown_category_or_pillar_raises(self):
        with self.assertRaises(ValueError):
            compute_fidelity([Deviation("H1", "engine")])
        with self.assertRaises(ValueError):
            compute_fidelity([Deviation("P1", "unknown_pillar")])
        with self.assertRaises(ValueError):
            compute_fidelity([Deviation("P1", state="skipped")])


if __name__ == "__main__":
    unittest.main()
