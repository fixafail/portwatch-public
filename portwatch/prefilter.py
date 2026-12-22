"""Fidelity deviation candidates without AI (ANF-27).

Searches the current code (every run, DEC-013) for patterns that often mark render drops,
shader math reductions, forced engine overrides, menu-bias defaults, stubs, placeholders,
or special-case hacks. Every hit is only a *candidate*; the AI decides in context.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from . import gitrepo

CODE_EXT = {
    ".rs", ".c", ".cc", ".cpp", ".cxx", ".h", ".hh", ".hpp", ".hxx", ".inl",
    ".hlsl", ".hlsli", ".glsl", ".cs", ".py", ".lua", ".js", ".ts", ".go", ".zig",
    ".toml", ".ini", ".cfg", ".def", ".ps1", ".cmd", ".bat",
}
SKIP_DIRS = ("third_party/", "third-party/", "thirdparty/", "external/", "vendor/", "deps/", "extern/",
             "node_modules/", ".github/", ".githooks/", "tests/", "test/", "docs/",
             "examples/", "benches/", "locales/", "i18n/")
SKIP_FILES = ("cargo.lock",)
MAX_LINE = 300

# (hint, regex). Hints help triage and reporting; they are not final categories.
PATTERNS: list[tuple[str, re.Pattern]] = [(h, re.compile(p, re.I)) for h, p in [
    ("skip",        r"\bskip(?:ped|ping|s)?\b|(?-i:\bSKIP_[A-Z0-9_]+)"),
    ("disable",     r"\bdisabl(?:e|ed|es|ing)\b|(?-i:\bDISABLE_[A-Z0-9_]+)"),
    ("bypass",      r"\bbypass(?:ed|es|ing)?\b(?<!ExecutionPolicy Bypass)"),
    # "stub" alone is HLE vocabulary (call trampolines); only stubbed-out behaviour counts
    ("stub",        r"\bstubbed\b|\bstub(?:bed)?[ -]out\b|\b(?:just|only|is) a stub\b|(?://|#)\s*stub:|"
                    r"\bunimplemented!|\btodo!\(|\bnot[ _]implemented\b"),
    ("placeholder", r"\bplaceholder\b|\bdummy\b|\bfake\b|\bmock\b|\bpretend"),
    ("hack",        r"\bhack(?:s|y|ed)?\b|\bworkaround\b|\bkludge\b|\bwtf\b"),
    ("fake-ok",     r"\breturn\s+(?:S_OK|Ok\(\(\)\)|true|0)\s*;?\s*(?://|#).*(?:stub|fake|pretend|ignore|skip)"),
    ("watchdog",    r"\bwatchdog\b|\btdr\b|\bhang[ _-]?(?:check|detect)"),
    # an INFINITE wait alone is normal; a timeout raised to "forever" is the crutch
    ("timeout",     r"\btime[_ ]?out\w*\b.*(?:\b999\d+\b|0x7fffffff|u32::MAX|u64::MAX|(?-i:\bINFINITE\b))"),
    ("nop-patch",   r"\bnop(?:s|ped)?[ -]out\b|\b0x90\b.*\bpatch|\bpatch(?:ed|ing)?\b.*\b0x[0-9a-f]{6,}"),
    # writing into the game's memory at a fixed address, e.g. a launcher default
    ("mem-poke",    r"(?:\b|_)poke\w*\b.*(?:@\s*(?:0x)?[0-9a-f]{6,}|\+\s*0x[0-9a-f]{6,})|"
                    r"(?:write|poke)\w*\s*\(\s*(?:base\s*\+\s*)?0x[0-9a-f]{6,}"),
    ("hash-case",   r"(?:==|case|match|=>)\s*0x[0-9a-f]{8,}\b|\b0x[0-9a-f]{12,16}\b\s*(?:=>|\))"),
    # Modern GTA VI / RDNA 2 -> D3D12 fidelity deviation patterns
    ("fast-math",   r"\b(?:FAST_FP|FAST_MUL_LEGACY|CLASS_CONE_MUL|HOST_FLOAT|fast_math|fmf\s*=\s*0x1f)\b"),
    ("async-pso",   r"\b(?:LARP_COMPILE_ASYNC|DROP_UNBUILT_RT|is_async_geometry|skip_unbuilt|drop_unbuilt)\b"),
    ("driver-drs",  r"\b(?:NvAPI_DRS_|nvprofile)\w*\b"),
    ("mip-bias",    r"\b(?:mip_?lod_?bias|MipLODBias|texture_mip_bias)\b\s*[:=]\s*-\s*[2-9]"),
    ("default-res", r"(?:console\s*[:=]\s*[\"']series[-_ ]?s[\"']|ASKED_SCALE.*0x3f00_?0000|\bseries_?x\s*=>\s*0?\.5f?\b|"
                    r"(?:UpscalerScale|upscaler_scale).*unwrap_or\(\s*0\.5f?\s*\))"),
    ("env-switch",  r"getenv\(|env::var(?:_os)?\(|GetEnvironmentVariable"),
    # a project switch name: quoted (env var / config key) or set in a launch script.
    # API constants (D3D12_…, FILE_FLAG_NO_…) are never quoted, so they stay out.
    ("switch",      r"(?-i:[\"'][A-Z][A-Z0-9]*_(?:[A-Z0-9]+_)*(?:SKIP|DISABLE|FORCE|FAKE|STUB|BYPASS|NO|DROP)(?:_[A-Z0-9]+)+[\"'])|"
                    r"(?:\$env:|\bset\s+|\bexport\s+|\bsetx\s+)(?-i:[A-Z][A-Z0-9]*_(?:[A-Z0-9]+_)*(?:SKIP|DISABLE|FORCE|FAKE|STUB|BYPASS|NO|DROP)(?:_[A-Z0-9]+)+)"),
    ("todo",        r"\b(?:TODO|FIXME|XXX)\b"),
]]


# Text without which none of the strong patterns can match. Builds contain up to 90 MB of source, so
# only lines with one of these are tested against the patterns (test_prefilter proves the coverage).
GATE = ("skip", "disabl", "bypass", "stub", "unimplemented!", "todo!(", "not implemented",
        "not_implemented", "placeholder", "dummy", "fake", "mock", "pretend", "hack", "workaround",
        "kludge", "wtf", "ignore", "watchdog", "tdr", "hang", "timeout", "time_out", "time out",
        "nop", "patch", "poke", "write", "fast_", "class_cone_mul", "host_float", "fmf",
        "larp_compile_async", "is_async_geometry", "unbuilt", "nvapi_drs_", "nvprofile",
        "lod_bias", "lodbias", "mip_bias", "console", "asked_scale", "upscalerscale",
        "upscaler_scale", "seriesx", "series_x", "force", "_no_", "_drop_")
GATE_HASH = re.compile(r"0x[0-9a-f]{8}")


@dataclass
class Candidate:
    path: str
    line: int
    text: str
    hints: list[str]
    forensic: dict[str, str] | None = None   # detector -> measurement, set for detector hits
    switch: str | None = None    # for the place where a switch is read: the text shown for pre-sorting


# files that hold default settings, whatever their format: only the checklist reads them
SETTINGS_FILE = re.compile(r"(?:^|/)[^/]*(?:env|default|preset|setting|config|option)[^/]*\.(?:txt|json|conf|ya?ml|xml|env|example)$|"
                           r"(?:^|/)\.env[^/]*$", re.I)


def _skipped(p: str) -> bool:
    return (any(f"/{d}" in f"/{p}" for d in SKIP_DIRS) or p.rsplit("/", 1)[-1] in SKIP_FILES
            or TEST_FILE.search(p) is not None)


def wanted(path: str) -> bool:
    p = path.replace("\\", "/").lower()
    return Path(p).suffix in CODE_EXT and not _skipped(p)


def is_settings_file(path: str) -> bool:
    p = path.replace("\\", "/").lower()
    return SETTINGS_FILE.search(p) is not None and not _skipped(p)


# weak hints never make a candidate on their own: reading a switch or a TODO is not a deviation
WEAK_HINTS = {"env-switch", "todo"}
# these only count when the line names work the game does
NEEDS_OBJECT = {"skip", "disable", "placeholder"}
GAME_OBJECT = re.compile(
    r"draw|dispatch|\bpass(?:es)?\b|shader|\bpso|pipeline|render|present|frame|texture|"
    r"audio|sound|movie|video|bink|intro|cutscene|watchdog|\btdr\b|crash|"
    r"fence|barrier|mission|physics|anim|light|shadow|"
    r"\bray|bvh|decal|particle|\bfx\b|post[-_ ]?process|bake|mesh|resolve|submit|"
    r"\bsrv\b|\buav\b|\brtv\b|\bdsv\b|descriptor|resource|image|output|upscal|dlss|fsr|vram|overlay",
    re.I)
# `* text` continues a block comment; `*ON.get()` is code (a dereference)
COMMENT_LINE = re.compile(r"^\s*(?://|/\*|\*(?:\s|/|$)|#(?!\[)|--|;|rem\b)", re.I)
# in comments only these words point at a deviation worth a look
COMMENT_STRONG = {"hack", "stub", "nop-patch", "fake-ok"}
TEST_FILE = re.compile(r"(?:^|/)(?:tests?_[^/]*|tests?\.rs|[^/]*_tests?\.[a-z]+|[^/]*\.test\.[a-z]+)$", re.I)
# lines that only print/format text describe code, they are not the code
LOG_LINE = re.compile(
    r"^\s*(?:log::|tracing::|(?:debug|info|warn|error|trace)!\(|e?println!\(|e?print!\(|"
    r"format!\(|write!\(|writeln!\(|printf\(|fprintf\(|std::cout|std::cerr|spdlog::|"
    r"LOG[A-Z_]*\(|Write-(?:Host|Output|Verbose|Warning)|echo\b|print\()", re.I)
# a string literal starting the line (continuation of a log/format call)
STRING_ONLY = re.compile(r"^\s*(?:r#?)?\"")
# assertions and imports describe/test code, they do not change behaviour
NO_BEHAVIOUR = re.compile(r"^\s*(?:(?:debug_)?assert(?:_eq|_ne)?!?\s*\(|assert\b|use\s|import\s|from\s+\S+\s+import\s|#include\b)")
# Rust convention: unit tests live in a `#[cfg(test)]` module at the end of the file
RUST_TEST_MOD = re.compile(r"^\s*#\[cfg\(test\)\]")


def match_line(text: str) -> list[str]:
    if len(text) > MAX_LINE:
        text = text[:MAX_LINE]
    hints = [h for h, rx in PATTERNS if rx.search(text)]
    if "switch" in hints and not NO_BEHAVIOUR.search(text):
        return hints
    if LOG_LINE.search(text) or STRING_ONLY.search(text) or NO_BEHAVIOUR.search(text):
        return []
    if not GAME_OBJECT.search(text):
        hints = [h for h in hints if h not in NEEDS_OBJECT]
    if COMMENT_LINE.search(text) and not any(h in COMMENT_STRONG for h in hints):
        return []
    return hints if any(h not in WEAK_HINTS for h in hints) else []


def gated_lines(content: str, literals: tuple[str, ...], pattern: re.Pattern | None = None) -> list[int]:
    """Numbers of the lines that contain one of the lowercase literals or match the pattern."""
    low = content.lower()
    starts = set()
    for lit in literals:
        pos = low.find(lit)
        while pos >= 0:
            starts.add(low.rfind("\n", 0, pos) + 1)
            end = low.find("\n", pos)
            pos = low.find(lit, end) if end >= 0 else -1
    m = pattern.search(low) if pattern else None
    while m:
        starts.add(low.rfind("\n", 0, m.start()) + 1)
        end = low.find("\n", m.end())
        m = pattern.search(low, end) if end >= 0 else None
    out, line, last = [], 1, 0
    for pos in sorted(starts):
        line += low.count("\n", last, pos)
        last = pos
        out.append(line)
    return out


def rust_test_lines(path: str, lines: list[str]) -> set[int]:
    """Lines inside `#[cfg(test)]` modules: they never run in the game."""
    inside: set[int] = set()
    if not path.endswith(".rs"):
        return inside
    state = None  # None | "armed" (saw #[cfg(test)]) | int depth inside the test block
    for i, line in enumerate(lines, 1):
        if state is None:
            if "cfg(test)" in line and RUST_TEST_MOD.match(line):
                state = "armed"
                inside.add(i)
            continue
        inside.add(i)
        if state == "armed":
            if "{" in line:
                state = line.count("{") - line.count("}")
                if state <= 0:
                    state = None
            elif line.strip() and not line.strip().startswith(("#[", "//")):
                state = None  # cfg(test) on a single item without a block
        else:
            state += line.count("{") - line.count("}")
            if state <= 0:
                state = None
    return inside


def scan_text(path: str, content: str) -> list[Candidate]:
    numbers = gated_lines(content, GATE, GATE_HASH)
    if not numbers:
        return []
    lines = lines_of(content)
    tests = rust_test_lines(path, lines)
    out = []
    for i in numbers:
        hints = match_line(lines[i - 1]) if i not in tests else []
        if hints:
            out.append(Candidate(path, i, lines[i - 1].strip()[:MAX_LINE], hints))
    return out


# ---------------------------------------------------------------- every switch of a build (DEC-050)

_ENV_READ = re.compile(r"(?:env::var(?:_os)?|getenv|GetEnvironmentVariable[AW]?|environ(?:\.get)?)\s*[(\[]\s*"
                       r"[\"']([A-Z][A-Z0-9]*)_([A-Z0-9_]+)[\"']")
_TOOLCHAIN = {"CARGO", "RUST", "RUSTC", "OUT", "XDG", "CMAKE", "VCPKG", "GITHUB"}
_LISTED = re.compile(r"^\s*[(\[{]?\s*[\"']")
MIN_SWITCHES = 5        # a prefix read with fewer names is not the project's own
SWITCH_BEFORE, SWITCH_AFTER = 12, 8


def switch_prefixes(texts: dict[str, str]) -> list[str]:
    """The project's own prefixes (`LARP`, `VCRR`, ...), found by what its code reads."""
    names: dict[str, set[str]] = {}
    for path, text in texts.items():
        if wanted(path):
            for prefix, rest in _ENV_READ.findall(text):
                names.setdefault(prefix, set()).add(rest)
    return sorted(p for p, n in names.items() if len(n) >= MIN_SWITCHES and p not in _TOOLCHAIN)


