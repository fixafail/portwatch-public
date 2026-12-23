"""Turns the answers of two AIs that worked blind into one verdict (DEC-040). Pure functions, no I/O.

Nothing is published as a deviation unless both AIs, asked the same question without knowing each
other's answer, reach the same result and prove it with verbatim quotes from the source.
Every doubt is resolved in favour of the build: a third AI then tries to refute each result that
would cost points.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from . import verify
from .score import BIAS_IDS, CATEGORY_IDS

# state of one AI answer / of the combined verdict
CLEAR = "clear"              # no deviation
ACTIVE = "active"            # deviation (or stock default) in effect without the player doing anything
OPT_IN = "opt_in"            # off by default: 0 points
MENU_SWITCH = "menu_switch"  # on by default, but the player can switch it off in a menu: 0 points
UPPER_LIMIT = "upper_limit"  # caps a quality level, not shown to be below Series X: 0 points (DEC-049)
POSSIBLE = "possible"        # confirmed code, but not shown to change anything in the game: 0 points (DEC-054)
UNPROVEN = "unproven"        # claimed, but a required quote is missing or not in the source
UNCLEAR = "unclear"
HELD_BACK = "held_back"      # the two AIs do not agree: 0 points, shown with both answers
CLAIMS = {ACTIVE, OPT_IN, MENU_SWITCH, UPPER_LIMIT}
UNSETTLED = {UNCLEAR, HELD_BACK}
BY_WEIGHT = (CLEAR, UNCLEAR, HELD_BACK, OPT_IN, POSSIBLE, UPPER_LIMIT, MENU_SWITCH, ACTIVE)  # what a checklist entry reports


@dataclass(frozen=True)
class Opinion:
    state: str
    pillar: str | None = None       # engine | menu_bias
    category: str | None = None     # P1..P5 | B1..B5
    units: int = 1
    why: str = ""                   # set by the checks below when a claim was not accepted


@dataclass(frozen=True)
class Verdict:
    state: str                      # CLEAR | ACTIVE | OPT_IN | MENU_SWITCH | UPPER_LIMIT | HELD_BACK | UNCLEAR
    pillar: str | None = None
    category: str | None = None
    units: int = 1
    note: str = ""                  # shown publicly: where the two answers differ


def opinion(answer: dict, window: str, shown: str) -> Opinion:
    """Check one AI answer. `window` is the code around the line, `shown` everything the AI saw."""
    verdict, category = answer["verdict"], answer["category"]
    is_switch, default_on = bool(answer["is_switch"]), answer["switch_default_on"]
    if answer["disables_safety_check"] and verdict != "unclear" and default_on is not False:
        verdict, category = "deviation", "P1"  # DEC-017: the game's own watchdog off is always P1
    if verdict == "not_deviation":
        return Opinion(CLEAR)
    pillar = "engine" if category in CATEGORY_IDS else "menu_bias" if category in BIAS_IDS else None
    if verdict == "unclear" or pillar is None:
        return Opinion(UNCLEAR)
    if pillar != {"deviation": "engine", "menu_bias": "menu_bias"}[verdict]:
        return Opinion(UNPROVEN, why="verdict and category contradict each other")
    units = answer["impact_units"]
    if not verify.code_quote_in(answer["quote"], window):
        return Opinion(UNPROVEN, pillar, category, units, "quote not found in the shown code")
    if is_switch or pillar == "menu_bias":
        if default_on is None:
            return Opinion(UNPROVEN, pillar, category, units, "default state not known")
        if not verify.code_quote_in(answer["default_evidence"], shown):
            return Opinion(UNPROVEN, pillar, category, units, "no code quote proves the default state")
        if not default_on:
            return Opinion(OPT_IN, pillar, category, units)
    if category == "P3" and answer["upper_limit"] and not answer["disables_safety_check"]:
        return Opinion(UPPER_LIMIT, pillar, category, units)
    if pillar == "engine" and is_switch and answer["menu_switch"]:
        if verify.code_quote_in(answer["menu_evidence"], shown):
            return Opinion(MENU_SWITCH, pillar, category, units)
        return Opinion(UNPROVEN, pillar, category, units, "no code quote proves the menu entry")
    return Opinion(ACTIVE, pillar, category, units)


def combine(a: Opinion, b: Opinion) -> Verdict:
    """Same pillar and same effect: confirmed. Anything else costs the build nothing."""
    if a.state in CLAIMS and b.state in CLAIMS and a.pillar == b.pillar:
        states = {a.state, b.state}
        if len(states) == 1 or OPT_IN not in states:
            # confirmed; if only one audit sees a reason for 0 points, that reason applies
            state = next(s for s in (MENU_SWITCH, UPPER_LIMIT, ACTIVE, OPT_IN) if s in states)
            if a.category == b.category:
                return Verdict(state, a.pillar, a.category, min(a.units, b.units))
            if a.pillar == "engine":  # confirmed, but filed differently: the cheaper category counts
                cat = max(a.category, b.category)
                return Verdict(state, a.pillar, cat, min(a.units, b.units),
                               f"Filed as {a.category} and {b.category}. The lower penalty ({cat}) counts.")
    first = next((o for o in (a, b) if o.state in CLAIMS | {UNPROVEN} and o.category), None)
    if first is None:
        return Verdict(CLEAR if a.state == b.state == CLEAR else UNCLEAR)
    if not {a.state, b.state} & CLAIMS and CLEAR in (a.state, b.state):
        return Verdict(UNCLEAR)  # one side sees nothing, the other could not prove its claim
    text = lambda o: o.state.replace("_", "-") + (f" {o.category}" if o.category else "") + (f" ({o.why})" if o.why else "")
    return Verdict(HELD_BACK, first.pillar, first.category, first.units,
                   f"First audit: {text(a)}. Second audit: {text(b)}.")


def refuted(answer: dict, shown: str) -> bool:
    """Third check (DEC-047): it can only clear a finding, and only with a quote from the shown code."""
    return bool(answer["refuted"] and answer["ground"] and verify.code_quote_in(answer["quote"], shown))


def effect(a: dict, b: dict, shown: str) -> str:
    """DEC-054: a confirmed finding costs points only if both audits show its effect with a quote and
    neither finds that the proof of the default belongs to something else."""
    if "wrong" in (a["default_proof"], b["default_proof"]):
        return HELD_BACK
    ok = all(x["effect"] == "shown" and verify.code_quote_in(x["quote"], shown) for x in (a, b))
    return ACTIVE if ok else POSSIBLE


SAVES_WORK, NO_SAVING, NOT_SHOWN = "saves_work", "no_saving", "not_shown"
_FPS_NUMBER = re.compile(r"\d[\d.,]*\s*(?:%|fps\b|ms\b|frames?\b)|\bfps\s*[:=]?\s*[+-]?\d", re.I)


def perf(a: dict, b: dict, shown: str, message: str) -> dict:
    """DEC-066: whether a shortcut does less work per frame than the console. It is information, it never
    changes points. Both audits have to agree and quote the code; otherwise it is not shown. A measured
    number counts only as a verbatim part of the commit message that contains a frame rate or frame time."""
    quoted = all(verify.code_quote_in(x["quote"], shown) for x in (a, b))
    if {a["saves_work"], b["saves_work"]} == {"yes"} and quoted:
        verdict = SAVES_WORK
    elif {a["saves_work"], b["saves_work"]} == {"no"} and quoted:
        verdict = NO_SAVING
    else:
        verdict = NOT_SHOWN
    flat = " ".join((message or "").split())
    fps = next((q for x in (a, b) if (q := " ".join(x["fps_quote"].split())) and q in flat
                and _FPS_NUMBER.search(q)), "") if verdict == SAVES_WORK else ""
    how = a["how"] if verdict == SAVES_WORK and a["how"] == b["how"] else "other" if verdict == SAVES_WORK else "none"
    return {"perf": verdict, "perf_how": how, "perf_quote": a["quote"] if verdict != NOT_SHOWN else "",
            "perf_reason": a["reason"] if verdict != NOT_SHOWN else "", "perf_fps": fps}


def preset(a: dict, b: dict, shown: str) -> str:
    """DEC-069: a Menu Bias value that only a preset file sets is a stock default only if both audits quote the
    code that applies this preset without a choice of the player. Everything else is listed like a switch
    that is off (0 points)."""
    quoted = all(verify.code_quote_in(x["quote"], shown) for x in (a, b))
    return ACTIVE if {a["applied"], b["applied"]} == {"yes"} and quoted else OPT_IN


def equal_answer(x: dict, shown: str, is_switch: bool) -> str:
    """An answer without a quote is no answer; for a switch the default of this build must be proven as well."""
    if x["result"] == "unclear" or not verify.code_quote_in(x["quote"], shown):
        return "unclear"
    if x["result"] == "applies" and is_switch and not verify.code_quote_in(x["default_evidence"], shown):
        return "unclear"
    return x["result"]


def equal(a: str, b: str) -> str:
    """DEC-055: a finding of another build, asked for the same code of this one. It needs both to add
    points, and both to take the finding back."""
    results = {a, b}
    if results == {"applies"}:
        return ACTIVE
    if results == {"wrong"}:
        return "wrong"
    if results <= {"differs", "wrong"}:
        return "differs"
    return HELD_BACK if "applies" in results else CLEAR


def menu(a: dict, b: dict, code: str) -> dict | None:
    """DEC-056: the answer that proves a menu entry which switches a counted effect off. One proof is
    enough: doubt never costs points. DEC-063: the label of an entry is a claim of the build, so the proof
    also quotes the code that reads the chosen value, and that is a different place than the entry."""
    same = lambda x: verify.code_quote_in(x["path_quote"], x["quote"]) or verify.code_quote_in(x["quote"], x["path_quote"])
    return next((x for x in (a, b) if x["menu"] == "yes" and verify.code_quote_in(x["quote"], code)
                 and verify.code_quote_in(x.get("path_quote"), code) and not same(x)), None)


def off_at_start(a: dict, b: dict, code: str) -> dict | None:
    """DEC-057: the answer that proves that the build itself switches the effect off at every start."""
    return next((x for x in (a, b) if x["default"] == "off" and verify.code_quote_in(x["default_quote"], code)), None)


def merge_groups(ids: list[str], *partitions: list[list[str]]) -> dict[str, str]:
    """id -> group name. Findings count separately only if every AI keeps them apart, so two
    findings are one as soon as one AI puts them together (chains included)."""
    parent = {i: i for i in ids}

    def root(i: str) -> str:
        while parent[i] != i:
            i = parent[i]
        return i

    for groups in partitions:
        for g in groups:
            known = [i for i in g if i in parent]
            for other in known[1:]:
                x, y = sorted((root(known[0]), root(other)), key=ids.index)
                parent[y] = x
    return {i: root(i) for i in ids}
