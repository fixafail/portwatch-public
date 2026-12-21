"""Parent/child relation between a port and its upstream (ANF-14, ANF-15, DEC-008/009).

Information only – never part of the score. A commit counts as taken over from the
upstream when its SHA or its patch id (same diff, other SHA) exists upstream.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime

MIRROR_MAX_OWN_COMMITS = 10


@dataclass
class Lineage:
    child: str
    parent: str
    shared: int            # same SHA in both
    copied: int            # child-only SHA, but same diff exists upstream
    own: int               # child's own work (commits with a diff)
    merges: int            # child-only merges/empty commits: no diff, not counted as work
    own_insertions: int
    own_deletions: int
    behind: int            # upstream commits whose diff is not in the child
    last_sync: str | None  # date of the newest upstream commit present in the child

    @property
    def taken_over(self) -> int:
        return self.shared + self.copied


def _repo_id(con: sqlite3.Connection, slug: str) -> int:
    row = con.execute("SELECT id FROM repos WHERE slug=?", (slug,)).fetchone()
    if row is None:
        raise KeyError(f"repo {slug} not crawled yet")
    return row[0]


def compute(con: sqlite3.Connection, child: str, parent: str) -> Lineage:
    c, p = _repo_id(con, child), _repo_id(con, parent)
    rows = lambda rid: {r[0]: (r[1], r[2], r[3], r[4]) for r in con.execute(
        """SELECT sha, patch_id, authored_at, insertions, deletions
           FROM repo_commits JOIN commits USING(sha) WHERE repo_id=?""", (rid,))}
    child_rows, parent_rows = rows(c), rows(p)
    parent_pids = {v[0] for v in parent_rows.values() if v[0]}
    child_pids = {v[0] for v in child_rows.values() if v[0]}

    shared = copied = own = merges = ins = dels = 0
    for sha, (pid, _, i, d) in child_rows.items():
        if sha in parent_rows:
            shared += 1
        elif pid == "":
            merges += 1
        elif pid in parent_pids:
            copied += 1
        else:
            own += 1
            ins += i
            dels += d

    behind = 0
    synced_dates = []
    for sha, (pid, date, _, _) in parent_rows.items():
        present = sha in child_rows or (pid and pid in child_pids)
        if present:
            synced_dates.append(date)
        elif pid != "":  # merges/empty commits carry no change of their own
            behind += 1
    # compare as real timestamps: authors use different time zones
    last = max(synced_dates, key=datetime.fromisoformat) if synced_dates else None
    return Lineage(child, parent, shared, copied, own, merges, ins, dels, behind, last)


def inherited_shas(con: sqlite3.Connection, child: str, parent: str) -> set[str]:
    """Child commits that came from the upstream (for inherited shortcuts, ANF-07)."""
    c, p = _repo_id(con, child), _repo_id(con, parent)
    return {r[0] for r in con.execute(
        """SELECT rc.sha FROM repo_commits rc JOIN commits cm USING(sha)
           WHERE rc.repo_id=? AND (
               rc.sha IN (SELECT sha FROM repo_commits WHERE repo_id=?)
               OR (cm.patch_id != '' AND cm.patch_id IN (
                   SELECT c2.patch_id FROM repo_commits r2 JOIN commits c2 USING(sha)
                   WHERE r2.repo_id=?)))""", (c, p, p))}


def is_mirror(own_commits: int, child_top: int, parent_top: int,
              max_own: int = MIRROR_MAX_OWN_COMMITS) -> bool:
    """ANF-15: no own ranking slot for near-copies that are not further than the parent.

    child_top / parent_top: index of the highest reached milestone (0 = none).
    """
    return own_commits < max_own and child_top <= parent_top
