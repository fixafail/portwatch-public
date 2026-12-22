"""Export everything the Portwatch v2 Console Fidelity website shows into one JSON file.

The site is static: it only reads out/projects.json. No secrets, no local paths.
Ranking order is inverted by deviations: highest Console Fidelity Score (fewest deviations)
ranks #1 at the top.
"""
from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import forensics, gitrepo, lineage, overrides
from .config import Config
from .evaluate import finding_to_deviation, source_url
from .score import (BIAS_FACTORS, BIAS_MAP, CATEGORIES, CATEGORY_MAP, MAX_MENU_BIAS, FidelityResult,
                    compute_fidelity, is_inactive, round_half_up)

_MENU_FPS_RE = re.compile(r"\b(menus?|title screen|pause)\b", re.I)
_CUTSCENE_FPS_RE = re.compile(r"\b(cutscenes?|intro|boot movie)\b", re.I)
_GAMEPLAY_FPS_RE = re.compile(
    r"\b(world|play|route|prison|water|scene|room|deck|outdoor|mission|session|4k|1440p|1080p|720p|ray tracing|dlss)\b",
    re.I,
)

DELTA_WINDOW_DAYS = 7   # 7-day Fidelity trend delta


def _fps_context(entry: dict) -> str:
    ctx = entry.get("context")
    if ctx in ("gameplay", "menu", "cutscene", "unknown"):
        return ctx
    quote = entry.get("quote") or ""
    if _MENU_FPS_RE.search(quote) and not _GAMEPLAY_FPS_RE.search(quote):
        return "menu"
    if _CUTSCENE_FPS_RE.search(quote) and not _GAMEPLAY_FPS_RE.search(quote):
        return "cutscene"
    if _GAMEPLAY_FPS_RE.search(quote):
        return "gameplay"
    return "unknown"


