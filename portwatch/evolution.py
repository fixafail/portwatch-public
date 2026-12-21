"""How much code the listed builds share (DEC-052). Information only: no function here touches a score.

Every build is read at its audited commit. Its code is turned into a set of lines: whitespace collapsed,
the project's own name neutralised (`LARP_X` and `VCRR_X` are the same line), without comments, imports,
tests, bundled libraries, short lines and data tables. Sets are compared, so repeated lines count once.
The result says which code is equal. It cannot say who wrote it first or whether it is better.
"""
from __future__ import annotations

import hashlib
import re
from array import array
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import gitrepo, prefilter

RULES = 2               # part of the cache name: raise it when the counting below changes
MIN_CHARS, MAX_CHARS = 20, 400
# HLSL is left out: most of it are replacement shaders, long listings that many builds share
CODE = {".rs", ".c", ".cc", ".cpp", ".cxx", ".h", ".hh", ".hpp", ".hxx", ".inl",
        ".cs", ".py", ".lua", ".js", ".ts", ".go", ".zig", ".ps1"}
AREAS = (  # the first match wins
    ("Launcher", re.compile(r"launcher|publisher|installer|updater", re.I)),
    ("Shader translation", re.compile(r"shader", re.I)),
    ("Graphics", re.compile(r"[-_/](?:gpu|d3d12|vulkan|dlss|fsr|render)", re.I)),
    ("System, audio, input", re.compile(r"[-_/](?:hle|core|loader|pe|game|formats|audio|input|opus|deflate)[-_/]|(?:^|/)apps/", re.I)),
    ("Other", re.compile("")),
)
_CRATE = re.compile(r"(?:^|/)crates/([a-z][a-z0-9]*)-[a-z]")
_WORD = re.compile(r"[A-Za-z_]{3,}")
_LITERAL = re.compile(r"\b0x[0-9a-fA-F_]+\w*|\b\d[\w.]*|\"(?:\\.|[^\"\\])*\"")


def own_names(texts: dict[str, str]) -> list[str]:
    """Names a project puts in front of its switches and crates."""
    crates = Counter(m.group(1) for m in {p.rsplit("/", 1)[0]: _CRATE.search(p) for p in texts}.values() if m)
    names = {p.lower() for p in prefilter.switch_prefixes(texts)} | {n for n, k in crates.items() if k >= 3}
    return sorted(names)


def code_lines(texts: dict[str, str]) -> dict[int, int]:
    """Hash of every different code line -> number of its area."""
    names = own_names(texts)
    neutral = re.compile(rf"\b(?:{'|'.join(names)})(?=[-_:])", re.I) if names else None
    out: dict[int, int] = {}
    for path in sorted(texts):
        if not prefilter.wanted(path) or Path(path).suffix.lower() not in CODE:
            continue
        area = next(i for i, (_, rx) in enumerate(AREAS) if rx.search(path))
        lines = prefilter.lines_of(texts[path])
        tests = prefilter.rust_test_lines(path, lines)
        for no, ln in enumerate(lines, 1):
            text = " ".join(ln.split())
            if (not MIN_CHARS <= len(text) <= MAX_CHARS or no in tests or prefilter.COMMENT_LINE.match(text)
                    or prefilter.NO_BEHAVIOUR.match(text) or len(_WORD.findall(_LITERAL.sub("", text))) < 2):
                continue
            if neutral:
                text = neutral.sub("x", text)
            out.setdefault(int.from_bytes(hashlib.blake2b(text.encode(), digest_size=8).digest(), "little"), area)
    return out


def compare(builds: dict[str, dict[int, int]]) -> dict:
    """Shares for each build and for each pair. Needs at least two builds."""
    seen = Counter(h for lines in builds.values() for h in lines)
    rows, matrix = [], {}
    for slug, lines in builds.items():
        only = [h for h in lines if seen[h] == 1]
        areas, only_areas = Counter(lines.values()), Counter(lines[h] for h in only)
        matrix[slug] = {other: len(lines.keys() & builds[other].keys()) for other in builds if other != slug}
        rows.append({
            "slug": slug, "lines": len(lines), "in_every_build": sum(seen[h] == len(builds) for h in lines),
            "only_here": len(only),
            "areas": [{"area": name, "lines": areas[i], "only_here": only_areas[i]} for i, (name, _) in enumerate(AREAS)],
        })
    return {"builds": rows, "shared": matrix, "in_every_build": sum(k == len(builds) for k in seen.values())}