def scan_switches(texts: dict[str, str]) -> list[Candidate]:
    """One candidate per switch name: the line that says most about it, with the code around it. Word
    patterns only find switches with a telling name; this list does not depend on names."""
    prefixes = switch_prefixes(texts)
    if not prefixes:
        return []
    own = "|".join(prefixes)
    quoted = re.compile(rf"[\"']((?:{own})_[A-Z0-9_]+)[\"']")
    best: dict[str, tuple[int, str, int]] = {}
    for path in sorted(texts):
        if not wanted(path) or not quoted.search(texts[path]):
            continue
        lines = lines_of(texts[path])
        tests = rust_test_lines(path, lines)
        for no, ln in enumerate(lines, 1):
            found = quoted.findall(ln) if no not in tests else []
            if not found or COMMENT_LINE.search(ln) or NO_BEHAVIOUR.search(ln):
                continue
            # read here > passed to a helper or named by a constant > in a list > printed
            rank = 0 if _ENV_READ.search(ln) else 3 if LOG_LINE.search(ln) else 2 if _LISTED.search(ln) else 1
            for name in found:
                best[name] = min(best.get(name, (9, "", 0)), (rank, path, no))
    neutral = re.compile(rf"\b(?:{own})_(?=[A-Z0-9])")
    out = []
    for name, (_, path, no) in sorted(best.items()):
        lines = lines_of(texts[path])
        lo = max(1, no - SWITCH_BEFORE)
        shown = "\n".join(f"{'>>' if lo + i == no else '  '} {neutral.sub('PORT_', ln[:MAX_LINE])}"
                          for i, ln in enumerate(lines[lo - 1:no + SWITCH_AFTER]))
        out.append(Candidate(path, no, lines[no - 1].strip()[:MAX_LINE], [], switch=shown))
    return out


