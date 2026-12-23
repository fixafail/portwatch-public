"""Evaluation pipeline (DEC-040): deterministic detectors, two blind AI reviews, scoring.

1. Detectors, pattern rules and the list of all switches pick candidate lines from the complete current code.
2. Pattern hits and switches are pre-sorted: one is dropped only if two AIs drop it. Detector hits skip this.
3. Two different AIs review every remaining line separately, with the same prompt and material.
4. judge.py publishes only what both confirm and prove with quotes; doubt costs the build nothing.
   A third AI then tries to refute every finding that would cost points (DEC-047), and both audits must
   show that the rest has an effect in the game (DEC-054).
5. equal.py compares the builds: the same code line must have the same result everywhere (DEC-055).
6. What still counts, and every menu entry an audit named, is checked against the menu code and against
   the values the build itself sets (DEC-056, DEC-057). A Menu Bias value that only a preset file sets needs
   the code that applies the preset without a choice of the player (DEC-069). Code sites of the same shortcut
   are grouped and count once.

Findings and score of a build are written in one transaction after everything is answered. If any
answer is missing the build keeps its last complete audit (ANF-22, DEC-002).
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from collections.abc import Callable
from concurrent.futures import FIRST_COMPLETED, Future, wait
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from . import ai, forensics, gitrepo, judge, lineage, overrides, prefilter, schemas, verify
from .parallel import AIPool, Claims
from .score import BIAS_IDS, Deviation, compute_fidelity

TRIAGE_BATCH = 150
SWITCH_BATCH = 50
REVIEW_BATCH = 8
CONTEXT_RADIUS = 25
RELATED_LINES = 16
SECOND_BATCH = 4        # items of the second look are larger
MENU_LOOKS = 5          # rounds of the menu check; each one after the second shows only new places
MENU_DEF_CHARS = 9_000  # DEC-065: code of the names the AIs asked for, per item and round
LOOKS = 2               # rounds with looked up code; the second only where a penalty hangs on a proof
MAX_NEEDS = 10          # names looked up per line, both audits together
DOC_CHARS = 4000
PROMPT_CHARS = 100_000
COMMIT_MESSAGES = 120


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


_PROSE_DASH = re.compile(r"\s*[—–]\s*")
_PROSE_WS = re.compile(r"[ \t]{2,}")


def clean_prose(text: str | None) -> str:
    """Enforce plain human punctuation on AI-authored prose (never called on verbatim quotes)."""
    if not text:
        return ""
    s = text.replace("\u201c", '"').replace("\u201d", '"').replace("\u2018", "'").replace("\u2019", "'")
    s = _PROSE_DASH.sub(", ", s)
    s = s.replace(" ,", ",").replace(",,", ",")
    return _PROSE_WS.sub(" ", s).strip()


@dataclass
class EvalReport:
    slug: str
    forensic_signals: int = 0
    candidates: int = 0
    switches: int = 0           # different switches found in the code
    triaged: int = 0            # lines sent to an AI by this build (the rest came from the cache)
    reviewed: int = 0
    checked: int = 0            # findings the third AI tried to refute
    refuted: int = 0
    no_effect_shown: int = 0    # confirmed, but nothing shows that it changes the game
    compared: int = 0           # lines that count in another build and were asked again here
    equal_added: int = 0        # of these: confirmed here as well
    in_menu: int = 0            # counted at first, but a menu entry switches it off
    menu_carried: int = 0       # menu answers "no entry" kept from the previous rule (DEC-064)
    preset_only: int = 0        # Menu Bias values that only a preset sets, which the player has to choose (DEC-069)
    second_looks: int = 0       # lines answered again with the code that was missing
    confirmed_sites: int = 0
    held_back: int = 0
    unresolved: int = 0
    findings_new: int = 0
    findings_fixed: int = 0
    quotes_rejected: int = 0
    report_eval: str = "skipped"
    fidelity_score: float | None = None
    grade: str | None = None
    menu_bias: float | None = None
    active_deviations: int = 0
    notes: list[str] = field(default_factory=list)


def _hash(*parts: str) -> str:
    return hashlib.sha256("\0".join(parts).encode("utf-8")).hexdigest()


def _identity(adapter: ai.Adapter, prompt: str, schema: dict) -> str:
    """Whatever can change an answer: the instructions, the schema and the exact AI."""
    return _hash(prompt, json.dumps(schema, sort_keys=True), adapter.name, adapter.model or "", adapter.effort or "",
                 *([adapter.setup] if adapter.setup else []))


# ---------------------------------------------------------------- asking the AIs

@dataclass(frozen=True)
class Item:
    """One question about one line. `key` covers the AI and everything it is shown."""
    key: str
    path: str
    text: str                   # the block shown to the AI


@dataclass(frozen=True)
class Job:
    kind: str                   # triage | review | group
    adapter: ai.Adapter
    items: list[Item]
    ask: Callable               # (adapter, items) -> {item key: answer}


def _select(prompt_name: str, adapter: ai.Adapter, items: list[Item]) -> dict[str, object]:
    lines = "\n".join(f"L{n}: {it.text}" for n, it in enumerate(items))
    res = adapter.ask(ai.load_prompt(prompt_name) + "\n" + ai.wrap_data(lines), schemas.TRIAGE)
    chosen = {s.strip() for s in res.data["selected"]}
    if unknown := chosen - {f"L{n}" for n in range(len(items))}:
        raise ai.AIError(f"{adapter.name}: triage answered unknown ids {sorted(unknown)[:5]}")
    return {it.key: f"L{n}" in chosen for n, it in enumerate(items)}


def _ask_triage(adapter: ai.Adapter, items: list[Item]) -> dict[str, object]:
    return _select("hack_triage", adapter, items)


def _ask_switches(adapter: ai.Adapter, items: list[Item]) -> dict[str, object]:
    return _select("hack_switches", adapter, items)


def _ask_items(prompt_name: str, schema: dict, adapter: ai.Adapter, items: list[Item]) -> dict[str, object]:
    out: dict[str, object] = {}
    open_items = items
    for _ in range(2):  # an AI sometimes leaves items out: ask once more for exactly those
        blocks = [f"### R{n} {it.text}" for n, it in enumerate(open_items)]
        res = adapter.ask(ai.load_prompt(prompt_name) + "\n" + ai.wrap_data("\n\n".join(blocks)), schema)
        answers: dict[str, list[dict]] = {}
        for a in res.data["items"]:
            answers.setdefault(a["id"], []).append(a)
        for n, it in enumerate(open_items):
            if len(answers.get(f"R{n}", [])) == 1:
                out[it.key] = answers[f"R{n}"][0]
        open_items = [it for it in open_items if it.key not in out]
        if not open_items:
            return out
    raise ai.AIError(f"{adapter.name}: no answer for {len(open_items)} line(s), e.g. {open_items[0].path}")


def _ask_review(adapter: ai.Adapter, items: list[Item]) -> dict[str, object]:
    return _ask_items("hack_review", schemas.REVIEW, adapter, items)


def _ask_check(adapter: ai.Adapter, items: list[Item]) -> dict[str, object]:
    return _ask_items("hack_check", schemas.CHECK, adapter, items)


def _ask_perf(adapter: ai.Adapter, items: list[Item]) -> dict[str, object]:
    return _ask_items("hack_perf", schemas.PERF, adapter, items)


def _ask_effect(adapter: ai.Adapter, items: list[Item]) -> dict[str, object]:
    return _ask_items("hack_effect", schemas.EFFECT, adapter, items)


def _ask_menu(adapter: ai.Adapter, items: list[Item]) -> dict[str, object]:
    return _ask_items("hack_menu", schemas.MENU, adapter, items)


def _ask_preset(adapter: ai.Adapter, items: list[Item]) -> dict[str, object]:
    return _ask_items("hack_preset", schemas.PRESET, adapter, items)


def _run_jobs(con, jobs: list[Job], pool: AIPool) -> None:
    """Run all jobs in parallel and store every answer at once. Only this thread uses the database.
    After the first error nothing new starts; stored answers stay, so the next run only asks the rest."""
    running: dict[Future, Job] = {pool.submit(j.adapter, j.ask, j.adapter, j.items): j for j in jobs}
    error: BaseException | None = None
    while running:
        done, _ = wait(running, return_when=FIRST_COMPLETED)
        for fut in done:
            job = running.pop(fut)
            if fut.cancelled():
                continue
            if fut.exception() is not None:
                error = error or fut.exception()
                for other in running:
                    other.cancel()
                continue
            con.executemany(
                "INSERT OR REPLACE INTO ai_answers(key, kind, adapter, model, path, answer, at) VALUES (?,?,?,?,?,?,?)",
                [(it.key, job.kind, job.adapter.name, job.adapter.model, it.path,
                  json.dumps(fut.result()[it.key]), now()) for it in job.items])
        con.commit()
    if error is not None:
        raise error


def _stored(con, keys: set[str]) -> dict[str, object]:
    out: dict[str, object] = {}
    ordered = sorted(keys)
    for i in range(0, len(ordered), 500):
        part = ordered[i:i + 500]
        out |= {r["key"]: json.loads(r["answer"]) for r in con.execute(
            f"SELECT key, answer FROM ai_answers WHERE key IN ({','.join('?' * len(part))})", part)}
    return out


def _carry_menu_no(con, pairs: list[tuple[str, str]]) -> int:
    """DEC-064: DEC-063 only adds a condition for a menu "yes". An answer of the previous menu check that found no entry
    is therefore still the answer under the new rule and is copied to the new question (new key, old key). A "yes" is
    never copied: it is asked again."""
    have = _stored(con, {new for new, _ in pairs}).keys()
    want = {new: old for new, old in pairs if new not in have}
    if not want:
        return 0
    rows = []
    olds = sorted(set(want.values()))
    for i in range(0, len(olds), 500):
        part = olds[i:i + 500]
        rows += con.execute(f"SELECT key, kind, adapter, model, path, answer FROM ai_answers WHERE key IN "
                            f"({','.join('?' * len(part))})", part).fetchall()
    old = {r["key"]: r for r in rows}
    copies = []
    for new, key in want.items():
        if key in old and (a := json.loads(old[key]["answer"])).get("menu") == "no":
            r = old[key]
            copies.append((new, r["kind"], r["adapter"], r["model"], r["path"],
                           json.dumps(a | {"path_quote": "", "carried_from": key}), now()))
    con.executemany("INSERT OR IGNORE INTO ai_answers(key, kind, adapter, model, path, answer, at) VALUES (?,?,?,?,?,?,?)",
                    copies)
    con.commit()
    return len(copies)


def _answers(con, kind: str, ask: Callable, size: int, questions: list[tuple[ai.Adapter, Item]],
             pool: AIPool, claims: Claims) -> tuple[dict[str, object], int]:
    """Answers for all questions, from the cache, from another build's running review or from the AI."""
    keys = {it.key for _, it in questions}
    asked = 0
    while missing := keys - _stored(con, keys).keys():
        mine = claims.take(missing)
        try:
            # another build may have stored an answer between the lookup and the claim
            todo = mine - _stored(con, mine).keys()
            per_ai: dict[int, tuple[ai.Adapter, dict[str, Item]]] = {}
            for adapter, it in questions:
                if it.key in todo:
                    per_ai.setdefault(id(adapter), (adapter, {}))[1][it.key] = it
            jobs = [Job(kind, adapter, items[i:i + size], ask)
                    for adapter, found in per_ai.values()
                    for items in [list(found.values())] for i in range(0, len(items), size)]
            asked += len(todo)
            _run_jobs(con, jobs, pool)
        finally:
            claims.release(mine)
        claims.wait(missing - mine)  # if that build failed, the next round takes its lines over
    return _stored(con, keys), asked


