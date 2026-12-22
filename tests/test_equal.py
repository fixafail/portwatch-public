"""DEC-055: the same code line has the same result in every build."""
import unittest
from pathlib import Path
from unittest import mock

from portwatch import __main__ as cli
from portwatch import db, equal, judge, prefilter
from tests.test_crawl import commit
from tests.test_evaluate import CLEAR, FakeAI
from tests.test_parallel import ParallelFixture

HACK = '  if (getenv("LARP_SKIP_BAKE")) return; // HACK: skip bake draw\n'


class EqualFixture(ParallelFixture):
    N = 3

    def setUp(self):
        super().setUp()
        for i in range(self.N):  # same line in the same function, other surroundings: three separate questions
            commit(self.origin_of(i), "shared.cpp", "// nothing\n")
            commit(self.origin_of(i), f"own{i}.cpp", "// nothing\n")
            commit(self.origin_of(i), "bake.rs", f"fn bake() {{\n  let build = {i};\n{HACK.replace('LARP', f'P{i}')}}}\n")
        self.run_cli(cli.cmd_crawl)

    def origin_of(self, i):
        return Path(self.tmp.name) / f"build{i}"

    def audit(self, review, first=None, second=None, checker=None, menu=None):
        """`review`: answer per build number."""
        by_build = lambda block: next((review[i] for i in range(self.N) if f"let build = {i};" in block), CLEAR)
        a, b = FakeAI(by_build), FakeAI(by_build, name="codex")
        a.equal, b.equal = first or {}, second if second is not None else first or {}
        a.menu = menu or {}
        self.con_reset()
        rc, out = self.run_cli(cli.cmd_evaluate, {"primary": a, "triage": a, "reviewer": b, "checker": checker})
        self.assertEqual(rc, 0, out)
        rows = self.rows("SELECT slug, state, category, impact_units, audit_note FROM findings JOIN repos ON repos.id=repo_id "
                         "WHERE state != 'withdrawn' ORDER BY 1")
        scores = [r[0] for r in self.rows("SELECT fidelity_score FROM scores JOIN repos ON repos.id=repo_id ORDER BY slug")]
        return a, rows, scores

    def con_reset(self):
        con = db.connect(self.cfg.data_dir / "portwatch.db")
        for t in ("findings", "ai_answers", "scores", "evaluations"):
            con.execute(f"DELETE FROM {t}")
        con.commit()
        con.close()


class TestEqual(EqualFixture):
    def test_same_line_counts_everywhere_if_both_confirm_it(self):
        a, rows, scores = self.audit([{}, CLEAR, CLEAR])
        self.assertEqual([r[1] for r in rows], ["active"] * 3)
        self.assertEqual((len(set(scores)), a.calls.count("equal")), (1, 1))
        self.assertLess(scores[0], 100)
        self.assertIn("same code counts in another port", rows[1][4])

    def test_other_code_behind_the_line_stays_free(self):
        _, rows, scores = self.audit([{}, CLEAR, CLEAR], {"result": "differs"})
        self.assertEqual(([r[0] for r in rows], scores[1:]), (["test/build0"], [100.0, 100.0]))

    def test_both_find_it_wrong_then_it_counts_nowhere(self):
        _, rows, scores = self.audit([{}, CLEAR, CLEAR], {"result": "wrong", "reason": "The result is the same."})
        self.assertEqual((rows[0][1], scores), ("held_back", [100.0] * 3))
        self.assertIn("The result is the same.", rows[0][4])

    def test_no_agreement_costs_the_other_build_nothing(self):
        _, rows, scores = self.audit([{}, CLEAR, CLEAR], None, {"result": "differs"})
        self.assertEqual(([r[1] for r in rows], scores[1:]), (["active", "held_back", "held_back"], [100.0, 100.0]))

    def test_unproven_answer_does_not_add_points(self):
        _, _, scores = self.audit([{}, CLEAR, CLEAR], {"quote": "not in the source"})
        self.assertEqual(scores[1:], [100.0, 100.0])

    def test_lowest_filing_counts_for_all(self):
        a, rows, scores = self.audit([{}, {"category": "P5"}, {}])
        self.assertEqual(([r[2] for r in rows], len(set(scores)), a.calls.count("equal")), (["P5"] * 3, 1, 0))

    def test_third_check_also_sees_added_findings(self):
        checker = FakeAI({"refuted": True, "ground": "misread", "quote": "let build = 1;"}, name="antigravity")
        _, rows, scores = self.audit([{}, CLEAR, CLEAR], checker=checker)
        self.assertEqual([r[1] for r in rows], ["active", "held_back", "active"])

    def test_failed_comparison_stores_nothing(self):
        with mock.patch.object(equal, "run", side_effect=RuntimeError("limit")):
            a = FakeAI(name="claude")
            rc, out = self.run_cli(cli.cmd_evaluate, {"primary": a, "triage": a, "reviewer": FakeAI(name="codex"), "checker": None})
        self.assertEqual((rc, self.rows("SELECT * FROM scores"), self.rows("SELECT * FROM findings")), (1, [], []), out)