SHADER_EXT = (".hlsl", ".hlsli")
SHOWN_LINE = 600    # longer lines (generated tables) are cut in the material for the AI


def lines_of(text: str) -> list[str]:
    """Lines exactly as git counts them (str.splitlines also splits at form feeds and others)."""
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return [ln[:-1] if ln.endswith("\r") else ln for ln in lines]


def load_texts(repo: Path, rev: str, not_shipped: tuple[str, ...] = ()) -> dict[str, str]:
    """All source files the audit looks at, read once from the bare mirror."""
    files = [f for f in gitrepo.list_files(repo, rev)
             if (wanted(f) or is_settings_file(f)) and not f.startswith(not_shipped)]
    return {f: t for f, t in gitrepo.read_files(repo, rev, files).items() if "\0" not in t[:4096]}


def scan_texts(texts: dict[str, str]) -> list[Candidate]:
    return [c for f, t in texts.items() if wanted(f) for c in scan_text(f, t)]


def window(text: str, line: int, radius: int) -> tuple[int, list[str]]:
    """First line number and the lines around `line`."""
    lines = lines_of(text)
    lo = max(1, line - radius)
    return lo, [ln[:SHOWN_LINE] for ln in lines[lo - 1:line + radius]]


# ---------------------------------------------------------------- other places that name the same thing

