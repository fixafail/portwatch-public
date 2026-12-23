"""CLI: python -m portwatch <command>

  crawl [--repo owner/name] [--no-api]   fetch git history, README, releases, issues
  status                                 show stored repos and fidelity scores
  lineage                                parent/child relation for repos with an upstream
  evaluate [--force]                     checklist + two separate AI audits + comparison + score
  export                                 write data/out/projects.json for the website
  build                                  export + assemble the static site in data/site
  upload                                 upload data/site to the server (atomic, via SSH)
  run [--no-upload]                      full scheduled job: crawl, evaluate, build, upload
"""
from __future__ import annotations

import argparse
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed

from . import db
from .config import load, load_env
from .crawl import crawl_repo
from .github_api import GitHub


def _each_build(cfg, repos, work) -> int:
    """Run work(connection, repo) -> (ok, text) for several builds at once; returns the failures."""
    db_path = cfg.data_dir / "portwatch.db"
    db.connect(db_path).close()  # create the schema once before threads open it

    def job(r):
        con = db.connect(db_path)  # SQLite connections belong to one thread
        try:
            return work(con, r)
        except Exception as e:  # one broken build must not stop the others
            return False, f"{r.slug}: ERROR {type(e).__name__}: {e}"
        finally:
            con.close()

    failed = 0
    with ThreadPoolExecutor(cfg.parallel["builds"], thread_name_prefix="build") as pool:
        try:
            for fut in as_completed([pool.submit(job, r) for r in repos]):
                ok, text = fut.result()
                failed += not ok
                print(text, flush=True)
        except KeyboardInterrupt:
            pool.shutdown(wait=False, cancel_futures=True)
            raise
    return failed


def cmd_crawl(args) -> int:
    cfg = load()
    gh = None if args.no_api else GitHub()
    repos = [r for r in cfg.repos if r.status == "active" and (not args.repo or r.slug == args.repo)]
    if not repos:
        print("no matching active repo in config.toml", file=sys.stderr)
        return 2

    def work(con, r):
        rep = crawl_repo(con, r, cfg.data_dir / "repos", gh)
        if rep.gone:
            return True, f"{rep.slug}: " + "; ".join(rep.notes)
        return True, (f"{rep.slug}: {'first clone, ' if rep.first else ''}"
                      f"+{rep.new_commits} commits (total {rep.total_commits}), "
                      f"+{rep.new_documents} documents"
                      + (f", REWRITTEN (-{rep.dropped_commits})" if rep.rewritten else "")
                      + (f", API skipped: {rep.api_skipped}" if rep.api_skipped else ""))

    failed = _each_build(cfg, repos, work)
    if gh and gh.calls:
        print(f"GitHub API calls: {gh.calls}, remaining: {gh.remaining}")
    return 1 if failed == len(repos) else 0


def cmd_status(args) -> int:
    cfg = load()
    con = db.connect(cfg.data_dir / "portwatch.db")
    rows = con.execute("SELECT * FROM repos ORDER BY slug").fetchall()
    if not rows:
        print("no repositories stored in database yet")
    for r in rows:
        q = lambda sql: con.execute(sql, (r["id"],)).fetchone()[0]
        sc = con.execute(
            "SELECT fidelity_score, grade, menu_bias, active_deviations, fixed_deviations "
            "FROM scores WHERE repo_id=? ORDER BY at DESC LIMIT 1",
            (r["id"],),
        ).fetchone()
        score_s = (f"fidelity={sc['fidelity_score']:.1f}({sc['grade']}) bias={sc['menu_bias']:.0f}/30 "
                   f"dev={sc['active_deviations']} fixed={sc['fixed_deviations']}") if sc else "unscored"
        print(f"{r['slug']:35} gpu={r['gpu']:7} head={(r['head_sha'] or '-')[:8]} "
              f"commits={q('SELECT COUNT(*) FROM repo_commits WHERE repo_id=?'):>5} {score_s}")
    print("distinct commits:", con.execute("SELECT COUNT(*) FROM commits").fetchone()[0])
    return 0


