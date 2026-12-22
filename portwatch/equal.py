"""Equal treatment (DEC-055, DEC-056): the same code must not cost one build points and another one none.

The audits of each build are blind, so two answers about the same code can differ by chance. After all
builds are audited, a line that counts in one build is looked up in the others: same text (without the
project's own prefix) in the same function, else the place where the same switch is read. Where it does
not count, both AIs see the finding together with the code of that build and decide once more. If the
finding does not hold for such equal code, the build where it counts is asked again too.
Then the lowest filing counts for all of them, and what is one shortcut in one build is one in all.
"""
from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field

from . import ai, evaluate, gitrepo, judge, prefilter, schemas
from .parallel import AIPool, Claims

_FN = re.compile(r"\bfn\s+(\w+)")
_PROJECT = re.compile(r"\b(?:[A-Z][A-Z0-9]*_(?=[A-Z0-9_]+\b)|[a-z][a-z0-9]*_(?=[a-z]+::))")
_GENERIC = {"install", "new", "init", "run", "start", "apply", "default", "load", "main"}  # say nothing without the file
Place = tuple[str, str]     # line text without the project prefix, function (or file name)
SETTLED = {judge.ACTIVE, judge.MENU_SWITCH, judge.UPPER_LIMIT}  # counted, or 0 points for a reason of its own
LOOKS = 2                   # further rounds with the code that was missing


def neutral(line: str) -> str:
    """`LARP_X` and `VCRR_X` are the same switch."""
    return " ".join(_PROJECT.sub("", line).split())


def place(lines: list[str], path: str, line: int) -> Place:
    text = lines[line - 1]
    indent = len(text) - len(text.lstrip())
    file = scope = path.rsplit("/", 1)[-1]
    if own := _FN.search(text):
        scope = own.group(1)
    elif indent:
        for ln in lines[max(0, line - 400):line - 1][::-1]:
            if (m := _FN.search(ln)) and len(ln) - len(ln.lstrip()) < indent and not prefilter.COMMENT_LINE.search(ln):
                scope = m.group(1)
                break
    return neutral(text), f"{file}:{scope}" if scope in _GENERIC else scope


def _places(texts: dict[str, str], wanted: set[Place]) -> dict[Place, list[tuple[str, int]]]:
    """Where the wanted lines are in one build."""
    out: dict[Place, list[tuple[str, int]]] = {}
    text_of, scopes = {t for t, _ in wanted}, {s for _, s in wanted}
    for path, text in sorted(texts.items()):
        if path.lower().endswith(prefilter.SHADER_EXT) and path.rsplit("/", 1)[-1] not in scopes:
            continue
        lines = prefilter.lines_of(text)
        for no, ln in enumerate(lines, 1):
            if ln.strip() and neutral(ln) in text_of and (p := place(lines, path, no)) in wanted:
                out.setdefault(p, []).append((path, no))
    return out


def _counts(f: dict) -> bool:
    return f["state"] == judge.ACTIVE and f["pillar"] == "engine" and f["decided_by"] == "both"


def _switches(f: dict) -> set[str]:
    return prefilter.switch_names(f["line_text"], f["quote"])


def _ask(adapter: ai.Adapter, items: list[evaluate.Item]) -> dict[str, object]:
    return evaluate._ask_items("hack_equal", schemas.EQUAL, adapter, items)


@dataclass
class _Question:
    audit: evaluate.Audit
    key: str                    # line key in this build
    cand: prefilter.Candidate
    material: evaluate.Material
    place: Place                # of the finding in the build where it counts
    finding: dict
    counter: str = ""           # why it does not hold in a build with the same line
    answers: tuple[dict, ...] = ()
    looked_up: set[str] = field(default_factory=set)

    def text(self) -> str:
        f = self.finding
        return (f"Finding: {f['category']}\n  code: {f['quote']}\n"
                + (f"  default there: {f['default_evidence']}\n" if f["default_evidence"] else "")
                + f"  reason: {f['reason']}" + (f"\n  objection: {self.counter}" if self.counter else ""))

    def views(self) -> list[str]:
        return [judge.equal_answer(x, self.material.shown, bool(self.finding["is_switch"])) for x in self.answers]


