"""Proof tests for Portwatch v2 export, static wiki site, XSS/CSP guards, and human writing rules."""
import json
import re
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from xml.etree import ElementTree

from portwatch import export, forensics, site
from portwatch.config import AiCfg, Config, RepoCfg, load
from tests.test_crawl import commit, sh
from tests.test_evaluate import EvalFixture, FakeAI


class TestMarkdown(unittest.TestCase):
    def test_tables_lists_code_headings_and_anchors(self):
        html = site.md_to_html(
            "# T\n\n## P1: Drops {#p1}\n\n| a | b |\n|---|---|\n| `x` | **y** |\n\n- one\n- two\n\n```\nscore = 1 < 2\n```\n"
        )
        self.assertIn("<h1>T</h1>", html)
        self.assertIn('<h2 id="p1">P1: Drops</h2>', html)
        self.assertIn("<td><code>x</code></td><td><b>y</b></td>", html)
        self.assertIn("<ul><li>one</li><li>two</li></ul>", html)
        self.assertIn("score = 1 &lt; 2", html)

    def test_html_in_markdown_is_escaped(self):
        html = site.md_to_html("Hello <script>alert(1)</script>")
        self.assertNotIn("<script>", html)

    def test_real_methodology_converts_with_all_glossary_anchors(self):
        html = site.md_to_html((site.ROOT / "docs" / "METHODOLOGY.md").read_text(encoding="utf-8"))
        self.assertIn("<table>", html)
        for anchor in ("p1", "p2", "p3", "p4", "p5", "b1", "b2", "b3", "b4", "b5", "menu-bias", "scoring-formula"):
            self.assertIn(f'id="{anchor}"', html, anchor)

    def test_every_link_into_the_methodology_has_a_target(self):
        html = site.md_to_html((site.ROOT / "docs" / "METHODOLOGY.md").read_text(encoding="utf-8"))
        self.assertNotIn("](", html, "a markdown link was not converted")
        ids = set(re.findall(r'id="([^"]+)"', html))
        links = set(re.findall(r'href="#([^"]+)"', html))
        self.assertIn("limits", links)
        for f in sorted((site.ROOT / "web").rglob("*")):
            if f.suffix in (".js", ".html"):
                text = f.read_text(encoding="utf-8")
                links |= set(re.findall(r"methodology\.html#([a-z0-9-]+)", text))
                links |= set(re.findall(r'anchor: "([^"]+)"', text))
        self.assertEqual(links - ids, set())


class TestHowItWorks(unittest.TestCase):
    TEXT = (site.ROOT / "docs" / "HOW_IT_WORKS.md").read_text(encoding="utf-8")

    def test_links_to_the_source_exist_and_vanish_without_a_public_repository(self):
        for path in re.findall(r"SOURCE_URL/(?:blob|tree)/main/([\w./-]+)", self.TEXT):
            self.assertTrue((site.ROOT / path).exists(), path)
        html = site.md_to_html(site.with_source(self.TEXT, "https://github.com/a/b/"))
        self.assertIn('href="https://github.com/a/b/blob/main/portwatch/judge.py"', html)
        self.assertNotIn("](", html)
        html = site.md_to_html(site.with_source(self.TEXT, None))
        self.assertNotIn("github.com", html)
        self.assertIn("judge.py", html)

    def test_links_into_the_methodology_exist(self):
        rules = site.md_to_html((site.ROOT / "docs" / "METHODOLOGY.md").read_text(encoding="utf-8"))
        for anchor in re.findall(r"methodology\.html#([a-z0-9-]+)", self.TEXT):
            self.assertIn(f'id="{anchor}"', rules)

    def test_numbers_and_models_on_the_page_match_the_code(self):
        ai = load().ai
        self.assertIn(f"the same {len(forensics.CHECKS)} mechanisms", " ".join(self.TEXT.split()))
        for role in ("primary", "reviewer", "checker"):
            self.assertIn(f"`{ai.model_for(role)}`", self.TEXT)

    def test_anf20_build_and_review_note_a_model_the_page_does_not_name(self):
        ai = AiCfg(models={"primary": "m-a", "reviewer": "m-b"})
        with tempfile.TemporaryDirectory() as d:
            doc = Path(d) / "HOW_IT_WORKS.md"
            doc.write_text("Claude (`m-a`) audits first.", encoding="utf-8")
            notes = site.model_notes(ai, doc)
        self.assertEqual(len(notes), 1)
        self.assertIn("reviewer model 'm-b'", notes[0])
        self.assertEqual(site.model_notes(load().ai), [])


