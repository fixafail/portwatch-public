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
        self.effect, self.equal, self.menu, self.perf, self.preset = {}, {}, {}, {}, {}

    def _ask(self, prompt, schema, images, tmp):
        props = set(schema["properties"])
        self.prompts.append(prompt)
        data = prompt.rsplit("<data>", 1)[1]
        if props == {"selected"}:
            self.calls.append("triage")
            return {"selected": [l.split(":", 1)[0] for l in data.splitlines()
                                 if l.startswith("L") and self.select(l)]}, {}
        if props == {"items"} and "effect" in schema["properties"]["items"]["items"]["properties"]:
            self.calls.append("effect")
            quote = lambda b: next(l for l in b.splitlines() if l.startswith(">>"))[2:].split(None, 1)[1]
            return {"items": [{"effect": "shown", "default_proof": "fits", "quote": quote(b), "reason": "It is left out.",
                               **self.effect, "id": b.split(" ", 1)[0]} for b in data.split("### ")[1:]]}, {}
        if props == {"items"} and "result" in schema["properties"]["items"]["items"]["properties"]:
            self.calls.append("equal")
            return {"items": [{"result": "applies", "quote": next(l for l in b.splitlines() if l.startswith(">>"))[2:].split(None, 1)[1],
                               "default_evidence": None, "reason": "The draw is skipped here.", "needs": [],
                               **(self.equal(b) if callable(self.equal) else self.equal), "id": b.split(" ", 1)[0]}
                              for b in data.split("### ")[1:]]}, {}
        if props == {"items"} and "menu" in schema["properties"]["items"]["items"]["properties"]:
            self.calls.append("menu")
            return {"items": [{"menu": "no", "quote": "", "path_quote": "", "default": "on", "default_quote": "", "reason": "There is no entry.", "needs": [],
                               **(self.menu(b) if callable(self.menu) else self.menu),
                               "id": b.split(" ", 1)[0]} for b in data.split("### ")[1:]]}, {}
        if props == {"items"} and "saves_work" in schema["properties"]["items"]["items"]["properties"]:
            self.calls.append("perf")
            return {"items": [{"saves_work": "unclear", "how": "none", "quote": "", "fps_quote": "", "reason": "Not shown.",
                               **(self.perf(b) if callable(self.perf) else self.perf),
                               "id": b.split(" ", 1)[0]} for b in data.split("### ")[1:]]}, {}
        if props == {"items"} and "applied" in schema["properties"]["items"]["items"]["properties"]:
            self.calls.append("preset")
            return {"items": [{"applied": "no", "quote": "", "reason": "Only the player loads it.",
                               **(self.preset(b) if callable(self.preset) else self.preset),
                               "id": b.split(" ", 1)[0]} for b in data.split("### ")[1:]]}, {}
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
        checked = FakeAI(on)
        checked.menu = {"menu": "yes", "quote": on["menu_evidence"], "path_quote": "if (skip_bake) return;"}
        rep, _ = self.run_eval(checked)
        self.assertEqual((self.finding()["state"], rep.fidelity_score), ("menu_switch", 100.0))
        self.assertIn("Menu entry named by a reviewer: " + on["menu_evidence"], checked.prompts[-1] + "".join(checked.prompts))
        self.con.execute("DELETE FROM ai_answers")
        rep, _ = self.run_eval(FakeAI(on))      # the menu check finds that the entry does not switch it off
        self.assertEqual((self.finding()["state"], self.finding()["menu_evidence"]), ("active", None))
        self.assertLess(rep.fidelity_score, 100)
        self.assertIn("There is no entry.", self.finding()["audit_note"])
        self.con.execute("DELETE FROM ai_answers")
        invented = FakeAI({**on, "menu_evidence": 'AddCheckbox("Invented", &x);'})
        rep, _ = self.run_eval(invented, FakeAI(on, name="codex"))
        self.assertEqual((self.finding()["state"], rep.quotes_rejected), ("held_back", 1))
        self.assertIn("no code quote proves the menu entry", self.finding()["audit_note"])

    def test_dec065_menu_check_shows_the_engine_code_an_ai_asks_for(self):
        self.change("menu.cpp", 'static bool decor = true;\nAddCheckbox("Baked decor", &decor);\nchoose_bake(decor);\n')
        self.change("engine/bridge.cpp", "void choose_bake(bool on) {\n  store_choice(on);\n}\n")
        self.change("bake.cpp", "static bool skip_bake = true;\nvoid store_choice(bool on) { skip_bake = !on; }\nvoid Bake() {\n"
                                "  if (skip_bake) return; // HACK: skip the bake draw\n  DrawBake();\n}\n")
        on = {"is_switch": True, "switch_default_on": True, "default_evidence": "static bool skip_bake = true;"}
        checked = FakeAI(on)
        checked.menu = lambda b: ({"menu": "yes", "quote": 'AddCheckbox("Baked decor", &decor);', "path_quote": "store_choice(on);"}
                                  if "  store_choice(on);" in b and "AddCheckbox" in b else {"needs": ["choose_bake"]})
        rep, _ = self.run_eval(checked)
        shown = "".join(checked.prompts)
        self.assertIn("Code of the names asked for:", shown)
        self.assertIn("engine/bridge.cpp", shown)     # no menu file: found by its definition
        self.assertEqual((self.finding()["state"], rep.fidelity_score), ("menu_switch", 100.0))

    def test_dec066_perf_is_stored_per_shortcut_and_never_changes_points(self):
        first = FakeAI()
        first.perf = {"saves_work": "yes", "how": "skips_work", "quote": "if (std::getenv(\"XSX_SKIP_BAKE\")) return;"}
        second = FakeAI(name="codex")
        second.perf = first.perf
        rep, _ = self.run_eval(first, second)
        rows = self.con.execute("SELECT verdict, how, quote FROM perf").fetchall()
        self.assertTrue(rows)
        self.assertEqual({tuple(r) for r in rows}, {("saves_work", "skips_work", 'if (std::getenv("XSX_SKIP_BAKE")) return;')})
        score = rep.fidelity_score
        self.con.execute("DELETE FROM ai_answers WHERE kind='perf'")
        rep, _ = self.run_eval()        # both say unclear: not shown, same points
        self.assertEqual({r[0] for r in self.con.execute("SELECT verdict FROM perf")}, {"not_shown"})
        self.assertEqual(rep.fidelity_score, score)

    def preset_eval(self, answer):
        """DEC-069: frame generation 2x only in a preset that the launcher loads when the player picks it."""
        self.change("presets/High End.ini", "; launcher preset\nframe_generation = 2x\n")
        self.change("launcher/app.rs", 'const PRESETS: [&str; 2] = ["XSX", "High End"];\n'
                                       'fn on_pick(i: usize) { load_preset(i); }\nfn start() { show_menu(); }\n')
        b3 = lambda block: ({"verdict": "menu_bias", "category": "B3", "switch_default_on": True,
                             "default_evidence": "frame_generation = 2x", "quote": "frame_generation = 2x"}
                            if "frame_generation = 2x" in block else {"verdict": "not_deviation", "category": None})
        first, second = FakeAI(b3), FakeAI(b3, name="codex")
        first.preset = second.preset = answer
        rep, _ = self.run_eval(first, second)
        rows = self.con.execute("SELECT state, category, audit_note FROM findings WHERE path LIKE 'presets/%'").fetchall()
        self.assertEqual(len(rows), 1)
        return rep, rows[0], first

    def test_dec069_preset_value_the_player_has_to_pick_is_no_stock_default(self):
        rep, f, first = self.preset_eval({"applied": "no", "quote": "fn on_pick(i: usize) { load_preset(i); }"})
        self.assertIn("preset", first.calls)
        self.assertIn("load_preset", "".join(first.prompts))     # the launcher code was shown
        self.assertEqual((f["state"], f["category"], rep.menu_bias, rep.preset_only), ("opt_in", "B3", 0.0, 1))
        self.assertIn("Only a preset sets this value", f["audit_note"])

    def test_dec069_preset_applied_by_the_build_itself_counts(self):
        rep, f, _ = self.preset_eval({"applied": "yes", "quote": "fn on_pick(i: usize) { load_preset(i); }"})
        self.assertEqual((f["state"], rep.preset_only), ("active", 0))
        self.assertGreater(rep.menu_bias, 0.0)

    def test_dec069_preset_claim_with_invented_code_does_not_count(self):
        rep, f, _ = self.preset_eval({"applied": "yes", "quote": "fn start() { load_preset(1); }"})
        self.assertEqual((f["state"], rep.menu_bias), ("opt_in", 0.0))

    def test_dec069_stock_default_outside_a_preset_file_is_not_asked(self):
        self.change("launcher/config.rs", 'let console = "series-s".into();\n')
        first = FakeAI({"verdict": "menu_bias", "category": "B1", "switch_default_on": True,
                        "default_evidence": 'let console = "series-s".into();'})
        rep, _ = self.run_eval(first, triage=FakeAI(select=lambda line: False))
        self.assertNotIn("preset", first.calls)
        self.assertEqual(rep.menu_bias, 10.0)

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


