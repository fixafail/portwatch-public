"""Crawler: git history + README + releases + issues into SQLite (phase 2, no AI).

Supports both GitHub and alternative Git hosts (Forgejo/Gitea like git.gtahub.st or
codefloe.com, GitLab). Non-GitHub hosts sync via bare git clone/fetch without requiring
GitHub REST API calls.
"""
from __future__ import annotations

import hashlib
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from . import gitrepo
from .config import RepoCfg
from .github_api import GitHub, RateLimited

README_NAMES = ("readme.md", "readme", "readme.txt", "readme.rst")


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class CrawlReport:
    slug: str
    first: bool = False
    new_commits: int = 0
    total_commits: int = 0
    rewritten: bool = False
    dropped_commits: int = 0
    new_documents: int = 0
    api_skipped: str | None = None
    gone: str | None = None
    notes: list[str] = field(default_factory=list)


def upsert_repo(con: sqlite3.Connection, cfg: RepoCfg) -> sqlite3.Row:
    con.execute(
        """INSERT INTO repos(slug, url, upstream_slug, gpu, status, wip) VALUES (?,?,?,?,?,?)
           ON CONFLICT(slug) DO UPDATE SET
               url=excluded.url, upstream_slug=excluded.upstream_slug,
               gpu=excluded.gpu, status=excluded.status, wip=excluded.wip""",
        (cfg.slug, cfg.url, cfg.upstream, cfg.gpu, cfg.status, int(cfg.wip)))
    return con.execute("SELECT * FROM repos WHERE slug=?", (cfg.slug,)).fetchone()


def store_document(con, repo_id, kind, ref, body, *, url=None, title=None, created_at=None):
    body = body or ""
    digest = hashlib.sha256(f"{title or ''}\n{body}".encode("utf-8")).hexdigest()
    cur = con.execute(
        """INSERT OR IGNORE INTO documents(repo_id, kind, ref, url, title, body, sha256, created_at, fetched_at)
           VALUES (?,?,?,?,?,?,?,?,?)""",
        (repo_id, kind, ref, url, title, body, digest, created_at, now()))
    if cur.rowcount == 0:
        return None
    return cur.lastrowid


def import_commits(con, repo_id: int, commits: list[gitrepo.CommitInfo]) -> int:
    """Insert commits shared across repos once; never touches ai_checked of known SHAs."""
    con.executemany(
        """INSERT OR IGNORE INTO commits(sha, parents, author, authored_at, message, files, insertions, deletions)
           VALUES (?,?,?,?,?,?,?,?)""",
        [(c.sha, c.parents, c.author, c.authored_at, c.message, c.files, c.insertions, c.deletions)
         for c in commits])
    before = con.total_changes
    con.executemany("INSERT OR IGNORE INTO repo_commits(repo_id, sha) VALUES (?,?)",
                    [(repo_id, c.sha) for c in commits])
    return con.total_changes - before


def fill_patch_ids(con, repo_id: int, path: Path, chunk: int = 2000) -> int:
    """Compute missing patch ids for this repo's commits."""
    todo = [r[0] for r in con.execute(
        """SELECT sha FROM repo_commits JOIN commits USING(sha)
           WHERE repo_id=? AND patch_id IS NULL""", (repo_id,))]
    con.commit()  # other builds may write while git works (DEC-038)
    for i in range(0, len(todo), chunk):
        ids = gitrepo.patch_ids(path, todo[i:i + chunk])
        con.executemany("UPDATE commits SET patch_id=? WHERE sha=?", [(v, k) for k, v in ids.items()])
        con.commit()
    return len(todo)


def crawl_git(con, repo: sqlite3.Row, mirrors: Path, report: CrawlReport,
              url: str | None = None, cfg: RepoCfg | None = None) -> Path:
    path = gitrepo.mirror_path(mirrors, repo["slug"])
    res = gitrepo.sync(url or repo["url"], path, repo["head_sha"])
    report.first = res.first
    report.rewritten = res.rewritten
    if res.rewritten:
        # ANF-45: history was rewritten -> drop vanished commits, schedule full rescan
        reachable = gitrepo.rev_list(path, res.head)
        known = {r[0] for r in con.execute("SELECT sha FROM repo_commits WHERE repo_id=?", (repo["id"],))}
        gone = known - reachable
        con.executemany("DELETE FROM repo_commits WHERE repo_id=? AND sha=?",
                        [(repo["id"], s) for s in gone])
        report.dropped_commits = len(gone)
        report.notes.append(f"history rewritten: {len(gone)} commits vanished, full rescan scheduled")
    report.new_commits = import_commits(con, repo["id"], res.new_commits)
    fill_patch_ids(con, repo["id"], path)
    report.total_commits = con.execute(
        "SELECT COUNT(*) FROM repo_commits WHERE repo_id=?", (repo["id"],)).fetchone()[0]
    # README from the default branch (read from git objects, nothing checked out)
    top = [f for f in gitrepo.list_files(path, res.head) if "/" not in f]
    readme = next((f for f in top if f.lower() in README_NAMES), None)
    text = (gitrepo.read_file(path, res.head, readme) or "") if readme else ""
    con.execute(
        """UPDATE repos SET head_sha=?, default_branch=?, last_crawl=?,
               needs_full_scan = CASE WHEN ? THEN 1 ELSE needs_full_scan END WHERE id=?""",
        (res.head, res.branch, now(), int(res.rewritten or res.first), repo["id"]))
    if readme:
        readme_url = cfg.blob_url(res.head, readme) if cfg else f"https://github.com/{repo['slug']}/blob/{res.head}/{readme}"
        doc = store_document(con, repo["id"], "readme", readme, text, url=readme_url)
        if doc:
            report.new_documents += 1
    return path


