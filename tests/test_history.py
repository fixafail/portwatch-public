"""Proof tests for deterministic commit-history notes (ANF-12, zero AI)."""
import unittest
from datetime import datetime, timezone

from portwatch import history
from tests.test_crawl import CrawlFixture, commit, sh


class TestHistory(CrawlFixture):
    def setUp(self):
        super().setUp()
        commit(self.origin, "fix.c", "int fix;\n")
        sh(self.origin, "revert", "--no-edit", "HEAD")
        _, self.mirror = self.crawl()
        self.repo = self.con.execute("SELECT * FROM repos").fetchone()
        self.at = datetime.now(timezone.utc).isoformat()

    def test_anf12_revert_detected(self):
        self.assertEqual(history.find_reverts(self.con, self.repo["id"], self.at), 1)
        w = self.con.execute("SELECT * FROM warnings WHERE kind='revert'").fetchall()
        self.assertEqual(len(w), 1)
        self.assertIn("add fix.c", w[0]["detail"])

    def test_code_lines_ignores_docs(self):
        commit(self.origin, "NOTES.md", "line1\nline2\nline3\n")
        _, mirror = self.crawl()
        head = self.con.execute("SELECT head_sha FROM repos").fetchone()[0]
        self.assertEqual(history.code_lines(mirror, head), 0)
        commit(self.origin, "engine.rs", "fn a() {}\nfn b() {}\n")
        _, mirror = self.crawl()
        head2 = self.con.execute("SELECT head_sha FROM repos").fetchone()[0]
        self.assertEqual(history.code_lines(mirror, head2), 2)


if __name__ == "__main__":
    unittest.main()
