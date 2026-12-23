"""Assemble the static website into data/site (phase 4): web/ + projects.json + methodology.html.

The methodology & fidelity glossary wiki page is generated directly from docs/METHODOLOGY.md
with deterministic heading anchor IDs (`{#p1}`, `{#menu-bias}`, or auto-slugged) so build reports
can link directly into exact definitions without ever drifting out of sync.
"""
from __future__ import annotations

import hashlib
import html
import json
import re
import shutil
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import quote

from .config import ROOT

WEB = ROOT / "web"
_EXPLICIT_ID = re.compile(r"\s*\{#([a-z0-9][a-z0-9_-]*)\}\s*$", re.I)


def _slugify(text: str) -> str:
    s = re.sub(r"`([^`]+)`", r"\1", text).lower()
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return s or "section"


def _inline(text: str) -> str:
    t = html.escape(text, quote=False)
    t = re.sub(r"`([^`]+)`", r"<code>\1</code>", t)
    t = re.sub(r"\[([^\]]+)\]\((#[a-z0-9-]+)\)", r'<a href="\2">\1</a>', t)  # links within the page
    t = re.sub(r"\[([^\]]+)\]\(((?:methodology|how-it-works|code-evolution|privacy|index)\.html(?:#[a-z0-9-]+)?)\)", r'<a href="\2">\1</a>', t)
    t = re.sub(r"\[([^\]]+)\]\((https://[\w.-]+/[\w./-]+)\)",
               r'<a href="\2" target="_blank" rel="noopener noreferrer">\1</a>', t)
    t = re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", t)
    t = re.sub(r"(?<![\w*])\*([^*\n]+)\*(?![\w*])", r"<i>\1</i>", t)
    return t


def md_to_html(md: str) -> str:
    """Small safe converter for our own docs: headings (with anchors), paragraphs, lists, tables, code."""
    out, para, lines = [], [], md.splitlines()
    i = 0

    def flush():
        if para:
            out.append("<p>" + _inline(" ".join(para)) + "</p>")
            para.clear()

    while i < len(lines):
        line = lines[i]
        if line.startswith("```"):
            flush()
            block = []
            i += 1
            while i < len(lines) and not lines[i].startswith("```"):
                block.append(lines[i])
                i += 1
            out.append("<pre><code>" + html.escape("\n".join(block)) + "</code></pre>")
        elif m := re.match(r"^(#{1,4})\s+(.*)", line):
            flush()
            n = len(m.group(1))
            raw_heading = m.group(2).strip()
            id_match = _EXPLICIT_ID.search(raw_heading)
            if id_match:
                hid = id_match.group(1).lower()
                heading_text = raw_heading[:id_match.start()].strip()
            else:
                hid = _slugify(raw_heading)
                heading_text = raw_heading
            id_attr = f' id="{html.escape(hid, quote=True)}"' if n >= 2 else ""
            out.append(f"<h{n}{id_attr}>{_inline(heading_text)}</h{n}>")
        elif line.startswith("|"):
            flush()
            rows = []
            while i < len(lines) and lines[i].startswith("|"):
                cells = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                if not all(re.fullmatch(r":?-{3,}:?", c) for c in cells):
                    rows.append(cells)
                i += 1
            i -= 1
            head, body = rows[0], rows[1:]
            out.append('<div class="matrix-wrap"><table><thead><tr>' + "".join(f"<th>{_inline(c)}</th>" for c in head) + "</tr></thead><tbody>"
                       + "".join("<tr>" + "".join(f"<td>{_inline(c)}</td>" for c in r) + "</tr>" for r in body)
                       + "</tbody></table></div>")
        elif re.match(r"^\s*\d+\.\s+", line):
            flush()
            items = []
            while i < len(lines) and re.match(r"^\s*\d+\.\s+|^\s{2,}\S", lines[i]):
                if re.match(r"^\s*\d+\.\s+", lines[i]):
                    items.append(re.sub(r"^\s*\d+\.\s+", "", lines[i]))
                else:
                    items[-1] += " " + lines[i].strip()
                i += 1
            i -= 1
            out.append("<ol>" + "".join(f"<li>{_inline(t)}</li>" for t in items) + "</ol>")
        elif re.match(r"^\s*[-*]\s+", line):
            flush()
            items = []
            while i < len(lines) and re.match(r"^\s*[-*]\s+|^\s{2,}\S", lines[i]):
                if re.match(r"^\s*[-*]\s+", lines[i]):
                    items.append(re.sub(r"^\s*[-*]\s+", "", lines[i]))
                else:
                    items[-1] += " " + lines[i].strip()
                i += 1
            i -= 1
            out.append("<ul>" + "".join(f"<li>{_inline(t)}</li>" for t in items) + "</ul>")
        elif not line.strip():
            flush()
        else:
            para.append(line.strip())
        i += 1
    flush()
    return "\n".join(out)