class TestExportV2(EvalFixture):
    def config(self, repos=None, **kw):
        repos = repos or [RepoCfg(slug="test/origin", **kw)]
        return Config(data_dir=Path(self.tmp.name), repos=repos, ai=AiCfg(),
                      site={"contact": "https://fluxer.fixafail.dev/"})

    def add_build(self, slug, score=None, bias=0.0, head=None):
        folder = Path(self.tmp.name) / slug.split("/")[1]
        folder.mkdir()
        sh(folder, "init", "-q", "-b", "main")
        commit(folder, "main.rs", "fn main() {}\n")
        self.crawl(RepoCfg(slug=slug), url=folder)
        row = self.con.execute("SELECT * FROM repos WHERE slug=?", (slug,)).fetchone()
        if score is not None:
            self.con.execute(
                "INSERT INTO scores(repo_id, at, fidelity_score, grade, menu_bias, head_sha) VALUES (?,?,?,'A',?,?)",
                (row["id"], datetime.now(timezone.utc).isoformat(), score, bias, head or row["head_sha"]))

    def test_export_matches_fidelity_score_and_multihost_links(self):
        rep, _ = self.run_eval()
        data = export.build(self.con, self.config(repos=[RepoCfg(
            slug="test/origin", gpu="nvidia", web_url_override="https://git.gtahub.st/test/origin")]))
        p = data["projects"][0]
        self.assertEqual(data["schema_version"], 3)
        self.assertEqual((p["fidelity_score"], p["grade"], p["audit_status"]), (rep.fidelity_score, "B", "current"))
        total_ded = sum(c["deducted"] for c in p["category_breakdown"])
        self.assertAlmostEqual(100.0 - total_ded, p["fidelity_score"], places=1)
        f = p["findings"][0]
        self.assertTrue(f["url"].startswith("https://git.gtahub.st/test/origin/src/commit/" + p["audited_sha"]))
        self.assertTrue(f["introduced_url"].startswith("https://git.gtahub.st/test/origin/commit/"))
        self.assertEqual(data["site"]["contact"], "https://fluxer.fixafail.dev/")
        self.assertIn("1 shortcut in P1", p["summary"])

    def test_dec042_left_out_folders_are_published_with_the_reason(self):
        cfg = self.config(not_shipped=("old/",), not_shipped_note="Not in release 2.")
        self.assertEqual(export.build(self.con, cfg)["projects"][0]["not_audited"],
                         {"folders": ["old/"], "reason": "Not in release 2."})
        self.assertIsNone(export.build(self.con, self.config())["projects"][0]["not_audited"])

    def test_unaudited_build_has_no_score_and_no_rank(self):
        self.run_eval()
        self.add_build("test/new")
        data = export.build(self.con, self.config(repos=[RepoCfg(slug="test/origin"), RepoCfg(slug="test/new")]))
        new = next(p for p in data["projects"] if p["slug"] == "test/new")
        self.assertEqual((new["audit_status"], new["fidelity_score"], new["rank"], new["summary"]),
                         ("pending", None, None, None))
        self.assertEqual((data["summary_stats"]["total_builds"], data["summary_stats"]["pending_builds"]), (1, 1))

    def test_newer_commit_is_marked_and_links_stay_on_the_audited_commit(self):
        self.run_eval()
        audited = self.repo["head_sha"]
        self.change("bake.cpp", "void Bake() {}\n")
        p = export.build(self.con, self.config())["projects"][0]
        self.assertEqual((p["audit_status"], p["audited_sha"], p["fidelity_score"]), ("outdated", audited, 86.0))
        self.assertIn(audited, p["findings"][0]["url"])

    def test_dec058_repeated_audit_of_the_same_commit_is_no_trend(self):
        self.run_eval()
        row = self.con.execute("SELECT repo_id, head_sha FROM scores").fetchone()
        self.con.execute("INSERT INTO scores(repo_id, at, fidelity_score, grade, menu_bias, head_sha) VALUES (?,?,40.0,'F',0,?)",
                         (row["repo_id"], "2020-01-01T00:00:00+00:00", row["head_sha"]))
        p = export.build(self.con, self.config())["projects"][0]
        self.assertEqual((p["delta_7d"], len(p["history"]), p["fidelity_score"]), (None, 1, 86.0))

    def test_dec041_equal_scores_share_a_rank_and_operator_is_last_among_equals(self):
        self.run_eval()                                    # 86.0
        self.add_build("test/aaa-own", 95.0)
        self.add_build("test/biased", 95.0, bias=30.0)
        self.add_build("test/plain", 95.0)
        self.add_build("test/wip", 100.0)
        cfg = self.config(repos=[RepoCfg(slug="test/origin"), RepoCfg(slug="test/aaa-own", operator_build=True),
                                 RepoCfg(slug="test/biased"), RepoCfg(slug="test/plain"),
                                 RepoCfg(slug="test/wip", wip=True)])
        data = export.build(self.con, cfg)
        self.assertEqual([(p["slug"], p["rank"]) for p in data["projects"]],
                         [("test/biased", 1), ("test/plain", 1), ("test/aaa-own", 1), ("test/origin", 4),
                          ("test/wip", None)])
        leaders = data["summary_stats"]["leaders"]
        self.assertEqual([(x["slug"], x["operator_build"]) for x in leaders],
                         [("test/biased", False), ("test/plain", False), ("test/aaa-own", True)])

    def test_sites_of_one_shortcut_are_one_entry_with_all_evidence(self):
        self.change("two.cpp", "void A() {\n  skip_draw_a(); // HACK: skip draw\n}\n")
        rep, _ = self.run_eval(FakeAI(merge=True))
        p = export.build(self.con, self.config())["projects"][0]
        self.assertEqual((p["counts"]["active"], len(p["findings"]), len(p["findings"][0]["more_sites"])), (1, 1, 1))

    def test_origin_is_only_claimed_if_the_upstream_was_compared(self):
        self.run_eval()
        self.assertFalse(export.build(self.con, self.config())["projects"][0]["origin_known"])
        self.assertFalse(export.build(self.con, self.config(upstream="a/gone"))["projects"][0]["origin_known"])

    def test_delta_7d_and_hall_of_fixes_exported(self):
        self.run_eval()
        now = datetime.now(timezone.utc)
        self.con.execute("UPDATE scores SET at=? WHERE repo_id=?", ((now - timedelta(days=8)).isoformat(), self.repo["id"]))
        self.change("bake.cpp", "void Bake() {\n  DrawBake();\n}\n")
        self.run_eval()
        p = export.build(self.con, self.config(), now=now)["projects"][0]
        self.assertEqual((p["fidelity_score"], p["delta_7d"], len(p["hall_of_fixes"])), (100.0, 14.0, 1))
        self.assertIsNotNone(p["hall_of_fixes"][0]["removed_url"])
        self.assertIn(self.repo["head_sha"], p["hall_of_fixes"][0]["url"])

    def test_site_build_contains_everything(self):
        self.run_eval()
        out = export.write(export.build(self.con, self.config()), Path(self.tmp.name) / "out")
        built = site.build(out, Path(self.tmp.name) / "site")
        for f in [
            "index.html", "project.html", "methodology.html", "how-it-works.html",
            "assets/app.js", "assets/index.js", "assets/project.js", "assets/method.js",
            "assets/style.css", "data/projects.json",
        ]:
            self.assertTrue((built / f).exists(), f)
        self.assertFalse((built / "doc.template.html").exists())
        for page in ("methodology.html", "how-it-works.html"):
            text = (built / page).read_text(encoding="utf-8")
            for leftover in ("SOURCE_URL", "<!--", "]("):
                self.assertNotIn(leftover, text, page)
        self.assertIn("Fidelity Watch Glossary", (built / "methodology.html").read_text(encoding="utf-8"))
        json.loads((built / "data" / "projects.json").read_text(encoding="utf-8"))