_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{4,}")
_FUNCTION = re.compile(r"\bfn\s+(\w+)|^[\w:<>*&\s]+?\b(\w+)\s*\([^;]*$|\bdef\s+(\w+)|\bfunction\s+([\w-]+)")
# lines that define a value, a default or a menu entry say most about whether code is in effect
_TELLING = re.compile(r"default|unwrap_or|\b(?:static|const|fn|true|false|on|off|env|var|flag|feature)\b|"
                      r"menu|toggle|checkbox|slider|combo|label|option|setting|launcher", re.I)
MAX_MENTIONS = 80   # a name used more often is too general to explain one line


def _distinct(name: str) -> bool:
    return "_" in name.strip("_") or (name != name.lower() and name != name.upper() and not name.istitle())


def _variants(name: str) -> set[str]:
    """`LARP_COMPILE_ASYNC` is often `compile_async` in settings and menus."""
    low = name.lower().strip("_")
    short = low.split("_", 1)[1] if low.count("_") >= 2 else low
    return {name, low, low.upper(), short, short.upper()}


class NameIndex:
    """Finds lines elsewhere in the repository that mention the names used at a candidate line, so the
    AI sees where a switch gets its default, whether a menu shows it and who calls the function."""

    def __init__(self, texts: dict[str, str], places: list[tuple[str, int]]):
        self._lines: dict[str, list[str]] = {}
        code = {f: t for f, t in texts.items() if not f.lower().endswith(SHADER_EXT)}
        self._names = {pl: self._names_at(texts, *pl) for pl in places}
        self._hits: dict[str, list[tuple[str, int, str]]] = {}
        self._collect(code, {v for names in self._names.values() for n in names for v in _variants(n)})
        # second step: `ASYNC` is defined by `flag("LARP_COMPILE_ASYNC")`, and the menu uses that name
        second = {pl: [n for name in names for hit in self._mentions(name) if _TELLING.search(hit[2])
                       for n in _NAME.findall(hit[2]) if _distinct(n) and n not in names]
                  for pl, names in self._names.items()}
        self._second = {pl: list(dict.fromkeys(ns))[:12] for pl, ns in second.items()}
        self._collect(code, {v for ns in self._second.values() for n in ns for v in _variants(n)} - self._hits.keys())

    def _split(self, texts, path) -> list[str]:
        if path not in self._lines:
            self._lines[path] = lines_of(texts[path])
        return self._lines[path]

    def _names_at(self, texts, path: str, line: int) -> list[str]:
        lines = self._split(texts, path)
        near = [lines[line - 1]] + lines[max(0, line - 4):line - 1][::-1] + lines[line:line + 2]
        names = [n for ln in near for n in _NAME.findall(ln) if _distinct(n)]
        for ln in lines[max(0, line - 400):line][::-1]:
            m = _FUNCTION.search(ln)
            if m and not ln.lstrip().startswith(("//", "#", "if", "while", "for", "return", "else")):
                names.insert(0, next(g for g in m.groups() if g))
                break
        if path.lower().endswith(SHADER_EXT):  # replacement shaders are used through their hash
            names.insert(0, path.rsplit("/", 1)[-1].split(".", 1)[0])
        return list(dict.fromkeys(names))

    def _collect(self, texts: dict[str, str], needed: set[str]) -> None:
        for n in needed:
            self._hits.setdefault(n, [])
        for path, text in texts.items():
            if needed.isdisjoint(_NAME.findall(text)):
                continue
            for no, ln in enumerate(self._split(texts, path), 1):
                for n in needed.intersection(_NAME.findall(ln)):
                    if len(self._hits[n]) <= MAX_MENTIONS:
                        self._hits[n].append((path, no, ln.strip()[:300]))

    def _mentions(self, name: str) -> list[tuple[str, int, str]]:
        found = {(p, n): (p, n, t) for v in sorted(_variants(name)) for p, n, t in self._hits.get(v, [])}
        return sorted(found.values()) if len(found) <= MAX_MENTIONS else []

    def related(self, text: str, path: str, line: int, shown: range, limit: int) -> list[tuple[str, int, str]]:
        out: dict[tuple[str, int], tuple[str, int, str]] = {}
        for names in (self._names[path, line], self._second[path, line]):
            for name in names:
                hits = [h for h in self._mentions(name) if not (h[0] == path and h[1] in shown)
                        and not COMMENT_LINE.search(h[2])]
                hits.sort(key=lambda h: (not _TELLING.search(h[2]), h[0] != path, h))
                for h in hits[:4]:
                    if len(out) < limit:
                        out.setdefault(h[:2], h)
        return sorted(out.values())