def cmd_lineage(args) -> int:
    from . import lineage
    cfg = load()
    con = db.connect(cfg.data_dir / "portwatch.db")
    for r in cfg.repos:
        if not r.upstream:
            continue
        try:
            li = lineage.compute(con, r.slug, r.upstream)
        except KeyError as e:
            print(f"{r.slug}: {e}")
            continue
        print(f"{r.slug} <- {r.upstream}")
        print(f"  own work: {li.own} commits (+{li.own_insertions} / -{li.own_deletions} lines), {li.merges} merges")
        print(f"  taken over: {li.taken_over} (same SHA {li.shared}, same diff {li.copied})")
        print(f"  behind upstream: {li.behind} commits, last sync {li.last_sync}")
    return 0


def _make_role(cfg, role: str):
    from . import ai
    name = cfg.ai.adapter_for(role)
    return ai.make(name, model=cfg.ai.model_for(role),
                   effort=cfg.ai.effort_for(role), timeout=cfg.ai.timeout) if name else None


def cmd_evaluate(args) -> int:
    from . import equal, evaluate, gitrepo, history
    from .parallel import AIPool, Claims
    cfg = load()
    primary = _make_role(cfg, "primary")
    triage = _make_role(cfg, "triage")
    reviewer = _make_role(cfg, "reviewer")
    checker = _make_role(cfg, "checker")
    claims = Claims()
    con = db.connect(cfg.data_dir / "portwatch.db")
    try:  # the same shader files are compared across all listed builds, also with --repo
        reference = evaluate.precise_reference(con, cfg.repos, cfg.data_dir / "repos")
    finally:
        con.close()

    audits, run_ids = {}, {}

    def failed_run(con, rep, slug, e):  # the other builds go on
        con.rollback()
        rep.notes.append(f"error: {type(e).__name__}: {e}")
        con.execute("UPDATE runs SET finished_at=?, ok=0, note=? WHERE id=?",
                    (evaluate.now(), "; ".join(rep.notes), run_ids[slug]))
        con.commit()
        return False, "\n".join([f"{slug}: NOT FINISHED, the last complete audit stays online; stored answers are "
                                 "reused next time"] + [f"    {n}" for n in rep.notes])

    def audit(con, r):
        repo = con.execute("SELECT * FROM repos WHERE slug=?", (r.slug,)).fetchone()
        if repo is not None and repo["gone_since"]:
            return True, f"{r.slug}: unavailable ({repo['gone_kind']}) since {repo['gone_since']}, last score kept"
        if repo is None or not repo["head_sha"]:
            return True, f"{r.slug}: not crawled yet, run crawl first"
        rep = evaluate.EvalReport(r.slug)
        run_ids[r.slug] = con.execute("INSERT INTO runs(started_at, kind, repo_id, ai) VALUES (?,?,?,?)",
                             (evaluate.now(), "evaluate", repo["id"], primary.name)).lastrowid
        con.commit()  # release write lock while git/AI work runs
        try:
            mirror = gitrepo.mirror_path(cfg.data_dir / "repos", r.slug)
            audits[r.slug] = evaluate.audit_build(
                con, repo, mirror, primary, rep, reviewer, pool, claims, triage_adapter=triage,
                precise_reference=reference, not_shipped=r.not_shipped, checker=checker)
        except Exception as e:
            return failed_run(con, rep, r.slug, e)
        return True, f"{r.slug}: audited, {sum(f['state'] == 'active' for f in audits[r.slug].found.values())} counted sites"

    def compare(con, _):
        n = equal.run(con, audits.values(), (primary, reviewer), checker, pool, claims)
        return True, f"equal treatment: {n} lines compared that count in another build"

    def settle(con, r):
        a = audits[r.slug]
        try:
            evaluate.settle(con, a, (primary, reviewer), pool, claims, operator_build=r.operator_build)
        except Exception as e:
            del audits[r.slug]
            return failed_run(con, a.report, r.slug, e)
        return True, f"{r.slug}: settled, {a.report.in_menu} of the counted sites have a menu entry"

    def perf(con, r):    # DEC-066: after the groups of all builds are final
        a = audits[r.slug]
        try:
            evaluate.perf_check(con, a, (primary, reviewer), pool, claims)
        except Exception as e:
            del audits[r.slug]
            return failed_run(con, a.report, r.slug, e)
        return True, f"{r.slug}: FPS question asked"

    def store(con, r):
        a = audits[r.slug]
        rep = a.report
        try:
            evaluate.store(con, a, r.upstream)
            evaluate.evaluate_report(con, a.repo, primary, rep, force=args.force, pool=pool)
            rev_n = history.find_reverts(con, a.repo["id"], evaluate.now())
            if rev_n:
                rep.notes.append(f"history: {rev_n} new revert(s) within {history.REVERT_DAYS}d")
            con.execute("UPDATE runs SET finished_at=?, ok=1, note=? WHERE id=?",
                        (evaluate.now(), "; ".join(rep.notes), run_ids[r.slug]))
            con.commit()
        except Exception as e:
            return failed_run(con, rep, r.slug, e)
        head = (f"{r.slug}: fidelity {rep.fidelity_score} ({rep.grade}), menu bias {rep.menu_bias}/30, "
                f"{rep.active_deviations} deviations at {rep.confirmed_sites} code sites "
                f"(+{rep.findings_new} new, {rep.findings_fixed} fixed), {rep.held_back} held back, "
                f"{rep.unresolved} unresolved. Candidates {rep.candidates} (detectors {rep.forensic_signals}, switches {rep.switches}), "
                f"asked now: triage {rep.triaged}, reviews {rep.reviewed}, second looks {rep.second_looks}; "
                f"{rep.no_effect_shown} without a shown effect; compared {rep.compared}, {rep.equal_added} added; {rep.in_menu} in a menu "
                f"({rep.menu_carried} earlier menu answers kept); "
                f"third check refuted {rep.refuted} of {rep.checked}; quotes rejected {rep.quotes_rejected}, "
                f"report {rep.report_eval}")
        return True, "\n".join([head] + [f"    {n}" for n in rep.notes])

    repos = [r for r in cfg.repos if r.status == "active"]
    with AIPool(cfg.parallel) as pool:
        failed = _each_build(cfg, repos, audit)
        done = [r for r in repos if r.slug in audits]
        if len(done) > 1 and _each_build(cfg, done[:1], compare):
            return 1    # nothing is stored: a comparison that did not finish would treat builds unequally
        failed += _each_build(cfg, done, settle)
        done = [r for r in done if r.slug in audits]
        print(f"equal grouping: {equal.regroup(audits.values())} shortcuts less, because another build has them as one")
        failed += _each_build(cfg, done, perf)
        done = [r for r in done if r.slug in audits]
        print(f"equal FPS answers: {equal.perf(audits.values())} sites take the answer of the same code in another build")
        failed += _each_build(cfg, done, store)
    for role, a in (("triage", triage), ("first audit", primary), ("second audit", reviewer), ("third check", checker)):
        if a and a.finished:
            print(f"AI use, {role}: {a.usage()}")
    return 1 if failed else 0


