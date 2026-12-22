"""Proof tests for parallel crawl and evaluate (DEC-038): real threads, database file, fake AI."""
import argparse
import contextlib
import io
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from portwatch import __main__ as cli
from portwatch import ai, db, evaluate
from portwatch.config import AiCfg, Config, RepoCfg
from portwatch.parallel import AIPool, Claims
from tests.test_crawl import CrawlFixture, commit, sh
from tests.test_evaluate import EvalFixture, FakeAI

SHARED = "".join(f'void P{i}() {{ if (std::getenv("XSX_SKIP_BAKE") && {i}) return; }} // HACK: skip draw {i}\n'
                 for i in range(25))


class SlowAI(FakeAI):
    """Needs time per call, records reviewed lines and how many calls ran at once."""

    def __init__(self, name, delay=0.05, fail_on=None, **kw):
        super().__init__(name=name, **kw)
        self.delay, self.fail_on = delay, fail_on
        self.lock = threading.Lock()
        self.active = self.peak = 0
        self.lines, self.effect_lines, self.menu_lines, self.perf_lines = [], [], [], []

    def _ask(self, prompt, schema, images, tmp):
        with self.lock:
            self.active += 1
            self.peak = max(self.peak, self.active)
        try:
            time.sleep(self.delay)
            if self.fail_on and self.fail_on in prompt:
                raise ai.AIError("simulated limit")
            if set(schema["properties"]) == {"items"}:
                fields = schema["properties"]["items"]["items"]["properties"]
                seen = (self.effect_lines if "effect" in fields else self.menu_lines if "menu" in fields
                        else self.perf_lines if "saves_work" in fields else self.lines)
                with self.lock:
                    seen.extend(l for l in prompt.splitlines() if l.startswith(">>"))
            return super()._ask(prompt, schema, images, tmp)
        finally:
            with self.lock:
                self.active -= 1


class TestTriageIds(EvalFixture):
    def test_triage_answer_selects_exactly_the_lines_it_named(self):
        """A forensic signal in the list must not shift the ids of the triaged lines."""
        commit(self.origin, "launcher/config.rs", 'let console = "series-s".into();\nbind(dummy, texture);\n')
        self.crawl()

        only = lambda line: "XSX_SKIP_BAKE" in line
        rep, _ = self.run_eval(second=FakeAI(name="codex", select=only), triage=FakeAI(select=only))
        self.assertGreaterEqual(rep.forensic_signals, 1)
        self.assertEqual(rep.triaged, 4)          # two lines, two AIs
        self.assertEqual([r[0] for r in self.con.execute("SELECT DISTINCT path FROM ai_answers WHERE kind='review' "
                                                         "ORDER BY 1")], ["bake.cpp", "launcher/config.rs"])
        self.assertEqual(self.count("SELECT COUNT(*) FROM findings WHERE line_text LIKE '%dummy, texture%'"), 0)

    def test_missing_upstream_is_a_note_not_a_crash(self):
        rep, _ = self.run_eval(upstream="larpcity/larp")
        self.assertTrue(any("larpcity/larp not crawled" in n for n in rep.notes))


class ParallelFixture(CrawlFixture):
    N = 4

    def setUp(self):
        super().setUp()
        root = Path(self.tmp.name)
        self.repos, self.urls = [], {}
        for i in range(self.N):
            o = root / f"build{i}"
            o.mkdir()
            sh(o, "init", "-q", "-b", "main")
            commit(o, "README.md", f"# Build {i}\n")
            commit(o, "shared.cpp", SHARED)
            commit(o, f"own{i}.cpp", f'if (std::getenv("XSX_SKIP_SHADOW")) return; // HACK: skip shadow draw of build {i}\n')
            slug = f"test/build{i}"
            self.repos.append(RepoCfg(slug=slug))
            self.urls[slug] = str(o)
        self.cfg = Config(data_dir=root / "data", repos=self.repos, ai=AiCfg(),
                          parallel={"builds": 4, "claude": 3, "codex": 2})

    def run_cli(self, fn, roles=None, **kw):
        out = io.StringIO()
        urls = self.urls
        with mock.patch.object(cli, "load", lambda: self.cfg), \
                mock.patch.object(RepoCfg, "url", property(lambda s: urls[s.slug])), \
                mock.patch.object(cli, "_make_role", lambda cfg, role: roles[role]), \
                mock.patch("portwatch.overrides.load", lambda: []), contextlib.redirect_stdout(out):
            rc = fn(argparse.Namespace(repo=None, no_api=True, force=False, **kw))
        return rc, out.getvalue()

    def rows(self, sql):
        con = db.connect(self.cfg.data_dir / "portwatch.db")
        try:
            return [tuple(r) for r in con.execute(sql)]
        finally:
            con.close()

    def roles(self, **kw):
        claude, codex = SlowAI("claude", **kw), SlowAI("codex")
        return {"primary": claude, "triage": claude, "reviewer": codex, "checker": SlowAI("antigravity")}