PEOPLE_DAYS = 7         # recent enough to leave out the history of the projects a build was started from
REGULAR = 3
_NOT_HUMAN = re.compile(r"\[bot\]|\bbot\b|claude|codex|copilot|cursor|gemini|devin|openai|anthropic|antigravity|github-actions", re.I)


def people(log: str, until: datetime) -> dict:
    """How many names wrote commits in the days before `until`. `log`: name, mail and author date per line, split
    by tabs. Entries with the same name or the same mail are one. Names and mails are never returned."""
    since, root, entries = until - timedelta(days=PEOPLE_DAYS), {}, []

    def find(x: str) -> str:
        root.setdefault(x, x)
        while root[x] != x:
            x = root[x]
        return x

    for line in log.splitlines():
        name, mail, at = line.split("\t")
        if since < datetime.fromisoformat(at) <= until and not _NOT_HUMAN.search(f"{name} {mail}"):
            entries.append("n:" + name.strip().lower())
            root[find(entries[-1])] = find("m:" + mail.strip().lower())
    commits = Counter(find(n) for n in entries)
    return {"names": len(commits), "regular": sum(k >= REGULAR for k in commits.values()), "commits": len(entries)}


def _load(cache: Path, mirror: Path, slug: str, sha: str, not_shipped: tuple[str, ...]) -> dict[int, int]:
    """Lines of one build at one commit, from the cache if nothing changed."""
    setup = hashlib.sha256("\0".join([str(RULES), sha, *not_shipped]).encode()).hexdigest()[:16]
    stem = slug.replace("/", "__")
    path = cache / f"{stem}.{setup}.bin"
    if path.exists():
        data = array("Q")
        data.frombytes(path.read_bytes())
        half = len(data) // 2
        return dict(zip(data[:half], data[half:]))
    lines = code_lines(prefilter.load_texts(mirror, sha, not_shipped))
    cache.mkdir(parents=True, exist_ok=True)
    for old in cache.glob(f"{stem}.*.bin"):
        old.unlink()
    path.write_bytes(array("Q", [*lines.keys(), *lines.values()]).tobytes())
    return lines


def measure(con, cfg) -> dict | None:
    """Comparison of all listed builds at their audited commits, None with fewer than two."""
    by_slug = {r.slug: r for r in cfg.repos}
    builds, commits, logs = {}, {}, {}
    for r in con.execute("""SELECT r.slug, (SELECT head_sha FROM scores s WHERE s.repo_id = r.id ORDER BY at DESC LIMIT 1)
                            AS sha FROM repos r WHERE r.status = 'active' AND r.gone_since IS NULL ORDER BY r.slug"""):
        repo = by_slug.get(r["slug"])
        if repo is None or r["sha"] is None or repo.wip:
            continue
        mirror = gitrepo.mirror_path(cfg.data_dir / "repos", r["slug"])
        lines = _load(cfg.data_dir / "evolution", mirror, r["slug"], r["sha"], repo.not_shipped)
        if lines:
            builds[r["slug"]] = lines
            commits[r["slug"]] = {"sha": r["sha"], "url": repo.commit_url(r["sha"]),
                                  "people_url": repo.contributors_url}
            logs[r["slug"]] = (gitrepo.git(mirror, "log", "--no-merges", "--format=%an%x09%ae%x09%aI", r["sha"]),
                               datetime.fromisoformat(gitrepo.git(mirror, "log", "-1", "--format=%cI", r["sha"]).strip()))
    if len(builds) < 2:
        return None
    out = compare(builds)
    # the same days for every build: up to the newest audited commit
    until = max(at for _, at in logs.values()).astimezone(timezone.utc)
    out["people"] = {"until": until.isoformat(timespec="seconds"), "days": PEOPLE_DAYS, "regular_from": REGULAR}
    for row in out["builds"]:
        row |= commits[row["slug"]] | {"people": people(logs[row["slug"]][0], until)}
    return out
