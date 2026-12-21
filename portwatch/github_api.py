"""Minimal GitHub REST client (stdlib only). Works without a token (60 req/h)."""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

from .net import ssl_context

API = "https://api.github.com"
USER_AGENT = "repo-tracker/0.1"


class RateLimited(RuntimeError):
    def __init__(self, reset_at: int):
        super().__init__(f"GitHub rate limit, resets at {time.strftime('%H:%M:%S', time.localtime(reset_at))}")
        self.reset_at = reset_at


class GitHub:
    def __init__(self, token: str | None = None):
        self.token = token or os.environ.get("GITHUB_TOKEN") or None
        self.remaining: int | None = None
        self.calls = 0

    def get(self, path: str, params: dict | None = None):
        url = API + path
        if params:
            url += "?" + urllib.parse.urlencode(params)  # search terms contain spaces/quotes
        req = urllib.request.Request(url, headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            **({"Authorization": f"Bearer {self.token}"} if self.token else {}),
        })
        self.calls += 1
        try:
            with urllib.request.urlopen(req, timeout=30, context=ssl_context()) as r:
                self.remaining = int(r.headers.get("X-RateLimit-Remaining", "-1"))
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code in (403, 429) and e.headers.get("X-RateLimit-Remaining") == "0":
                raise RateLimited(int(e.headers.get("X-RateLimit-Reset", "0"))) from e
            if e.code == 404:
                return None  # deleted, or made private
            if e.code == 451:
                return {"__gone__": "dmca"}  # "Repository unavailable due to DMCA takedown"
            if e.code == 409:
                return None  # "Git Repository is empty"
            raise

    def repo(self, slug: str):
        return self.get(f"/repos/{slug}")

    def releases(self, slug: str, per_page: int = 30):
        return self.get(f"/repos/{slug}/releases", {"per_page": per_page}) or []

    def search_repos(self, query: str, per_page: int = 30) -> list[dict]:
        res = self.get("/search/repositories", {"q": query, "sort": "updated", "per_page": per_page})
        return (res or {}).get("items", [])

    def forks(self, slug: str, per_page: int = 100) -> list[dict]:
        return self.get(f"/repos/{slug}/forks", {"sort": "newest", "per_page": per_page}) or []

    def tree(self, slug: str, branch: str) -> list[str] | None:
        """File paths of a branch (no file contents are downloaded)."""
        res = self.get(f"/repos/{slug}/git/trees/{urllib.parse.quote(branch, safe='')}", {"recursive": 1})
        if not res or "tree" not in res:
            return None
        return [t["path"] for t in res["tree"] if t.get("type") == "blob"]

    def issues(self, slug: str, per_page: int = 30):
        # newest first, open and closed; pull requests are included by GitHub and kept
        return self.get(f"/repos/{slug}/issues",
                        {"state": "all", "sort": "updated", "per_page": per_page}) or []