# ---------------------------------------------------------------- candidates and material

def precise_reference(con, repos: list, mirrors: Path) -> dict[str, int]:
    """Highest number of `precise` per replacement shader file among all listed builds."""
    heads = {r["slug"]: r["head_sha"] for r in con.execute("SELECT * FROM repos WHERE gone_since IS NULL")}
    counts = []
    for r in repos:
        if rev := heads.get(r.slug):
            mirror = gitrepo.mirror_path(mirrors, r.slug)
            files = [f for f in gitrepo.list_files(mirror, rev) if forensics.is_replacement(f) and not f.startswith(r.not_shipped)]
            counts.append(forensics.replacement_precision(gitrepo.read_files(mirror, rev, files)))
    return forensics.precision_reference(counts)


def _candidates(texts: dict[str, str], report: EvalReport,
                precise_reference: dict[str, int] | None = None) -> list[prefilter.Candidate]:
    """One candidate per code line. A detector hit keeps its measurement and skips triage."""
    by_line: dict[tuple[str, int], prefilter.Candidate] = {}
    signals = forensics.scan_texts(texts, precise_reference)
    report.forensic_signals = len(signals)
    for s in signals:
        c = by_line.setdefault((s.path, s.line), prefilter.Candidate(s.path, s.line, s.text, [], forensic={}))
        c.forensic[s.detector] = s.measurement
    for c in prefilter.scan_texts(texts):
        by_line.setdefault((c.path, c.line), c)
    switches = prefilter.scan_switches(texts)
    report.switches = len(switches)
    for c in switches:
        by_line.setdefault((c.path, c.line), c).switch = c.switch
    report.candidates = len(by_line)
    return sorted(by_line.values(), key=lambda c: (c.path, c.line))


@dataclass
class Material:
    window: str                 # code around the line
    related: list[tuple[str, int, str]]
    shown: str                  # window + related lines, plain code: quotes are checked against this
    prompt: str                 # what the AI reads (with line numbers)
    key: str                    # the same without line numbers: moved code stays cached
    second: bool = False        # contains the code that was missing in the first answers
    names: tuple[str, ...] = ()  # what was looked up for that