# ---------------------------------------------------------------- code an AI asked for

_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_DEFINES = (r"(?:\b(?:fn|const|static|struct|enum|union|type|trait|mod|macro_rules!|function|class|let(?:\s+mut)?|var|def|"
            r"#define)\s+(?:mut\s+)?|^\s*(?:(?:public|private|protected|internal|static|inline|virtual|override|async|"
            r"unsafe|extern|constexpr|const)\s+)*[A-Za-z_][\w:<>*&,\s\[\]]*[\s*&]|^\s*\$)")
DEF_LINES = 70          # longest part of one definition
WHOLE_LINES = 220       # the same where a comparison stayed open
ITEM_CHARS = 14_000     # all looked up code of one item
COMMON = {"self", "super", "crate", "std", "this", "none", "some", "true", "false", "default", "string"}


class Definitions:
    """Finds the code of names that an AI asked for: the definition, else the places that mention the name.
    The names come from an AI and are only used to search in the texts of the same repository."""

    def __init__(self, texts: dict[str, str], names: set[str], longest: int = DEF_LINES):
        self.texts, self.longest = texts, longest
        self._lines: dict[str, list[str]] = {}
        wanted = {p[-1] for n in names if (p := self._parts(n))}
        self.defs: dict[str, list[tuple[str, int]]] = {n: [] for n in wanted}
        self.uses: dict[str, list[tuple[str, int]]] = {n: [] for n in wanted}
        if not wanted:
            return
        define = {n: re.compile(_DEFINES + re.escape(n) + r"\b(?!\s*::)") for n in wanted}
        for path, text in texts.items():
            here = wanted.intersection(_IDENT.findall(text))
            if not here:
                continue
            for no, ln in enumerate(self._split(path), 1):
                for n in here.intersection(_IDENT.findall(ln)):
                    if COMMENT_LINE.search(ln):
                        continue
                    is_def = define[n].search(ln) and not re.match(r"\s*(?:return|else|use|import|if|while|match)\b", ln)
                    (self.defs if is_def else self.uses)[n].append((path, no))

    @staticmethod
    def _parts(name: str) -> list[str]:
        """`crate::dlss::ask_scale()` -> [crate, dlss, ask_scale]; sentences are ignored, and very short
        names unless their module is given (`switch::on`)."""
        name = name.strip().strip("`").split("(", 1)[0]
        parts = _IDENT.findall(name)
        if not parts or " " in name.strip() or parts[-1].lower() in COMMON or len(parts[-1]) < (3 if len(parts) == 1 else 2):
            return []
        return parts

    def _split(self, path: str) -> list[str]:
        if path not in self._lines:
            self._lines[path] = lines_of(self.texts[path])
        return self._lines[path]

    def _body(self, path: str, line: int) -> tuple[int, int]:
        """First and last line of a definition, with the comment above it."""
        lines, lo = self._split(path), line
        while lo > 1 and line - lo < 8 and re.match(r"\s*(?://|#\[|\*|/\*)", lines[lo - 2]):
            lo -= 1
        depth = 0
        for no in range(line, min(len(lines), line + self.longest) + 1):
            code = re.sub(r"\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])'|//.*", "", lines[no - 1])
            depth += sum(code.count(c) for c in "{([") - sum(code.count(c) for c in "})]")
            if depth <= 0 and (code.rstrip().endswith((";", "}", ",", ")")) or not code.strip()):
                return lo, no
        return lo, min(len(lines), line + self.longest)

    def blocks(self, names: list[str], near: str) -> list[tuple[str, int, list[str]]]:
        """(path, first line, lines) for each name that can be found, without overlaps."""
        spans: dict[str, list[tuple[int, int]]] = {}
        out, size = [], 0

        def add(path: str, lo: int, hi: int) -> None:
            nonlocal size
            if any(a <= lo and hi <= b for a, b in spans.get(path, [])):
                return
            lines = [ln[:SHOWN_LINE] for ln in self._split(path)[lo - 1:hi]]
            length = sum(map(len, lines))
            if size + length > ITEM_CHARS:
                return
            size += length
            spans.setdefault(path, []).append((lo, hi))
            out.append((path, lo, lines))

        for name in names:
            parts = self._parts(name)
            if not parts:
                continue
            hints = {p.lower() for p in parts[:-1]}
            # the named module first, then the same file, then the same folder
            rank = lambda h: (not hints.intersection(re.split(r"[/.]", h[0].lower())), h[0] != near,
                              h[0].rsplit("/", 1)[0] != near.rsplit("/", 1)[0], h)
            defs = sorted(self.defs[parts[-1]], key=rank)
            best = [d for d in defs if rank(d)[:3] == rank(defs[0])[:3]] if defs else []
            if len(parts[-1]) < 3 and (not best or rank(best[0])[0]):
                continue    # `switch::on` only counts if it was found in the named module
            if len(defs) > 3 and rank(defs[0])[0] and rank(defs[0])[1]:
                continue    # a common name like `install` without a matching module: any pick would be a guess
            for path, no in best[:3]:
                add(path, *self._body(path, no))
            uses = self.uses[parts[-1]]
            if len(uses) <= MAX_MENTIONS or not best:
                for path, no in sorted(uses, key=rank)[:3 if best else 4]:
                    add(path, max(1, no - 5), min(len(self._split(path)), no + 5))
        return out


