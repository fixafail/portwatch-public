"""Bare git mirrors of tracked repos (ANF-29, ANF-41, ANF-42, ANF-45).

Safety: repos are cloned *bare* (no working tree is ever checked out), without
submodules, LFS smudging or tags. Nothing from a repo is built or executed.
Code is only read through `git log`, `git show` and `git grep`.
"""
from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

RS, US = "\x1e", "\x1f"
_LOG_FORMAT = f"--format={RS}%H{US}%P{US}%an{US}%aI{US}%B{US}"


class GitError(RuntimeError):
    pass


def _env() -> dict[str, str]:
    env = dict(os.environ)
    env.update({
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_LFS_SKIP_SMUDGE": "1",
        "GIT_CONFIG_NOSYSTEM": "1",
    })
    return env


def git(repo: Path | None, *args: str, check: bool = True) -> str:
    cmd = ["git", "-c", "core.hooksPath=/dev/null", "-c", "i18n.logOutputEncoding=UTF-8"]
    if repo is not None:
        cmd += ["--git-dir", str(repo)]
    cmd += list(args)
    p = subprocess.run(cmd, capture_output=True, env=_env())
    out = p.stdout.decode("utf-8", errors="replace")
    if check and p.returncode != 0:
        raise GitError(f"{' '.join(args[:3])}: {p.stderr.decode('utf-8', 'replace').strip()}")
    return out


@dataclass
class CommitInfo:
    sha: str
    parents: str
    author: str
    authored_at: str
    message: str
    files: int
    insertions: int
    deletions: int


@dataclass
class SyncResult:
    head: str
    branch: str
    new_commits: list[CommitInfo]
    rewritten: bool          # old head no longer an ancestor (force push)
    first: bool


def mirror_path(root: Path, slug: str) -> Path:
    return root / (slug.replace("/", "__") + ".git")


def _parse_log(text: str) -> list[CommitInfo]:
    commits = []
    for rec in text.split(RS)[1:]:
        parts = rec.split(US)
        if len(parts) < 6:
            continue
        sha, parents, author, date, msg, numstat = parts[:6]
        files = ins = dels = 0
        for line in numstat.strip().splitlines():
            cols = line.split("\t")
            if len(cols) >= 3:
                files += 1
                ins += int(cols[0]) if cols[0].isdigit() else 0   # "-" for binary
                dels += int(cols[1]) if cols[1].isdigit() else 0
        commits.append(CommitInfo(sha, parents, author, date, msg.strip(), files, ins, dels))
    return commits


def _default_branch(repo: Path) -> str:
    ref = git(repo, "symbolic-ref", "HEAD").strip()
    return ref.removeprefix("refs/heads/")


def is_ancestor(repo: Path, old: str, new: str) -> bool:
    if not git(repo, "cat-file", "-t", old, check=False).strip():
        return False
    p = subprocess.run(["git", "--git-dir", str(repo), "merge-base", "--is-ancestor", old, new],
                       capture_output=True, env=_env())
    return p.returncode == 0


def log(repo: Path, rev_range: str) -> list[CommitInfo]:
    return _parse_log(git(repo, "log", "--numstat", "--no-renames", _LOG_FORMAT, rev_range))


def rev_list(repo: Path, head: str) -> set[str]:
    return set(git(repo, "rev-list", head).split())


def sync(url: str, path: Path, known_head: str | None) -> SyncResult:
    """Clone (first time) or fetch the default branch; return only commits not seen before."""
    first = not path.exists()
    if first:
        path.parent.mkdir(parents=True, exist_ok=True)
        git(None, "clone", "--bare", "--single-branch", "--no-tags",
            "--config", "core.hooksPath=/dev/null", url, str(path))
    branch = _default_branch(path)
    if not first:
        git(path, "fetch", "--no-tags", "--prune", "origin",
            f"+refs/heads/{branch}:refs/heads/{branch}")
    head = git(path, "rev-parse", f"refs/heads/{branch}").strip()

    rewritten = False
    if known_head and known_head != head:
        rewritten = not is_ancestor(path, known_head, head)

    if first or not known_head or rewritten:
        new = log(path, head)
    elif known_head == head:
        new = []
    else:
        new = log(path, f"{known_head}..{head}")
    return SyncResult(head, branch, new, rewritten, first)


def patch_ids(repo: Path, shas: list[str]) -> dict[str, str]:
    """Content hash per commit (git patch-id --stable), DEC-009.

    Equal diffs give equal ids even when the SHA differs (cherry-pick, rebase,
    copy). Merges and empty commits get no id and map to ''.
    """
    if not shas:
        return {}
    env = _env()
    log = subprocess.run(
        ["git", "--git-dir", str(repo), "log", "-p", "--no-merges", "--no-renames",
         "--no-walk=unsorted", "--stdin", "--format=commit %H"],
        input="\n".join(shas).encode(), capture_output=True, env=env)
    if log.returncode != 0:
        raise GitError("log -p: " + log.stderr.decode("utf-8", "replace").strip())
    pid = subprocess.run(["git", "patch-id", "--stable"], input=log.stdout,
                         capture_output=True, env=env)
    result = {s: "" for s in shas}
    for line in pid.stdout.decode("ascii", "replace").splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1] in result:
            result[parts[1]] = parts[0]
    return result


def contains(repo: Path, rev: str, text: str) -> bool:
    """Whether a file of this commit contains `text` literally (one line; only reads the repository)."""
    return bool(text.strip()) and bool(git(repo, "grep", "-F", "-l", "-I", "-e", text.strip(), rev, "--", check=False).strip())


def read_file(repo: Path, rev: str, file: str) -> str | None:
    out = subprocess.run(["git", "--git-dir", str(repo), "show", f"{rev}:{file}"],
                         capture_output=True, env=_env())
    if out.returncode != 0:
        return None
    return out.stdout.decode("utf-8", errors="replace")


def read_files(repo: Path, rev: str, files: list[str]) -> dict[str, str]:
    """Contents of many files with one git process (one process per file takes minutes on Windows)."""
    if not files:
        return {}
    out = subprocess.run(["git", "--git-dir", str(repo), "cat-file", "--batch"],
                         input="".join(f"{rev}:{f}\n" for f in files).encode("utf-8"),
                         capture_output=True, env=_env())
    if out.returncode != 0:
        raise GitError("cat-file: " + out.stderr.decode("utf-8", "replace").strip())
    result, data, pos = {}, out.stdout, 0
    for f in files:
        end = data.index(b"\n", pos)
        head, pos = data[pos:end].rsplit(b" ", 2), end + 1   # "<sha> blob <size>" or "<name> missing"
        if head[-1].isdigit():
            size = int(head[-1])
            if head[-2] == b"blob":
                result[f] = data[pos:pos + size].decode("utf-8", errors="replace")
            pos += size + 1
    return result


def list_files(repo: Path, rev: str) -> list[str]:
    # -z: names with umlauts or spaces come back as they are, not quoted
    return [f for f in git(repo, "ls-tree", "-r", "-z", "--name-only", rev).split("\0") if f]