class TestSwitches(EvalFixture):
    """DEC-050: every switch is looked at, also one whose name says nothing."""
    QUIET = ("".join(f'int s{i} = get(std::getenv("ABC_LEVEL_{i}"));\n' for i in range(5)) +
             "// Treats inputs as finite.\nbool calm() {\n  return on(std::getenv(\"ABC_CALM\"), true);\n}\n")

    def test_dec050_switch_without_a_telling_name_reaches_the_audit(self):
        self.change("math.cpp", self.QUIET)

        class Picks(FakeAI):
            def _ask(self, prompt, schema, images, tmp):
                if set(schema["properties"]) != {"selected"} or "PORT_" not in prompt.rsplit("<data>", 1)[1]:
                    return super()._ask(prompt, schema, images, tmp)
                self.prompts.append(prompt)
                self.calls.append("switches")
                items = prompt.rsplit("<data>", 1)[1].split("\nL")[1:]
                return {"selected": ["L" + i.split(":", 1)[0] for i in items if ">>   return on(" in i]}, {}
        none = lambda line: False
        a, b = Picks({"category": "P2"}, select=none), FakeAI({"category": "P2"}, name="codex", select=none)
        rep, _ = self.run_eval(a, b)
        self.assertEqual(rep.switches, 6)
        self.assertIn("switches", a.calls)
        f = self.finding()
        self.assertEqual((f["path"], f["line"], f["state"], f["category"]), ("math.cpp", 8, "active", "P2"))

    def test_further_look_only_while_a_proof_for_a_penalty_is_missing(self):
        self.change("chain.cpp", "bool first_step() {\n  return second_step();\n}\n")
        self.change("chain2.cpp", "bool second_step() {\n  return true; // default\n}\n")
        def answer(claim):
            def f(block):
                if "return true; // default" in block:
                    return {}
                return {**claim, "needs": ["second_step" if "return second_step" in block else "first_step"]}
            return f
        open_claim = {"is_switch": True, "switch_default_on": None}
        rep, _ = self.run_eval(FakeAI(answer(open_claim)), FakeAI(answer(open_claim), name="codex"))
        self.assertEqual((self.finding()["state"], rep.fidelity_score), ("active", 86.0))
        unsure = {"verdict": "unclear", "category": None}
        self.con.execute("DELETE FROM ai_answers")
        first = FakeAI(answer(unsure))
        self.run_eval(first, FakeAI(answer(unsure), name="codex"))
        self.assertEqual(first.calls.count("review"), 2)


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


