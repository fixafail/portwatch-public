"""SQLite store (ANF-40, DEC-040). One file: data/portwatch.db."""
from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA_VERSION = 3

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);

CREATE TABLE IF NOT EXISTS repos (
    id              INTEGER PRIMARY KEY,
    slug            TEXT UNIQUE NOT NULL,            -- owner/name
    url             TEXT NOT NULL,
    upstream_slug   TEXT,                            -- for inherited deviations (ANF-07)
    gpu             TEXT NOT NULL DEFAULT 'unknown', -- info only (ANF-13)
    status          TEXT NOT NULL DEFAULT 'active',  -- active | ignored
    wip             INTEGER NOT NULL DEFAULT 0,      -- 1 = Unverified/WIP section below ranking
    default_branch  TEXT,
    head_sha        TEXT,
    needs_full_scan INTEGER NOT NULL DEFAULT 1,      -- set on first crawl and on rewrite (ANF-45)
    stars           INTEGER,
    pushed_at       TEXT,
    last_crawl      TEXT,
    fail_count      INTEGER NOT NULL DEFAULT 0,
    gone_kind       TEXT,
    gone_since      TEXT,
    last_ok         TEXT,
    renamed_to      TEXT
);

-- one row per commit SHA, shared by all repos that contain it (ANF-42)
CREATE TABLE IF NOT EXISTS commits (
    sha           TEXT PRIMARY KEY,
    parents       TEXT NOT NULL,
    author        TEXT,
    authored_at   TEXT,
    message       TEXT,
    files         INTEGER NOT NULL DEFAULT 0,
    insertions    INTEGER NOT NULL DEFAULT 0,
    deletions     INTEGER NOT NULL DEFAULT 0,
    ai_checked    INTEGER NOT NULL DEFAULT 0,
    ai_checked_at TEXT,
    patch_id      TEXT   -- content hash of the diff (git patch-id --stable); '' = none (merge/empty)
);

CREATE TABLE IF NOT EXISTS repo_commits (
    repo_id INTEGER NOT NULL REFERENCES repos(id),
    sha     TEXT NOT NULL REFERENCES commits(sha),
    PRIMARY KEY (repo_id, sha)
);

-- texts used as report sources (README, releases, issues); a new row only when changed
CREATE TABLE IF NOT EXISTS documents (
    id         INTEGER PRIMARY KEY,
    repo_id    INTEGER NOT NULL REFERENCES repos(id),
    kind       TEXT NOT NULL,            -- readme | release | issue
    ref        TEXT NOT NULL,            -- file path, release tag or issue number
    url        TEXT,
    title      TEXT,
    body       TEXT NOT NULL,
    sha256     TEXT NOT NULL,
    created_at TEXT,
    fetched_at TEXT NOT NULL,
    UNIQUE (repo_id, kind, ref, sha256)
);

-- one row per code site the audit reports: engine deviation (P1..P5) or stock default (B1..B5)
CREATE TABLE IF NOT EXISTS findings (
    id                INTEGER PRIMARY KEY,
    repo_id           INTEGER NOT NULL REFERENCES repos(id),
    line_key          TEXT NOT NULL,                    -- path + line text + occurrence (DEC-016)
    state             TEXT NOT NULL,                    -- active | opt_in | menu_switch | upper_limit | possible | held_back | fixed | withdrawn
    pillar            TEXT NOT NULL,                    -- engine | menu_bias
    category          TEXT NOT NULL,                    -- P1..P5 | B1..B5
    impact_units      INTEGER NOT NULL DEFAULT 1,       -- 1..3 scope weight
    group_key         TEXT,                             -- sites of one shortcut share it and count once
    path              TEXT NOT NULL,
    line              INTEGER NOT NULL,
    line_text         TEXT NOT NULL,
    quote             TEXT NOT NULL,
    default_evidence  TEXT,                             -- code that proves the default state
    menu_evidence     TEXT,                             -- code that proves the menu entry
    is_switch         INTEGER NOT NULL DEFAULT 0,
    safety_check      INTEGER NOT NULL DEFAULT 0,       -- game watchdog / crash check disabled
    reason            TEXT,
    technical_note    TEXT,
    decided_by        TEXT NOT NULL,                    -- both | operator
    audit_note        TEXT,                             -- where the two AIs differ
    second_reason     TEXT,                             -- what the second AI wrote
    detector          TEXT,                             -- checklist entries (forensics.CHECKS) that found the line
    measurement       TEXT,                             -- exact numbers counted by the detector
    introduced_sha    TEXT,
    inherited         INTEGER NOT NULL DEFAULT 0,
    seen_sha          TEXT NOT NULL,                    -- last audited commit that contains the line
    removed_sha       TEXT                              -- first audited commit without it (state fixed)
);