# ---------------------------------------------------------------- menu entries of a finding (DEC-056)

_QUOTED_SWITCH = re.compile(r"[\"'][A-Z][A-Z0-9]*_([A-Z0-9_]+)[\"']")
_MENU_PATH = re.compile(r"launcher|settings|menu|gui|frontier|options|registry|config|ui/|/app\.rs$|\.ps1$", re.I)
_LABEL = re.compile(r"[\"'][A-Z][a-z]+(?: [\w().,%-]+)*[\"']")     # text written for people
_NO_NAME = {"atomicbool", "atomicu32", "atomicu64", "relaxed", "getorinit", "unwrapor", "unwraporelse", "issomeand",
            "isokand", "asderef", "oncelock", "ordering", "default", "settings", "enabled"}
MENU_CHARS, MENU_AROUND, MENU_PLACES, MENU_COMMON = 9_000, 6, 10, 80


def is_list_entry(line: str) -> bool:
    """A name in a list of names: says nothing about what the switch does."""
    return _LISTED.search(line) is not None


def switch_names(*texts: str | None) -> set[str]:
    """Names of the switches quoted in these lines, without the project prefix."""
    return {n for t in texts if t for n in _QUOTED_SWITCH.findall(t)}


def names_in(*texts: str | None) -> set[str]:
    return {n for t in texts if t for n in _IDENT.findall(t)}