def _decide(con, asked: list[_Question], adapters, pool: AIPool, claims: Claims) -> None:
    """Both AIs answer every question; what stays open is asked again with the code they name as missing."""
    idents = [evaluate._identity(x, ai.load_prompt("hack_equal"), schemas.EQUAL) for x in adapters]
    for a in {id(q.audit): q.audit for q in asked}.values():    # a list of defaults or a launcher can decide the default
        mine = {id(q): _switches(q.finding) | prefilter.switch_names(q.cand.text) for q in asked if q.audit is a}
        if names := set().union(*mine.values()):
            sets = prefilter.setters(a.texts(), names)
            for q in asked:
                if q.audit is a:
                    q.material = evaluate.extended(q.material, [b for n in sorted(mine[id(q)]) for b in sets.get(n, ())])
    todo = asked
    for look in range(LOOKS + 1):
        items = [[evaluate.Item(evaluate._hash("equal", i, q.material.key, q.text()), q.cand.path,
                                f"{q.material.prompt}\n{q.text()}") for i in idents] for q in todo]
        answers, _ = evaluate._answers(con, "equal", _ask, evaluate.SECOND_BATCH,
                                       [(adapters[n], pair[n]) for n in (0, 1) for pair in items], pool, claims)
        for q, pair in zip(todo, items):
            q.answers = tuple(answers[it.key] for it in pair)
        if look == LOOKS:
            return
        again = []
        for a in {id(q.audit): q.audit for q in todo}.values():
            missing = [(q, names) for q in todo if q.audit is a and "unclear" in q.views()
                       and (names := sorted({n.strip() for x in q.answers for n in x["needs"][:5] if n.strip()} - q.looked_up))]
            if not missing:
                continue
            lookup = prefilter.Definitions(a.texts(), {n for _, names in missing for n in names}, prefilter.WHOLE_LINES)
            for q, names in missing:
                q.looked_up.update(names)
                more = evaluate.extended(q.material, lookup.blocks(names[:evaluate.MAX_NEEDS], q.cand.path))
                if more is not q.material:
                    q.material = more
                    again.append(q)
        if not again:
            return
        todo = again