def _dt(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def _latest_eval(con, repo_id):
    row = con.execute("SELECT result, at FROM evaluations WHERE repo_id=? ORDER BY id DESC LIMIT 1",
                      (repo_id,)).fetchone()
    return (json.loads(row["result"]), row["at"]) if row else (None, None)


def _scores(con, repo_id):
    return con.execute(
        """SELECT at, fidelity_score, grade, menu_bias, active_deviations,
                  own_deviations, inherited_deviations, fixed_deviations, head_sha, unresolved, checks
           FROM scores WHERE repo_id=? ORDER BY at""",
        (repo_id,),
    ).fetchall()


def _per_commit(rows) -> list:
    """The last audit of each commit in a row. A repeated audit of the same code replaces the earlier one:
    a different score then comes from the audit and says nothing about the build (DEC-058)."""
    return [r for r, later in zip(rows, [*rows[1:], None]) if later is None or later["head_sha"] != r["head_sha"]]


def _delta_7d(rows, now: datetime) -> float | None:
    if len(rows) < 2:
        return None
    latest = rows[-1]["fidelity_score"]
    cutoff = now - timedelta(days=DELTA_WINDOW_DAYS)
    older = [r for r in rows[:-1] if _dt(r["at"]) <= cutoff]
    ref = older[-1] if older else rows[0]
    diff = round_half_up(latest - ref["fidelity_score"])
    return diff


def _activity(con, repo_id, now: datetime):
    rows = con.execute(
        """SELECT c.authored_at, c.author, c.insertions, c.deletions, c.patch_id
           FROM repo_commits rc JOIN commits c USING(sha) WHERE rc.repo_id=?""",
        (repo_id,),
    ).fetchall()
    if not rows:
        return {
            "commits_7d": 0, "commits_30d": 0, "commits_total": 0, "authors": 0,
            "insertions_30d": 0, "deletions_30d": 0, "weekly_12": [0] * 12,
            "last_commit": None, "inactive": True,
        }
    dates = [_dt(r["authored_at"]) for r in rows]
    last = max(dates)
    cut7 = now - timedelta(days=7)
    cut30 = now - timedelta(days=30)
    weekly = [0] * 12
    ins30 = del30 = c7 = c30 = 0
    authors = set()
    for r, d in zip(rows, dates):
        if r["author"]:
            authors.add(r["author"])
        if d > cut7:
            c7 += 1
        if d > cut30:
            c30 += 1
            if r["patch_id"] != "":
                ins30 += r["insertions"] or 0
                del30 += r["deletions"] or 0
        age_days = (now - d).total_seconds() / 86400
        if -1 <= age_days < 84:
            bucket = 11 - max(0, int(age_days // 7))
            weekly[bucket] += 1
    return {
        "commits_7d": c7, "commits_30d": c30, "commits_total": len(rows),
        "authors": len(authors), "insertions_30d": ins30, "deletions_30d": del30,
        "weekly_12": weekly,
        "last_commit": last.astimezone(timezone.utc).isoformat(timespec="seconds"),
        "inactive": is_inactive(last, now),
    }


def _releases(con, repo_id: int) -> list[dict]:
    rows = con.execute(
        """SELECT d.ref, d.title, d.url, COALESCE(d.created_at, d.fetched_at) AS at
           FROM documents d
           JOIN (SELECT ref, MAX(id) AS id FROM documents WHERE repo_id=? AND kind='release' GROUP BY ref) latest
             ON latest.id = d.id
           ORDER BY COALESCE(d.created_at, d.fetched_at) DESC, d.id DESC
           LIMIT 5""",
        (repo_id,),
    ).fetchall()
    return [{"ref": r["ref"], "title": r["title"] or r["ref"], "url": r["url"], "at": r["at"]} for r in rows]


def _serialize_finding(cfg_repo, row) -> dict:
    return {
        "state": row["state"],
        "pillar": row["pillar"],
        "category": row["category"],
        "impact_units": row["impact_units"],
        "group": row["group_key"],
        "safety_check": bool(row["safety_check"]),
        "inherited": bool(row["inherited"]),
        "path": row["path"],
        "line": row["line"],
        "quote": row["quote"],
        "default_evidence": row["default_evidence"],
        "menu_evidence": row["menu_evidence"],
        "reason": row["reason"],
        "technical_note": row["technical_note"] or "",
        "detector": row["detector"],
        "measurement": row["measurement"],
        "decided_by": row["decided_by"],
        "audit_note": row["audit_note"],
        "second_reason": row["second_reason"],
        # always a commit that was audited and contains the line, also for fixed findings
        "url": cfg_repo.blob_url(row["seen_sha"], row["path"], row["line"]),
        "quote_line": None,   # set by _link_quotes when the quote is not in the checked line
        "quote_url": None,
        "introduced_in": row["introduced_sha"],
        "introduced_url": cfg_repo.commit_url(row["introduced_sha"]),
        "removed_in": row["removed_sha"],
        "removed_url": cfg_repo.commit_url(row["removed_sha"]),
    }


def _quote_line(lines: list[str], quote: str, near: int) -> int | None:
    """Line where the quoted code starts, the closest one to the checked line. Spacing may differ."""
    want = " ".join(quote.split())
    if not want:
        return None
    flat = [" ".join(t.split()) for t in lines]
    hits = []
    for i, first in enumerate(flat):
        if want in first:
            hits.append(i + 1)
        elif first and (want.startswith(first) or want.split(" ", 1)[0] in first):
            rest = " ".join(t for t in flat[i:i + 12] if t)
            if 0 <= rest.find(want) < len(first):
                hits.append(i + 1)
    return min(hits, key=lambda n: (abs(n - near), n), default=None)


def _link_quotes(cfg_repo, mirror: Path, rows, items: list[dict]) -> None:
    """The checked line and the quoted code can be some lines apart: link the quote as well (DEC-059)."""
    if not mirror.is_dir():
        return
    texts: dict[str, dict] = {}
    for sha in {r["seen_sha"] for r in rows}:
        files = sorted({r["path"] for r in rows if r["seen_sha"] == sha})
        texts[sha] = {p: t.split("\n") for p, t in gitrepo.read_files(mirror, sha, files).items()}
    for row, item in zip(rows, items):
        n = _quote_line(texts[row["seen_sha"]].get(row["path"], []), row["quote"] or "", row["line"])
        if n and n != row["line"]:
            item["quote_line"], item["quote_url"] = n, cfg_repo.blob_url(row["seen_sha"], row["path"], n)


def _shortcuts(items: list[dict]) -> list[dict]:
    """Code sites of one shortcut as one entry; the site of the counted category comes first."""
    groups: dict[str, list[dict]] = {}
    for n, it in enumerate(items):
        groups.setdefault(it["group"] or f"#{n}", []).append(it)
    out = []
    for sites in groups.values():
        sites.sort(key=lambda f: (f["category"], -f["impact_units"], f["path"], f["line"]))
        out.append({**sites[0], "impact_units": max(f["impact_units"] for f in sites),
                    "inherited": all(f["inherited"] for f in sites), "more_sites": sites[1:]})
    return sorted(out, key=lambda f: (f["category"], f["path"], f["line"]))


def _summary(res: FidelityResult, unresolved: int) -> str:
    """Plain sentences computed from the counted findings, never written by an AI."""
    n = lambda k, word: f"{k} {word}{'' if k == 1 else 's'}"
    parts = [f"{n(c.count, 'shortcut')} in {c.category} ({CATEGORY_MAP[c.category]['label']})"
             for c in res.categories if c.count]
    bias = [f"{b.code} ({BIAS_MAP[b.code]['label']})" for b in res.bias_factors if b.active]
    text = ("Confirmed deviations from retail Xbox Series X: " + ", ".join(parts) + "." if parts
            else "The audit confirmed no active deviation. This covers the checked source code only.")
    text += " Stock defaults below Series X: " + ", ".join(bias) + "." if bias else " No stock default below Series X was confirmed."
    if res.fixed_deviations:
        text += f" {n(res.fixed_deviations, 'earlier deviation')} removed since the first audit."
    if res.possible:
        text += f" {n(res.possible, 'further shortcut')} confirmed in the code, but without proof of an effect in the game (0 points)."
    if res.held_back or unresolved:
        text += (f" Not counted: {n(res.held_back, 'finding')} the checks disagree on"
                 f" and {n(unresolved, 'line')} neither audit could settle.")
    return text


def project(con, cfg_repo, repo, corrections, now: datetime, mirrors: Path) -> dict:
    rid = repo["id"]
    result, _ = _latest_eval(con, rid)
    rows = con.execute(
        "SELECT * FROM findings WHERE repo_id=? AND state != 'withdrawn' ORDER BY pillar, category, path, line",
        (rid,)).fetchall()
    computed = compute_fidelity([finding_to_deviation(r) for r in rows])
    items = [_serialize_finding(cfg_repo, r) for r in rows]
    perf = {r["line_key"]: r for r in con.execute("SELECT * FROM perf WHERE repo_id=?", (rid,))}
    for row, it in zip(rows, items):     # DEC-066: information only, the score above does not use it
        p = perf.get(row["line_key"])
        it["perf"] = {"verdict": p["verdict"], "how": p["how"], "quote": p["quote"], "reason": p["reason"],
                      "fps_quote": p["fps_quote"] or None, "fps_url": cfg_repo.commit_url(p["fps_sha"]) if p["fps_sha"] else None,
                      "from_build": p["from_build"]} if p else None
    _link_quotes(cfg_repo, gitrepo.mirror_path(mirrors, repo["slug"]), rows, items)
    by_state = lambda state, pillar=None: [f for f in items if f["state"] == state and pillar in (None, f["pillar"])]
    menu_bias_findings = by_state("active", "menu_bias")

    score_rows = _per_commit(_scores(con, rid))
    audit = score_rows[-1] if score_rows else None
    audit_status = "pending" if audit is None else "current" if audit["head_sha"] == repo["head_sha"] else "outdated"

    gpu = cfg_repo.gpu if cfg_repo.gpu != "unknown" else ((result or {}).get("gpu") or "unknown")
    if cfg_repo.os:
        platforms = [{"os": o, "native": True, "source": None, "quote": None} for o in cfg_repo.os]
        os_source = "operator"
    else:
        platforms = (result or {}).get("platforms", [])
        os_source = "ai"

    warnings = [
        {"kind": w["kind"], "sha": w["sha"], "detail": w["detail"],
         "url": cfg_repo.commit_url(w["sha"])}
        for w in con.execute("SELECT * FROM warnings WHERE repo_id=? ORDER BY kind, created_at", (rid,))
    ]
    fair_play = [
        {"area": fp.get("area") or "other", "detail": fp.get("detail") or "",
         "quote": fp.get("quote") or "",
         "source_url": source_url(con, repo, fp.get("source", ""), cfg_repo.commit_url)}
        for fp in (result or {}).get("fair_play", [])
    ]
    visual_issues = [
        {"area": v.get("area") or "other", "detail": v.get("detail") or "",
         "quote": v.get("quote") or "",
         "source_url": source_url(con, repo, v.get("source", ""), cfg_repo.commit_url)}
        for v in (result or {}).get("visual_issues", [])
    ]
    fps_reports = [{**f, "context": _fps_context(f)} for f in (result or {}).get("fps_reports", [])]

    listed = [*_shortcuts(by_state("active", "engine")), *menu_bias_findings, *_shortcuts(by_state("opt_in")),
              *_shortcuts(by_state("menu_switch")), *_shortcuts(by_state("upper_limit"))]
    verdict = lambda f: (f["perf"] or {}).get("verdict") or "not_shown"
    out = {
        "slug": repo["slug"],
        "name": repo["slug"].split("/", 1)[1],
        "owner": repo["slug"].split("/", 1)[0],
        "url": cfg_repo.web_url,
        "host_type": cfg_repo.host_type,
        "avatar": f"https://github.com/{repo['slug'].split('/', 1)[0]}.png?size=88" if cfg_repo.is_github else None,
        "gpu": gpu,
        "gpu_source": "operator" if cfg_repo.gpu != "unknown" else "ai",
        "platforms": platforms,
        "os_source": os_source,
        "low_end": cfg_repo.low_end,
        "wip": bool(cfg_repo.wip),
        "operator_build": cfg_repo.operator_build,
        "not_audited": ({"folders": list(cfg_repo.not_shipped), "reason": cfg_repo.not_shipped_note}
                        if cfg_repo.not_shipped else None),
        "rank": None,
        "stars": repo["stars"],
        # an unaudited build has no score: "nothing found" and "not checked" must never look alike
        "audit_status": audit_status,
        "fidelity_score": audit["fidelity_score"] if audit else None,
        "grade": audit["grade"] if audit else None,
        "grade_label": computed.grade_label if audit else None,
        "delta_7d": _delta_7d(score_rows, now),
        "menu_bias": audit["menu_bias"] if audit else None,
        "origin_known": bool(cfg_repo.upstream) and con.execute(
            "SELECT 1 FROM repos r JOIN repo_commits c ON c.repo_id=r.id WHERE r.slug=? LIMIT 1",
            (cfg_repo.upstream,)).fetchone() is not None,
        "counts": {
            "active": computed.active_deviations,
            "own": computed.own_deviations,
            "inherited": computed.inherited_deviations,
            "fixed": computed.fixed_deviations,
            "opt_in": computed.opt_in_controls,
            "menu_switch": computed.menu_switches,
            "upper_limit": computed.upper_limits,
            "possible": computed.possible,
            "held_back": computed.held_back,
            "unresolved": audit["unresolved"] if audit else 0,
            "menu_bias_items": len(menu_bias_findings),
        },
        "category_breakdown": [
            {
                "category": c.category, "label": c.label, "anchor": c.anchor,
                "budget": c.budget, "count": c.count, "own_count": c.own_count,
                "inherited_count": c.inherited_count, "impact_units": c.impact_units,
                "deducted": c.deducted, "remaining": c.remaining,
            }
            for c in computed.categories
        ],
        "bias_breakdown": [
            {
                "code": b.code, "label": b.label, "anchor": b.anchor,
                "points": b.points, "active": b.active, "count": b.count,
            }
            for b in computed.bias_factors
        ],
        # the same checklist for every build; a missing entry means that no code matched
        "checks": [{"id": cid, "label": label, "result": json.loads(audit["checks"]).get(cid, "no_match")}
                   for cid, label in forensics.CHECKS.items()] if audit else [],
        "findings": _shortcuts(by_state("active", "engine")),
        "menu_bias_findings": menu_bias_findings,
        "opt_in_controls": _shortcuts(by_state("opt_in")),
        "menu_switches": _shortcuts(by_state("menu_switch")),
        "upper_limits": _shortcuts(by_state("upper_limit")),
        "possible_findings": _shortcuts(by_state("possible")),
        "held_back_findings": by_state("held_back"),
        "hall_of_fixes": _shortcuts(by_state("fixed")),
        "fair_play": fair_play,
        "visual_issues": visual_issues,
        "fps_reports": fps_reports,
        # DEC-066: per listed shortcut, whether the code proves that it does less work per frame than the console
        "perf": {"listed": len(listed), "saves_work": sum(verdict(f) == "saves_work" for f in listed),
                 "no_saving": sum(verdict(f) == "no_saving" for f in listed),
                 "measured": sum(bool((f["perf"] or {}).get("fps_quote")) for f in listed if verdict(f) == "saves_work"),
                 "shortcuts": [{"state": f["state"], "category": f["category"], "path": f["path"], "line": f["line"],
                                "url": f["url"], "reason": f["reason"], **f["perf"]}
                               for f in listed if verdict(f) == "saves_work"]} if audit else None,
        "corrections": [
            {"path": o.path, "match": o.match, "verdict": o.verdict,
             "category": o.category, "reason": o.reason}
            for o in corrections if o.repo in ("*", repo["slug"]) and not cfg_repo.operator_build
        ],
        "warnings": warnings,
        "releases": _releases(con, rid),
        "summary": _summary(computed, audit["unresolved"]) if audit else None,
        "audited_at": audit["at"] if audit else None,
        "audited_sha": audit["head_sha"] if audit else None,
        "audited_url": cfg_repo.commit_url(audit["head_sha"]) if audit else None,
        "activity": _activity(con, rid, now),
        "history": [
            {"at": r["at"], "fidelity_score": r["fidelity_score"], "menu_bias": r["menu_bias"],
             "active_deviations": r["active_deviations"]}
            for r in score_rows
        ],
        "upstream": cfg_repo.upstream,
        "lineage": None,
        "mirror_of": None,
        "renamed_to": repo["renamed_to"],
    }
    if cfg_repo.upstream:
        try:
            li = lineage.compute(con, repo["slug"], cfg_repo.upstream)
            out["lineage"] = {
                "own": li.own, "own_insertions": li.own_insertions,
                "own_deletions": li.own_deletions, "merges": li.merges,
                "shared": li.shared, "copied": li.copied, "behind": li.behind,
                "last_sync": li.last_sync,
            }
        except KeyError:
            pass
    return out


def _summary_stats(projects: list[dict]) -> dict:
    ranked = [p for p in projects if p["rank"] is not None]
    leaders = [p for p in ranked if p["rank"] == 1]
    return {
        "total_builds": len(ranked),
        "pending_builds": sum(1 for p in projects if p["audit_status"] == "pending"),
        "wip_builds": sum(1 for p in projects if p["wip"]),
        "total_active_deviations": sum(p["counts"]["active"] for p in ranked),
        "total_fixed_deviations": sum(p["counts"]["fixed"] for p in ranked),
        "avg_fidelity": round_half_up(sum(p["fidelity_score"] for p in ranked) / len(ranked)) if ranked else None,
        "leaders": [{
            "slug": p["slug"], "name": p["name"], "owner": p["owner"],
            "fidelity_score": p["fidelity_score"], "grade": p["grade"],
            "active_deviations": p["counts"]["active"], "menu_bias": p["menu_bias"],
            "operator_build": p["operator_build"],
        } for p in leaders],
    }


def build(con: sqlite3.Connection, cfg: Config, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    corrections = overrides.load()
    by_slug = {r.slug: r for r in cfg.repos}
    projects = []
    for repo in con.execute("SELECT * FROM repos WHERE status='active' ORDER BY slug"):
        # ANF-50, DEC-039: unavailable builds stay in the database but are not listed
        if repo["slug"] in by_slug and repo["head_sha"] and not repo["gone_since"]:
            projects.append(project(con, by_slug[repo["slug"]], repo, corrections, now, cfg.data_dir / "repos"))

    # ANF-15: near-copies (< 10 own commits) without higher Fidelity than their parent nest under it
    scores_by_slug = {p["slug"]: (p["fidelity_score"] if p["fidelity_score"] is not None else -1.0)
                      for p in projects}
    for p in projects:
        if p["lineage"] and p["upstream"] in scores_by_slug and lineage.is_mirror(
                p["lineage"]["own"], scores_by_slug[p["slug"]], scores_by_slug[p["upstream"]]):
            p["mirror_of"] = p["upstream"]

    # Highest Fidelity Score first. Builds with the same score share a rank; the operator's own build
    # is listed last among equals and Menu Bias never decides (DEC-041).
    projects.sort(key=lambda p: (
        p["wip"], p["fidelity_score"] is None, -(p["fidelity_score"] or 0.0), p["operator_build"], p["slug"].lower()))
    ranked = [p for p in projects if not p["wip"] and not p["mirror_of"] and p["fidelity_score"] is not None]
    for p in ranked:
        p["rank"] = 1 + sum(q["fidelity_score"] > p["fidelity_score"] for q in ranked)
    site = getattr(cfg, "site", {}) or {}
    return {
        "schema_version": 3,
        "generated_at": now.isoformat(timespec="seconds"),
        "site": {"contact": site.get("contact"), "domain": site.get("domain"),
                 "source": site.get("source") or None},
        "categories": [
            {"id": cid, "label": label, "budget": budget, "base": base, "step": step, "anchor": anchor}
            for cid, label, budget, base, step, anchor in CATEGORIES
        ],
        "bias_factors": [
            {"code": bid, "label": label, "points": pts, "anchor": anchor}
            for bid, label, pts, anchor in BIAS_FACTORS
        ],
        "max_menu_bias": MAX_MENU_BIAS,
        "summary_stats": _summary_stats(projects),
        "projects": projects,
    }


def write(data: dict, out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    tmp = out_dir / "projects.json.tmp"
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    final = out_dir / "projects.json"
    tmp.replace(final)
    return final