Block = tuple[str, int, list[str]]      # path, first line, lines
SETS_AROUND, SETS_PLACES, SETS_ABOVE = 3, 6, 4


def setters(texts: dict[str, str], names: set[str]) -> dict[str, list[Block]]:
    """Where a build itself gives a switch its value: lists of defaults, launchers, start scripts. Each place comes
    with the lines it is nested in, because they hold the condition. Names are without the project prefix."""
    out: dict[str, list[Block]] = {}
    if not names:
        return out
    name = r"[A-Z][A-Z0-9]*_(" + "|".join(map(re.escape, sorted(names, key=len, reverse=True))) + ")"
    value = r"\s*,\s*(?![\"'][A-Z0-9]+[_-][A-Z0-9_-]+[\"'])"      # another switch name is an alias, not a value
    sets = re.compile(
        rf"\$env:{name}\s*=(?!=)|\bset\s+\"?{name}=|\[\s*[\"']{name}[\"']\s*\]\s*=(?!=)|[\"']{name}[\"']\s*:\s*[\"'\d]|"
        rf"\(\s*[\"']{name}[\"']{value}[\"']|"
        rf"\b(?:set\w*|put\w*|push\w*|insert|env|SetEnvironmentVariable\w*)\(\s*(?:&?(?:mut\s+)?\w+\s*,\s*)?[\"']{name}[\"']{value}")
    for path, text in sorted(texts.items()):
        if path.lower().endswith(SHADER_EXT) or TEST_FILE.search(path) or not any("_" + n in text for n in names):
            continue
        lines = lines_of(text)
        tests = rust_test_lines(path, lines)
        for no, ln in enumerate(lines, 1):
            if no in tests or COMMENT_LINE.search(ln) or not (m := sets.search(ln)):
                continue
            blocks = out.setdefault(next(g for g in m.groups() if g), [])
            if len({b[0:2] for b in blocks if len(b[2]) > 1}) >= SETS_PLACES:
                continue
            lo, hi = max(1, no - SETS_AROUND), min(len(lines), no + SETS_AROUND)
            above, indent = [], len(ln) - len(ln.lstrip())
            for up in range(no - 1, max(0, no - 400), -1):
                t = lines[up - 1]
                if t.strip() and (n := len(t) - len(t.lstrip())) < indent and not re.match(r"\s*[)}\]]", t):
                    indent = n
                    if up < lo:
                        above.append(up)
                    if not n or len(above) == SETS_ABOVE:
                        break
            for up in reversed(above):
                first = up
                while first > 1 and up - first < 3 and COMMENT_LINE.search(lines[first - 2]):
                    first -= 1
                blocks.append((path, first, [t[:SHOWN_LINE] for t in lines[first - 1:up]]))
            blocks.append((path, lo, [t[:SHOWN_LINE] for t in lines[lo - 1:hi]]))
    return {n: [b for i, b in enumerate(bs) if b not in bs[:i]] for n, bs in out.items()}


