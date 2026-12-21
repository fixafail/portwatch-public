"""Deterministic commit-history notes (ANF-12, zero AI). Shown as neutral info, never scored.

- revert: a commit reverts another commit within REVERT_DAYS
"""
from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

from . import gitrepo

REVERT_DAYS = 7
_REVERTS = re.compile(r"This reverts commit ([0-9a-f]{7,40})")
DOC_EXT = {".md", ".txt", ".rst", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".pdf"}


def _add(con, repo_id, kind, sha, detail, at) -> int:
    return con.execute("INSERT OR IGNORE INTO warnings(repo_id, kind, sha, detail, created_at) VALUES (?,?,?,?,?)",
                       (repo_id, kind, sha, detail, at)).rowcount


def find_reverts(con, repo_id: int, at: str) -> int:
    rows = con.execute(
        """SELECT c.sha, c.authored_at, c.message FROM repo_commits rc JOIN commits c USING(sha)
           WHERE rc.repo_id=? AND c.message LIKE '%This reverts commit %'""",
        (repo_id,),
    ).fetchall()
    n = 0
    for sha, date, msg in rows:
        m = _REVERTS.search(msg or "")
        if not m:
            continue
        orig = con.execute(
            """SELECT c.sha, c.authored_at, c.message FROM repo_commits rc JOIN commits c USING(sha)
               WHERE rc.repo_id=? AND c.sha LIKE ?""",
            (repo_id, m.group(1) + "%"),
        ).fetchone()
        if not orig:
            continue
        days = (datetime.fromisoformat(date) - datetime.fromisoformat(orig[1])).total_seconds() / 86400
        if 0 <= days <= REVERT_DAYS:
            first = (orig[2] or "").splitlines()[0][:120] if orig[2] else ""
            n += _add(con, repo_id, "revert", sha,
                      f"reverted {orig[0][:8]} ({first}) after {days:.1f} days", at)
    return n


def code_lines(mirror: Path, sha: str) -> int:
    """Changed lines in code files of one commit (docs and images do not count)."""
    out = gitrepo.git(mirror, "show", "--numstat", "--format=", "--no-renames", sha, check=False)
    total = 0
    for line in out.splitlines():
        cols = line.split("\t")
        if len(cols) == 3 and Path(cols[2].lower()).suffix not in DOC_EXT:
            total += sum(int(x) for x in cols[:2] if x.isdigit())
    return total