-- DEC-066: whether a listed shortcut does less work per frame than the console; information, never points
CREATE TABLE IF NOT EXISTS perf (
    repo_id   INTEGER NOT NULL REFERENCES repos(id),
    line_key  TEXT NOT NULL,
    verdict   TEXT NOT NULL,                  -- saves_work | no_saving | not_shown
    how       TEXT,                           -- kind of saved work (schemas.PERF)
    quote     TEXT,                           -- verbatim code both audits rely on
    reason    TEXT,
    fps_quote TEXT,                           -- measured number, verbatim from the commit message
    fps_sha   TEXT,                           -- that commit
    from_build TEXT,                          -- the proof comes from the same code in this build
    PRIMARY KEY (repo_id, line_key)
);

CREATE TABLE IF NOT EXISTS scores (
    repo_id              INTEGER NOT NULL REFERENCES repos(id),
    at                   TEXT NOT NULL,
    fidelity_score       REAL NOT NULL,                 -- 100.0 -> 0.0 (higher = cleaner)
    grade                TEXT NOT NULL,                 -- A+, A, B, C, D, F
    menu_bias            REAL NOT NULL DEFAULT 0,       -- 0.0 -> 30.0 (separate)
    active_deviations    INTEGER NOT NULL DEFAULT 0,
    own_deviations       INTEGER NOT NULL DEFAULT 0,
    inherited_deviations INTEGER NOT NULL DEFAULT 0,
    fixed_deviations     INTEGER NOT NULL DEFAULT 0,
    head_sha             TEXT NOT NULL,                 -- the commit this audit covers
    unresolved           INTEGER NOT NULL DEFAULT 0,    -- lines neither confirmed nor cleared
    checks               TEXT NOT NULL DEFAULT '{}',    -- checklist entry -> strongest result (JSON)
    PRIMARY KEY (repo_id, at)
);

CREATE TABLE IF NOT EXISTS runs (
    id          INTEGER PRIMARY KEY,
    started_at  TEXT NOT NULL,
    finished_at TEXT,
    kind        TEXT NOT NULL,            -- crawl | evaluate | export
    repo_id     INTEGER REFERENCES repos(id),
    ai          TEXT,
    ok          INTEGER,
    note        TEXT
);

-- raw AI answers. The key covers prompt, model, path and everything the AI was shown, so an answer
-- is reused for identical input only, in later runs and across forks (DEC-013, DEC-040)
CREATE TABLE IF NOT EXISTS ai_answers (
    key     TEXT PRIMARY KEY,
    kind    TEXT NOT NULL,            -- triage | review | group
    adapter TEXT NOT NULL,
    model   TEXT,
    path    TEXT,
    answer  TEXT NOT NULL,            -- JSON
    at      TEXT NOT NULL
);

-- one report evaluation per repo and input state (fair_play, gpu, platforms, visual_issues, fps)
CREATE TABLE IF NOT EXISTS evaluations (
    id         INTEGER PRIMARY KEY,
    repo_id    INTEGER NOT NULL REFERENCES repos(id),
    at         TEXT NOT NULL,
    input_hash TEXT NOT NULL,
    adapter    TEXT NOT NULL,
    result     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS warnings (
    id         INTEGER PRIMARY KEY,
    repo_id    INTEGER NOT NULL REFERENCES repos(id),
    kind       TEXT NOT NULL,          -- revert
    sha        TEXT,
    detail     TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (repo_id, kind, sha)
);
"""

TABLES = [
    "repos", "commits", "repo_commits", "documents", "findings",
    "scores", "runs", "ai_answers", "evaluations", "warnings",
]


def _ensure_indexes(con: sqlite3.Connection) -> None:
    con.execute("CREATE INDEX IF NOT EXISTS idx_commits_patch_id ON commits(patch_id)")
    con.execute("CREATE INDEX IF NOT EXISTS idx_findings_repo_active ON findings(repo_id, state)")


def connect(path: str | Path) -> sqlite3.Connection:
    path = Path(path)
    if str(path) != ":memory:":
        path.parent.mkdir(parents=True, exist_ok=True)
    # wait up to 60 s for another portwatch process instead of failing with 'database is locked'
    con = sqlite3.connect(path, timeout=60)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    if str(path) != ":memory:":
        con.execute("PRAGMA journal_mode = WAL")
    old = con.execute("SELECT name FROM sqlite_master WHERE name='meta'").fetchone() and \
        con.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
    if old and old[0] != str(SCHEMA_VERSION):
        con.close()
        raise RuntimeError(f"{path} has database version {old[0]}, this Portwatch needs {SCHEMA_VERSION}. "
                           "Move the file away and run crawl + evaluate again.")
    con.executescript(SCHEMA)
    if "from_build" not in {r[1] for r in con.execute("PRAGMA table_info(perf)")}:    # DEC-066, added later
        con.execute("ALTER TABLE perf ADD COLUMN from_build TEXT")
    _ensure_indexes(con)
    con.execute("INSERT OR IGNORE INTO meta(key, value) VALUES ('schema_version', ?)",
                (str(SCHEMA_VERSION),))
    con.commit()
    return con