def _material(texts: dict[str, str], c: prefilter.Candidate, index: prefilter.NameIndex) -> Material:
    lo, lines = prefilter.window(texts[c.path], c.line, CONTEXT_RADIUS)
    window = "\n".join(lines)
    related = index.related(texts[c.path], c.path, c.line, range(lo, lo + len(lines)), RELATED_LINES)
    measured = "".join(f"\n[Measurement: {m}]" for m in (c.forensic or {}).values() if m)
    numbered = "\n".join(f"{'>>' if lo + i == c.line else '  '}{lo + i:>6}  {t}" for i, t in enumerate(lines))
    rel = "\n".join(f"  {p}:{n}: {t}" for p, n, t in related)
    prompt = f"{c.path} line {c.line}{measured}\n{numbered}" + (f"\nRelated lines:\n{rel}" if rel else "")
    key = _hash(c.path, measured, str(c.line - lo), window, *[f"{p}: {t}" for p, _, t in related])
    return Material(window, related, window + "\n" + "\n".join(t for _, _, t in related), prompt, key)


def _second_look(texts: dict[str, str], chosen: list[prefilter.Candidate], material: list[Material],
                 answers: dict[tuple[int, str], dict], only_claims: bool = False) -> list[Material]:
    """Unsettled lines get the code that either AI named as missing. Both AIs then see the same.
    `only_claims`: only lines where an audit claims a deviation in effect or lacks a proof for one."""
    wanted: dict[int, list[str]] = {}
    for i, m in enumerate(material):
        pair = [answers[n, m.key] for n in (0, 1)]
        views = [judge.opinion(a, m.window, m.shown) for a in pair]
        if judge.combine(*views).state not in judge.UNSETTLED:
            continue
        if only_claims and not {v.state for v in views} & {judge.ACTIVE, judge.UNPROVEN}:
            continue
        # sorted: the order must not tell who asked for what
        names = sorted({n.strip() for a in pair for n in a["needs"][:5] if n.strip()})[:MAX_NEEDS]
        if names:
            wanted[i] = names
    lookup = prefilter.Definitions(texts, {n for names in wanted.values() for n in names})
    out = list(material)
    for i, names in wanted.items():
        c, m = chosen[i], material[i]
        blocks = lookup.blocks(names, c.path)
        if m.second:    # a further look must add something
            blocks = [b for b in blocks if "\n".join(b[2]) not in m.shown]
        if not blocks:
            continue
        out[i] = extended(m, blocks)
        out[i].names = (*m.names, *names)
    return out


def _numbered(blocks: list[prefilter.Block]) -> str:
    return "\n".join(f"  {p}:\n" + "\n".join(f"  {lo + k:>6}  {t}" for k, t in enumerate(lines)) for p, lo, lines in blocks)


def _plain(blocks: list[prefilter.Block]) -> str:
    return "\n".join("\n".join(lines) for _, _, lines in blocks)


def extended(m: Material, blocks: list[tuple[str, int, list[str]]]) -> Material:
    """The same question with more code of the same repository."""
    blocks = [b for b in blocks if "\n".join(b[2]) not in m.shown]
    if not blocks:
        return m
    plain = _plain(blocks)
    return Material(m.window + "\n" + plain, m.related, m.shown + "\n" + plain,
                    f"{m.prompt}\nMore code from the same repository:\n{_numbered(blocks)}",
                    _hash(m.key, *[p + "\0" + "\n".join(lines) for p, _, lines in blocks]), True, m.names)


# ---------------------------------------------------------------- audit of one build

@dataclass
class Audit:
    """The answers about one build before they are compared with the other builds and stored."""
    slug: str
    repo: sqlite3.Row
    mirror: Path
    report: EvalReport
    not_shipped: tuple[str, ...]
    cands: list[prefilter.Candidate]
    line_keys: dict[tuple[str, int], str]
    material: dict[str, Material]           # line key -> what the AIs saw
    found: dict[str, dict]                  # line key -> finding
    checked_lines: list[tuple[str, str, str]]   # check id, line key, result of the two audits
    unclear: set[str]                       # lines neither confirmed nor cleared
    checks: dict[str, str] = field(default_factory=dict)    # checklist entry -> final result

    def texts(self) -> dict[str, str]:
        """Read again when needed: the sources of all builds together are large."""
        return prefilter.load_texts(self.mirror, self.repo["head_sha"], self.not_shipped)

    @property
    def names(self) -> dict[str, tuple[str, ...]]:
        return {k: m.names for k, m in self.material.items()}

    def add_line(self, c: prefilter.Candidate) -> None:
        if (c.path, c.line) not in self.line_keys:
            text = verify.normalise(c.text)
            nth = sum(o.path == c.path and verify.normalise(o.text) == text for o in self.cands)
            self.cands.append(c)
            self.line_keys[c.path, c.line] = _hash(c.path, text, str(nth))


def scan_deviations(con, repo: sqlite3.Row, mirror: Path, adapter: ai.Adapter, report: EvalReport,
                    reviewer_adapter: ai.Adapter, upstream: str | None = None, corrections: list | None = None,
                    pool: AIPool | None = None, claims: Claims | None = None, operator_build: bool = False, **kw) -> None:
    """Audit and store one build on its own, without the comparison with the others."""
    if pool is None:
        with AIPool() as pool:
            return scan_deviations(con, repo, mirror, adapter, report, reviewer_adapter, upstream, corrections,
                                   pool, claims, operator_build, **kw)
    claims = claims or Claims()
    audit = audit_build(con, repo, mirror, adapter, report, reviewer_adapter, pool, claims, **kw)
    settle(con, audit, (adapter, reviewer_adapter), pool, claims, corrections, operator_build)
    perf_check(con, audit, (adapter, reviewer_adapter), pool, claims)
    store(con, audit, upstream)


