"""Proof tests for core security and structural guarantees: ANF-14, ANF-15, ANF-29, ANF-45."""
import ast
import os
import subprocess
import unittest
from pathlib import Path
from unittest import mock

from portwatch import export, upload
from portwatch.config import AiCfg, Config, RepoCfg
from tests.test_crawl import CrawlFixture, commit, sh
from tests.test_evaluate import EvalFixture

PKG = Path(__file__).resolve().parent.parent / "portwatch"


class TestLineageOnSite(CrawlFixture):
    """ANF-14 shown on the site, ANF-15 mirror rule applied in the ranking."""

    def make_fork(self, own_commits):
        fork = Path(self.tmp.name) / "fork"
        subprocess.run(["git", "clone", "-q", str(self.origin), str(fork)], check=True, capture_output=True)
        for i in range(own_commits):
            commit(fork, f"own{i}.c", f"int own{i};\n")
        self.crawl()
        self.crawl(RepoCfg(slug="test/fork", upstream="test/origin"), url=fork)
        cfg = Config(
            data_dir=Path(self.tmp.name), ai=AiCfg(),
            repos=[RepoCfg(slug="test/origin"), RepoCfg(slug="test/fork", upstream="test/origin")],
        )
        return {p["slug"]: p for p in export.build(self.con, cfg)["projects"]}

    def test_anf14_lineage_exported(self):
        p = self.make_fork(2)["test/fork"]
        self.assertEqual((p["lineage"]["own"], p["lineage"]["shared"], p["lineage"]["behind"]), (2, 3, 0))

    def test_anf15_near_copy_is_listed_as_mirror(self):
        self.assertEqual(self.make_fork(2)["test/fork"]["mirror_of"], "test/origin")

    def test_anf15_own_work_gets_own_place(self):
        self.assertIsNone(self.make_fork(10)["test/fork"]["mirror_of"])


class TestNothingIsExecuted(unittest.TestCase):
    """ANF-29: only git, ssh and the AI CLIs are ever started; forensics.py never spawns processes."""

    def test_only_three_modules_start_programs(self):
        starters = set()
        for py in PKG.glob("*.py"):
            tree = ast.parse(py.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Attribute) and node.attr in (
                    "run", "Popen", "call", "check_output", "system", "startfile", "execv", "spawnv"
                ):
                    if isinstance(node.value, ast.Name) and node.value.id in ("subprocess", "os"):
                        starters.add(py.name)
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("exec", "eval"):
                    starters.add(py.name + ":" + node.func.id)
        self.assertEqual(starters, {"ai.py", "gitrepo.py", "upload.py"})

    def test_programs_started_are_git_ssh_or_ai_cli(self):
        src = {n: (PKG / n).read_text(encoding="utf-8") for n in ("gitrepo.py", "upload.py", "ai.py")}
        self.assertIn('cmd = ["git"', src["gitrepo.py"])
        self.assertNotIn("checkout", src["gitrepo.py"].replace("no working tree is ever checked out", ""))
        self.assertIn('cmd = [_ssh()', src["upload.py"])
        self.assertIn(Path(upload._ssh()).name.lower(), ("ssh", "ssh.exe"))
        for cli in ('_resolve("claude"', '_resolve("codex"', '_resolve("agy"'):
            self.assertIn(cli, src["ai.py"])

    def test_upload_can_use_its_own_key_and_ssh_program(self):
        with mock.patch.dict(os.environ, {"PORTWATCH_SSH_KEY": __file__, "PORTWATCH_SSH": "C:/Git/ssh.exe"}):
            self.assertEqual(upload._key(), ["-i", __file__, "-o", "IdentitiesOnly=yes"])
            self.assertEqual(upload._ssh(), "C:/Git/ssh.exe")
        with mock.patch.dict(os.environ, {"PORTWATCH_SSH_KEY": "no/such/key", "PORTWATCH_SSH": "C:/x/cmd.exe"}):
            self.assertRaises(SystemExit, upload._key)
            self.assertRaises(SystemExit, upload._ssh)

    def test_upload_prefers_windows_openssh(self):
        own = mock.patch.dict(os.environ)      # a local .env must not change this test
        own.start()
        self.addCleanup(own.stop)
        os.environ.pop("PORTWATCH_SSH", None)
        with mock.patch("portwatch.upload.os.name", "nt"), \
                mock.patch.dict(os.environ, {"SystemRoot": r"C:\WinTest"}), \
                mock.patch.object(Path, "exists", return_value=True):
            self.assertEqual(upload._ssh(), r"C:\WinTest\System32\OpenSSH\ssh.exe")
        with mock.patch("portwatch.upload.os.name", "nt"), \
                mock.patch.object(Path, "exists", return_value=False):
            self.assertEqual(upload._ssh(), "ssh")
        with mock.patch("portwatch.upload.os.name", "posix"):
            self.assertEqual(upload._ssh(), "ssh")


class TestRewrite(EvalFixture):
    def test_anf45_rewritten_history_gets_full_scan(self):
        self.run_eval()
        self.assertEqual(self.count("SELECT needs_full_scan FROM repos"), 0)
        sh(self.origin, "reset", "-q", "--hard", "HEAD~1")
        commit(self.origin, "other.cpp", "void Other() {}\n")
        rep, _ = self.crawl()
        self.assertTrue(rep.rewritten)
        self.assertEqual(self.count("SELECT needs_full_scan FROM repos"), 1)
        erep, _ = self.run_eval()
        self.assertEqual(erep.findings_fixed, 1)
        self.assertEqual(self.count("SELECT needs_full_scan FROM repos"), 0)


if __name__ == "__main__":
    unittest.main()