def _export_data(con, cfg) -> dict:
    from . import evolution, export
    # DEC-052: the code comparison is added after ranks and scores are final, it cannot change them
    return {**export.build(con, cfg), "evolution": evolution.measure(con, cfg)}


def cmd_export(args) -> int:
    from . import export
    cfg = load()
    con = db.connect(cfg.data_dir / "portwatch.db")
    data = _export_data(con, cfg)
    path = export.write(data, cfg.data_dir / "out")
    print(f"{path}: {len(data['projects'])} projects")
    for p in data["projects"]:
        extra = f" bias={p['menu_bias']}/30" if p["menu_bias"] is not None else ""
        wip = " [WIP]" if p["wip"] else ""
        print(f"  {p['fidelity_score']!s:>5} ({p['grade'] or '-':>2}) {p['slug']}{extra}{wip}"
              + (f" mirror of {p['mirror_of']}" if p["mirror_of"] else ""))
    return 0


def cmd_build(args) -> int:
    from . import export, site
    cfg = load()
    con = db.connect(cfg.data_dir / "portwatch.db")
    data = _export_data(con, cfg)
    out = export.write(data, cfg.data_dir / "out")
    path = site.build(out, cfg.data_dir / "site")
    print(f"site built: {path} ({len(data['projects'])} projects)")
    for note in site.model_notes(cfg.ai):
        print(note)
    return 0