def audit_build(con, repo: sqlite3.Row, mirror: Path, adapter: ai.Adapter, report: EvalReport,
                reviewer_adapter: ai.Adapter, pool: AIPool, claims: Claims,
                triage_adapter: ai.Adapter | None = None, precise_reference: dict[str, int] | None = None,
                not_shipped: tuple[str, ...] = (), checker: ai.Adapter | None = None) -> Audit:
    triage = triage_adapter or adapter
    rev = repo["head_sha"]
    texts = prefilter.load_texts(mirror, rev, not_shipped)
    if not_shipped:
        present = gitrepo.list_files(mirror, rev)
        report.notes += [f"not_shipped folder does not exist (stale?): {d}" for d in not_shipped
                         if not any(f.startswith(d) for f in present)]
    cands = _candidates(texts, report, precise_reference)

    # step 2: pre-sorting sees path and line only, so equal lines of one file share the answer.
    # A line is dropped only if two different AIs drop it.
    sorters = [(a, _identity(a, ai.load_prompt("hack_triage"), schemas.TRIAGE)) for a in (triage, reviewer_adapter)]
    triage_key = lambda ident, c: _hash("triage", ident, c.path, c.text)
    answers, report.triaged = _answers(
        con, "triage", _ask_triage, TRIAGE_BATCH,
        [(a, Item(triage_key(ident, c), c.path, f"{c.path}:{c.line}: {c.text}"))
         for a, ident in sorters for c in cands if c.hints and not c.forensic],
        pool, claims)
    # every switch is shown with its comment and code, without path or project name: the same switch in
    # two builds is one question and gets one answer (DEC-050)
    switchers = [(a, _identity(a, ai.load_prompt("hack_switches"), schemas.TRIAGE)) for a in (triage, reviewer_adapter)]
    switch_key = lambda ident, c: _hash("switch", ident, c.switch)
    more, asked = _answers(
        con, "triage", _ask_switches, SWITCH_BATCH,
        [(a, Item(switch_key(ident, c), c.path, f"\n{c.switch}"))
         for a, ident in switchers for c in cands if c.switch and not c.forensic],
        pool, claims)
    answers |= more
    report.triaged += asked
    chosen = [c for c in cands if c.forensic
              or c.hints and any(answers[triage_key(ident, c)] for _, ident in sorters)
              or c.switch and any(answers[switch_key(ident, c)] for _, ident in switchers)]

    # step 3: both AIs get identical material and do not learn about each other
    index = prefilter.NameIndex(texts, [(c.path, c.line) for c in chosen])
    material = [_material(texts, c, index) for c in chosen]
    idents = [_identity(a, ai.load_prompt("hack_review"), schemas.REVIEW) for a in (adapter, reviewer_adapter)]
    review_key = lambda n, m: _hash("review", idents[n], m.key)
    answers, report.reviewed = _answers(
        con, "review", _ask_review, REVIEW_BATCH,
        [(a, Item(review_key(n, m), c.path, m.prompt))
         for n, a in enumerate((adapter, reviewer_adapter)) for c, m in zip(chosen, material)],
        pool, claims)

    for look in range(LOOKS):
        before = material
        given = {(n, m.key): answers[review_key(n, m)] for m in material for n in (0, 1)}
        material = _second_look(texts, chosen, material, given, only_claims=look > 0)
        more, asked = _answers(
            con, "review", _ask_review, SECOND_BATCH,
            [(a, Item(review_key(n, m), c.path, m.prompt))
             for n, a in enumerate((adapter, reviewer_adapter))
             for c, m, old in zip(chosen, material, before) if m is not old],
            pool, claims)
        answers |= more
        report.reviewed += asked
    report.second_looks = sum(m.second for m in material)

    # step 4: one verdict per line
    found: dict[str, dict] = {}
    shown: dict[str, Material] = {}
    checked_lines: list[tuple[str, str, str]] = []   # check id, line key, result of the two audits
    line_keys = _line_keys(cands)
    unclear: set[str] = set()
    for c, m in zip(chosen, material):
        first, second = (answers[review_key(n, m)] for n in (0, 1))
        shown[line_keys[c.path, c.line]] = m
        a, b = (judge.opinion(x, m.window, m.shown) for x in (first, second))
        report.quotes_rejected += sum(o.state == judge.UNPROVEN and bool(o.why) for o in (a, b))
        v = judge.combine(a, b)
        checked_lines += [(check, line_keys[c.path, c.line], v.state) for check in c.forensic or ()]
        if v.state == judge.CLEAR:
            continue
        if v.state == judge.UNCLEAR:
            unclear.add(line_keys[c.path, c.line])
            continue
        # the text comes from an AI whose claim matches the result
        lead, other = (first, second) if a.state in judge.CLAIMS | {judge.UNPROVEN} else (second, first)
        if v.state in (judge.MENU_SWITCH, judge.UPPER_LIMIT) and a.state != v.state:
            lead, other = second, first
        # a menu entry named by an audit is a claim until the menu check has seen the menu code (DEC-057)
        state = judge.ACTIVE if (v.state == judge.MENU_SWITCH and v.pillar == "engine"
                                 and not lead["disables_safety_check"]) else v.state
        found[line_keys[c.path, c.line]] = {
            "line_key": line_keys[c.path, c.line],
            "state": state, "pillar": v.pillar, "category": v.category, "impact_units": v.units,
            "path": c.path, "line": c.line, "line_text": c.text, "quote": lead["quote"],
            "default_evidence": lead["default_evidence"], "menu_evidence": lead["menu_evidence"],
            "is_switch": int(lead["is_switch"]), "safety_check": int(lead["disables_safety_check"]),
            "reason": clean_prose(lead["reason"]), "technical_note": clean_prose(lead["technical_note"]),
            "decided_by": "both", "audit_note": v.note or None, "second_reason": clean_prose(other["reason"]),
            "detector": ", ".join(c.forensic) if c.forensic else None,
            "measurement": " ".join(m for m in (c.forensic or {}).values() if m) or None,
        }
    if checker:
        _third_check(con, found, shown, checker, pool, claims, report)
    _effect_check(con, found, shown, (adapter, reviewer_adapter), pool, claims, report)
    return Audit(repo["slug"], repo, mirror, report, not_shipped, cands, line_keys, shown, found, checked_lines, unclear)


def settle(con, audit: Audit, adapters: tuple[ai.Adapter, ai.Adapter], pool: AIPool, claims: Claims,
           corrections: list | None = None, operator_build: bool = False) -> None:
    """Step 6: menu entries, operator corrections, and which sites are one shortcut."""
    found, report = audit.found, audit.report
    _menu_check(con, audit, adapters, pool, claims)
    _preset_check(con, audit, adapters, pool, claims)
    _apply_overrides(found, audit.cands, audit.line_keys, audit.slug, corrections, operator_build, report)
    # the checklist shows the final result: strongest one among the lines of an entry
    for check, k, state in audit.checked_lines:
        final = found[k]["state"] if k in found else state if state == judge.UNCLEAR else judge.CLEAR
        audit.checks[check] = max(audit.checks.get(check, judge.CLEAR), final, key=judge.BY_WEIGHT.index)
    report.unresolved = len(audit.unclear - found.keys())
    # count shortcuts, not lines
    _group(con, found, adapters, pool, claims)


def store(con, audit: Audit, upstream: str | None = None) -> None:
    """Step 7: findings and score of one build, written at once."""
    _store_audit(con, audit.repo, audit.mirror, audit.texts(), audit.found, audit.checks, upstream, audit.report,
                 audit.not_shipped)


PERF_STATES = (judge.ACTIVE, judge.MENU_SWITCH, judge.OPT_IN, judge.UPPER_LIMIT)
PERF_MESSAGE = 1_500    # characters of the commit message shown


def perf_check(con, audit: Audit, adapters: tuple[ai.Adapter, ai.Adapter], pool: AIPool, claims: Claims) -> None:
    """DEC-066: for each listed shortcut both audits say whether it does less work per frame than the console.
    One question per shortcut, about its first site; the answer holds for all its sites. Information only."""
    found = audit.found
    listed = {k: f for k, f in found.items() if f["state"] in PERF_STATES and k in audit.material}
    groups: dict[str, list[str]] = {}
    for k in sorted(listed, key=lambda k: (listed[k]["path"], listed[k]["line"], k)):
        groups.setdefault(listed[k].get("group_key") or k, []).append(k)
    known = dict(con.execute("SELECT line_key, introduced_sha FROM findings WHERE repo_id=?", (audit.repo["id"],)))
    idents = [_identity(a, ai.load_prompt("hack_perf"), schemas.PERF) for a in adapters]
    items: dict[str, tuple[list[str], str | None, str, list[Item]]] = {}
    for g, ks in groups.items():
        f, m = listed[ks[0]], audit.material[ks[0]]
        sha = known.get(ks[0]) or blame_line(audit.mirror, audit.repo["head_sha"], f["path"], f["line"])
        row = con.execute("SELECT message FROM commits WHERE sha=?", (sha,)).fetchone() if sha else None
        message = ((row["message"] if row else "") or "").strip()[:PERF_MESSAGE]
        claim = _claim(f)
        text = f"{m.prompt}\n{claim}\nCommit message:\n{message or '(not known)'}"
        items[g] = ks, sha, message, [Item(_hash("perf", ident, m.key, claim, message), f["path"], text)
                                      for ident in idents]
    answers, _ = _answers(con, "perf", _ask_perf, SECOND_BATCH,
                          [(a, v[3][n]) for n, a in enumerate(adapters) for v in items.values()], pool, claims)
    for ks, sha, message, pair in items.values():
        a, b = (answers[it.key] for it in pair)
        res = judge.perf(a, b, audit.material[ks[0]].shown, message)
        res |= {"perf_reason": clean_prose(res["perf_reason"]), "perf_sha": sha if res["perf_fps"] else None,
                "perf_from": None}
        for k in ks:
            found[k] |= res


