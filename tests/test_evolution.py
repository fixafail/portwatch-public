"""ANF-98: shared code between the builds, information only (DEC-052)."""
import unittest
from datetime import datetime, timezone

from portwatch import __main__ as cli
from portwatch import evolution, export, site
from tests.test_evaluate import EvalFixture

COMMON = "".join(f"let shared_value_{i} = compute_shared(input_{i});\n" for i in range(4))


def build(prefix, *own):
    reads = "".join(f'    std::env::var("{prefix}_NAME_{i}").ok();\n' for i in range(5))
    return {"crates/x-gpu/src/a.rs": COMMON + reads + "".join(line + "\n" for line in own)}


class TestLines(unittest.TestCase):
    def test_project_names_and_spacing_make_no_difference(self):
        a = evolution.code_lines(build("LARP", 'if switch::on("LARP_TURN_LIMIT") { patch_camera(); }'))
        b = evolution.code_lines(build("VCRR", 'if  switch::on("VCRR_TURN_LIMIT")  { patch_camera(); }'))
        self.assertEqual(a, b)
        self.assertEqual(len(a), 10)

    def test_what_is_not_counted(self):
        base = len(evolution.code_lines(build("LARP")))
        noise = ["// a comment about the renderer code", "use crate::renderer::pipeline::State;", "0x3f800000, 0x40000000, 0x1234,",
                 "}", "short();", '#[cfg(test)]\nmod tests {\n    fn only_a_test_function() { run_it(); }\n}']
        self.assertEqual(len(evolution.code_lines(build("LARP", *noise))), base)
        texts = build("LARP") | {"third-party/lib/a.rs": "let bundled_value = other_library();\n",
                                 "shaders/replace/a.hlsl": "float4 replaced = sample_texture(uv);\n"}
        self.assertEqual(len(evolution.code_lines(texts)), base)

    def test_shares_and_directions(self):
        lines = {n: evolution.code_lines(build("LARP", *own)) for n, own in {
            "a/one": ["let only_in_one = special_case();"], "b/two": ["let in_two_and_three = other_case();"],
            "c/three": ["let in_two_and_three = other_case();", "let extra_in_three = third_case();"]}.items()}
        d = evolution.compare(lines)
        rows = {r["slug"]: r for r in d["builds"]}
        self.assertEqual(d["in_every_build"], 9)
        self.assertEqual({s: (r["lines"], r["in_every_build"], r["only_here"]) for s, r in rows.items()},
                         {"a/one": (10, 9, 1), "b/two": (10, 9, 0), "c/three": (11, 9, 1)})
        self.assertEqual((d["shared"]["b/two"]["c/three"], d["shared"]["c/three"]["a/one"]), (10, 9))
        self.assertEqual(next(a for a in rows["a/one"]["areas"] if a["area"] == "Graphics")["only_here"], 1)


class TestPeople(unittest.TestCase):
    LOG = "\n".join("\t".join(x) for x in [
        ("Ann", "ann-mail", "2026-12-20T10:00:00+01:00"), ("Ann B", "ann-mail", "2026-12-20T11:00:00+01:00"),
        ("ann b", "other-mail", "2026-12-19T10:00:00+00:00"), ("Ben", "ben-mail", "2026-12-18T10:00:00+00:00"),
        ("Early", "early-mail", "2026-12-07T10:00:00+00:00"), ("Claude", "noreply@anthropic.com", "2026-12-20T10:00:00+00:00"),
        ("x[bot]", "bot-mail", "2026-12-20T10:00:00+00:00")])

    def test_only_numbers_without_ai_bots_and_older_history(self):
        got = evolution.people(self.LOG, datetime(2026, 12, 21, tzinfo=timezone.utc))
        self.assertEqual(got, {"names": 2, "regular": 1, "commits": 4})


class TestPage(EvalFixture):
    DATA = {"people": {"until": "2026-12-21T12:00:00+00:00", "days": 7, "regular_from": 3}, "in_every_build": 9, "shared": {"z/One": {"a/Two": 9}, "a/Two": {"z/One": 9}}, "builds": [
        {"slug": s, "lines": n, "in_every_build": 9, "only_here": n - 9, "sha": "f" * 40, "url": u,
         "people": {"names": 2, "regular": 1, "commits": 30}, "people_url": "https://example.org/people",
         "areas": [{"area": "Graphics", "lines": n, "only_here": n - 9}]}
        for s, n, u in (("a/Two", 12, "https://example.org/x"), ("z/One", 10, "https://github.com/z/One/commit/" + "f" * 40))]}

    def page(self, evo):
        md = site.with_source((site.ROOT / "docs" / "EVOLUTION.md").read_text(encoding="utf-8"), None)
        return site.md_to_html(site.with_evolution(md, evo))

    def test_tables_are_filled_in_alphabetical_order(self):
        html = self.page(self.DATA)
        self.assertNotIn("{{", html)
        self.assertNotIn("](", html)
        self.assertIn("<td><b>One</b></td><td>10</td><td>90 %</td><td>0 %</td><td>10 %</td><td>Two (90 %)</td>", html)
        self.assertLess(html.index("<b>One</b>"), html.index("<b>Two</b>"))
        self.assertIn('href="https://github.com/z/One/commit/', html)
        self.assertIn("Period: 2026-12-14 12:00 to 2026-12-21 12:00 UTC", html)
        self.assertIn('<td>2</td><td>1</td><td>30</td><td><a href="https://example.org/people"', html)
        self.assertIn("There is no measurement yet", self.page(None))

    def test_measured_at_the_audited_commit_from_the_cache_and_without_effect_on_the_score(self):
        self.change("a.cpp", COMMON)
        self.run_eval()
        cfg = self.config_two()
        first = evolution.measure(self.con, cfg)
        self.assertEqual({r["slug"]: r["lines"] for r in first["builds"]}["o/copy"], 5)
        self.assertEqual(first["in_every_build"], 5)
        self.change("a.cpp", COMMON + "let not_audited_yet = later_change();\n")
        self.assertEqual(evolution.measure(self.con, cfg), first)
        data, plain = cli._export_data(self.con, cfg), export.build(self.con, cfg)
        self.assertEqual(data.pop("evolution"), first)
        self.assertEqual(data["projects"], plain["projects"])

    def config_two(self):
        """A second listed build with the same source."""
        import shutil
        from pathlib import Path

        from portwatch import gitrepo
        from portwatch.config import AiCfg, Config, RepoCfg
        root = Path(self.tmp.name) / "repos"
        for slug in ("test/origin", "o/copy"):
            target = gitrepo.mirror_path(root, slug)
            if target != self.mirror and not target.exists():
                shutil.copytree(self.mirror, target)
        sha = self.con.execute("SELECT head_sha FROM repos").fetchone()[0]
        self.con.execute("INSERT INTO repos(slug, url, status, head_sha) VALUES ('o/copy', 'u', 'active', ?)", (sha,))
        rid = self.con.execute("SELECT id FROM repos WHERE slug='o/copy'").fetchone()[0]
        cols = [r[1] for r in self.con.execute("PRAGMA table_info(scores)") if r[1] not in ("id", "repo_id")]
        self.con.execute(f"INSERT INTO scores(repo_id, {', '.join(cols)}) SELECT ?, {', '.join(cols)} FROM scores LIMIT 1", (rid,))
        self.con.commit()
        return Config(data_dir=Path(self.tmp.name), repos=[RepoCfg(slug="test/origin"), RepoCfg(slug="o/copy")], ai=AiCfg(), site={})


if __name__ == "__main__":
    unittest.main()