class TestEffect(EvalFixture):
    """DEC-054: confirmed code costs points only if both audits show that it changes the game."""

    def run_effect(self, first=None, second=None, answer=None):
        a, b = FakeAI(answer), FakeAI(answer, name="codex")
        a.effect, b.effect = first or {}, second or {}
        self.con.execute("DELETE FROM ai_answers WHERE kind='effect'")
        rep, _ = self.run_eval(a, b)
        return rep, a, self.finding()

    def test_only_a_shown_effect_costs_points(self):
        rep, a, f = self.run_effect()
        self.assertEqual((a.calls.count("effect"), f["state"], rep.fidelity_score), (1, "active", 86.0))
        no = {"effect": "not_shown", "reason": "No loop reaches the limit."}
        for first, second in ((no, no), (no, None), (None, no), ({"quote": "not in the source"}, None)):
            rep, _, f = self.run_effect(first, second)
            self.assertEqual((f["state"], rep.no_effect_shown, rep.fidelity_score), ("possible", 1, 100.0))
        self.assertIn("No loop reaches the limit.", self.run_effect(no)[2]["audit_note"])

    def test_default_proof_of_another_switch_does_not_count(self):
        rep, _, f = self.run_effect(None, {"default_proof": "wrong", "reason": "That is the haptics switch."})
        self.assertEqual((f["state"], rep.fidelity_score), ("held_back", 100.0))
        self.assertIn("haptics switch", f["audit_note"])

    def test_the_games_own_watchdog_is_the_deviation_itself(self):
        rep, a, f = self.run_effect({"effect": "not_shown"}, answer={"disables_safety_check": True})
        self.assertEqual((a.calls.count("effect"), f["state"], rep.fidelity_score), (0, "active", 86.0))

    def test_checklist_shows_the_final_result(self):
        self.change("bake.cpp", 'void Bake() {\n  if (getenv("LARP_TITLE_WATCHDOG")) return; // skip\n}\n')
        self.run_effect({"effect": "not_shown"})
        checks = self.con.execute("SELECT checks FROM scores ORDER BY rowid DESC LIMIT 1").fetchone()[0]
        self.assertIn('"title_watchdog": "possible"', checks)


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