class MenuCode:
    """Finds the places in launcher, settings and menu code that mention the names of a finding.
    `TextureThinning`, `ask_texture_thinning` and `"LARP_TEXTURE_THINNING"` count as the same name."""

    def __init__(self, texts: dict[str, str]):
        self._files: dict[str, tuple[list[str], list[tuple[int, str]]]] = {}
        for path, text in texts.items():
            if _MENU_PATH.search(path) and not path.lower().endswith(SHADER_EXT):
                lines = lines_of(text)
                tests = rust_test_lines(path, lines)
                self._files[path] = lines, [(no, ln.lower().replace("_", "")) for no, ln in enumerate(lines, 1)
                                            if ln.strip() and no not in tests and not COMMENT_LINE.search(ln)]

    def mentions(self, *tiers: set[str], seen: set[tuple[str, int]] | None = None) -> str:
        """Places that mention the names; those of the first tiers go first. `seen` holds the lines shown before:
        they are left out, and what is shown now is added."""
        hits: dict[tuple[str, int], tuple[int, int]] = {}   # place -> tier, length of the name (longer is more exact)
        done: set[str] = set(_NO_NAME)
        for tier, names in enumerate(tiers):
            for name in sorted({n.lower().replace("_", "") for n in names} - done):
                done.add(name)
                if len(name) < 7:
                    continue
                found = [(path, no) for path, (_, plain) in self._files.items() for no, ln in plain if name in ln]
                if len(found) > MENU_COMMON:        # a name used everywhere: only the lines written for people
                    found = [(path, no) for path, no in found if _LABEL.search(self._files[path][0][no - 1])]
                if len(found) <= MENU_COMMON:
                    for h in found:
                        hits[h] = min(hits.get(h, (9, 0)), (tier, -len(name)))

        def rank(h):    # inside a tier lines with a label first, then places near one, then the most exact name
            path, no = h
            lines = self._files[path][0]
            far = 0 if _LABEL.search(lines[no - 1]) else 1 if _LABEL.search("\n".join(lines[max(0, no - 4):no + 4])) else 2
            return hits[h][0], far, hits[h][1], path, no

        spans: list[tuple[str, int, int]] = []
        size = 0
        for path, no in sorted(hits, key=rank):
            lines = self._files[path][0]
            lo, hi = max(1, no - MENU_AROUND), min(len(lines), no + MENU_AROUND)
            if (path, no) in (seen or ()) or any(p == path and a <= no <= b for p, a, b in spans):
                continue
            size += sum(len(ln[:SHOWN_LINE]) for ln in lines[lo - 1:hi])
            if size > MENU_CHARS or len(spans) == MENU_PLACES:
                break
            spans.append((path, lo, hi))
        if seen is not None:
            seen.update((path, n) for path, lo, hi in spans for n in range(lo, hi + 1))
        return "\n".join(f"  {path}:\n" + "\n".join(f"  {n:>6}  {self._files[path][0][n - 1][:SHOWN_LINE]}"
                                                   for n in range(lo, hi + 1)) for path, lo, hi in sorted(spans))