def cmd_upload(args) -> int:
    from . import release, upload
    cfg = load()
    release.require_approval(cfg.data_dir)
    print(upload.upload(cfg.data_dir / "site"))
    release.mark_online(cfg.data_dir)
    return 0


def cmd_review(args) -> int:
    from . import release, site
    cfg = load()
    path = cfg.data_dir / "portwatch.db"
    con = db.connect(path) if path.exists() else None
    print(release.review(cfg.data_dir, con))
    for note in site.model_notes(cfg.ai):
        print(note)
    return 0


def cmd_approve(args) -> int:
    from . import release
    print(release.approve(load().data_dir, args.id))
    return 0


def cmd_run(args) -> int:
    """ANF-47: scheduled job (crawl, evaluate, build; lock taken in main). It never uploads (DEC-048)."""
    from datetime import datetime
    stamp = lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    steps = [
        ("crawl", lambda: cmd_crawl(argparse.Namespace(repo=None, no_api=False))),
        ("evaluate", lambda: cmd_evaluate(argparse.Namespace(force=False))),
        ("build", lambda: cmd_build(args)),
    ]
    rc = 0
    for name, fn in steps:
        print(f"[{stamp()}] {name} ...", flush=True)
        r = fn()
        if r and name in ("crawl", "build"):
            print(f"[{stamp()}] {name} failed, stopping")
            return r
        rc = rc or r
    print(f"[{stamp()}] done (exit {rc}), nothing was uploaded: python -m portwatch review")
    return rc


def main(argv=None) -> int:
    load_env()
    p = argparse.ArgumentParser(prog="portwatch")
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("crawl")
    c.add_argument("--repo")
    c.add_argument("--no-api", action="store_true")
    c.set_defaults(fn=cmd_crawl)
    sub.add_parser("status").set_defaults(fn=cmd_status)
    sub.add_parser("lineage").set_defaults(fn=cmd_lineage)
    e = sub.add_parser("evaluate")   # always all builds: they are compared with each other (DEC-055)
    e.add_argument("--force", action="store_true")
    e.set_defaults(fn=cmd_evaluate)
    sub.add_parser("export").set_defaults(fn=cmd_export)
    sub.add_parser("build").set_defaults(fn=cmd_build)
    sub.add_parser("upload").set_defaults(fn=cmd_upload)
    sub.add_parser("review").set_defaults(fn=cmd_review)
    ap = sub.add_parser("approve")
    ap.add_argument("id")
    ap.set_defaults(fn=cmd_approve)
    sub.add_parser("run").set_defaults(fn=cmd_run)
    args = p.parse_args(argv)
    if args.cmd not in WRITERS:
        return args.fn(args)
    fh = _lock()
    if fh is None:
        print("another portwatch run is still active - skipped")
        return 0
    try:
        return args.fn(args)
    finally:
        fh.close()


# every command that writes data or the site takes the same lock (ANF-47)
WRITERS = {"crawl", "evaluate", "build", "approve", "upload", "run"}


def _lock():
    import msvcrt
    cfg = load()
    cfg.data_dir.mkdir(parents=True, exist_ok=True)
    fh = open(cfg.data_dir / ".run.lock", "a+")
    try:
        msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        fh.close()
        return None
    return fh


if __name__ == "__main__":
    raise SystemExit(main())
