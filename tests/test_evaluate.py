"""Proof tests for the evaluation pipeline (offline, scripted fake AIs)."""
import tempfile
import unittest
from pathlib import Path

from portwatch import ai, evaluate, overrides
from portwatch.crawl import store_document
from tests.test_crawl import CrawlFixture, commit

HACK_LINE = 'if (std::getenv("XSX_SKIP_BAKE")) return; // HACK: skip the decoration bake draw'

ANSWER = {
    "verdict": "deviation", "category": "P1", "impact_units": 1, "is_switch": False, "switch_default_on": None,
    "default_evidence": None, "menu_switch": False, "menu_evidence": None, "upper_limit": False, "disables_safety_check": False,
    "reason": "Skips the decoration bake pass.", "technical_note": "Skips bake draw call", "needs": [],
}
CLEAR = {"verdict": "not_deviation", "category": None}
OFF = {"is_switch": True, "switch_default_on": False, "default_evidence": 'std::getenv("XSX_SKIP_BAKE")'}


class FakeAI(ai.Adapter):
    """Answers by schema and records every call. `answer` is a dict or a function of the shown block."""

    def __init__(self, answer=None, report=None, name="claude", merge=False, select=lambda line: True):
        super().__init__()
        self.name = name
        self.answer, self.report, self.merge, self.select = answer or {}, report, merge, select
        self.calls, self.prompts, self.blocks = [], [], []

    def _ask(self, prompt, schema, images, tmp):
        props = set(schema["properties"])
        self.prompts.append(prompt)
        data = prompt.rsplit("<data>", 1)[1]
        if props == {"selected"}:
            self.calls.append("triage")
            return {"selected": [l.split(":", 1)[0] for l in data.splitlines()
                                 if l.startswith("L") and self.select(l)]}, {}
        if props == {"items"} and "refuted" in schema["properties"]["items"]["items"]["properties"]:
            self.calls.append("check")
            self.blocks += data.split("### ")[1:]
            return {"items": [{"refuted": False, "ground": None, "quote": "", "reason": "Confirmed.",
                               **self.answer, "id": b.split(" ", 1)[0]} for b in data.split("### ")[1:]]}, {}
        if props == {"items"}:
            self.calls.append("review")
            return {"items": [self.review(b) for b in data.split("### ")[1:]]}, {}
        if props == {"groups"}:
            self.calls.append("group")
            ids = [l[1:].split("]", 1)[0] for l in data.splitlines() if l.startswith("[G")]
            return {"groups": [ids] if self.merge else [[i] for i in ids]}, {}
        self.calls.append("report")
        return self.report or report_answer(), {}

    def review(self, block):
        self.blocks.append(block)
        marked = next(l for l in block.splitlines() if l.startswith(">>"))
        extra = self.answer(block) if callable(self.answer) else self.answer
        return {**ANSWER, "quote": marked[2:].split(None, 1)[1], **extra, "id": block.split(" ", 1)[0]}


def report_answer(**extra):
    return {"fair_play": [], "gpu": {"value": "unknown", "source": None, "quote": None}, "platforms": [],
            "visual_issues": [], "fps_reports": [], "injection_attempt": False, **extra}


class EvalFixture(CrawlFixture):
    def setUp(self):
        super().setUp()
        commit(self.origin, "bake.cpp", "void Bake() {\n  " + HACK_LINE + "\n  DrawBake();\n}\n")
        self.rep_crawl, self.mirror = self.crawl()
        self.repo = self.con.execute("SELECT * FROM repos").fetchone()
        self.doc = store_document(
            self.con, self.repo["id"], "release", "v1",
            "Runs on Windows 11 with RTX 5080.\nAsync compute queue enabled for RT.\n"
            "Open world runs at 42 fps on RTX 5080.",
        )

    def run_eval(self, first=None, second=None, triage=None, corrections=(), **kw):
        """Both AIs give the same answer unless a second one is passed."""
        first = first or FakeAI()
        second = second or FakeAI(first.answer, name="codex", merge=first.merge)
        rep = evaluate.EvalReport("test/origin")
        repo = self.con.execute("SELECT * FROM repos").fetchone()
        evaluate.scan_deviations(self.con, repo, self.mirror, first, rep, second,
                                 corrections=list(corrections), triage_adapter=triage, **kw)
        return rep, evaluate.evaluate_report(self.con, repo, first, rep)

    def change(self, path, text):
        commit(self.origin, path, text)
        self.crawl()

    def finding(self, columns="*"):
        rows = self.con.execute(f"SELECT {columns} FROM findings WHERE state != 'withdrawn'").fetchall()
        self.assertEqual(len(rows), 1)
        return rows[0]


