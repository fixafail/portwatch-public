"""Quote check (ANF-22): an AI claim only counts if its quote is really in the source.

Comparison ignores differences in whitespace, typographic quotes/dashes and markdown
emphasis, because models normalise those; everything else (including case) must match exactly.
"""
from __future__ import annotations

import re
import unicodedata

_WS = re.compile(r"\s+")
_TRANSLATE = str.maketrans({
    "‘": "'", "’": "'", "“": '"', "”": '"', "–": "-", "—": "-",
    " ": " ", "…": "...",
})
MIN_QUOTE = 8  # shorter quotes prove nothing ("menu", "yes")


def normalise(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).translate(_TRANSLATE)
    text = text.replace("**", "").replace("__", "").replace("`", "")
    return _WS.sub(" ", text).strip()


def code_quote_in(quote: str | None, source: str | None) -> bool:
    """Quote check for source code: only whitespace may differ (`__skip` is not `skip`)."""
    if not quote or not source:
        return False
    q = _WS.sub(" ", quote).strip()
    return len(q) >= MIN_QUOTE and q in _WS.sub(" ", source)


def quote_in(quote: str | None, source: str | None) -> bool:
    if not quote or not source:
        return False
    q = normalise(quote)
    if len(q) < MIN_QUOTE:
        return False
    return q in normalise(source)