class TestQuoteLines(unittest.TestCase):
    CODE = ["fn a() {", "    store(1);", "}", "fn b() {", "    if x", "        && y {", "    store(1);", "}"]

    def test_the_closest_line_with_the_quoted_code_is_linked(self):
        self.assertEqual(export._quote_line(self.CODE, "store(1);", 1), 2)
        self.assertEqual(export._quote_line(self.CODE, "store(1);", 8), 7)
        self.assertEqual(export._quote_line(self.CODE, "if x && y {", 1), 5)
        self.assertEqual(export._quote_line(self.CODE, "if x\n        && y {", 1), 5)
        self.assertIsNone(export._quote_line(self.CODE, "store(2);", 1))
        self.assertIsNone(export._quote_line(self.CODE, " ", 1))


class TestPagesAndAssets(unittest.TestCase):
    APP = (site.ROOT / "web" / "assets" / "app.js").read_text(encoding="utf-8")

    def test_every_page_of_the_site_passes_the_link_filter(self):
        rule = re.search(r"\|\| /(.+)/\.test\(u\)", self.APP)[1]
        pages = set(re.findall(r'href: "([a-z-]+\.html[^"]*)"', self.APP)) | {d[1] for d in site.DOC_PAGES}
        self.assertLessEqual({"how-it-works.html", "code-evolution.html"}, pages)
        for page in pages | {"project.html?p=a/b", "methodology.html#p1"}:
            self.assertRegex(page, rule)
        for bad in ("javascript:alert(1)", "//evil.example/a.html", "http://evil.example/a.html", "../a.html"):
            self.assertNotRegex(bad, rule)

    def test_a_changed_asset_gets_a_new_address(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "assets").mkdir()
            page = '<link href="assets/a.css"><script src="assets/b.js"></script>'
            seen = []
            for css in ("x", "y"):
                (root / "assets" / "a.css").write_text(css)
                (root / "assets" / "b.js").write_text("same")
                (root / "index.html").write_text(page)
                site._version_assets(root)
                seen.append(re.findall(r'assets/[\w.]+\?v=[0-9a-f]{10}', (root / "index.html").read_text()))
            self.assertEqual([len(s) for s in seen], [2, 2])
            self.assertNotEqual(seen[0][0], seen[1][0])
            self.assertEqual(seen[0][1], seen[1][1])