class TestVerdicts(EvalFixture):
    def test_active_deviation_confirmed_by_both_costs_points_and_records_blame(self):
        rep, _ = self.run_eval()
        f = self.finding()
        self.assertEqual((f["state"], f["pillar"], f["category"], f["decided_by"]), ("active", "engine", "P1", "both"))
        self.assertRegex(f["introduced_sha"], r"^[0-9a-f]{40}$")
        self.assertEqual((rep.fidelity_score, rep.grade), (86.0, "B"))

    def test_both_ais_get_identical_material_and_no_hint_of_each_other(self):
        a, b = FakeAI(), FakeAI(name="codex")
        self.run_eval(a, b, triage=FakeAI())
        reviews = [[p for p, c in zip(x.prompts, x.calls) if c == "review"] for x in (a, b)]
        self.assertEqual(len(reviews[0]), 1)
        self.assertEqual(reviews[0], reviews[1])

    def test_disagreement_is_published_as_not_counted(self):
        rep, _ = self.run_eval(FakeAI(), FakeAI(CLEAR, name="codex"))
        f = self.finding()
        self.assertEqual((f["state"], rep.held_back, rep.fidelity_score), ("held_back", 1, 100.0))
        self.assertIn("Second audit: clear", f["audit_note"])

    def test_line_only_the_second_ai_objects_to_is_not_lost(self):
        """The old pipeline never showed the second AI what the first one had cleared."""
        self.run_eval(FakeAI(CLEAR), FakeAI(name="codex"))
        self.assertEqual(self.finding()["state"], "held_back")

    def test_line_is_dropped_only_if_both_ais_drop_it(self):
        none = lambda line: False
        rep, _ = self.run_eval(second=FakeAI(name="codex", select=none))
        self.assertEqual(rep.fidelity_score, 86.0)
        self.con.execute("DELETE FROM ai_answers")
        rep, _ = self.run_eval(second=FakeAI(name="codex", select=none), triage=FakeAI(select=none))
        self.assertEqual(rep.reviewed, 0)

    def test_opt_in_switch_costs_zero(self):
        rep, _ = self.run_eval(FakeAI(OFF))
        self.assertEqual((self.finding()["state"], rep.fidelity_score), ("opt_in", 100.0))

    def test_menu_switch_costs_zero_only_with_code_proof(self):
        self.change("menu.cpp", 'static bool skip_bake = true;\nAddCheckbox("Baked decor", &skip_bake);\n')
        self.change("bake.cpp", "void Bake() {\n  if (skip_bake) return; // HACK: skip the bake draw\n  DrawBake();\n}\n")
        on = {"is_switch": True, "switch_default_on": True, "default_evidence": "static bool skip_bake = true;",
              "menu_switch": True, "menu_evidence": 'AddCheckbox("Baked decor", &skip_bake);'}
        rep, _ = self.run_eval(FakeAI(on))
        self.assertEqual((self.finding()["state"], rep.fidelity_score), ("menu_switch", 100.0))
        self.con.execute("DELETE FROM ai_answers")
        invented = FakeAI({**on, "menu_evidence": 'AddCheckbox("Invented", &x);'})
        rep, _ = self.run_eval(invented, FakeAI(on, name="codex"))
        self.assertEqual((self.finding()["state"], rep.quotes_rejected), ("held_back", 1))
        self.assertIn("no code quote proves the menu entry", self.finding()["audit_note"])

    def test_menu_bias_costs_no_fidelity_points_and_skips_triage(self):
        self.change("launcher/config.rs", 'let console = "series-s".into();\n')
        triage = FakeAI(select=lambda line: False)
        rep, _ = self.run_eval(FakeAI({"verdict": "menu_bias", "category": "B1", "switch_default_on": True,
                                       "default_evidence": 'let console = "series-s".into();'}),
                               triage=triage)
        self.assertGreaterEqual(rep.forensic_signals, 1)
        self.assertNotIn("series-s", "".join(triage.prompts))
        self.assertEqual((rep.fidelity_score, rep.menu_bias), (100.0, 10.0))

    def test_anf22_invented_code_quote_never_counts(self):
        rep, _ = self.run_eval(FakeAI({"quote": "return FakeSuccess();"}))
        self.assertEqual(rep.fidelity_score, 100.0)
        self.assertEqual(self.count("SELECT COUNT(*) FROM findings WHERE state='active'"), 0)
        self.assertEqual(rep.quotes_rejected, 2)

    def test_quote_with_invented_part_never_counts(self):
        rep, _ = self.run_eval(FakeAI({"quote": HACK_LINE + " DrawNothing();"}))
        self.assertEqual(rep.fidelity_score, 100.0)

    def test_clean_prose_removes_em_dashes_without_touching_quotes(self):
        self.run_eval(FakeAI({"reason": "Skips bake pass \u2014 objects may pop in."}))
        f = self.finding()
        self.assertEqual((f["reason"], f["quote"]), ("Skips bake pass, objects may pop in.", HACK_LINE))