class TestMenuCarry(unittest.TestCase):
    """DEC-064: under the stricter DEC-063 only a menu "yes" is asked again."""

    def test_no_answers_are_kept_yes_answers_asked_again(self):
        import json, tempfile
        from pathlib import Path
        from portwatch import db, evaluate
        with tempfile.TemporaryDirectory() as tmp:
            con = db.connect(Path(tmp) / "t.db")
            row = lambda key, answer: (key, "menu", "claude", "m", "a.rs", json.dumps(answer), "2026-12-21T00:00:00+00:00")
            con.executemany("INSERT INTO ai_answers(key, kind, adapter, model, path, answer, at) VALUES (?,?,?,?,?,?,?)",
                            [row("old-no", {"menu": "no", "default": "on", "needs": ["x"]}),
                             row("old-yes", {"menu": "yes", "quote": "checkbox(\"A\")", "default": "on"}),
                             row("new-kept", {"menu": "yes", "path_quote": "read(a)"}),
                             row("old-kept", {"menu": "no"})])
            con.commit()
            n = evaluate._carry_menu_no(con, [("new-no", "old-no"), ("new-yes", "old-yes"), ("new-kept", "old-kept"),
                                              ("new-none", "old-none")])
            got = evaluate._stored(con, {"new-no", "new-yes", "new-kept", "new-none"})
            con.close()
        self.assertEqual(n, 1)
        self.assertEqual(set(got), {"new-no", "new-kept"})
        self.assertEqual((got["new-no"]["menu"], got["new-no"]["path_quote"], got["new-no"]["carried_from"]),
                         ("no", "", "old-no"))
        self.assertEqual(got["new-kept"]["menu"], "yes")    # an answer to the new question is never replaced

    def test_previous_rule_is_frozen(self):
        from portwatch import ai, schemas
        self.assertNotIn("path_quote", ai.load_prompt("legacy/hack_menu_v1"))
        self.assertNotIn("path_quote", schemas.MENU_V1["properties"]["items"]["items"]["properties"])


if __name__ == "__main__":
    unittest.main()