class TestSearchEngines(unittest.TestCase):
    def test_sitemap_robots_and_one_canonical_address_per_page(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("index.html", "methodology.html", "project.html"):
                (root / name).write_text('<head><title>T</title>\n<meta name="description" content="D">\n</head>')
            site._for_search_engines(root, {"site": {"domain": "x.example"}, "projects": [
                {"slug": "a/b", "audited_at": "2026-12-21T10:00:00"}, {"slug": "c/d", "audited_at": None}]})
            urls = [e.text for e in ElementTree.parse(root / "sitemap.xml").iter() if e.tag.endswith("loc")]
            self.assertEqual(urls, ["https://x.example/", *(f"https://x.example/{d[1]}" for d in site.DOC_PAGES),
                                    "https://x.example/project.html?p=a%2Fb"])
            self.assertIn("Sitemap: https://x.example/sitemap.xml", (root / "robots.txt").read_text())
            self.assertIn('rel="canonical" href="https://x.example/"', (root / "index.html").read_text())
            self.assertIn('rel="canonical" href="https://x.example/methodology.html"',
                          (root / "methodology.html").read_text())
            self.assertNotIn("canonical", (root / "project.html").read_text())


class TestNoUnsafeDom(unittest.TestCase):
    """XSS guard: repository text must never be inserted as HTML by site scripts."""

    def test_no_innerhtml_or_inline_styles(self):
        for js in (site.WEB / "assets").glob("*.js"):
            text = js.read_text(encoding="utf-8")
            for bad in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "style:"):
                self.assertNotIn(bad, text, f"{js.name} uses {bad}")

    def test_csp_on_every_page(self):
        for page in ("index.html", "project.html", "doc.template.html"):
            text = (site.WEB / page).read_text(encoding="utf-8")
            self.assertIn("Content-Security-Policy", text, page)
            self.assertIn("script-src 'self' https://*.googletagmanager.com;", text, page)
            self.assertNotIn("unsafe-inline", text, page)
            self.assertIn('src="assets/analytics.js"', text, page)
            self.assertNotIn("gtm.js", text, page)   # ANF-105: only the consent script may load it
        scripts = {f.name for f in (site.WEB / "assets").glob("*.js") if "gtm.js" in f.read_text(encoding="utf-8")}
        self.assertEqual(scripts, {"analytics.js"})


class TestHumanWritingGuards(unittest.TestCase):
    """DEC-036: zero em-dashes or spaced en-dashes in public web UI, methodology, and prose prompts."""

    def test_no_em_or_spaced_en_dashes_in_web_or_methodology(self):
        targets = (
            list((site.WEB).glob("*.html"))
            + list((site.WEB / "assets").glob("*.js"))
            + [site.ROOT / "docs" / "METHODOLOGY.md", site.ROOT / "docs" / "HOW_IT_WORKS.md",
               site.ROOT / "docs" / "EVOLUTION.md", site.ROOT / "docs" / "PRIVACY.md", site.ROOT / "README.md"]
        )
        for path in targets:
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("\u2014", text, f"{path.name} contains an em-dash")
            self.assertNotIn(" \u2013 ", text, f"{path.name} contains a spaced en-dash")

    def test_prompts_contain_human_writing_rules_and_no_em_dash_examples(self):
        common = (site.ROOT / "prompts" / "common.md").read_text(encoding="utf-8")
        self.assertIn("NEVER use em-dashes", common)
        self.assertIn("negative parallelism", common)
        for p in (site.ROOT / "prompts").glob("*.md"):
            if p.name == "common.md":
                continue  # common.md explicitly quotes the banned glyph once in its prohibition rule
            text = p.read_text(encoding="utf-8")
            self.assertNotIn("\u2014", text, f"prompt {p.name} contains an em-dash")
            self.assertNotIn(" \u2013 ", text, f"prompt {p.name} contains a spaced en-dash")


if __name__ == "__main__":
    unittest.main()