def run(con, audits: Iterable[evaluate.Audit], adapters: tuple[ai.Adapter, ai.Adapter], checker: ai.Adapter | None,
        pool: AIPool, claims: Claims) -> int:
    """Changes `found` of the audits; returns how many lines were compared."""
    audits = sorted(audits, key=lambda a: a.slug)
    counted: dict[Place, tuple[evaluate.Audit, dict]] = {}
    for a in audits:
        mine = sorted((f for f in a.found.values() if _counts(f)), key=lambda f: (f["path"], f["line"]))
        texts = a.texts() if mine else {}
        for f in mine:
            counted.setdefault(place(prefilter.lines_of(texts[f["path"]]), f["path"], f["line"]), (a, f))
    if len(audits) < 2 or not counted:
        return 0

    # which builds have the same line or the same switch, without counting it?
    where: list[dict[Place, list[tuple[str, int]]]] = []
    asked: list[_Question] = []
    for a in audits:
        texts = a.texts()
        here = _places(texts, set(counted))
        where.append(here)
        settled = {s for f in a.found.values() if f["state"] in SETTLED for s in _switches(f)}
        reads = {s: (c.path, c.line) for c in a.cands if c.switch and not prefilter.is_list_entry(c.text)
                 for s in prefilter.switch_names(c.text)}
        todo: dict[tuple[str, int], Place] = {}
        for p, (_, f) in counted.items():
            names = _switches(f)
            if names & settled:
                continue
            if spots := here.get(p):
                states = {x["state"] for s in spots if (x := a.found.get(a.line_keys.get(s)))}
                if not states & SETTLED:
                    todo.setdefault(min(spots, key=lambda s: (s not in a.line_keys, s)), p)
            else:
                for s in sorted(names & reads.keys())[:1]:
                    todo.setdefault(reads[s], p)
        cands = [prefilter.Candidate(path, no, prefilter.lines_of(texts[path])[no - 1].strip()[:prefilter.MAX_LINE], [])
                 for path, no in todo]
        index = prefilter.NameIndex(texts, [(c.path, c.line) for c in cands
                                            if a.line_keys.get((c.path, c.line)) not in a.material])
        names = [counted[p][0].names.get(counted[p][1]["line_key"], ()) for p in todo.values()]
        lookup = prefilter.Definitions(texts, {n for ns in names for n in ns})
        for p, c, ns in zip(todo.values(), cands, names):
            a.add_line(c)
            key = a.line_keys[c.path, c.line]
            m = a.material.get(key) or evaluate._material(texts, c, index)
            # with the code that settled it in the other build
            asked.append(_Question(a, key, c, evaluate.extended(m, lookup.blocks(list(ns), c.path)), p, counted[p][1]))
    _decide(con, asked, adapters, pool, claims)

    wrong: dict[Place, str] = {}
    counter: dict[Place, str] = {}
    added: dict[int, dict[str, dict]] = {}
    for q in asked:
        a, f, c = q.audit, q.finding, q.cand
        one, two = q.answers
        result = judge.equal(*q.views())
        a.report.compared += 1
        a.material[q.key] = q.material
        same_line = any((c.path, c.line) in h.get(q.place, ()) for b, h in zip(audits, where) if b is a)
        if result == "wrong" and same_line:
            wrong[q.place] = evaluate.clean_prose(one["reason"])
        elif result in ("differs", "wrong") and same_line:
            counter.setdefault(q.place, evaluate.clean_prose(one["reason"]))
        new = {**f, "line_key": q.key, "path": c.path, "line": c.line, "line_text": c.text, "menu_evidence": None,
               "reason": evaluate.clean_prose(one["reason"]), "second_reason": evaluate.clean_prose(two["reason"]),
               "technical_note": "", "detector": None, "measurement": None}
        if result == judge.ACTIVE:
            a.report.equal_added += 1
            a.found[q.key] = {**new, "quote": one["quote"], "default_evidence": one["default_evidence"],
                              "audit_note": "The same code counts in another port. Asked again, both audits confirmed it here."}
            added.setdefault(id(a), {})[q.key] = a.found[q.key]
        elif result == judge.HELD_BACK and q.key not in a.found:
            a.found[q.key] = {**new, "quote": c.text, "default_evidence": None, "state": judge.HELD_BACK, "audit_note": (
                "The same code counts in another port. Asked again, the audits do not agree that it "
                f"applies here (first audit: {one['result']}, second audit: {two['result']}).")}

    def counted_here(a, here, p):
        return [f for s in here.get(p, ()) if (f := a.found.get(a.line_keys.get(s))) and _counts(f)]

    def take_back(a, f, note):
        f |= {"state": judge.HELD_BACK, "audit_note": note}
        added.get(id(a), {}).pop(f["line_key"], None)

    # the other direction: if a finding does not hold for the same line of one build, ask again where it counts
    back = [_Question(a, f["line_key"], prefilter.Candidate(f["path"], f["line"], f["line_text"], []),
                      a.material[f["line_key"]], p, f, counter=counter[p])
            for a, here in zip(audits, where) for p in counter if p not in wrong for f in counted_here(a, here, p)
            if f["line_key"] in a.material]
    _decide(con, back, adapters, pool, claims)
    for q in back:
        q.audit.report.compared += 1
        if judge.equal(*q.views()) in ("differs", "wrong"):
            take_back(q.audit, q.finding, "Asked again after a comparison with another port, both audits found that this "
                                          f"does not hold. {evaluate.clean_prose(q.answers[0]['reason'])}")
    for a, here in zip(audits, where):
        for p, why in wrong.items():
            for f in counted_here(a, here, p):
                take_back(a, f, f"Compared with the same code in another port, both audits found that this does not hold. {why}")
    if checker:
        for a in audits:
            if new := added.get(id(a)):
                evaluate._third_check(con, new, a.material, checker, pool, claims, a.report)

    # one filing for one code or switch: the lowest category and the lowest units count everywhere
    level: dict[object, list[dict]] = {}
    for a, here in zip(audits, where):
        for p in here:
            level.setdefault(p, []).extend(counted_here(a, here, p))
        for f in a.found.values():
            for s in _switches(f) if _counts(f) else ():
                level.setdefault(s, []).append(f)
    changed = True
    while changed:      # a line can share its text with one build and its switch with another
        changed = False
        for _, fs in sorted(level.items(), key=lambda x: str(x[0])):
            if len({(f["category"], f["impact_units"]) for f in fs}) > 1:
                changed = True
                category, units = max(f["category"] for f in fs), min(f["impact_units"] for f in fs)
                for f in fs:
                    if (f["category"], f["impact_units"]) != (category, units):
                        f |= {"category": category, "impact_units": units, "audit_note":
                              f"The same code is filed lower in another port. The lower filing ({category}) counts."}
    return len(asked) + len(back)