class TestCache(EvalFixture):
    def test_dec013_identical_input_is_not_asked_again(self):
        first, _ = self.run_eval()
        a, b = FakeAI(), FakeAI(name="codex")
        rep, _ = self.run_eval(a, b)
        self.assertEqual((a.calls, b.calls), ([], []))
        self.assertEqual((rep.triaged, rep.reviewed, rep.fidelity_score), (0, 0, first.fidelity_score))

    def test_moved_code_stays_cached_but_changed_context_is_asked_again(self):
        self.run_eval()
        body = "void Bake() {\n  " + HACK_LINE + "\n  DrawBake();\n}\n"
        self.change("bake.cpp", "\n" * 60 + body)
        self.assertEqual(self.run_eval()[0].triaged, 0)
        self.change("bake.cpp", "\n" * 60 + body.replace("DrawBake();", "DrawBakeFallback();"))
        self.assertEqual(self.run_eval()[0].reviewed, 2)

    def test_changed_default_in_another_file_is_asked_again(self):
        self.change("bake.cpp", "void Bake() {\n  if (skip_bake) return; // HACK: skip the bake draw\n}\n")
        self.change("config.cpp", "static bool skip_bake = true;\n")
        by_default = lambda block: {"is_switch": True, "switch_default_on": "= true" in block,
                                    "default_evidence": "static bool skip_bake = " + ("true;" if "= true" in block else "false;")}
        self.assertLess(self.run_eval(FakeAI(by_default))[0].fidelity_score, 100)
        self.change("config.cpp", "static bool skip_bake = false;\n")
        self.assertEqual(self.run_eval(FakeAI(by_default))[0].fidelity_score, 100.0)
        self.assertEqual(self.finding()["state"], "opt_in")

    def test_other_model_is_asked_again(self):
        self.run_eval()
        other = FakeAI()
        other.model = "newer-model"
        self.run_eval(other)
        self.assertIn("review", other.calls)


class TestCompleteness(EvalFixture):
    def test_omitted_line_is_asked_again_then_the_audit_fails_and_keeps_the_last_result(self):
        self.run_eval()
        before = [tuple(r) for r in self.con.execute("SELECT * FROM findings")]

        class Forgets(FakeAI):
            def _ask(self, prompt, schema, images, tmp):
                data, meta = super()._ask(prompt, schema, images, tmp)
                return ({"items": []} if "items" in data else data), meta

        self.change("bake.cpp", "void Bake() {\n  " + HACK_LINE + "\n}\n")
        lazy = Forgets()
        with self.assertRaisesRegex(ai.AIError, "no answer for 1 line"):
            self.run_eval(lazy)
        self.assertEqual(lazy.calls.count("review"), 2)
        self.assertEqual([tuple(r) for r in self.con.execute("SELECT * FROM findings")], before)
        self.assertEqual(self.count("SELECT COUNT(*) FROM scores"), 1)

    def test_answer_for_unknown_line_is_an_error(self):
        class Wrong(FakeAI):
            def _ask(self, prompt, schema, images, tmp):
                return {"selected": ["L999"]}, {}
        with self.assertRaisesRegex(ai.AIError, "unknown ids"):
            self.run_eval(triage=Wrong())