DOC_PAGES = (  # source in docs/, page, menu key, title, description
    ("METHODOLOGY.md", "methodology.html", "method", "Fidelity Glossary & Methodology",
     "How Fidelity Watch audits Console Fidelity: P1 to P5 engine deviation budgets, Out-of-the-Box Menu Bias B1 to B5, "
     "the checklist, two separate audits, conflict of interest, and limits."),
    ("HOW_IT_WORKS.md", "how-it-works.html", "how", "How It Works",
     "Every step of a Fidelity Watch audit, who runs the project, and how to check a result with the public source code."),
    ("EVOLUTION.md", "code-evolution.html", "evolution", "Code Evolution",
     "How much code the listed GTA VI PC builds share and how much each has of its own. No influence on the score."),
    ("PRIVACY.md", "privacy.html", "privacy", "Privacy",
     "What happens with data when you open Fidelity Watch, and how to allow or decline Google Analytics."),
)


def model_notes(ai, doc: Path = ROOT / "docs" / "HOW_IT_WORKS.md") -> list[str]:
    """ANF-20: How it works names the auditing models. After a switch in config.toml it must follow."""
    text = doc.read_text(encoding="utf-8") if doc.exists() else ""
    return [f"note: {doc.name} does not name the {role} model {model!r} from config.toml, update it before you approve"
            for role in ("primary", "reviewer", "checker") if (model := ai.model_for(role)) and model not in text]


def with_source(md: str, source: str | None) -> str:
    """Links to the public source code. Without a public repository only their text stays."""
    if source:
        return md.replace("SOURCE_URL", source.rstrip("/"))
    return re.sub(r"\[([^\]]+)\]\(SOURCE_URL[^)]*\)", r"\1", md)


def _table(head: list[str], rows: list[list[str]]) -> str:
    return "\n".join("| " + " | ".join(r) + " |" for r in [head, ["---"] * len(head), *rows])


def with_evolution(md: str, evo: dict | None) -> str:
    """Fills the measured tables into docs/EVOLUTION.md. Without data the sections stay, the tables do not."""
    tables = dict.fromkeys(("BUILDS", "AREAS", "MATRIX", "COMMITS", "PEOPLE", "PERIOD"), "")
    tables["STATE"] = "There is no measurement yet. It needs at least two audited builds."
    if evo:
        rows = sorted(evo["builds"], key=lambda r: r["slug"].split("/", 1)[1].lower())
        name = {r["slug"]: r["slug"].split("/", 1)[1] for r in rows}
        pct = lambda part, whole: f"{100 * part / whole:.0f} %"
        tables["STATE"] = (f"Compared: {len(rows)} builds. {evo['in_every_build']:,} different code lines are in "
                           "every one of them.")
        lines = []
        for r in rows:
            n, near = r["lines"], evo["shared"][r["slug"]]
            best = min(near, key=lambda s: (-near[s], s))
            lines.append([f"**{name[r['slug']]}**", f"{n:,}", pct(r["in_every_build"], n),
                          pct(n - r["in_every_build"] - r["only_here"], n), pct(r["only_here"], n),
                          f"{name[best]} ({pct(near[best], n)})"])
        tables["BUILDS"] = _table(["Build", "Compared lines", "In every build", "In some builds", "Only here",
                                   "Closest build"], lines)
        tables["AREAS"] = _table(["Build", *(a["area"] for a in rows[0]["areas"])],
                                 [[f"**{name[r['slug']]}**", *(f"{a['only_here']:,}" for a in r["areas"])] for r in rows])
        tables["MATRIX"] = _table(["", *(name[r["slug"]] for r in rows)], [
            [f"**{name[r['slug']]}**", *("-" if c is r else pct(evo["shared"][r["slug"]][c["slug"]], r["lines"]) for c in rows)]
            for r in rows])
        tables["COMMITS"] = _table(["Build", "Commit"], [
            [r["slug"], f"[{r['sha'][:12]}]({r['url']})"] for r in rows])
        until = datetime.fromisoformat(evo["people"]["until"])
        tables["PERIOD"] = (f"Period: {until - timedelta(days=evo['people']['days']):%Y-%m-%d %H:%M} to "
                            f"{until:%Y-%m-%d %H:%M} UTC, the same for every build.")
        tables["PEOPLE"] = _table(["Build", "Names", f"With {evo['people']['regular_from']} or more commits", "Commits",
                                   "Who contributes"], [
            [f"**{name[r['slug']]}**", str(r["people"]["names"]), str(r["people"]["regular"]), f"{r['people']['commits']:,}",
             f"[List at the source]({r['people_url']})"] for r in rows])
    return re.sub(r"\{\{([A-Z]+)\}\}", lambda m: tables[m.group(1)], md)