class TestRules(unittest.TestCase):
    def test_place_ignores_project_prefix_and_separates_functions(self):
        code = lambda p, fn: [f"fn {fn}() {{", f'    if on("{p}_WAIT") {{ return; }}', "}", f"const {p}_WAIT: u32 = 1;"]
        a, b, c = code("LARP", "wait"), code("VCRR", "wait"), code("LARP", "other")
        self.assertEqual(equal.place(a, "x/make.rs", 2), equal.place(b, "y/make.rs", 2))
        self.assertNotEqual(equal.place(a, "x/make.rs", 2), equal.place(c, "x/make.rs", 2))
        self.assertEqual(equal.place(a, "x/make.rs", 4)[1], "make.rs")

    def test_functions_with_a_common_name_need_the_same_file(self):
        code = ["pub fn install(base: usize) {"]
        self.assertNotEqual(equal.place(code, "a/weather.rs", 1), equal.place(code, "a/poolfull.rs", 1))
        self.assertEqual(equal.place(code, "a/poolfull.rs", 1), equal.place(code, "b/poolfull.rs", 1))

    def test_switch_needs_the_default_line_of_this_build(self):
        yes = {"result": "applies", "quote": "return skip_it();", "default_evidence": None}
        shown = "return skip_it();\nlet on = true_by_default();"
        view = lambda x, is_switch: judge.equal_answer(x, shown, is_switch)
        self.assertEqual((view(yes, False), view(yes, True)), ("applies", "unclear"))
        self.assertEqual(view({**yes, "default_evidence": "let on = true_by_default();"}, True), "applies")
        self.assertEqual(view({**yes, "quote": "not in the source"}, False), "unclear")

    def test_points_and_taking_back_need_both(self):
        table = {("applies", "applies"): judge.ACTIVE, ("applies", "unclear"): judge.HELD_BACK,
                 ("applies", "differs"): judge.HELD_BACK, ("wrong", "wrong"): "wrong", ("wrong", "differs"): "differs",
                 ("differs", "unclear"): judge.CLEAR, ("unclear", "unclear"): judge.CLEAR}
        self.assertEqual({k: judge.equal(*k) for k in table}, table)

    def test_menu_code_is_found_by_name_and_tests_are_left_out(self):
        texts = {"crates/game/src/settings.rs": 'row("Far textures", Switch::TextureThinning);\n',
                 "crates/gpu/src/mem.rs": "fn ask_texture_thinning() {}\n",
                 "launcher/src/run.rs": '#[cfg(test)]\nmod tests {\n    fn t() { set("LARP_TEXTURE_THINNING"); }\n}\n'}
        found = prefilter.MenuCode(texts).mentions(prefilter.switch_names('on("LARP_TEXTURE_THINNING")'))
        self.assertIn("Far textures", found)
        self.assertNotIn("mem.rs", found)
        self.assertNotIn("run.rs", found)


    def test_a_name_used_everywhere_is_shown_where_it_has_a_label(self):
        texts = {f"launcher/a{i}.rs": "let stream_budget = 1;\n" * 30 for i in range(4)}
        texts["launcher/z.ps1"] = "Add-Choice 'stream_budget' 'Streaming budget' @(@('The own one', 'title'))\n"
        self.assertIn("The own one", prefilter.MenuCode(texts).mentions({"stream_budget"}))

    def test_next_round_shows_only_new_places(self):
        search = prefilter.MenuCode({f"launcher/a{i:02}.rs": f'row("Number {i}", stream_budget);\n' for i in range(15)})
        seen = set()
        one, two = search.mentions({"stream_budget"}, seen=seen), search.mentions({"stream_budget"}, seen=seen)
        self.assertEqual((one.count("row("), two.count("row("), search.mentions({"stream_budget"}, seen=seen)), (10, 5, ""))
        self.assertFalse({l for l in one.splitlines() if "row(" in l} & {l for l in two.splitlines() if "row(" in l})

    def test_places_that_set_a_switch(self):
        texts = {"a.ps1": "function Set-Env {\n    # all cards\n    if ($family -eq 'X') {\n" + "        $a = 1\n" * 9
                          + "        $env:LARP_LEAVE_OUT = 'abc'\n    }\n}\n",
                 "b.rs": 'const D: &[(&str, &str)] = &[\n    ("VCRR_POOL", "0"),\n];\nfn f() { set_var("VCRR_POOL", "1"); }\n',
                 "c.rs": 'let on = env::var("LARP_POOL").is_ok();\n("OLD_POOL", "LARP_POOL"),\n// ("LARP_POOL", "3")\n'
                         'if $env:LARP_POOL == 1 {}\nparse("LARP_POOL", "POOL-FLAG", false)\n',
                 "tests_x.rs": 'set_var("LARP_POOL", "1");\n'}
        got = prefilter.setters(texts, {"POOL", "LEAVE_OUT"})
        self.assertEqual({(p, lo) for p, lo, _ in got["POOL"]}, {("b.rs", 1)})
        above = "\n".join("\n".join(ls) for _, _, ls in got["LEAVE_OUT"])
        self.assertIn("function Set-Env", above)
        self.assertIn("if ($family -eq 'X')", above)
        self.assertEqual(prefilter.setters(texts, set()), {})