def perf(audits: Iterable[evaluate.Audit], has=None) -> int:
    """DEC-066: the same code gets the same answer about saved work in every build. If both audits prove a saving
    for a line in one build, it holds for the same line in another build whose source contains the quoted code
    too. If both audits prove a saving in one build and both prove none in another, it stays open everywhere.
    A shortcut is one answer: the result covers all its sites. `has(audit, quote)` looks in the source of a build.
    Returns how many sites changed."""
    has = has or (lambda a, q: gitrepo.contains(a.mirror, a.repo["head_sha"], q))
    seen: dict[tuple[str, str], bool] = {}
    flat = lambda t: " ".join((t or "").split())
    audits = sorted(audits, key=lambda a: a.slug)
    sites: dict[str, list[tuple[evaluate.Audit, str]]] = {}
    for a in audits:
        for k, f in sorted(a.found.items()):
            if f.get("perf"):
                sites.setdefault(flat(f["line_text"]), []).append((a, k))

    def members(a: evaluate.Audit, k: str) -> list[str]:
        g = a.found[k].get("group_key")
        return [m for m, f in a.found.items() if f.get("perf") and g and f.get("group_key") == g] or [k]

    changed, locked = 0, set()
    for xs in sites.values():
        if {a.found[k]["perf"] for a, k in xs} >= {judge.SAVES_WORK, judge.NO_SAVING}:
            for a, k in xs:
                for m in members(a, k):
                    locked.add((a.slug, m))
                    if a.found[m]["perf"] != judge.NOT_SHOWN:
                        changed += 1
                        a.found[m] |= {"perf": judge.NOT_SHOWN, "perf_how": "none", "perf_quote": "", "perf_reason": "",
                                       "perf_fps": "", "perf_sha": None, "perf_from": None}
    more = True
    while more:     # a shortcut that took a proof can pass it on through its other lines
        more = False
        for xs in sites.values():
            proofs = [(a, k) for a, k in xs if a.found[k]["perf"] == judge.SAVES_WORK and (a.slug, k) not in locked]
            if not proofs:
                continue
            proofs.sort(key=lambda p: (bool(p[0].found[p[1]]["perf_from"]), p[0].slug))
            for a, k in xs:
                if a.found[k]["perf"] != judge.NOT_SHOWN or (a.slug, k) in locked:
                    continue
                for src_a, src_k in proofs:     # the first proof whose quoted code this build contains too
                    quote = src_a.found[src_k]["perf_quote"]
                    if (a.slug, quote) not in seen:
                        seen[a.slug, quote] = "\n" not in quote.strip() and has(a, quote)
                    if seen[a.slug, quote]:
                        break
                else:
                    continue
                src = src_a.found[src_k]
                origin = src["perf_from"] or src_a.slug
                for m in members(a, k):
                    if a.found[m]["perf"] == judge.SAVES_WORK or (a.slug, m) in locked:
                        continue
                    changed += 1
                    more = True
                    a.found[m] |= {"perf": judge.SAVES_WORK, "perf_how": src["perf_how"], "perf_quote": quote,
                                   "perf_reason": src["perf_reason"], "perf_fps": "", "perf_sha": None,
                                   "perf_from": None if origin == a.slug else origin}
    return changed


def regroup(audits: Iterable[evaluate.Audit]) -> int:
    """Sites that are one shortcut in one build are one in every build; returns how many groups fell away."""
    marks: list[tuple[evaluate.Audit, dict[str, set]]] = []
    known: list[set] = []       # what belongs together, as places and switches
    for a in sorted(audits, key=lambda a: a.slug):
        mine = {k: f for k, f in a.found.items() if f["state"] == judge.ACTIVE and f["pillar"] == "engine"}
        texts = a.texts() if mine else {}
        here = {k: {place(prefilter.lines_of(texts[f["path"]]), f["path"], f["line"])} | _switches(f)
                for k, f in mine.items()}
        marks.append((a, here))
        groups: dict[str, set] = {}
        for k, m in here.items():
            groups.setdefault(mine[k]["group_key"], set()).update(m)
        known += groups.values()
    fewer = 0
    for a, here in marks:
        ids = sorted(here, key=lambda k: (a.found[k]["path"], a.found[k]["line"]))
        before = {a.found[k]["group_key"] for k in ids}
        own = [[k for k in ids if a.found[k]["group_key"] == g] for g in before]
        root = judge.merge_groups(ids, own, [[k for k in ids if here[k] & g] for g in known])
        for k in ids:
            a.found[k]["group_key"] = root[k][:16]
        fewer += len(before) - len({root[k] for k in ids})
    return fewer