def build(out_json: Path, site_dir: Path) -> Path:
    # empty the folder instead of deleting it: a preview server may have it open (Windows)
    site_dir.mkdir(parents=True, exist_ok=True)
    for child in site_dir.iterdir():
        shutil.rmtree(child) if child.is_dir() else child.unlink()
    shutil.copytree(WEB, site_dir, dirs_exist_ok=True)
    (site_dir / "data").mkdir(exist_ok=True)
    shutil.copy2(out_json, site_dir / "data" / "projects.json")
    data = json.loads(out_json.read_text(encoding="utf-8"))
    source = (data.get("site") or {}).get("source")
    tpl = (WEB / "doc.template.html").read_text(encoding="utf-8")
    for md, page, key, title, description in DOC_PAGES:
        text = with_source((ROOT / "docs" / md).read_text(encoding="utf-8"), source)
        body = md_to_html(with_evolution(text, data.get("evolution")) if key == "evolution" else text)
        text = tpl.replace("<!--TITLE-->", html.escape(title)).replace("<!--DESCRIPTION-->", html.escape(description))
        (site_dir / page).write_text(text.replace("<!--PAGE-->", key).replace("<!--CONTENT-->", body), encoding="utf-8")
    (site_dir / "doc.template.html").unlink()
    _version_assets(site_dir)
    _for_search_engines(site_dir, data)
    return site_dir


def _for_search_engines(site_dir: Path, data: dict) -> None:
    """Canonical address, link preview, sitemap.xml and robots.txt (DEC-061)."""
    domain = (data.get("site") or {}).get("domain")
    if not domain:
        return
    root = f"https://{domain}/"
    audited = {p["slug"]: p["audited_at"][:10] for p in data["projects"] if p.get("audited_at")}
    newest = max(audited.values(), default=None)
    pages = [("", newest)] + [(d[1], newest if d[2] == "evolution" else None) for d in DOC_PAGES]
    pages += [(f"project.html?p={quote(slug, safe='')}", day) for slug, day in sorted(audited.items())]
    for page in site_dir.glob("*.html"):
        text = page.read_text(encoding="utf-8")
        title = re.search(r"<title>(.*?)</title>", text)[1]
        words = re.search(r'<meta name="description" content="(.*?)">', text)[1]
        url = root + ("" if page.name == "index.html" else page.name)
        # one file serves all build reports: its script sets the canonical address of the build shown
        head = "" if page.name == "project.html" else f'  <link rel="canonical" href="{url}">\n'
        head += "".join(f'  <meta property="og:{k}" content="{v}">\n' for k, v in (
            ("type", "website"), ("site_name", "Fidelity Watch"), ("title", title), ("description", words), ("url", url)))
        page.write_text(text.replace("</head>", head + "</head>", 1), encoding="utf-8")
    entries = "".join(f"  <url><loc>{html.escape(root + path)}</loc>" + (f"<lastmod>{day}</lastmod>" if day else "")
                      + "</url>\n" for path, day in pages)
    (site_dir / "sitemap.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"{entries}</urlset>\n", encoding="utf-8")
    (site_dir / "robots.txt").write_text(f"User-agent: *\nAllow: /\n\nSitemap: {root}sitemap.xml\n", encoding="utf-8")


def _version_assets(site_dir: Path) -> None:
    """A changed script or stylesheet gets a new address: browsers and the CDN keep the old one for hours."""
    for page in site_dir.glob("*.html"):
        text = page.read_text(encoding="utf-8")
        page.write_text(re.sub(
            r'(?<=")assets/[\w.-]+(?=")',
            lambda m: f"{m[0]}?v={hashlib.sha256((site_dir / m[0]).read_bytes()).hexdigest()[:10]}", text), encoding="utf-8")
