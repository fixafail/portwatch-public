"""Assemble the static website into data/site (phase 4): web/ + projects.json + methodology.html.

The methodology & fidelity glossary wiki page is generated directly from docs/METHODOLOGY.md
with deterministic heading anchor IDs (`{#p1}`, `{#menu-bias}`, or auto-slugged) so build reports
can link directly into exact definitions without ever drifting out of sync.
"""
from __future__ import annotations

import html
import json
import re
import shutil
from pathlib import Path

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
    t = re.sub(r"\[([^\]]+)\]\(((?:methodology|how-it-works|index)\.html(?:#[a-z0-9-]+)?)\)", r'<a href="\2">\1</a>', t)
    t = re.sub(r"\[([^\]]+)\]\((https://github\.com/[\w./-]+)\)",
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
            out.append("<table><thead><tr>" + "".join(f"<th>{_inline(c)}</th>" for c in head) + "</tr></thead><tbody>"
                       + "".join("<tr>" + "".join(f"<td>{_inline(c)}</td>" for c in r) + "</tr>" for r in body)
                       + "</tbody></table>")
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
     "How Portwatch audits Console Fidelity: P1 to P5 engine deviation budgets, Out-of-the-Box Menu Bias B1 to B5, "
     "the checklist, two separate audits, conflict of interest, and limits."),
    ("HOW_IT_WORKS.md", "how-it-works.html", "how", "How It Works",
     "Every step of a Portwatch audit, who runs the project, and how to check a result with the public source code."),
)


def with_source(md: str, source: str | None) -> str:
    """Links to the public source code. Without a public repository only their text stays."""
    if source:
        return md.replace("SOURCE_URL", source.rstrip("/"))
    return re.sub(r"\[([^\]]+)\]\(SOURCE_URL[^)]*\)", r"\1", md)


def build(out_json: Path, site_dir: Path) -> Path:
    # empty the folder instead of deleting it: a preview server may have it open (Windows)
    site_dir.mkdir(parents=True, exist_ok=True)
    for child in site_dir.iterdir():
        shutil.rmtree(child) if child.is_dir() else child.unlink()
    shutil.copytree(WEB, site_dir, dirs_exist_ok=True)
    (site_dir / "data").mkdir(exist_ok=True)
    shutil.copy2(out_json, site_dir / "data" / "projects.json")
    source = (json.loads(out_json.read_text(encoding="utf-8")).get("site") or {}).get("source")
    tpl = (WEB / "doc.template.html").read_text(encoding="utf-8")
    for md, page, key, title, description in DOC_PAGES:
        body = md_to_html(with_source((ROOT / "docs" / md).read_text(encoding="utf-8"), source))
        text = tpl.replace("<!--TITLE-->", html.escape(title)).replace("<!--DESCRIPTION-->", html.escape(description))
        (site_dir / page).write_text(text.replace("<!--PAGE-->", key).replace("<!--CONTENT-->", body), encoding="utf-8")
    (site_dir / "doc.template.html").unlink()
    return site_dir
