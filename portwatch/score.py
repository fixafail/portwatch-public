"""Console Fidelity scoring engine (Portwatch v2 — docs/KONZEPT.md, docs/METHODOLOGY.md).

Pure functions only: no I/O, no AI. Two strictly separated pillars:

1. Fidelity Score (100.0 -> 0.0, higher = closer to retail Xbox Series X, ranked #1 at top):
   Starts at 100.0 and deducts only for verified, non-optional engine, shader, and pipeline
   deviations across five budgeted categories (P1..P5, budgets sum to 100):
     P1 Render, Pass & Safety Omissions       max -35  (base 14, +7 per extra unit)
     P2 Shader Math & Precision Reductions    max -30  (base 12, +6 per extra unit)
     P3 Forced Overrides & System Changes     max -20  (base  8, +4 per extra unit)
     P4 Stubs & Placeholder Outputs           max -10  (base  4, +2 per extra unit)
     P5 Targeted Workarounds & Crutches       max  -5  (base  2, +1 per extra unit)
   One shortcut counts once, however many code sites it has. Switches that are off by default
   and switches the player finds in a menu cost 0 points. Removed deviations cost 0 points
   and appear in the Hall of Fixes. Inherited upstream deviations count fully and are flagged
   separately as Own vs. Inherited.

2. Out-of-the-Box Menu Bias (0.0 -> 30.0, 0 = matches retail Xbox Series X defaults):
   Tracked and displayed strictly separately from the Fidelity Score so user-changeable
   launcher/menu defaults never distort equal-settings engine fidelity:
     B1 Console profile default below Series X (e.g. Series S)         +10
     B2 Resolution / upscaler scale default below Series X 2/3 (0.67)   +8
     B3 Frame generation enabled by default                             +6
     B4 Ray tracing / shadows / quality preset lowered by default       +4
     B5 Auto-sharpening / post-FX masking enabled by default            +2
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

# Engine Fidelity deviation categories: (id, label, budget, base_penalty, step_penalty, anchor)
CATEGORIES: list[tuple[str, str, int, int, int, str]] = [
    ("P1", "Render, Pass & Safety Omissions",    35, 14, 7, "p1"),
    ("P2", "Shader Math & Precision Reductions", 30, 12, 6, "p2"),
    ("P3", "Forced Overrides & System Changes",  20,  8, 4, "p3"),
    ("P4", "Stubs & Placeholder Outputs",        10,  4, 2, "p4"),
    ("P5", "Targeted Workarounds & Crutches",     5,  2, 1, "p5"),
]
CATEGORY_MAP = {
    cid: {"id": cid, "label": label, "budget": budget, "base": base, "step": step, "anchor": anchor}
    for cid, label, budget, base, step, anchor in CATEGORIES
}
CATEGORY_IDS = [c[0] for c in CATEGORIES]

# Out-of-the-Box Menu Bias factors: (id, label, points, anchor) — strictly separate from Fidelity Score
BIAS_FACTORS: list[tuple[str, str, int, str]] = [
    ("B1", "Console profile default (e.g. Series S)",             10, "b1"),
    ("B2", "Render / upscaler scale default below Series X 2/3",   8, "b2"),
    ("B3", "Frame generation enabled by default",                  6, "b3"),
    ("B4", "Ray tracing / shadows lowered by default",             4, "b4"),
    ("B5", "Auto-sharpening / post-FX masking default",            2, "b5"),
]
BIAS_MAP = {
    bid: {"id": bid, "label": label, "points": pts, "anchor": anchor}
    for bid, label, pts, anchor in BIAS_FACTORS
}
BIAS_IDS = [b[0] for b in BIAS_FACTORS]
MAX_MENU_BIAS = sum(b[2] for b in BIAS_FACTORS)  # 30

# Fidelity grades (highest fidelity = A+)
GRADES: list[tuple[float, str, str]] = [
    (95.0, "A+", "Near-Reference"),
    (90.0, "A",  "High Fidelity"),
    (80.0, "B",  "Minor Deviations"),
    (65.0, "C",  "Moderate Deviations"),
    (45.0, "D",  "Heavy Deviations"),
    (0.0,  "F",  "Extensive Deviations"),
]

INACTIVE_AFTER = timedelta(days=30)  # ANF-11: info badge only, never changes score


STATES = {
    "active",       # confirmed and in effect: the only state that costs points
    "opt_in",       # off by default
    "upper_limit",  # caps a quality level, not shown to be below Series X (DEC-049)
    "menu_switch",  # on by default, but the player can switch it off in the launcher or game menu
    "possible",     # confirmed code, but not shown to change anything in the game (DEC-054)
    "held_back",    # the two AIs do not agree
    "fixed",        # confirmed earlier, code removed since (Hall of Fixes)
}


@dataclass(frozen=True)
class Deviation:
    """One code site of an engine deviation (P1..P5) or menu bias (B1..B5)."""
    category: str
    pillar: str = "engine"             # engine | menu_bias
    impact_units: int = 1              # 1 = single site, 2 = subsystem, 3 = broad/corpus-wide
    state: str = "active"
    inherited: bool = False            # ANF-07: display only, counts fully
    group: str | None = None           # sites of the same shortcut share a group and count once


@dataclass
class CategoryBreakdown:
    category: str
    label: str
    anchor: str
    budget: int
    count: int              # counting shortcuts in this category (not code sites)
    own_count: int          # non-inherited counting findings
    inherited_count: int    # inherited counting findings
    impact_units: int       # summed scope of the shortcuts
    deducted: float         # points deducted (0..budget)
    remaining: float        # budget - deducted


@dataclass
class BiasBreakdown:
    code: str
    label: str
    anchor: str
    points: int
    active: bool
    count: int              # number of evidence sites matching this bias factor


@dataclass
class FidelityResult:
    fidelity_score: float                           # 100.0 -> 0.0 (higher = cleaner)
    grade: str                                      # A+, A, B, C, D, F
    grade_label: str
    menu_bias: float                                # 0.0 -> 30.0 (strictly separate)
    active_deviations: int                          # counting engine deviations
    own_deviations: int
    inherited_deviations: int
    fixed_deviations: int                           # removed engine deviations (Hall of Fixes)
    opt_in_controls: int                            # off by default (0 penalty)
    upper_limits: int                               # caps of quality levels (0 penalty)
    possible: int                                   # effect in the game not shown (0 penalty)
    menu_switches: int                              # on by default, switchable in a menu (0 penalty)
    held_back: int                                  # the two AIs do not agree (0 penalty)
    categories: list[CategoryBreakdown] = field(default_factory=list)
    bias_factors: list[BiasBreakdown] = field(default_factory=list)


def grade_for(score: float) -> tuple[str, str]:
    for threshold, letter, label in GRADES:
        if score >= threshold:
            return letter, label
    return "F", "Extensive Deviations"


def category_deduction(category: str, units: int) -> float:
    """First unit deducts base; each additional unit adds step, capped at category budget."""
    if units <= 0:
        return 0.0
    spec = CATEGORY_MAP[category]
    raw = spec["base"] + (units - 1) * spec["step"]
    return float(min(spec["budget"], raw))


def compute_fidelity(deviations: list[Deviation] | None = None) -> FidelityResult:
    """Compute Console Fidelity Score (100 -> 0) and Out-of-the-Box Menu Bias (0 -> 30).

    - Starts at 100.0 (1:1 Retail Xbox Series X reference).
    - Each engine category P1..P5 deducts base + step * (units - 1), capped at its budget.
    - Total budgets across P1..P5 equal 100, so Fidelity Score is naturally bounded in [0, 100].
    - Out-of-the-Box Menu Bias factors B1..B5 are deduplicated by factor code (max 30.0)
      and NEVER subtract from the Fidelity Score.
    """
    totals = {st: 0 for st in STATES}
    cat_counts = {c: 0 for c in CATEGORY_IDS}
    cat_own = {c: 0 for c in CATEGORY_IDS}
    cat_inh = {c: 0 for c in CATEGORY_IDS}
    cat_units = {c: 0 for c in CATEGORY_IDS}
    bias_counts = {b: 0 for b in BIAS_IDS}
    shortcuts: dict[tuple[str, str], list[Deviation]] = {}

    for n, d in enumerate(deviations or []):
        known = {"engine": CATEGORY_MAP, "menu_bias": BIAS_MAP}.get(d.pillar)
        if known is None or d.category not in known or d.state not in STATES:
            raise ValueError(f"unknown pillar, category or state: {d}")
        if d.pillar == "menu_bias" and d.state == "active":
            bias_counts[d.category] += 1
        else:
            shortcuts.setdefault((d.state, d.group or f"#{n}"), []).append(d)

    # every shortcut counts once: most severe category and widest scope among its code sites
    for (state, _), sites in shortcuts.items():
        totals[state] += 1
        if state == "active":
            cat = min(d.category for d in sites)
            cat_counts[cat] += 1
            cat_units[cat] += max(max(1, min(3, int(d.impact_units))) for d in sites)
            if all(d.inherited for d in sites):
                cat_inh[cat] += 1
            else:
                cat_own[cat] += 1

    categories: list[CategoryBreakdown] = []
    total_deducted = 0.0
    for cid, label, budget, _, _, anchor in CATEGORIES:
        ded = category_deduction(cid, cat_units[cid])
        total_deducted += ded
        categories.append(CategoryBreakdown(
            category=cid, label=label, anchor=anchor, budget=budget,
            count=cat_counts[cid], own_count=cat_own[cid], inherited_count=cat_inh[cid],
            impact_units=cat_units[cid], deducted=round_half_up(ded),
            remaining=round_half_up(budget - ded),
        ))

    bias_list: list[BiasBreakdown] = []
    total_bias = 0.0
    for bid, label, pts, anchor in BIAS_FACTORS:
        active = bias_counts[bid] > 0
        if active:
            total_bias += pts
        bias_list.append(BiasBreakdown(
            code=bid, label=label, anchor=anchor, points=pts,
            active=active, count=bias_counts[bid],
        ))

    score = round_half_up(max(0.0, 100.0 - total_deducted))
    grade, grade_label = grade_for(score)
    return FidelityResult(
        fidelity_score=score,
        grade=grade,
        grade_label=grade_label,
        menu_bias=round_half_up(min(float(MAX_MENU_BIAS), total_bias)),
        active_deviations=sum(cat_counts.values()),
        own_deviations=sum(cat_own.values()),
        inherited_deviations=sum(cat_inh.values()),
        fixed_deviations=totals["fixed"],
        opt_in_controls=totals["opt_in"],
        upper_limits=totals["upper_limit"],
        possible=totals["possible"],
        menu_switches=totals["menu_switch"],
        held_back=totals["held_back"],
        categories=categories,
        bias_factors=bias_list,
    )


def round_half_up(x: float) -> float:
    """6.25 -> 6.3 (Python's round() gives 6.2, which looks inconsistent on a public page)."""
    return float(Decimal(repr(x)).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))


def is_inactive(last_commit: datetime, now: datetime) -> bool:
    """ANF-11: badge only, never a penalty."""
    return now - last_commit > INACTIVE_AFTER
