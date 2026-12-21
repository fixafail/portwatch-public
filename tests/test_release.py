"""ANF-94: nothing goes online without an approval of exactly the built files (DEC-048)."""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from portwatch import __main__ as cli
from portwatch import release


def finding(**extra):
    return {"category": "P1", "path": "a.rs", "line": 3, "quote": "skip_draw();", "reason": "A draw is left out.",
            "url": "https://example.org/a.rs#L3", **extra}


def project(score=80.0, findings=(), **extra):
    return {"slug": "o/build", "fidelity_score": score, "rank": 1, "menu_bias": 0.0, "audit_status": "current",
            "counts": {"held_back": 1, "unresolved": 2}, "findings": list(findings), "menu_bias_findings": [], **extra}


class TestRelease(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name)
        self.site = self.data / "site"
        (self.site / "data").mkdir(parents=True)
        (self.site / "index.html").write_text("<p>hi</p>", encoding="utf-8")
        self.publish([project()])

    def publish(self, projects):
        (self.site / "data" / "projects.json").write_text(json.dumps({"projects": projects}), encoding="utf-8")

    def upload(self):
        with mock.patch.object(cli, "load", return_value=SimpleNamespace(data_dir=self.data)), \
                mock.patch("portwatch.upload.upload", return_value="live") as sent, \
                contextlib.redirect_stdout(io.StringIO()):
            try:
                cli.cmd_upload(None)
            except SystemExit as e:
                self.assertIn("not approved", str(e))
            return sent.called

    def test_upload_needs_an_approval_of_exactly_these_files(self):
        self.assertFalse(self.upload())
        with self.assertRaisesRegex(SystemExit, "run review again"):
            release.approve(self.data, "0" * 16)
        self.assertFalse(self.upload())
        release.approve(self.data, release.site_id(self.site))
        self.assertTrue(self.upload())
        (self.site / "index.html").write_text("<p>ho</p>", encoding="utf-8")   # same size, other content
        self.assertFalse(self.upload())

    def test_review_lists_new_and_vanished_findings_and_large_changes(self):
        self.assertIn("everything is new", release.review(self.data))
        old = finding(quote="old_skip();")
        self.publish([project(90.0, [old]), {**project(), "slug": "o/gone"}])
        release.approve(self.data, release.site_id(self.site))
        self.assertTrue(self.upload())
        more = finding(path="b.rs", quote="other_site();")
        self.publish([project(72.0, [finding(more_sites=[more])])])
        text = release.review(self.data)
        for part in ("score 90.0 -> 72.0  LARGE CHANGE", "+ P1 a.rs:3  skip_draw();", "+ P1 b.rs:3  other_site();",
                     "- P1 a.rs:3  old_skip();", "o/gone: no longer listed", "NOT approved"):
            self.assertIn(part, text)
        self.assertNotIn("LARGE", "".join(release.compare({"projects": [project(80.0)]}, {"projects": [project(85.0)]})))

    def test_a_full_run_never_uploads(self):
        steps = []
        fakes = {f"cmd_{n}": mock.DEFAULT for n in ("crawl", "evaluate", "build", "upload")}
        with mock.patch.multiple(cli, **fakes) as called, contextlib.redirect_stdout(io.StringIO()):
            for name in fakes:
                called[name].side_effect = lambda *_, n=name: steps.append(n) or 0
            self.assertEqual(cli.cmd_run(None), 0)
        self.assertEqual(steps, ["cmd_crawl", "cmd_evaluate", "cmd_build"])


if __name__ == "__main__":
    unittest.main()
