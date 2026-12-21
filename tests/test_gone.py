"""Proof tests for vanished repositories (ANF-50) and non-GitHub hosts."""
import unittest
from datetime import datetime, timezone
from pathlib import Path

from portwatch import crawl, export
from portwatch.config import AiCfg, Config, RepoCfg
from tests.test_crawl import CrawlFixture


class FakeGH:
    def __init__(self, answer):
        self.answer = answer
        self.calls = 0

    def repo(self, slug):
        self.calls += 1
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer

    def releases(self, slug):
        return []

    def issues(self, slug):
        return []


class TestGone(CrawlFixture):
    def run_crawl(self, gh):
        rep = crawl.crawl_repo(self.con, self.cfg, self.mirrors, gh)
        return rep, self.con.execute("SELECT * FROM repos WHERE slug=?", (self.cfg.slug,)).fetchone()

    def setUp(self):
        super().setUp()
        self.cfg = RepoCfg(slug="test/origin")
        self._orig_url = RepoCfg.url
        type(self.cfg).url = property(lambda s, o=str(self.origin): o)

    def tearDown(self):
        type(self.cfg).url = self._orig_url
        super().tearDown()

    def test_anf50_gone_only_after_three_failures(self):
        self.run_crawl(FakeGH({"full_name": "test/origin"}))
        for n in (1, 2):
            rep, row = self.run_crawl(FakeGH(None))
            self.assertEqual((rep.gone, row["fail_count"], row["gone_since"]), ("not_found", n, None))
        rep, row = self.run_crawl(FakeGH(None))
        self.assertEqual((row["fail_count"], row["gone_kind"]), (3, "not_found"))
        self.assertIsNotNone(row["gone_since"])

    def test_anf50_dmca_detected(self):
        for _ in range(3):
            _, row = self.run_crawl(FakeGH({"__gone__": "dmca"}))
        self.assertEqual(row["gone_kind"], "dmca")
        self.assertIsNotNone(row["gone_since"])

    def test_network_trouble_never_counts_as_gone(self):
        for _ in range(4):
            rep, row = self.run_crawl(FakeGH(OSError("timed out")))
        self.assertIsNone(rep.gone)
        self.assertEqual(row["fail_count"], 0)
        self.assertGreater(rep.total_commits, 0)

    def test_recovery_resets(self):
        for _ in range(3):
            self.run_crawl(FakeGH(None))
        _, row = self.run_crawl(FakeGH({"full_name": "test/origin"}))
        self.assertEqual((row["fail_count"], row["gone_since"]), (0, None))

    def test_rename_reported(self):
        rep, row = self.run_crawl(FakeGH({"full_name": "newowner/origin"}))
        self.assertEqual(row["renamed_to"], "newowner/origin")
        self.assertTrue(any("update config.toml" in n for n in rep.notes))

    def test_git_messages_that_mean_gone(self):
        for msg in [
            "fatal: repository 'https://github.com/a/b.git/' not found",
            "remote: Repository not found.",
            "remote: Access to this repository has been disabled by GitHub staff due to a DMCA takedown",
            "The requested URL returned error: 451",
        ]:
            self.assertTrue(crawl._GIT_GONE.search(msg), msg)
        self.assertFalse(crawl._GIT_GONE.search("Could not resolve host: github.com"))


class TestGoneExport(CrawlFixture):
    """DEC-039: unavailable builds are not listed, but nothing is deleted."""

    def build(self, *repos):
        return export.build(self.con, Config(data_dir=Path(self.tmp.name), repos=list(repos), ai=AiCfg()))

    def test_anf50_unavailable_build_not_listed_but_kept_and_returns(self):
        self.crawl()
        rid = self.con.execute("SELECT id FROM repos").fetchone()[0]
        self.con.execute("INSERT INTO scores(repo_id, at, fidelity_score, grade, head_sha) VALUES (?,?,86.0,'B','x')",
                         (rid, datetime.now(timezone.utc).isoformat()))
        report = crawl.CrawlReport("test/origin")
        for n in (1, 2, 3):
            self.assertEqual(len(self.build(self.cfg)["projects"]), 1, f"still listed after {n - 1} failures")
            crawl.mark_failure(self.con, rid, "dmca", report)
        d = self.build(self.cfg)
        self.assertEqual((d["projects"], d["summary_stats"]["total_builds"]), ([], 0))
        self.assertEqual(self.count("SELECT COUNT(*) FROM scores"), 1)
        self.assertEqual(self.count("SELECT COUNT(*) FROM repo_commits"), 3)
        crawl.mark_ok(self.con, rid)
        self.assertEqual([p["fidelity_score"] for p in self.build(self.cfg)["projects"]], [86.0])

    def test_anf50_operator_marked_gone_is_never_fetched_or_listed(self):
        gh = FakeGH({"full_name": "should/not-be-called"})
        rcfg = RepoCfg(slug="TrustNo1/Darner", web_url_override="https://codefloe.com/TrustNo1/Darner",
                       gone_kind="not_found")
        rep = crawl.crawl_repo(self.con, rcfg, self.mirrors, gh)
        self.assertEqual((rep.gone, gh.calls), ("not_found", 0))
        self.assertEqual(self.build(rcfg)["projects"], [])
        self.assertEqual(self.count("SELECT COUNT(*) FROM repos"), 1)


if __name__ == "__main__":
    unittest.main()