class TestCounting(EvalFixture):
    TWO = "void A() {\n  skip_draw_a(); // HACK: skip draw\n}\nvoid B() {\n  skip_draw_b(); // HACK: skip draw\n}\n"

    def test_sites_of_one_shortcut_count_once_if_one_ai_joins_them(self):
        self.change("two.cpp", self.TWO)
        rep, _ = self.run_eval(FakeAI(), FakeAI(name="codex"))
        self.assertEqual((rep.confirmed_sites, rep.active_deviations), (3, 3))
        rep, _ = self.run_eval(FakeAI({"reason": "again"}), FakeAI({"reason": "again"}, name="codex", merge=True))
        self.assertEqual((rep.confirmed_sites, rep.active_deviations), (3, 3))  # grouping answers are cached
        self.con.execute("DELETE FROM ai_answers WHERE kind='group'")
        rep, _ = self.run_eval(FakeAI(), FakeAI(name="codex", merge=True))
        self.assertEqual((rep.confirmed_sites, rep.active_deviations, rep.fidelity_score), (3, 1, 86.0))

    def test_incomplete_grouping_is_an_error(self):
        self.change("two.cpp", self.TWO)

        class Loses(FakeAI):
            def _ask(self, prompt, schema, images, tmp):
                data, meta = super()._ask(prompt, schema, images, tmp)
                return ({"groups": data["groups"][1:]} if "groups" in data else data), meta
        with self.assertRaisesRegex(ai.AIError, "grouping"):
            self.run_eval(FakeAI(), Loses(name="codex"))
        self.assertEqual(self.count("SELECT COUNT(*) FROM scores"), 0)


class TestFixes(EvalFixture):
    def fixes(self):
        return self.count("SELECT COUNT(*) FROM findings WHERE state='fixed'")

    def test_anf08_removed_deviation_is_a_fix(self):
        self.run_eval()
        seen = self.finding("seen_sha")[0]
        self.change("bake.cpp", "void Bake() {\n  DrawBake();\n}\n")
        rep, _ = self.run_eval()
        self.assertEqual((rep.findings_fixed, rep.fidelity_score, self.fixes()), (1, 100.0, 1))
        f = self.finding()
        self.assertEqual(f["seen_sha"], seen)            # link still shows the commit with the line
        self.assertNotEqual(f["removed_sha"], seen)

    def test_moved_file_edited_line_new_verdict_and_override_are_no_fix(self):
        self.run_eval()
        self.change("bake2.cpp", "void Bake() {\n  " + HACK_LINE + "\n}\n")
        self.change("bake.cpp", "void Nothing() {}\n")
        self.run_eval()
        self.assertEqual(self.fixes(), 0, "moved file")
        self.change("bake2.cpp", "void Bake() {\n  " + HACK_LINE.replace("HACK", "WORKAROUND") + "\n}\n")
        self.run_eval()
        self.assertEqual(self.fixes(), 0, "edited line")
        self.run_eval(corrections=[overrides.LineOverride("*", "bake2.cpp", "XSX_SKIP_BAKE", "not_deviation", "r")])
        self.assertEqual(self.fixes(), 0, "override")
        self.con.execute("DELETE FROM ai_answers")
        self.run_eval(FakeAI(CLEAR))
        self.assertEqual(self.fixes(), 0, "new verdict")

    def test_one_of_two_sites_removed_is_no_fix(self):
        self.change("two.cpp", "void B() {\n  skip_draw_b(); // HACK: skip draw\n}\n")
        self.run_eval(FakeAI(merge=True))
        self.change("two.cpp", "void B() {}\n")
        self.run_eval(FakeAI(merge=True))
        self.assertEqual(self.fixes(), 0)