class TestPerfEqual(unittest.TestCase):
    """DEC-066: the same code gets the same answer about saved work in every build."""

    def build(self, slug, verdict, shown="if skip_glass() { return; }", group=None, more=None):
        from types import SimpleNamespace
        f = lambda v: {"line_text": "  if skip_glass() { return; }", "group_key": group, "perf": v, "perf_from": None,
                       "perf_how": "skips_work" if v == judge.SAVES_WORK else "none", "perf_reason": "The pass is skipped.",
                       "perf_quote": "if skip_glass() { return; }" if v != judge.NOT_SHOWN else "", "perf_fps": "", "perf_sha": None}
        found = {"k1": f(verdict), **({"k2": {**f(verdict), "line_text": "other_site();"}} if more else {})}
        return SimpleNamespace(slug=slug, found=found, material={"k1": SimpleNamespace(shown=shown)})

    @staticmethod
    def has(a, quote):
        return quote in a.material["k1"].shown

    def test_a_proof_holds_for_the_same_code_and_its_whole_shortcut(self):
        a, b = self.build("a/one", judge.SAVES_WORK), self.build("b/two", judge.NOT_SHOWN, group="g", more=True)
        self.assertEqual(equal.perf([a, b], self.has), 2)
        self.assertEqual({f["perf"] for f in b.found.values()}, {judge.SAVES_WORK})
        self.assertEqual(b.found["k2"]["perf_from"], "a/one")

    def test_a_taken_proof_passes_on_through_the_other_lines_of_a_shortcut(self):
        a, b = self.build("a/one", judge.SAVES_WORK), self.build("b/two", judge.NOT_SHOWN, group="g", more=True)
        c = self.build("c/three", judge.NOT_SHOWN)
        c.found["k1"]["line_text"] = "other_site();"     # only the second line of b's shortcut is in c
        equal.perf([a, b, c], self.has)
        self.assertEqual((c.found["k1"]["perf"], c.found["k1"]["perf_from"]), (judge.SAVES_WORK, "a/one"))

    def test_each_proof_is_tried_until_one_quote_is_in_the_build(self):
        a, b = self.build("a/one", judge.SAVES_WORK), self.build("b/two", judge.SAVES_WORK)
        a.found["k1"]["perf_quote"] = "only_in_a();"
        c = self.build("c/three", judge.NOT_SHOWN)
        equal.perf([a, b, c], self.has)
        self.assertEqual((c.found["k1"]["perf"], c.found["k1"]["perf_from"]), (judge.SAVES_WORK, "b/two"))

    def test_no_proof_where_the_quoted_code_is_not_shown(self):
        a, b = self.build("a/one", judge.SAVES_WORK), self.build("b/two", judge.NOT_SHOWN, shown="something else")
        self.assertEqual(equal.perf([a, b], self.has), 0)
        self.assertEqual(b.found["k1"]["perf"], judge.NOT_SHOWN)

    def test_opposite_proofs_leave_it_open_everywhere(self):
        a, b, c = (self.build("a/one", judge.SAVES_WORK), self.build("b/two", judge.NO_SAVING),
                   self.build("c/three", judge.NOT_SHOWN))
        equal.perf([a, b, c], self.has)
        self.assertEqual([x.found["k1"]["perf"] for x in (a, b, c)], [judge.NOT_SHOWN] * 3)


