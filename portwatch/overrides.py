"""Operator corrections of AI verdicts (ANF-26). File: overrides.toml, shown publicly.

    [[line]]
    repo = "owner/name"            # or "*" for every repo
    path = "src/x.rs"
    match = "return S_OK;"         # substring of the flagged line
    verdict = "not_deviation"      # deviation | menu_bias | not_deviation
    category = "P2"                # optional: P1..P5 (for deviation) or B1..B5 (for menu_bias)
    impact_units = 2               # optional: 1..3 scope weight
    reason = "public factual explanation"
"""
from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path

from .config import ROOT
from .score import BIAS_IDS, CATEGORY_IDS

ALL_CATS = set(CATEGORY_IDS) | set(BIAS_IDS)
VALID_VERDICTS = {"deviation", "menu_bias", "not_deviation"}


@dataclass(frozen=True)
class LineOverride:
    repo: str
    path: str
    match: str
    verdict: str
    reason: str
    category: str | None = None
    impact_units: int | None = None

    def applies(self, slug: str, path: str, text: str) -> bool:
        return self.repo in ("*", slug) and self.path == path and self.match in text


def load(path: Path | None = None) -> list[LineOverride]:
    path = path or ROOT / "overrides.toml"
    if not path.exists():
        return []
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    out = []
    for i, o in enumerate(raw.get("line", [])):
        where = f"overrides.toml [[line]] #{i + 1}"
        for key in ("repo", "path", "match", "verdict", "reason"):
            if not str(o.get(key, "")).strip():
                raise ValueError(f"{where}: '{key}' is required")
        verdict = o["verdict"]
        if verdict not in VALID_VERDICTS:
            raise ValueError(f"{where}: verdict must be one of {sorted(VALID_VERDICTS)}")
        cat = o.get("category")
        if cat is not None and cat not in ALL_CATS:
            raise ValueError(f"{where}: category must be one of {sorted(ALL_CATS)}")
        if verdict == "deviation" and cat is not None and cat not in CATEGORY_IDS:
            raise ValueError(f"{where}: deviation category must be one of {CATEGORY_IDS}")
        if verdict == "menu_bias" and cat is not None and cat not in BIAS_IDS:
            raise ValueError(f"{where}: menu_bias category must be one of {BIAS_IDS}")
        units = o.get("impact_units")
        if units is not None and (not isinstance(units, int) or isinstance(units, bool) or units not in (1, 2, 3)):
            raise ValueError(f"{where}: impact_units must be 1, 2, or 3")
        out.append(LineOverride(
            o["repo"], o["path"], o["match"], verdict, o["reason"].strip(), cat, units,
        ))
    return out
