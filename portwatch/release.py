"""Release lock (DEC-048): a built site goes online only after it was compared and approved.

`review` lists what changed since the version that is online. `approve <id>` releases exactly the built
files with that id; one changed byte needs a new approval. Nothing here can change a finding or a score.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
from pathlib import Path

from .equal import neutral

JUMP = 10.0   # score changes from here on are marked for a closer look


def _paths(data_dir: Path) -> tuple[Path, Path, Path]:
    folder = data_dir / "release"
    return data_dir / "site", folder / "approved.txt", folder / "online.json"


def site_id(site_dir: Path) -> str:
    """Short id of the exact content of all files."""
    if not (site_dir / "index.html").exists() or not (site_dir / "data" / "projects.json").exists():
        raise SystemExit(f"{site_dir} is not a built site (run: python -m portwatch build)")
    h = hashlib.sha256()
    for path in sorted(p for p in site_dir.rglob("*") if p.is_file()):
        content = path.read_bytes()
        h.update(f"{path.relative_to(site_dir).as_posix()}\0{len(content)}\0".encode())
        h.update(content)
    return h.hexdigest()[:16]


def _counted(p: dict) -> dict[tuple, dict]:
    """Every code site that costs points or counts as Menu Bias."""
    sites = [s for f in p["findings"] + p["menu_bias_findings"] for s in (f, *f.get("more_sites", []))]
    return {(s["category"], s["path"], s["quote"]): s for s in sites}


def compare(old: dict | None, new: dict) -> list[str]:
    before = {p["slug"]: p for p in (old or {}).get("projects", [])}
    out = []
    for p in new["projects"]:
        q = before.pop(p["slug"], None)
        a, b = _counted(q) if q else {}, _counted(p)
        s0, s1 = q and q["fidelity_score"], p["fidelity_score"]
        jump = s0 is not None and s1 is not None and abs(s1 - s0) >= JUMP
        out.append(f"{p['slug']}: score {'-' if s0 is None else s0} -> {'-' if s1 is None else s1}"
                   f"{'  LARGE CHANGE' if jump else ''}, rank {(q or {}).get('rank') or '-'} -> {p['rank'] or '-'}, "
                   f"menu bias {'-' if p['menu_bias'] is None else p['menu_bias']}, audit {p['audit_status']}, "
                   f"held back {p['counts']['held_back']}, unresolved {p['counts']['unresolved']}")
        for mark, keys, side in (("+", b.keys() - a.keys(), b), ("-", a.keys() - b.keys(), a)):
            for k in sorted(keys):
                f = side[k]
                out.append(f"  {mark} {f['category']} {f['path']}:{f['line']}  {f['quote'][:100]}\n"
                           f"      {f['reason']}\n      {f['url']}")
        out += [f"  corrected by hand: {c['path']}: {c['match']}" for c in p.get("corrections", [])]
    return out + [f"{slug}: no longer listed" for slug in sorted(before)]




def unequal(con) -> list[str]:
    """The same code line with another result in another listed build (DEC-051). That can be right, because
    defaults differ, but it has to be read in the source before the release."""
    lines: dict[str, list] = {}
    for r in con.execute("""SELECT r.slug, f.state, f.category, f.path, f.line, f.line_text FROM findings f
                            JOIN repos r ON r.id = f.repo_id
                            WHERE r.gone_since IS NULL AND f.state NOT IN ('fixed', 'withdrawn')
                            ORDER BY r.slug, f.path, f.line"""):
        # `LARP_X` and `VCRR_X` are the same switch
        lines.setdefault(neutral(r["line_text"]), []).append(r)
    out = []
    for text, rows in sorted(lines.items()):
        results = {(r["state"], r["category"]) for r in rows}
        if len(results) > 1 and len({r["slug"] for r in rows}) > 1 and any(s == "active" for s, _ in results):
            out.append(f"  {text[:110]}")
            out += [f"      {r['state']} {r['category']}  {r['slug']}  {r['path']}:{r['line']}" for r in rows]
    return ["Same code line, different result:", *out] if out else ["No equal code line has different results."]


def review(data_dir: Path, con=None) -> str:
    site_dir, approved, online = _paths(data_dir)
    current = site_id(site_dir)
    old = json.loads(online.read_text(encoding="utf-8")) if online.exists() else None
    new = json.loads((site_dir / "data" / "projects.json").read_text(encoding="utf-8"))
    head = "Compared with the version online:" if old else "Nothing was released from here yet, so everything is new:"
    done = approved.exists() and approved.read_text(encoding="utf-8").strip() == current
    return "\n".join([head, *compare(old, new), "", *(unequal(con) + [""] if con else []),
                      f"id {current}: " + ("approved" if done else f"NOT approved (python -m portwatch approve {current})")])


def approve(data_dir: Path, wanted: str) -> str:
    site_dir, approved, _ = _paths(data_dir)
    current = site_id(site_dir)
    if wanted != current:
        raise SystemExit(f"the built site has the id {current}, not {wanted}: run review again")
    approved.parent.mkdir(parents=True, exist_ok=True)
    approved.write_text(current + "\n", encoding="utf-8")
    return f"approved: {current}"


def require_approval(data_dir: Path) -> None:
    site_dir, approved, _ = _paths(data_dir)
    current = site_id(site_dir)
    if not approved.exists() or approved.read_text(encoding="utf-8").strip() != current:
        raise SystemExit(f"upload refused: the built site {current} is not approved (python -m portwatch review)")


def mark_online(data_dir: Path) -> None:
    site_dir, _, online = _paths(data_dir)
    shutil.copy2(site_dir / "data" / "projects.json", online)