def _claim(f: dict) -> str:
    return (f"Finding: {f['pillar']} {f['category']}\n  code: {f['quote']}\n"
            + (f"  proof that it is on by default: {f['default_evidence']}\n" if f["default_evidence"] else "")
            + f"  first reviewer: {f['reason']}\n  second reviewer: {f['second_reason']}")


def _effect_check(con, found: dict[str, dict], shown: dict[str, Material], adapters: tuple[ai.Adapter, ai.Adapter],
                  pool: AIPool, claims: Claims, report: EvalReport) -> None:
    """Engine findings keep their penalty only if both audits show the effect. The game's own watchdog
    being off is the deviation itself (DEC-017), and a stock default is in effect by definition."""
    idents = [_identity(a, ai.load_prompt("hack_effect"), schemas.EFFECT) for a in adapters]
    items: dict[str, list[Item]] = {}
    for k, f in found.items():
        if f["state"] == judge.ACTIVE and f["pillar"] == "engine" and not f["safety_check"]:
            claim = _claim(f)
            items[k] = [Item(_hash("effect", ident, shown[k].key, claim), f["path"], f"{shown[k].prompt}\n{claim}")
                        for ident in idents]
    answers, _ = _answers(con, "effect", _ask_effect, SECOND_BATCH,
                          [(a, pair[n]) for n, a in enumerate(adapters) for pair in items.values()], pool, claims)
    for k, pair in items.items():
        a, b = (answers[it.key] for it in pair)
        state = judge.effect(a, b, shown[k].shown)
        if state == judge.ACTIVE:
            continue
        report.no_effect_shown += state == judge.POSSIBLE
        doubt = next((x for x in (a, b) if (x["default_proof"] == "wrong" if state == judge.HELD_BACK
                                            else x["effect"] == "not_shown")), None)
        text = ("The quoted default belongs to something else." if state == judge.HELD_BACK else
                "Both audits confirmed the code, but not that it changes something in the game.")
        found[k] |= {"state": state, "audit_note": text + (f" {clean_prose(doubt['reason'])}" if doubt else "")}


def _menu_check(con, audit: Audit, adapters: tuple[ai.Adapter, ai.Adapter], pool: AIPool, claims: Claims) -> None:
    """The blind audits see one place each: they can miss the menu entry of a switch, or name one that changes only
    a part. Here a program collects the mentions in launcher, settings and menu code, once more under the names the
    AIs ask for, and the places where the build itself sets the switches. The game's own watchdog stays P1 (DEC-017)."""
    found, report = audit.found, audit.report
    todo = {k: f for k, f in found.items()
            if f["state"] == judge.ACTIVE and f["pillar"] == "engine" and not f["safety_check"] and k in audit.material}
    if not todo:
        return
    texts = audit.texts()
    search = prefilter.MenuCode(texts)
    switches = {k: prefilter.switch_names(f["line_text"], f["quote"], f["default_evidence"], audit.material[k].shown)
                for k, f in todo.items()}
    sets = prefilter.setters(texts, set().union(*switches.values()))
    set_by = {k: list(dict.fromkeys((p, lo, "\n".join(ls)) for n in sorted(names) for p, lo, ls in sets.get(n, ())))
              for k, names in switches.items()}
    set_by = {k: [(p, lo, t.split("\n")) for p, lo, t in bs] for k, bs in set_by.items()}
    claimed = {k for k, f in todo.items() if f["menu_evidence"]}
    said: dict[str, str] = {}
    idents = [_identity(a, ai.load_prompt("hack_menu"), schemas.MENU) for a in adapters]
    before = [_identity(a, ai.load_prompt("legacy/hack_menu_v1"), schemas.MENU_V1) for a in adapters]  # DEC-064
    needs: dict[str, set[str]] = {k: set() for k in todo}
    asked: dict[str, list[str]] = {k: [] for k in todo}     # the names as the AIs wrote them, with their module
    seen: dict[str, set[tuple[str, int]]] = {k: set() for k in todo}
    shown_code = ""     # an answer may quote the entry from the question next to it
    for look in range(MENU_LOOKS):
        items: dict[str, tuple[str, list[Item]]] = {}
        carry: list[tuple[str, str]] = []
        waiting: dict[str, set[str]] = {}   # nothing new to show in this round: the names wait for the last one
        lookup = (prefilter.Definitions(texts, {n for k in needs for n in [*asked[k], *needs[k]]})
                  if look == MENU_LOOKS - 1 else None)   # DEC-065: a last round, the earlier ones stay as they were
        for k in needs:
            f, m = found[k], audit.material[k]
            own = (f["line_text"], f["quote"], f["default_evidence"])
            if look < 2 or lookup:      # the last round shows the menu code again, next to the code it asked for
                now: set[tuple[str, int]] = set()
                code = search.mentions(needs[k], prefilter.switch_names(*own) | prefilter.names_in(*own[1:]),
                                       prefilter.switch_names(m.shown), seen=now)
                seen[k] |= now
            else:
                code = search.mentions(needs[k], seen=seen[k])
            defs = _menu_defs(lookup, [*asked[k], *sorted(needs[k])], f["path"], seen[k]) if lookup else ""
            if lookup and not defs:
                continue    # the last round has nothing to show that the earlier ones did not
            if look >= 2 and not code:
                waiting[k] = needs[k]
                continue
            more = (f"Possible menu code:\n{code or '  (no mention found)'}"
                    + (f"\nCode of the names asked for:\n{defs}" if defs else "")
                    + (f"\nPlaces that set the switches:\n{_numbered(set_by[k])}" if set_by[k] else "")
                    + (f"\nMenu entry named by a reviewer: {f['menu_evidence']}" if k in claimed else ""))
            text = f"{m.prompt}\n{_claim(f)}\n{more}"
            items[k] = f"{code}\n{defs}", [Item(_hash("menu", ident, m.key, _claim(f), more), f["path"], text)
                                            for ident in idents]
            carry += [(it.key, _hash("menu", old, m.key, _claim(f), more)) for it, old in zip(items[k][1], before)]
        report.menu_carried += _carry_menu_no(con, carry)
        answers, _ = _answers(con, "menu", _ask_menu, SECOND_BATCH,
                              [(a, pair[n]) for n, a in enumerate(adapters) for _, pair in items.values()], pool, claims)
        missing: dict[str, set[str]] = {}
        asked = {k: asked[k] if k in waiting else [] for k in todo}
        shown_code = "\n".join([shown_code, *(code for code, _ in items.values())])
        for k, (_, pair) in items.items():
            a, b = (answers[it.key] for it in pair)
            said[k] = clean_prose(a["reason"])
            if proof := judge.off_at_start(a, b, _plain(set_by[k])):
                found[k] |= {"state": judge.OPT_IN, "default_evidence": proof["default_quote"], "menu_evidence": None,
                             "audit_note": f"The build itself switches this off at the start. {clean_prose(proof['reason'])}"}
            elif proof := judge.menu(a, b, "\n".join((shown_code, audit.material[k].shown, _plain(set_by[k])))):
                found[k] |= {"state": judge.MENU_SWITCH, "menu_evidence": proof["quote"],
                             "audit_note": f"The player can switch this off in a menu. {clean_prose(proof['reason'])}"}
            elif names := {n for x in (a, b) for n in prefilter.names_in(*x["needs"][:5])}:
                missing[k] = names
                asked[k] = list(dict.fromkeys(n for x in (a, b) for n in x["needs"][:5]))
        needs = missing | waiting
    for k in claimed:
        if found[k]["state"] == judge.ACTIVE:
            found[k] |= {"menu_evidence": None, "audit_note":
                         f"An audit named a menu entry. The menu code does not show that it switches this off. {said[k]}"}
    # one switch, one menu entry: it covers every site that depends on the same switch
    entry = {s: f for f in found.values() if f["state"] == judge.MENU_SWITCH
             for s in prefilter.switch_names(f["line_text"], f["quote"])}
    for k, f in todo.items():
        named = {n.split("_", 1)[-1] for n in prefilter.names_in(f["line_text"], f["quote"])}
        if f["state"] == judge.ACTIVE and (same := sorted(named & entry.keys())):
            f |= {"state": judge.MENU_SWITCH, "menu_evidence": entry[same[0]]["menu_evidence"],
                  "audit_note": "The player can switch this off in a menu, as the other code of the same switch shows."}
    report.in_menu = sum(f["state"] == judge.MENU_SWITCH for f in todo.values())