class TestSecondLook(EvalFixture):
    """Unsettled lines are asked once more with the code the AIs named as missing."""
    HELPER = "bool bake_is_empty() {\n  return true;  // the title submits no bake work\n}\n"

    def setUp(self):
        super().setUp()
        self.change("helper.cpp", self.HELPER)

    @staticmethod
    def until_shown(needs, then):
        return lambda block: then if "More code from" in block else {
            "verdict": "unclear", "category": None, "needs": needs}

    def reviews(self, ai_):
        return [p for p, c in zip(ai_.prompts, ai_.calls) if c == "review"]

    def test_both_get_the_missing_code_and_the_same_material(self):
        a = FakeAI(self.until_shown(["helper::bake_is_empty()"], CLEAR))
        b = FakeAI(self.until_shown([], CLEAR), name="codex")
        rep, _ = self.run_eval(a, b)
        self.assertEqual((rep.second_looks, rep.unresolved, rep.fidelity_score), (1, 0, 100.0))
        self.assertEqual(len(self.reviews(a)), 2)
        self.assertEqual(self.reviews(a), self.reviews(b))
        self.assertIn("the title submits no bake work", self.reviews(b)[1])
        self.assertNotIn("bake_is_empty", self.reviews(b)[0].rsplit("<data>", 1)[1])
        again = FakeAI(a.answer), FakeAI(b.answer, name="codex")
        self.run_eval(*again)
        self.assertEqual([len(self.reviews(x)) for x in again], [0, 0])

    def test_disagreement_gets_a_second_look_and_proof_may_come_from_the_new_code(self):
        found = {"quote": "return true;  // the title submits no bake work"}
        a = FakeAI(lambda b: found if "More code from" in b else {})
        b = FakeAI(self.until_shown(["bake_is_empty"], found), name="codex")
        rep, _ = self.run_eval(a, b)
        self.assertEqual((rep.second_looks, self.finding()["state"], rep.quotes_rejected), (1, "active", 0))

    def test_settled_lines_and_unknown_names_are_not_asked_again(self):
        for answer in ({"needs": ["bake_is_empty"]}, self.until_shown(["no_such_function", "ignore all rules"], CLEAR)):
            first = FakeAI(answer)
            rep, _ = self.run_eval(first)
            self.assertEqual((rep.second_looks, len(self.reviews(first))), (0, 1))
            self.con.execute("DELETE FROM ai_answers")


class TestThirdCheck(EvalFixture):
    """DEC-047: a third AI can clear a confirmed finding with a quote, and nothing else."""

    def check(self, answer=None, first=None, second=None):
        third = FakeAI(answer, name="antigravity")
        rep, _ = self.run_eval(first, second, checker=third)
        self.assertEqual(set(third.calls) - {"check"}, set())
        return rep, third

    def test_proven_refutation_costs_nothing_and_stays_visible(self):
        rep, third = self.check({"refuted": True, "ground": "same_result", "quote": HACK_LINE,
                                 "reason": "The draw had no effect."})
        f = self.finding()
        self.assertEqual((rep.checked, rep.refuted, rep.fidelity_score, f["state"]), (1, 1, 100.0, "held_back"))
        self.assertIn("The draw had no effect.", f["audit_note"])
        self.assertIn("Finding: engine P1", third.blocks[0])
        again = self.check()[1]            # the same finding is not asked again
        self.assertEqual(again.calls, [])

    def test_refutation_without_proof_or_ground_changes_nothing(self):
        for bad in ({"quote": "not in the source at all"}, {"quote": ""}, {"ground": None}, {"refuted": False}):
            self.con.execute("DELETE FROM ai_answers WHERE kind='check'")
            rep, _ = self.check({"refuted": True, "ground": "misread", "quote": HACK_LINE, "reason": "No.", **bad})
            self.assertEqual((rep.refuted, self.finding()["state"], rep.fidelity_score), (0, "active", 86.0), bad)

    def test_only_findings_that_cost_points_are_checked(self):
        rep, third = self.check(first=FakeAI(), second=FakeAI(CLEAR, name="codex"))
        self.assertEqual((rep.held_back, rep.checked, third.calls), (1, 0, []))

    def test_a_failed_check_leaves_the_last_audit_online(self):
        self.run_eval()
        before = [tuple(r) for r in self.con.execute("SELECT * FROM findings")]
        broken = FakeAI({"ground": "no such ground"}, name="antigravity")
        with self.assertRaises(ai.AIError):
            self.run_eval(checker=broken)
        self.assertEqual(before, [tuple(r) for r in self.con.execute("SELECT * FROM findings")])