class TestParallelRun(ParallelFixture):
    def test_builds_run_at_once_shared_lines_reviewed_once_limits_kept(self):
        rc, out = self.run_cli(cli.cmd_crawl)
        self.assertEqual((rc, out.count("first clone")), (0, self.N), out)
        roles = self.roles()
        rc, out = self.run_cli(cli.cmd_evaluate, roles)
        self.assertEqual(rc, 0, out)
        lines = roles["primary"].lines
        self.assertEqual(len(lines), 25 + self.N)              # not (25 + 1) * N
        self.assertEqual(roles["primary"].peak, 3)
        self.assertEqual(roles["reviewer"].peak, 2)
        self.assertEqual(len(roles["reviewer"].lines), 25 + self.N)
        self.assertEqual(len(roles["checker"].lines), 25 + self.N)   # every counted line, once
        self.assertEqual([(len(roles[r].effect_lines), len(roles[r].menu_lines)) for r in ("primary", "reviewer")],
                         [(25 + self.N, 25 + self.N)] * 2)
        # every build still gets all of its findings and a score
        self.assertEqual(self.rows("SELECT COUNT(*) FROM findings GROUP BY repo_id"), [(26,)] * self.N)
        self.assertEqual(len(self.rows("SELECT * FROM scores")), self.N)
        self.assertEqual(self.rows("SELECT ok, COUNT(*) FROM runs WHERE kind='evaluate' GROUP BY ok"), [(1, self.N)])

    def test_parallel_result_equals_sequential_result(self):
        self.run_cli(cli.cmd_crawl)
        query = ("SELECT slug, path, line, category, impact_units, state, group_key, audit_note, reason FROM findings "
                 "JOIN repos ON repos.id = repo_id ORDER BY 1, 2, 3")
        self.run_cli(cli.cmd_evaluate, self.roles(delay=0))
        parallel = self.rows(query)
        con = db.connect(self.cfg.data_dir / "portwatch.db")
        for t in ("findings", "ai_answers", "scores", "evaluations"):
            con.execute(f"DELETE FROM {t}")
        con.commit()
        con.close()
        self.cfg.parallel = {"builds": 1, "claude": 1, "codex": 1}
        self.run_cli(cli.cmd_evaluate, self.roles(delay=0))
        self.assertEqual(self.rows(query), parallel)
        self.assertEqual(len(parallel), 26 * self.N)

    def test_failed_build_does_not_stop_others_and_next_run_continues(self):
        self.run_cli(cli.cmd_crawl)
        rc, out = self.run_cli(cli.cmd_evaluate, self.roles(fail_on="shadow draw of build 2"))
        self.assertEqual(rc, 1)
        self.assertIn("test/build2: NOT FINISHED", out)
        self.assertIn("simulated limit", out)
        self.assertEqual(len(self.rows("SELECT * FROM scores")), self.N - 1)
        roles = self.roles()
        rc, out = self.run_cli(cli.cmd_evaluate, roles)
        self.assertEqual(rc, 0, out)
        self.assertLess(len(roles["primary"].lines), 25)       # stored answers are not asked again
        self.assertEqual(len(self.rows("SELECT DISTINCT repo_id FROM scores")), self.N)

    def test_database_stays_writable_while_ai_works(self):
        self.run_cli(cli.cmd_crawl)
        roles = self.roles(delay=0.4)
        blocked = []

        def probe():
            con = db.connect(self.cfg.data_dir / "portwatch.db")
            con.execute("PRAGMA busy_timeout = 250")
            while not stop.is_set():
                try:
                    con.execute("BEGIN IMMEDIATE")
                    con.rollback()
                except Exception as e:
                    blocked.append(str(e))
                time.sleep(0.05)
            con.close()

        stop = threading.Event()
        t = threading.Thread(target=probe)
        t.start()
        try:
            rc, out = self.run_cli(cli.cmd_evaluate, roles)
        finally:
            stop.set()
            t.join()
        self.assertEqual((rc, blocked), (0, []), out)


class TestClaims(unittest.TestCase):
    def test_line_is_held_by_one_build_and_waiters_continue_after_release(self):
        c = Claims()
        self.assertEqual(c.take({"a", "b"}), {"a", "b"})
        self.assertEqual(c.take({"b", "c"}), {"c"})
        done = threading.Event()
        t = threading.Thread(target=lambda: (c.wait({"b"}), done.set()))
        t.start()
        self.assertFalse(done.wait(0.1))
        c.release({"a", "b"})
        self.assertTrue(done.wait(2))
        t.join()

    def test_pool_uses_the_limit_of_each_ai(self):
        a = SlowAI("claude", delay=0.05)
        with AIPool({"claude": 2}) as pool:
            for f in [pool.submit(a, a.ask, "<data>\nL1: x", evaluate.schemas.TRIAGE) for _ in range(6)]:
                f.result()
        self.assertEqual(a.peak, 2)


if __name__ == "__main__":
    unittest.main()
