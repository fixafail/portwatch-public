"""Proof tests for crawler, SQLite v2 store, and multi-host config."""
import subprocess
import tempfile
import unittest
from pathlib import Path

from portwatch import db, gitrepo
from portwatch.config import RepoCfg, load
from portwatch.crawl import CrawlReport, crawl_git, upsert_repo


def sh(cwd, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
                   cwd=cwd, check=True, capture_output=True)


def commit(cwd: Path, name: str, text: str):
    (cwd / name).parent.mkdir(parents=True, exist_ok=True)
    (cwd / name).write_text(text, encoding="utf-8")
    sh(cwd, "add", name)
    sh(cwd, "commit", "-q", "-m", f"add {name}")


class CrawlFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.origin = root / "origin"
        self.origin.mkdir()
        sh(self.origin, "init", "-q", "-b", "main")
        commit(self.origin, "README.md", "# Port\nRuns GTA VI on Windows 11.\n")
        commit(self.origin, "a.c", "int a;\n")
        commit(self.origin, "b.c", "int b;\n")
        self.mirrors = root / "mirrors"
        self.con = db.connect(":memory:")
        self.cfg = RepoCfg(slug="test/origin")

    def tearDown(self):
        self.con.close()
        self.tmp.cleanup()

    def crawl(self, cfg=None, url=None):
        cfg = cfg or self.cfg
        repo = upsert_repo(self.con, cfg)
        rep = CrawlReport(cfg.slug)
        path = crawl_git(self.con, repo, self.mirrors, rep, url=str(url or self.origin), cfg=cfg)
        self.con.commit()
        return rep, path

    def count(self, sql, *p):
        return self.con.execute(sql, p).fetchone()[0]


class TestDatabase(unittest.TestCase):
    def test_anf40_all_v2_tables_exist(self):
        con = db.connect(":memory:")
        names = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for t in db.TABLES:
            self.assertIn(t, names)
        ver = con.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0]
        self.assertEqual(ver, str(db.SCHEMA_VERSION))

    def test_older_database_is_refused_with_a_clear_message(self):
        with tempfile.TemporaryDirectory() as d:
            con = db.connect(Path(d) / "p.db")
            con.execute("UPDATE meta SET value='2' WHERE key='schema_version'")
            con.commit()
            con.close()
            with self.assertRaisesRegex(RuntimeError, "database version 2"):
                db.connect(Path(d) / "p.db")


class TestHistory(CrawlFixture):
    def test_anf41_first_crawl_imports_full_history(self):
        rep, _ = self.crawl()
        self.assertTrue(rep.first)
        self.assertEqual((rep.new_commits, rep.total_commits), (3, 3))
        self.assertEqual(self.count("SELECT needs_full_scan FROM repos"), 1)

    def test_anf42_only_new_commits_and_shared_commits_stored_once(self):
        self.crawl()
        fork = Path(self.tmp.name) / "fork"
        subprocess.run(["git", "clone", "-q", str(self.origin), str(fork)], check=True, capture_output=True)
        commit(fork, "fork.c", "int f;\n")
        self.crawl(RepoCfg(slug="test/fork", upstream="test/origin"), url=fork)
        self.assertEqual(self.count("SELECT COUNT(*) FROM commits"), 4)
        self.assertEqual(self.count("SELECT COUNT(*) FROM repo_commits"), 3 + 4)

    def test_anf45_force_push_detected(self):
        self.crawl()
        sh(self.origin, "reset", "-q", "--hard", "HEAD~1")
        commit(self.origin, "x.c", "int x;\n")
        self.con.execute("UPDATE repos SET needs_full_scan=0")
        rep, _ = self.crawl()
        self.assertTrue(rep.rewritten)
        self.assertEqual(rep.dropped_commits, 1)
        self.assertEqual(rep.total_commits, 3)
        self.assertEqual(self.count("SELECT needs_full_scan FROM repos"), 1)

    def test_readme_url_respects_custom_git_host(self):
        cfg = RepoCfg(slug="cuddlyblanket/larp-frontier",
                      web_url_override="https://git.gtahub.st/cuddlyblanket/larp-frontier")
        self.crawl(cfg=cfg)
        url = self.con.execute("SELECT url FROM documents WHERE kind='readme'").fetchone()[0]
        self.assertTrue(url.startswith("https://git.gtahub.st/cuddlyblanket/larp-frontier/src/commit/"), url)


class TestSafety(CrawlFixture):
    def test_anf29_mirror_is_bare_no_checkout(self):
        _, path = self.crawl()
        self.assertEqual(gitrepo.git(path, "rev-parse", "--is-bare-repository").strip(), "true")
        self.assertFalse((path / "README.md").exists())
        self.assertFalse((path / "a.c").exists())