# DEC-069: a data file in a folder or under a name with "preset" in it (presets/Default.ini, launcher_presets.json)
PRESET_FILE = re.compile(r"(?:^|/)[^/]*preset[^/]*(?:/[^/]+)*\.(?:ini|toml|json|cfg|conf|txt|ya?ml)$", re.I)
PRESET_NAMES = ("presets", "load_preset", "apply_preset", "preset_file", "default_preset", "selected_preset")


def _preset_check(con, audit: Audit, adapters: tuple[ai.Adapter, ai.Adapter], pool: AIPool, claims: Claims) -> None:
    """DEC-069: Menu Bias counts what a player gets who changes nothing. A value that only a preset file sets is
    such a default only if both audits quote the code that applies this preset by itself. A program collects the
    places in launcher, settings and menu code that name or load presets; otherwise it is listed as off (0 points)."""
    found, report = audit.found, audit.report
    todo = {k: f for k, f in found.items() if f["state"] == judge.ACTIVE and f["pillar"] == "menu_bias"
            and PRESET_FILE.search(f["path"]) and k in audit.material}
    if not todo:
        return
    search = prefilter.MenuCode(audit.texts())
    idents = [_identity(a, ai.load_prompt("hack_preset"), schemas.PRESET) for a in adapters]
    items: dict[str, tuple[str, list[Item]]] = {}
    for k, f in todo.items():
        m, stem = audit.material[k], Path(f["path"]).stem
        code = search.mentions({stem, Path(f["path"]).name}, set(PRESET_NAMES))
        more = f"Preset file: {f['path']}\nCode that names or loads presets:\n{code or '  (no mention found)'}"
        items[k] = code, [Item(_hash("preset", ident, m.key, _claim(f), more), f["path"], f"{m.prompt}\n{_claim(f)}\n{more}")
                          for ident in idents]
    answers, _ = _answers(con, "preset", _ask_preset, SECOND_BATCH,
                          [(a, pair[n]) for n, a in enumerate(adapters) for _, pair in items.values()], pool, claims)
    for k, (code, pair) in items.items():
        a, b = (answers[it.key] for it in pair)
        if judge.preset(a, b, "\n".join((code, audit.material[k].shown))) == judge.ACTIVE:
            found[k] |= {"audit_note": f"The build applies this preset without a choice of the player. {clean_prose(a['reason'])}"}
            continue
        report.preset_only += 1
        no = next((x for x in (a, b) if x["applied"] == "no"), None)
        found[k] |= {"state": judge.OPT_IN, "audit_note": "Only a preset sets this value, and the code does not show that the "
                     "build applies it without a choice of the player." + (f" {clean_prose(no['reason'])}" if no else "")}


def _menu_defs(lookup: prefilter.Definitions, names: list[str], near: str, seen: set[tuple[str, int]]) -> str:
    """DEC-065: the definitions of the names an AI asked for, in the whole source of the build. The path from a menu
    value to the code of a finding often runs through engine code that no menu file mentions. Places shown before
    in this check are left out, and what is shown now is added to `seen`."""
    out, size = [], 0
    for path, lo, lines in lookup.blocks(names, near):
        span = range(lo, lo + len(lines))
        if all((path, n) in seen for n in span):
            continue
        size += sum(map(len, lines))
        if size > MENU_DEF_CHARS:
            break
        seen.update((path, n) for n in span)
        out.append(f"  {path}:\n" + "\n".join(f"  {n:>6}  {t}" for n, t in zip(span, lines)))
    return "\n".join(out)


def _third_check(con, found: dict[str, dict], shown: dict[str, Material], checker: ai.Adapter, pool: AIPool,
                 claims: Claims, report: EvalReport) -> None:
    """A third AI tries to refute what would cost points. It never adds or raises anything."""
    ident = _identity(checker, ai.load_prompt("hack_check"), schemas.CHECK)
    items = {}
    for k, f in found.items():
        if f["state"] != judge.ACTIVE:
            continue
        claim = _claim(f)
        items[k] = Item(_hash("check", ident, shown[k].key, claim), f["path"], f"{shown[k].prompt}\n{claim}")
    answers, _ = _answers(con, "check", _ask_check, SECOND_BATCH, [(checker, it) for it in items.values()], pool, claims)
    report.checked += len(items)
    for k, it in items.items():
        a = answers[it.key]
        if judge.refuted(a, shown[k].shown):
            report.refuted += 1
            found[k] |= {"state": judge.HELD_BACK, "audit_note": (
                f"Both audits confirmed this. The third check refuted it ({a['ground'].replace('_', ' ')}): "
                f"{clean_prose(a['reason'])} Code: {verify.normalise(a['quote'])}")}


