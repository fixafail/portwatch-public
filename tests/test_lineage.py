"""Proof tests for parent/child lineage (ANF-14, ANF-15, ANF-07 via patch id)."""
import subprocess
import unittest
from pathlib import Path

from portwatch import db, gitrepo, lineage
from portwatch.config import RepoCfg
from tests.test_crawl import CrawlFixture, commit, sh


class TestLineage(CrawlFixture):
    """origin: R, a, b (+ c, d later). fork: clone at b, cherry-picks c, adds own f."""

    def setUp(self):
        super().setUp()
        self.fork = Path(self.tmp.name) / "fork"
        subprocess.run(["git", "clone", "-q", str(self.origin), str(self.fork)],
                       check=True, capture_output=True)
        commit(self.origin, "c.c", "int c;\n")
        c_sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=self.origin,
                               capture_output=True, text=True).stdout.strip()
        commit(self.fork, "own.c", "int own;\nint own2;\n")
        sh(self.fork, "fetch", "-q", str(self.origin), "main")
        sh(self.fork, "cherry-pick", c_sha)          # same diff, new SHA
        commit(self.origin, "d.c", "int d;\n")       # never reaches the fork
        self.crawl()
        self.crawl(RepoCfg(slug="test/fork", upstream="test/origin"), url=self.fork)

    def test_anf14_counts(self):
        li = lineage.compute(self.con, "test/fork", "test/origin")
        self.assertEqual((li.shared, li.copied, li.own, li.behind), (3, 1, 1, 1))
        self.assertEqual((li.own_insertions, li.taken_over), (2, 4))
        self.assertIsNotNone(li.last_sync)
        self.assertEqual(li.merges, 0)

    def test_merges_not_counted_as_own_work(self):
        sh(self.fork, "fetch", "-q", str(self.origin), "main")
        sh(self.fork, "merge", "-q", "--no-ff", "-m", "merge upstream", "FETCH_HEAD")
        self.crawl(RepoCfg(slug="test/fork", upstream="test/origin"), url=self.fork)
        li = lineage.compute(self.con, "test/fork", "test/origin")
        self.assertEqual((li.own, li.merges, li.behind), (1, 1, 0))

    def test_dec009_cherry_pick_same_patch_id(self):
        rows = self.con.execute(
            "SELECT patch_id, COUNT(*) FROM commits WHERE message='add c.c' GROUP BY patch_id").fetchall()
        self.assertEqual(len(rows), 1)       # two SHAs, one patch id
        self.assertEqual(rows[0][1], 2)
        self.assertNotEqual(rows[0][0], "")

    def test_anf07_cherry_picked_commit_is_inherited(self):
        inh = lineage.inherited_shas(self.con, "test/fork", "test/origin")
        msgs = {self.con.execute("SELECT message FROM commits WHERE sha=?", (s,)).fetchone()[0] for s in inh}
        self.assertIn("add c.c", msgs)
        self.assertNotIn("add own.c", msgs)

    def test_patch_ids_backfilled_for_old_database(self):
        self.con.execute("UPDATE commits SET patch_id=NULL")
        from portwatch.crawl import fill_patch_ids
        path = gitrepo.mirror_path(self.mirrors, "test/fork")
        rid = self.con.execute("SELECT id FROM repos WHERE slug='test/fork'").fetchone()[0]
        self.assertEqual(fill_patch_ids(self.con, rid, path), 5)
        self.assertEqual(self.count(
            "SELECT COUNT(*) FROM repo_commits JOIN commits USING(sha) WHERE repo_id=? AND patch_id IS NULL", rid), 0)

    def test_migration_adds_column(self):
        con = db.connect(":memory:")
        cols = {r[1] for r in con.execute("PRAGMA table_info(commits)")}
        self.assertIn("patch_id", cols)


class TestMirrorRule(unittest.TestCase):
    def test_anf15_copy_without_progress_is_mirror(self):
        self.assertTrue(lineage.is_mirror(own_commits=3, child_top=5, parent_top=5))

    def test_anf15_own_work_is_not_mirror(self):
        self.assertFalse(lineage.is_mirror(own_commits=10, child_top=5, parent_top=5))

    def test_anf15_further_than_parent_is_not_mirror(self):
        self.assertFalse(lineage.is_mirror(own_commits=2, child_top=6, parent_top=5))


if __name__ == "__main__":
    unittest.main()