class TestOtherWays(EqualFixture):
    """DEC-056"""

    def write(self, i, body):
        commit(self.origin_of(i), "bake.rs", f"fn bake{i if i else ''}() {{\n  let build = {i};\n{body}}}\n")

    def test_same_switch_in_other_code_is_compared(self):
        for i in (1, 2):
            commit(self.origin_of(i), "more.cpp", "".join(f'int s{n} = getenv("P{i}_OPT_{n}") != 0;\n' for n in range(6)))
            self.write(i, f'  let on = getenv("P{i}_SKIP_BAKE") == 0; // HACK: skip bake draw, other text\n')
        self.run_cli(cli.cmd_crawl)
        _, rows, scores = self.audit([{}, CLEAR, CLEAR])
        self.assertEqual(([r[1] for r in rows], len(set(scores))), (["active"] * 3, 1))

    def test_missing_code_is_looked_up_and_asked_again(self):
        for i in range(self.N):
            commit(self.origin_of(i), "pressure.rs", "fn pressure_on() -> bool {\n  true\n}\n")
        self.run_cli(cli.cmd_crawl)
        answer = lambda b: {} if "fn pressure_on" in b else {"result": "unclear", "needs": ["pressure_on"]}
        a, rows, scores = self.audit([{}, CLEAR, CLEAR], answer)
        self.assertEqual(([r[1] for r in rows], a.calls.count("equal"), len(set(scores))), (["active"] * 3, 2, 1))

    def test_objection_of_an_equal_line_is_checked_where_it_counts(self):
        a, rows, scores = self.audit([{}, CLEAR, CLEAR], {"result": "differs", "reason": "The switch needs HDR."})
        self.assertEqual((rows[0][1], scores), ("held_back", [100.0] * 3))
        self.assertIn("The switch needs HDR.", rows[0][4])
        self.assertTrue(any("objection: The switch needs HDR." in p for p in a.prompts))

    def test_one_shortcut_in_one_build_is_one_everywhere(self):
        two = lambda i: (HACK + HACK.replace("SKIP_BAKE", "SKIP_LAMP")).replace("LARP", f"P{i}")
        for i in range(self.N):
            self.write(i, two(i))
        self.run_cli(cli.cmd_crawl)
        real = FakeAI._ask

        def grouping(ai_, prompt, schema, images, tmp):     # only the first build is seen as one shortcut
            ai_.merge = "P0_SKIP" in prompt
            return real(ai_, prompt, schema, images, tmp)
        with mock.patch.object(FakeAI, "_ask", grouping):
            _, rows, scores = self.audit([{}, {}, {}])
        self.assertEqual((len(rows), len(set(scores))), (6, 1))
        self.assertEqual([r[0] for r in self.rows("SELECT COUNT(DISTINCT group_key) FROM findings WHERE state='active' "
                                                  "GROUP BY repo_id")], [1] * 3)

    def test_menu_entry_found_later_costs_nothing(self):
        commit(self.origin_of(1), "launcher/settings.rs", 'checkbox("Skip the bake", &mut cfg, "P1_SKIP_BAKE");\n')
        self.run_cli(cli.cmd_crawl)
        a, rows, scores = self.audit([{}, {}, {}], menu={"menu": "yes", "quote": 'checkbox("Skip the bake"',
                                                              "path_quote": 'getenv("P1_SKIP_BAKE")'})
        self.assertEqual(([r[1] for r in rows], scores[1]), (["active", "menu_switch", "active"], 100.0))
        # DEC-063: without the place that reads the value, the entry is only a claim
        a, rows, scores = self.audit([{}, {}, {}], menu={"menu": "yes", "quote": 'checkbox("Skip the bake"'})
        self.assertEqual([r[1] for r in rows], ["active", "active", "active"])

    def test_menu_entry_under_another_name_is_searched_again(self):
        commit(self.origin_of(1), "launcher/registry.rs", 'choice("Startup movies", "movies_mode", ["all", "off"]);\n')
        self.run_cli(cli.cmd_crawl)
        entry = {"menu": "yes", "quote": 'choice("Startup movies"', "path_quote": 'getenv("P1_SKIP_BAKE")'}
        a, rows, _ = self.audit([{}, {}, {}], menu=lambda b: entry if "Startup movies" in b else {"needs": ["movies_mode"]})
        self.assertEqual([r[1] for r in rows], ["active", "menu_switch", "active"])

    def test_quote_from_the_question_next_to_it_is_accepted(self):
        commit(self.origin_of(1), "launcher/settings.rs", 'checkbox("Skip the bake", &mut cfg, "P1_SKIP_BAKE");\n')
        self.write(1, HACK.replace("LARP", "P1") + "  let build = 1; if (lamp_off) return; // HACK: skip lamp draw\n")
        self.run_cli(cli.cmd_crawl)
        a, rows, _ = self.audit([{}, {}, {}], menu={"menu": "yes", "quote": 'checkbox("Skip the bake"',
                                                    "path_quote": 'getenv("P1_SKIP_BAKE")'})
        self.assertEqual({r[1] for r in rows if r[0] == "test/build1"}, {"menu_switch"})

    def test_switch_that_the_build_turns_off_itself_costs_nothing(self):
        commit(self.origin_of(1), "defaults.rs", '/// applied first in main\nconst DEFAULTS: &[(&str, &str)] = &[\n    ("P1_SKIP_BAKE", "0"),\n];\n')
        self.run_cli(cli.cmd_crawl)
        off = {"default": "off", "default_quote": '("P1_SKIP_BAKE", "0")', "reason": "The list sets it to 0."}
        a, rows, scores = self.audit([{}, {}, {}], menu=off)
        self.assertEqual(([r[1] for r in rows], scores[1]), (["active", "opt_in", "active"], 100.0))
        self.assertIn("The list sets it to 0.", rows[1][4])
        self.assertEqual(sum("\nPlaces that set the switches:\n" in p for p in a.prompts), 1)

    def test_list_of_names_is_no_place_of_a_switch(self):
        self.assertTrue(prefilter.is_list_entry('    "LARP_PIPELINE_WAIT_MS",'))
        self.assertFalse(prefilter.is_list_entry('let on = env::var("LARP_PIPELINE_WAIT_MS");'))


if __name__ == "__main__":
    unittest.main()