class TestConfig(unittest.TestCase):
    def test_real_config_sets_model_and_effort_for_every_role(self):
        # ANF-20: no model name is fixed here, so a switch in config.toml does not break this test
        cfg = load()
        for role in ("triage", "primary", "reviewer", "checker"):
            self.assertTrue(cfg.ai.model_for(role), role)
            self.assertTrue(cfg.ai.effort_for(role), role)
        self.assertEqual(len({cfg.ai.adapter_for(r) for r in ("primary", "reviewer", "checker")}), 3)

    def test_role_values_win_over_cli_values(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "c.toml"
            p.write_text('[ai]\ntriage = "claude"\n[ai.models]\nclaude = "m-cli"\ntriage = "m-role"\n'
                         '[ai.efforts]\nclaude = "medium"\ntriage = "low"\n', encoding="utf-8")
            ai = load(p).ai
        self.assertEqual((ai.model_for("triage"), ai.effort_for("triage")), ("m-role", "low"))
        self.assertEqual((ai.model_for("primary"), ai.effort_for("primary")), ("m-cli", "medium"))
        self.assertIsNone(ai.model_for("reviewer"))

    def test_anf20_unknown_ai_name_stops_at_load(self):
        from portwatch import ai
        from portwatch.config import ADAPTER_EFFORTS
        self.assertEqual(set(ADAPTER_EFFORTS), set(ai.ADAPTERS))
        real = (Path(__file__).resolve().parent.parent / "config.toml").read_text(encoding="utf-8")
        for line, bad in (('primary  = "claude"', 'primary  = "claud"'),
                          ('triage   = "claude"', 'triage   = "sonnet"'),
                          ('checker  = "antigravity"', 'checker  = "gemini"')):
            self.assertEqual(real.count(line), 1, line)
            with tempfile.TemporaryDirectory() as tmp:
                (Path(tmp) / "config.toml").write_text(real.replace(line, bad), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "unknown AI", msg=bad):
                    load(Path(tmp) / "config.toml")

    def test_three_different_ais_are_required_and_a_typo_is_an_error(self):
        real = (Path(__file__).resolve().parent.parent / "config.toml").read_text(encoding="utf-8")
        line = 'checker  = "antigravity"'
        self.assertEqual(real.count(line), 1)
        for bad in ('checker  = ""', 'checker  = "codex"', 'chekcer  = "antigravity"'):
            with tempfile.TemporaryDirectory() as tmp:
                (Path(tmp) / "config.toml").write_text(real.replace(line, bad), encoding="utf-8")
                with self.assertRaises(ValueError, msg=bad):
                    load(Path(tmp) / "config.toml")

    def test_multihost_blob_and_commit_urls(self):
        gh = RepoCfg(slug="larpcity/larp")
        self.assertEqual(gh.blob_url("abc123", "src/host.rs", 42),
                         "https://github.com/larpcity/larp/blob/abc123/src/host.rs#L42")
        self.assertEqual(gh.commit_url("abc123"), "https://github.com/larpcity/larp/commit/abc123")

        gt = RepoCfg(slug="gimzzy/GimzzyLarp", web_url_override="https://git.gtahub.st/gimzzy/GimzzyLarp")
        self.assertEqual(gt.host_type, "gitea")
        self.assertEqual(gt.blob_url("abc123", "src/host.rs", 42),
                         "https://git.gtahub.st/gimzzy/GimzzyLarp/src/commit/abc123/src/host.rs#L42")
        self.assertEqual(gt.commit_url("abc123"), "https://git.gtahub.st/gimzzy/GimzzyLarp/commit/abc123")

        gl = RepoCfg(slug="o/r", web_url_override="https://gitlab.example.org/o/r")
        self.assertEqual(gl.host_type, "gitlab")
        self.assertEqual(gl.blob_url("abc123", "a.rs", 5),
                         "https://gitlab.example.org/o/r/-/blob/abc123/a.rs#L5")

    def test_invalid_slug_gpu_os_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "c.toml"
            for bad in (
                '[[repo]]\nslug = "https://evil.example/x"\n',
                '[[repo]]\nslug = "a/b"\ngpu = "intel-maybe"\n',
                '[[repo]]\nslug = "a/b"\nos = "linux"\n',
                '[[repo]]\nslug = "a/b"\nos = ["freebsd"]\n',
                '[[repo]]\nslug = "a/b"\nhost_type = "svn"\n',
            ):
                p.write_text(bad, encoding="utf-8")
                with self.assertRaises(ValueError, msg=bad):
                    load(p)

    def test_dec038_parallel_limits_validated(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "c.toml"
            p.write_text("[parallel]\nclaude = 6\n", encoding="utf-8")
            self.assertEqual((load(p).parallel["claude"], load(p).parallel["builds"]), (6, 4))
            for bad in ("claude = 0", "codex = 99", "builds = true", "gpt = 2"):
                p.write_text(f"[parallel]\n{bad}\n", encoding="utf-8")
                with self.assertRaises(ValueError, msg=bad):
                    load(p)

    def test_wip_flag_parsed(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "c.toml"
            p.write_text('[[repo]]\nslug = "a/b"\nwip = true\n', encoding="utf-8")
            self.assertTrue(load(p).repos[0].wip)

    def test_dec042_not_shipped_needs_public_reason_and_is_denied_for_own_build(self):
        head = '[[repo]]\nslug = "a/b"\n'
        good = head + 'not_shipped = ["old/"]\nnot_shipped_note = "Not in release 2."\n'
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "c.toml"
            p.write_text(good, encoding="utf-8")
            r = load(p).repos[0]
            self.assertEqual((r.not_shipped, r.not_shipped_note), (("old/",), "Not in release 2."))
            for bad in (head + 'not_shipped = ["old/"]\n', good + "operator_build = true\n",
                        good.replace("old/", "old"), good.replace("old/", "../x/"), good.replace("old/", "/")):
                p.write_text(bad, encoding="utf-8")
                with self.assertRaises(ValueError, msg=bad):
                    load(p)


if __name__ == "__main__":
    unittest.main()