def _line_keys(cands: list[prefilter.Candidate]) -> dict[tuple[str, int], str]:
    """Identity of a finding: file, line text and which of several equal lines (DEC-016)."""
    seen: dict[tuple[str, str], int] = {}
    out = {}
    for c in cands:
        text = verify.normalise(c.text)
        nth = seen[c.path, text] = seen.get((c.path, text), -1) + 1
        out[c.path, c.line] = _hash(c.path, text, str(nth))
    return out


def _apply_overrides(found: dict[str, dict], cands: list[prefilter.Candidate],
                     line_keys: dict[tuple[str, int], str], slug: str, corrections: list | None,
                     operator_build: bool, report: EvalReport) -> None:
    """ANF-26: public operator decisions. They never touch the operator's own build (DEC-041)."""
    for o in corrections if corrections is not None else overrides.load():
        if o.repo not in ("*", slug):
            continue
        if operator_build:
            report.notes.append(f"override ignored, this is the operator's own build: {o.path}: {o.match}")
            continue
        used = False
        for c in cands:
            if not o.applies(slug, c.path, c.text):
                continue
            used = True
            key = line_keys[c.path, c.line]
            old = found.pop(key, None)
            if o.verdict == "not_deviation":
                continue
            category = o.category or (old or {}).get("category") or ("B1" if o.verdict == "menu_bias" else "P5")
            found[key] = {
                "quote": c.text, "default_evidence": None, "menu_evidence": None, "is_switch": 0, "safety_check": 0,
                "technical_note": "", "impact_units": 1, "detector": None, "measurement": None, **(old or {}),
                "path": c.path, "line": c.line, "line_text": c.text,
                "state": judge.ACTIVE, "pillar": "menu_bias" if category in BIAS_IDS else "engine",
                "category": category, "reason": o.reason, "decided_by": "operator",
                "audit_note": None, "second_reason": None,
                **({"impact_units": o.impact_units} if o.impact_units else {}),
            }
        if not used:
            report.notes.append(f"override matches nothing (stale?): {o.path}: {o.match}")


def _group(con, found: dict[str, dict], adapters: tuple[ai.Adapter, ai.Adapter], pool: AIPool, claims: Claims) -> None:
    """Both AIs sort the engine findings into shortcuts; a pair is separate only if both say so."""
    for state in (judge.ACTIVE, judge.MENU_SWITCH, judge.UPPER_LIMIT, judge.POSSIBLE, judge.OPT_IN):
        members = {k: f for k, f in found.items() if f["pillar"] == "engine" and f["state"] == state}
        ids = {f"G{n}": k for n, k in enumerate(sorted(members, key=lambda k: (members[k]["path"], members[k]["line"])))}
        partitions = []
        if len(ids) > 1:
            block = "\n".join(f"[{i}] {f['category']} {f['path']}\n    code: {f['quote']}\n    effect: {f['reason']}"
                              for i, k in ids.items() for f in [members[k]])

            def ask(adapter, items):
                prompt = ai.load_prompt("hack_group") + "\n" + ai.wrap_data(items[0].text)
                for _ in range(2):
                    groups = adapter.ask(prompt, schemas.GROUPS).data["groups"]
                    if sorted(i for g in groups for i in g) == sorted(ids):
                        return {items[0].key: groups}
                raise ai.AIError(f"{adapter.name}: grouping does not list every finding exactly once")

            questions = [(a, Item(_hash("group", _identity(a, ai.load_prompt("hack_group"), schemas.GROUPS), block),
                                  "", block)) for a in adapters]
            answers, _ = _answers(con, "group", ask, 1, questions, pool, claims)
            partitions = [answers[it.key] for _, it in questions]
        merged = judge.merge_groups(list(ids), *partitions)
        for i, k in ids.items():
            found[k]["group_key"] = ids[merged[i]][:16]


COLUMNS = ("state", "pillar", "category", "impact_units", "group_key", "path", "line", "line_text", "quote",
           "default_evidence", "menu_evidence", "is_switch", "safety_check", "reason", "technical_note",
           "decided_by", "audit_note", "second_reason", "detector", "measurement")