def crawl_api(con, repo: sqlite3.Row, gh: GitHub, report: CrawlReport, meta: dict | None = None) -> None:
    try:
        meta = meta if meta is not None else gh.repo(repo["slug"])
        if meta and not meta.get("__gone__"):
            con.execute("UPDATE repos SET stars=?, pushed_at=? WHERE id=?",
                        (meta.get("stargazers_count"), meta.get("pushed_at"), repo["id"]))
        con.commit()  # no write lock while the network works (DEC-038)
        for rel in gh.releases(repo["slug"]):
            body = rel.get("body") or ""
            doc = store_document(con, repo["id"], "release", rel.get("tag_name") or str(rel["id"]), body,
                                 url=rel.get("html_url"), title=rel.get("name"),
                                 created_at=rel.get("published_at"))
            if doc:
                report.new_documents += 1
        con.commit()
        for iss in gh.issues(repo["slug"]):
            body = iss.get("body") or ""
            doc = store_document(con, repo["id"], "issue", str(iss["number"]), body,
                                 url=iss.get("html_url"), title=iss.get("title"),
                                 created_at=iss.get("created_at"))
            if doc:
                report.new_documents += 1
    except RateLimited as e:
        report.api_skipped = str(e)
    except OSError as e:  # URLError/TLS/timeouts: keep the git part of the run
        report.api_skipped = f"network error: {e}"


GONE_AFTER_FAILURES = 3  # ANF-50: about 9 hours with the 3-hour schedule
_GIT_GONE = re.compile(r"repository not found|not found|has been disabled|dmca|returned error: 451", re.I)


def availability(gh: GitHub | None, slug: str) -> tuple[str, dict | None]:
    """'ok' | 'not_found' | 'dmca' | 'unknown' (no API or network trouble: never counts as gone)."""
    if gh is None:
        return "unknown", None
    try:
        meta = gh.repo(slug)
    except (RateLimited, OSError):
        return "unknown", None
    if meta is None:
        return "not_found", None
    if meta.get("__gone__"):
        return meta["__gone__"], None
    return "ok", meta


def mark_failure(con, repo_id: int, kind: str, report: CrawlReport) -> None:
    row = con.execute("SELECT fail_count, gone_since FROM repos WHERE id=?", (repo_id,)).fetchone()
    count = row["fail_count"] + 1
    gone_since = row["gone_since"] or (now() if count >= GONE_AFTER_FAILURES else None)
    con.execute("UPDATE repos SET fail_count=?, gone_kind=?, gone_since=? WHERE id=?",
                (count, kind, gone_since, repo_id))
    report.gone = kind
    report.notes.append(f"unavailable ({kind}), {count} time(s) in a row"
                        + (f", gone since {gone_since}" if gone_since else ""))


def mark_ok(con, repo_id: int) -> None:
    con.execute("UPDATE repos SET fail_count=0, gone_kind=NULL, gone_since=NULL, last_ok=? WHERE id=?",
                (now(), repo_id))


def crawl_repo(con, cfg: RepoCfg, mirrors: Path, gh: GitHub | None) -> CrawlReport:
    report = CrawlReport(cfg.slug)
    repo = upsert_repo(con, cfg)
    run_id = con.execute("INSERT INTO runs(started_at, kind, repo_id) VALUES (?,?,?)",
                         (now(), "crawl", repo["id"])).lastrowid
    con.commit()  # never hold the write lock while git/network work runs
    ok = 0
    try:
        if cfg.gone_kind:
            since = repo["gone_since"] or cfg.gone_since or now()
            con.execute("UPDATE repos SET fail_count=?, gone_kind=?, gone_since=? WHERE id=?",
                        (max(repo["fail_count"], GONE_AFTER_FAILURES), cfg.gone_kind, since, repo["id"]))
            report.gone = cfg.gone_kind
            report.notes.append(f"unavailable ({cfg.gone_kind}) since {since}")
            ok = 1
            return report
        gh_active = gh if cfg.is_github else None
        state, meta = availability(gh_active, cfg.slug)
        if state in ("not_found", "dmca"):
            mark_failure(con, repo["id"], state, report)
            ok = 1
            return report
        try:
            crawl_git(con, repo, mirrors, report, cfg=cfg)
        except gitrepo.GitError as e:
            if not _GIT_GONE.search(str(e)):
                raise
            mark_failure(con, repo["id"], "not_found", report)
            ok = 1
            return report
        mark_ok(con, repo["id"])
        if meta and meta.get("full_name", cfg.slug).lower() != cfg.slug.lower():
            con.execute("UPDATE repos SET renamed_to=? WHERE id=?", (meta["full_name"], repo["id"]))
            report.notes.append(f"renamed to {meta['full_name']}: please update config.toml")
        if gh_active is not None:
            crawl_api(con, repo, gh_active, report, meta)
        ok = 1
    except Exception as e:
        report.notes.append(f"error: {e}")
        raise
    finally:
        con.execute("UPDATE runs SET finished_at=?, ok=?, note=? WHERE id=?",
                    (now(), ok, "; ".join(report.notes + ([report.api_skipped] if report.api_skipped else [])),
                     run_id))
        con.commit()
    return report