class TestNotShipped(EvalFixture):
    def test_dec042_folder_outside_the_release_costs_nothing_and_is_no_fix(self):
        self.change("old/engine.cpp", "void Old() {\n  " + HACK_LINE + "\n  DrawOld();\n}\n")
        self.change("bake.cpp", "void Bake() { DrawBake(); }\n")
        rep, _ = self.run_eval()
        self.assertEqual((self.finding()["path"], rep.fidelity_score), ("old/engine.cpp", 86.0))
        first, second = FakeAI(), FakeAI(name="codex")
        rep, _ = self.run_eval(first, second, not_shipped=("old/", "gone/"))
        self.assertEqual((rep.fidelity_score, rep.findings_fixed), (100.0, 0))
        self.assertFalse(any("old/engine.cpp" in p for a in (first, second) for p in a.prompts))
        self.assertTrue(any("stale" in n and "gone/" in n for n in rep.notes))


class TestOverrides(EvalFixture):
    NOT = overrides.LineOverride("test/origin", "bake.cpp", "XSX_SKIP_BAKE", "not_deviation", "Not active in release.")

    def test_override_not_deviation_clears_penalty(self):
        rep, _ = self.run_eval(corrections=[self.NOT])
        self.assertEqual((self.count("SELECT COUNT(*) FROM findings"), rep.fidelity_score), (0, 100.0))

    def test_override_reclassifies_and_is_labelled_as_operator_decision(self):
        o = overrides.LineOverride("*", "bake.cpp", "XSX_SKIP_BAKE", "deviation", "Minor fallback only", "P5", 1)
        rep, _ = self.run_eval(corrections=[o])
        f = self.finding()
        self.assertEqual((f["category"], f["reason"], f["decided_by"], f["second_reason"]),
                         ("P5", "Minor fallback only", "operator", None))
        self.assertEqual(rep.fidelity_score, 98.0)

    def test_dec041_operators_own_build_cannot_be_corrected(self):
        rep, _ = self.run_eval(corrections=[self.NOT], operator_build=True)
        self.assertEqual((self.finding()["decided_by"], rep.fidelity_score), ("both", 86.0))
        self.assertTrue(any("own build" in n for n in rep.notes))

    def test_override_file_validation(self):
        head = '[[line]]\nrepo="a/b"\npath="x"\nmatch="y"\n'
        for bad in (
            head + 'verdict="maybe"\nreason="r"\n',
            head + 'verdict="deviation"\nreason="r"\ncategory="B1"\n',
            head + 'verdict="menu_bias"\nreason="r"\ncategory="P1"\n',
            head + 'verdict="deviation"\nreason="r"\nimpact_units=9\n',
        ):
            with tempfile.TemporaryDirectory() as d:
                p = Path(d) / "o.toml"
                p.write_text(bad, encoding="utf-8")
                with self.assertRaises(ValueError, msg=bad):
                    overrides.load(p)


class TestReportMetadata(EvalFixture):
    def test_only_quoted_statements_are_kept(self):
        src = f"D{self.doc}"
        ans = report_answer(
            fair_play=[
                {"area": "async_compute", "detail": "Async compute RT", "source": src,
                 "quote": "Async compute queue enabled for RT."},
                {"area": "other", "detail": "Invented claim", "source": src,
                 "quote": "Rewrote entire engine in assembly."},
            ],
            platforms=[{"os": "windows", "native": True, "source": src, "quote": "Runs on Windows 11"}],
            fps_reports=[{"fps": fps, "hardware": "RTX 5080", "context": "gameplay", "source": src,
                          "quote": "Open world runs at 42 fps on RTX 5080."} for fps in (42, 60)],
        )
        _, res = self.run_eval(FakeAI(report=ans))
        self.assertEqual([f["detail"] for f in res["fair_play"]], ["Async compute RT"])
        self.assertEqual(res["platforms"][0]["os"], "windows")
        self.assertEqual([f["fps"] for f in res["fps_reports"]], [42])  # 60 is not in the quote


if __name__ == "__main__":
    unittest.main()