def _store_audit(con, repo: sqlite3.Row, mirror: Path, texts: dict[str, str], found: dict[str, dict],
                 checks: dict[str, str], upstream: str | None, report: EvalReport,
                 not_shipped: tuple[str, ...] = ()) -> None:
    """Findings and score belong together: one transaction, or nothing changes."""
    rid, rev = repo["id"], repo["head_sha"]
    inherited: set[str] = set()
    if upstream:
        try:
            inherited = lineage.inherited_shas(con, repo["slug"], upstream)
        except KeyError:
            report.notes.append(f"upstream {upstream} not crawled: inherited code cannot be told apart")
    known = {r["line_key"]: r for r in con.execute(
        "SELECT * FROM findings WHERE repo_id=? AND state NOT IN ('fixed', 'withdrawn')", (rid,))}
    # git work first: the database lock is only taken for the writes below
    blamed = {k: blame_line(mirror, rev, f["path"], f["line"]) for k, f in found.items() if k not in known}
    gone = {k: r for k, r in known.items() if k not in found}
    fixed = {k for k, r in gone.items() if _is_fix(r, known, found, texts, not_shipped)}
    try:
        for k, f in found.items():
            values = [f.get(c) for c in COLUMNS]
            if k in known:
                con.execute(f"UPDATE findings SET {', '.join(c + '=?' for c in COLUMNS)}, seen_sha=? WHERE id=?",
                            (*values, rev, known[k]["id"]))
            else:
                con.execute(
                    f"INSERT INTO findings(repo_id, line_key, {', '.join(COLUMNS)}, introduced_sha, inherited, seen_sha) "
                    f"VALUES ({','.join('?' * (len(COLUMNS) + 5))})",
                    (rid, k, *values, blamed[k], int(blamed[k] in inherited), rev))
                report.findings_new += 1
        for k, r in gone.items():
            con.execute("UPDATE findings SET state=?, removed_sha=? WHERE id=?",
                        ("fixed" if k in fixed else "withdrawn", rev if k in fixed else None, r["id"]))
        report.findings_fixed = len(fixed)
        con.execute("DELETE FROM perf WHERE repo_id=?", (rid,))
        con.executemany("INSERT INTO perf(repo_id, line_key, verdict, how, quote, reason, fps_quote, fps_sha, from_build) "
                        "VALUES (?,?,?,?,?,?,?,?,?)",
                        [(rid, k, f["perf"], f["perf_how"], f["perf_quote"], f["perf_reason"], f["perf_fps"],
                          f["perf_sha"], f.get("perf_from")) for k, f in found.items() if f.get("perf")])
        rows = con.execute("SELECT * FROM findings WHERE repo_id=? AND state != 'withdrawn'", (rid,)).fetchall()
        res = compute_fidelity([finding_to_deviation(r) for r in rows])
        con.execute(
            """INSERT INTO scores(repo_id, at, fidelity_score, grade, menu_bias, active_deviations,
                   own_deviations, inherited_deviations, fixed_deviations, head_sha, unresolved, checks)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (rid, datetime.now(timezone.utc).isoformat(timespec="microseconds"), res.fidelity_score, res.grade,
             res.menu_bias, res.active_deviations, res.own_deviations, res.inherited_deviations,
             res.fixed_deviations, rev, report.unresolved, json.dumps(checks, sort_keys=True)))
        con.execute("UPDATE repos SET needs_full_scan=0 WHERE id=?", (rid,))  # ANF-45: complete tree scanned
        con.commit()
    except BaseException:
        con.rollback()
        raise
    report.confirmed_sites = sum(f["state"] == judge.ACTIVE and f["pillar"] == "engine" for f in found.values())
    report.held_back = sum(f["state"] == judge.HELD_BACK for f in found.values())
    report.fidelity_score, report.grade, report.menu_bias = res.fidelity_score, res.grade, res.menu_bias
    report.active_deviations = res.active_deviations


def _is_fix(old, known: dict, found: dict[str, dict], texts: dict[str, str],
            not_shipped: tuple[str, ...] = ()) -> bool:
    """ANF-08: a fix is credited only if a confirmed shortcut is really gone. A moved file, a new
    verdict, an override, an edited line, a folder left out of the audit or one of several sites is no fix."""
    if old["path"].startswith(not_shipped):
        return False
    if old["state"] != judge.ACTIVE or any(old["line_text"] in t for t in texts.values()):
        return False
    if any(r["group_key"] == old["group_key"] and k in found for k, r in known.items() if old["group_key"]):
        return False
    return not any(f["category"] == old["category"] for k, f in found.items() if k not in known)


def finding_to_deviation(row) -> Deviation:
    """One findings row as input of the pure scoring function (used by evaluate and export)."""
    return Deviation(category=row["category"], pillar=row["pillar"], impact_units=row["impact_units"],
                     state=row["state"], inherited=bool(row["inherited"]), group=row["group_key"])


def blame_line(mirror: Path, rev: str, path: str, line: int) -> str | None:
    out = gitrepo.git(mirror, "blame", "--porcelain", "-L", f"{line},{line}", rev, "--", path, check=False)
    first = out.split(" ", 1)[0] if out else ""
    return first if re.fullmatch(r"[0-9a-f]{40}", first) else None


# ---------------------------------------------------------------- what the project says about itself

def _sources(con, repo_id: int) -> tuple[dict[str, str], str]:
    """Latest version of every document + recent commit messages, as id -> text."""
    src: dict[str, str] = {}
    parts = []
    docs = con.execute(
        """SELECT d.* FROM documents d
           JOIN (SELECT kind, ref, MAX(id) AS id FROM documents WHERE repo_id=? GROUP BY kind, ref) l
             ON l.id = d.id
           ORDER BY CASE d.kind WHEN 'readme' THEN 0 WHEN 'release' THEN 1 ELSE 2 END,
                    d.created_at DESC""", (repo_id,)).fetchall()
    budget = PROMPT_CHARS
    for d in docs:
        body = (d["title"] + "\n" if d["title"] else "") + (d["body"] or "")
        body = body[:DOC_CHARS]
        sid = f"D{d['id']}"
        block = f"[{sid}] {d['kind']} {d['ref']} {d['created_at'] or ''}\n{body}"
        if len(block) > budget:
            break
        budget -= len(block)
        src[sid] = body
        parts.append(block)
    msgs = con.execute(
        """SELECT sha, authored_at, message FROM repo_commits JOIN commits USING(sha)
           WHERE repo_id=? AND patch_id != '' ORDER BY authored_at DESC LIMIT ?""",
        (repo_id, COMMIT_MESSAGES)).fetchall()
    lines = []
    for m in msgs:
        sid = f"C{m['sha'][:8]}"
        text = (m["message"] or "").strip()[:500]
        src[sid] = text
        lines.append(f"[{sid}] {m['authored_at'][:10]} {text}")
    block = "Recent commit messages (newest first):\n" + "\n".join(lines)
    parts.append(block[:max(budget, 2000)])
    return src, "\n\n".join(parts)


def _checked(items: list[dict], src: dict[str, str], report: EvalReport) -> list[dict]:
    ok = []
    for it in items:
        if verify.quote_in(it.get("quote"), src.get(it.get("source", ""))):
            ok.append(it)
        else:
            report.quotes_rejected += 1
    return ok


def _has_number(quote: str, value: float) -> bool:
    return re.search(rf"(?<![\d.]){re.escape(format(value, 'g'))}(?!\d)", quote) is not None


def evaluate_report(con, repo: sqlite3.Row, adapter: ai.Adapter, report: EvalReport,
                    force: bool = False, pool: AIPool | None = None) -> dict:
    """Quoted statements from README, releases and commits: targets, engineering notes, known issues,
    FPS. Information only, never part of the score."""
    src, data = _sources(con, repo["id"])
    prompt = ai.load_prompt("repo_report")
    input_hash = _hash(_identity(adapter, prompt, schemas.REPO_REPORT), data)
    last = con.execute("SELECT * FROM evaluations WHERE repo_id=? ORDER BY id DESC LIMIT 1",
                       (repo["id"],)).fetchone()
    if last and last["input_hash"] == input_hash and not force:
        report.report_eval = "unchanged"
        return json.loads(last["result"])
    ask = (prompt + "\n\n" + ai.wrap_data(data), schemas.REPO_REPORT)
    d = (pool.submit(adapter, adapter.ask, *ask).result() if pool else adapter.ask(*ask)).data
    prose = lambda items: [{**x, "detail": clean_prose(x["detail"])} for x in _checked(items, src, report)]
    result = {
        "fair_play": prose(d["fair_play"]),
        "gpu": None,
        "platforms": [],
        "visual_issues": prose(d["visual_issues"]),
        # the quoted text must contain the number itself
        "fps_reports": [f for f in _checked(d["fps_reports"], src, report) if _has_number(f["quote"], f["fps"])],
        "injection_attempt": d["injection_attempt"],
    }
    g = d["gpu"]
    if g["value"] != "unknown" and _checked([{"source": g["source"] or "", "quote": g["quote"]}], src, report):
        result["gpu"] = g["value"]
    by_os: dict[str, dict] = {}
    for pl in _checked(d["platforms"], src, report):
        cur = by_os.get(pl["os"])
        if cur is None or (pl["native"] and not cur["native"]):
            by_os[pl["os"]] = pl
    result["platforms"] = list(by_os.values())
    con.execute(
        "INSERT INTO evaluations(repo_id, at, input_hash, adapter, result) VALUES (?,?,?,?,?)",
        (repo["id"], now(), input_hash, adapter.name, json.dumps(result)),
    )
    con.commit()
    report.report_eval = "evaluated"
    return result


def source_url(con, repo, sid: str, commit_url_fn=None) -> str | None:
    if sid.startswith("D"):
        r = con.execute("SELECT url FROM documents WHERE id=?", (int(sid[1:]),)).fetchone()
        return r["url"] if r else None
    if sid.startswith("C"):
        r = con.execute("SELECT sha FROM repo_commits WHERE repo_id=? AND sha LIKE ?",
                        (repo["id"], sid[1:] + "%")).fetchone()
        if not r:
            return None
        if commit_url_fn:
            return commit_url_fn(r["sha"])
        return f"https://github.com/{repo['slug']}/commit/{r['sha']}"
    return None
