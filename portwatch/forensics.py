"""Deterministic checklist of known mechanisms (no subprocess, no AI).

Every build is searched for the same mechanisms, whatever its author calls them: the rules look for
the part of a name all variants share (`LARP_HOST_FLOAT`, `VCRR_HOST_FLOAT`, ...), not for one build's
spelling. A hit only says "look here"; whether the code is in effect and changes the result is decided
by the review. The checklist and its result are published for every build (ANF-84).
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .prefilter import (COMMENT_LINE, LOG_LINE, NO_BEHAVIOUR, SHADER_EXT, gated_lines, lines_of,
                        rust_test_lines)

MAX_LINE = 300


@dataclass
class ForensicSignal:
    path: str
    line: int
    text: str                    # exact source line (trimmed to MAX_LINE)
    detector: str                # id from CHECKS
    measurement: str = ""        # exact numbers, only for detectors that count something


# id -> what is looked for (public, shown on every report)
CHECKS: dict[str, str] = {
    "draws_while_compiling": "Draws while their pipeline still compiles",
    "rt_unbuilt": "Ray tracing over structures that are not built yet",
    "vendor_drop": "Shaders or passes left out on one GPU vendor",
    "pipeline_skip_list": "Shaders or pipelines skipped by a list",
    "title_watchdog": "The game's own watchdog",
    "host_float": "Host float shortcuts instead of console float rules",
    "fast_fp": "Relaxed (fast) shader math flags",
    "multiply_rules": "Simplified console multiply rules",
    "precise_removed_by_tool": "Tools that remove `precise` from shaders",
    "replacement_precise": "`precise` in replacement shaders compared with the same files in other builds",
    "shader_loop_discard": "Replacement shaders with a loop cap and discard",
    "empty_shader": "Empty replacement shaders",
    "shadow_atlas": "Shadow atlas format changes",
    "mip_bias": "Texture mip bias of -2.0 or lower",
    "automatic_settings": "Graphics settings changed automatically",
    "driver_profile": "Changes to the global NVIDIA driver profile",
    "overlay_scale": "Scaling of the UI layer",
    "game_patch": "Patches of the game executable at fixed addresses",
    "default_console": "Default console profile",
    "default_scale": "Default render or upscaler scale",
    "default_framegen": "Default frame generation",
    "default_rt": "Default ray-traced shadows",
    "default_sharpening": "Default sharpening",
}

_SETTINGS_PATH = re.compile(r"launcher|settings|config|preset|default|first_?(?:run|launch)|"
                            r"(?:^|[/_-])(?:env|cli|main|args|profiles?)\b", re.I)
_UPSCALE_PATH = re.compile(_SETTINGS_PATH.pattern + r"|dlss|fsr|upscal|scale|rcas|nis", re.I)

# (check, path filter, pattern, report every match instead of the most telling one per name and file)
_LINE_RULES: list[tuple[str, re.Pattern | None, re.Pattern, bool]] = [
    ("draws_while_compiling", None,
     re.compile(r"(?:COMPILE_ASYNC|PIPELINE_(?:WAIT|DROP|SKIP)_MS|ASYNC_GRACE)\b|"
                r"\b(?:is_async_geometry|skip_unbuilt_pso|drop_unbuilt_draw|parse_wait_budget)\b"), False),
    ("rt_unbuilt", None, re.compile(r"drop_unbuilt", re.I), False),
    ("vendor_drop", None,
     re.compile(r"AMD_GLASS_PREPASS|glass_(?:left_out|driver)|skip_glass|(?:AMD|NVIDIA|NV|INTEL)_SKIP_|"
                r"vendor_shader_blacklist|drop_vendor_shader|skip_shader_for_vendor|blacklisted_shader_hash", re.I), False),
    ("pipeline_skip_list", None, re.compile(r"(?:SKIP|REFUSE|DROP)_(?:PIPELINES|SHADERS|PROGRAMS?)\b"), False),
    ("title_watchdog", None, re.compile(r"title_watchdog", re.I), False),
    ("host_float", None, re.compile(r"(?:HOST|RDNA)_FLOAT(?![A-Z])|\bhost_float_bits\b"), False),
    ("fast_fp", None,
     re.compile(r"(?:FAST_FP|FAST_MUL_LEGACY|CLASS_CONE_MUL|LLVM_FAST_MATH)(?![A-Z])|FastFpMode|"
                r"fast_fp_mode|\benable_fast_math\b|(?:fast_math_flags|fmf)\s*=\s*0x1[fF]\b"), False),
    ("multiply_rules", None,
     re.compile(r"(?:LEGACY_MUL(?:_ZERO_SIGN)?|FLM3|FLM_FMAD|FMAD_CONTRACT|FMA_SPLIT|STRICT_FP)(?![A-Z])"), False),
    ("precise_removed_by_tool", None,
     re.compile(r"(?:strip|remove|drop)_precise\b|\.replace\(\s*[\"']precise\s+[\"']\s*,\s*[\"'][\"']\s*\)", re.I), False),
    ("shadow_atlas", None,
     re.compile(r"\bshadow_atlas\b.*(?:sqrt\(|<<\s*\d|>>\s*\d)|"
                r"(?:unorm|r16|d16).*shadow_atlas.*(?:sqrt|bright|bias)", re.I), False),
    ("mip_bias", None,
     re.compile(r"(?:mip_?lod_?bias|mip_bias)\b[\"']?\s*[:=]\s*-\s*(?:[2-9]|\d{2,})(?:\.\d+)?f?\b", re.I), False),
    ("automatic_settings", _SETTINGS_PATH,
     re.compile(r"\bfn\s+(?:\w*(?:sanitize_for|sanitize_settings|low_vram|for_card|for_vram|clamp_for|force_low)\w*|"
                r"clamp_\w*(?:ultra|setting|preset|quality|resolution|texture|shadow)\w*|\w+_clamped|"
                r"(?:migrate|reset|lock|downgrade)_\w*(?:preset|setting|quality|resolution|texture|shadow)\w*)\s*[(<]|"
                r"\b(?:rt_ultra|shadow_soft_shadows)\b.*(?:migrate|clamp|force_auto|overwrite)|"
                r"[\"'][^\"']*\b(?:clamped|locked|forced|lowered)\s+(?:to|off)\b", re.I), True),
    ("driver_profile", None,
     re.compile(r"\bNvAPI_DRS_(?:SetSetting|SaveSettings|CreateProfile)\b|\bnvprofile::\w+\(", re.I), False),
    ("overlay_scale", None,
     re.compile(r"\b(?:scene_plane|overlay_plane)\b.*(?:presentation_size|downsample|lock_swapchain)|"
                r"\bfn\s+(?:for_planes|set_default_present_cap|picture_size)\b|scene plane sets the presentation size", re.I), True),
    ("game_patch", None,
     re.compile(r"\b(?:SPOTMETER_[A-Z0-9_]+|patch_game_rva|patch_title_bytes)\b|"
                r"(?:\b|_)poke\w*\b.*@\s*(?:0x)?[0-9a-f]{6,}|"
                r"\bfn\s+\w+\(\s*(?:blake3_hex|hash)\s*:\s*&str,\s*base\s*:\s*usize", re.I), True),
    # stock defaults (Menu Bias)
    ("default_console", _SETTINGS_PATH,
     re.compile(r"(?:console|profile)[\"']?\s*(?:[:=]|,)\s*(?:[\"']?series[-_ ]?s\b|ConsoleProfile::SeriesS)|"
                r"[\"']console[\"']\s*:\s*\(\s*[\"']Series S[\"']|\bdefault\b.*\bSeriesS\b", re.I), True),
    ("default_scale", _UPSCALE_PATH,
     re.compile(r"ASKED_SCALE.*0x3[fF]00_?0000|\bSeries_?X\s*=>\s*0?\.5f?\b|"  # DEC-063: default per console
                r"(?:upscaler_?scale|render_?scale|upscaler_mode)[\"']?.*"
                r"(?:unwrap_or\(\s*0\.5f?\s*\)|[:=,]\s*[\"']?0?\.5f?\b|[\"'](?:ultra_)?performance[\"'])", re.I), True),
    ("default_framegen", _SETTINGS_PATH,
     re.compile(r"frame_?gen(?:eration)?[\"']?\s*[:=,]\s*(?:true\b|[\"']?[2-4]x\b|[\"']on[\"']|FrameGen::X[2-4]|2\b)", re.I), True),
    ("default_rt", _SETTINGS_PATH,
     re.compile(r"(?:rt_(?:dynamic_)?shadows|rt_(?:sun|local)_shadows|ray_?traced_(?:sun|local)_shadows)[\"']?\s*[:=,]\s*"
                r"(?:false\b|[\"']?off\b|0\b)", re.I), True),
    ("default_sharpening", _UPSCALE_PATH,
     re.compile(r"(?:Target::Sharpening|(?:upscaler|rcas|nis)_sharp(?:ening|ness))[\"']?\s*(?:=>|[:=,]).*"
                r"(?:unwrap_or\(\s*0?\.\d*[1-9]|0?\.\d*[1-9]\d*f?\b)", re.I), True),
]

# lowercase text without which no line rule can match (see prefilter.GATE)
_GATE = ("compile_async", "pipeline_wait_ms", "pipeline_drop_ms", "pipeline_skip_ms", "async_grace",
         "is_async_geometry", "unbuilt", "parse_wait_budget", "glass", "_skip_", "vendor_shader", "for_vendor",
         "blacklisted_shader", "skip_p", "skip_shaders", "refuse_", "drop_p", "drop_shaders", "title_watchdog",
         "_float", "legacy_mul", "flm3", "flm_fmad", "fmad_contract", "fma_split", "strict_fp", "fast_", "fastfp", "class_cone_mul", "fmf", "_precise", "\"precise", "'precise", "shadow_atlas",
         "lod_bias", "lodbias", "mip_bias", "fn ", "clamped", "rt_ultra", "soft_shadows", "locked", "forced",
         "lowered", "reset", "nvapi_drs", "nvprofile", "scene_plane", "overlay_plane", "scene plane",
         "spotmeter_", "patch_game_rva", "patch_title_bytes", "poke", "console", "profile", "seriess", "seriesx", "series_x",
         "asked_scale", "upscaler", "render_scale", "renderscale", "framegen", "frame_gen", "_shadows",
         "sharpening", "_sharp")

# the line that says how a switch is set explains more than one that only uses it
_DEFAULT = re.compile(r"env::var|getenv|environ|GetEnvironment|^\s*[A-Z][A-Z0-9_]+\s*=")
_DEFINES = re.compile(r"unwrap_or|is_none_or|map_or|default|\b(?:fn|static|const|def)\b", re.I)

# HLSL entry-point & stub analysis
_HLSL_ENTRY = re.compile(
    r"^\s*(?:\[numthreads\([^\)]+\)\]\s*)?(?:void|float4|SV_Target\w*)\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(",
    re.M,
)
_HLSL_PRECISE = re.compile(r"\bprecise\b")
_HLSL_LOOP_DISCARD = re.compile(r"\bdiscard\s*;")
_HLSL_LOOP_CAP = re.compile(r"\b(?:for|while)\s*\([^)]*(?:128|256|64)\b")


def _is_empty_hlsl_stub(content: str) -> tuple[int, str] | None:
    """Detect replacement HLSL shaders whose main entry point has an empty/no-op body."""
    stripped = re.sub(r"//[^\n]*", "", content)
    stripped = re.sub(r"/\*.*?\*/", "", stripped, flags=re.S)
    m = re.search(r"\b(?:void|float4)\s+(main|CSMain|PSMain|VSMain|MSMain)\s*\([^)]*\)\s*(?::\s*\w+)?\s*\{([^}]*)\}",
                  stripped, re.S)
    if not m:
        return None
    body = re.sub(r"\s+", " ", m.group(2)).strip()
    if body in ("", "return;", "return float4(0, 0, 0, 0);", "return (float4)0;", "return 0;"):
        # Find exact line of the entry point in original content
        fn_name = m.group(1)
        for idx, line in enumerate(content.splitlines(), 1):
            if fn_name in line and "(" in line:
                return idx, line.strip()[:MAX_LINE]
    return None


_REPLACEMENT = re.compile(r"(?:^|/)replace[\w-]*/[^/]+\.hlsli?$", re.I)
_IEEE_STRICT = re.compile(r"[\"'\s]-Gis\b|D3DCOMPILE_IEEE_STRICTNESS")


def is_replacement(path: str) -> bool:
    return _REPLACEMENT.search(path) is not None


def replacement_precision(texts: dict[str, str]) -> dict[str, int]:
    """`precise` qualifiers per replacement shader file."""
    return {f: len(_HLSL_PRECISE.findall(t)) for f, t in texts.items() if is_replacement(f)}


def precision_reference(builds: list[dict[str, int]]) -> dict[str, int]:
    """Highest count found in any tracked build for the same shader file (named after its hash)."""
    out: dict[str, int] = {}
    for counts in builds:
        for path, n in counts.items():
            name = path.rsplit("/", 1)[-1].lower()
            out[name] = max(out.get(name, 0), n)
    return out


def _entry_line(content: str) -> tuple[int, str]:
    for idx, ln in enumerate(lines_of(content), 1):
        if _HLSL_ENTRY.match(ln) or "main(" in ln:
            return idx, ln.strip()[:MAX_LINE]
    return 1, lines_of(content)[0].strip()[:MAX_LINE]


def scan_replacement_precision(texts: dict[str, str], reference: dict[str, int]) -> list[ForensicSignal]:
    """One signal per folder that has less than half of the `precise` the same files have elsewhere."""
    folders: dict[str, dict[str, int]] = {}
    for path, n in replacement_precision(texts).items():
        folders.setdefault(path.rsplit("/", 1)[0], {})[path] = n
    strict = [f"{f}:{n}" for f, t in texts.items() if "Gis" in t or "IEEE_STRICT" in t
              for n, ln in enumerate(lines_of(t), 1) if _IEEE_STRICT.search(ln) and not COMMENT_LINE.search(ln)]
    out = []
    for folder, counts in sorted(folders.items()):
        best = {p: reference.get(p.rsplit("/", 1)[-1].lower(), 0) for p in counts}
        own, other = sum(counts.values()), sum(best.values())
        if own * 2 >= other or other - own < 100:
            continue
        worst = max(sorted(counts), key=lambda p: best[p] - counts[p])
        line, text = _entry_line(texts[worst])
        out.append(ForensicSignal(
            worst, line, text, "replacement_precise",
            f"The {len(counts)} shader files in {folder}/ contain {own} `precise` qualifiers. The same files "
            f"contain up to {other} in other tracked builds. This file: {counts[worst]} instead of {best[worst]}. "
            + (f"The compiler option for strict IEEE math (-Gis) appears at {', '.join(strict[:3])}." if strict else
               "No compiler option for strict IEEE math (-Gis) was found in this repository.")))
    return out


def scan_hlsl_corpus(shader_files: list[tuple[str, str]]) -> list[ForensicSignal]:
    """Empty entry points, and loop caps combined with a pixel discard, in replacement shaders."""
    signals: list[ForensicSignal] = []
    for path, content in shader_files:
        if stub := _is_empty_hlsl_stub(content):
            signals.append(ForensicSignal(path, *stub, "empty_shader"))
        if _HLSL_LOOP_DISCARD.search(content) and _HLSL_LOOP_CAP.search(content):
            idx, ln = next((i, l) for i, l in enumerate(lines_of(content), 1) if _HLSL_LOOP_DISCARD.search(l))
            signals.append(ForensicSignal(path, idx, ln.strip()[:MAX_LINE], "shader_loop_discard"))
    return signals


def scan_file_lines(path: str, content: str) -> list[ForensicSignal]:
    """Run the line rules on one file (comments, log lines and Rust tests are skipped)."""
    numbers = gated_lines(content, _GATE)
    if not numbers:
        return []
    lines = lines_of(content)
    tests = rust_test_lines(path, lines)
    rules = [r for r in _LINE_RULES if r[1] is None or r[1].search(path)]
    hits: dict[tuple[str, str], list[tuple[int, int, str]]] = {}
    for idx in numbers:
        line = lines[idx - 1]
        clipped = line.strip()[:MAX_LINE]
        if idx in tests or not clipped or LOG_LINE.search(line) or NO_BEHAVIOUR.search(line):
            continue
        comment = COMMENT_LINE.search(line)
        for check, _, pattern, every in rules:
            # a comment is accepted only as documentation of the overlay lock
            if (not comment or check == "overlay_scale") and (m := pattern.search(clipped)):
                rank = 0 if _DEFAULT.search(clipped) else 1 if _DEFINES.search(clipped) else 2
                hits.setdefault((check, "" if every else m.group(0).upper()), []).append((rank, idx, clipped))
    # two mechanisms in one file must not hide each other: one hit for each matched name, where
    # `HOST_FLOAT` and `host_float_bits` are one name
    for check, name in sorted(hits):
        if short := next((n for c, n in hits if c == check and n and n != name and name.startswith(n)), None):
            hits[check, short] += hits.pop((check, name))
    every = {check for check, _, _, all_lines in rules if all_lines}
    return [ForensicSignal(path, idx, text, check)
            for (check, _), found in sorted(hits.items(), key=lambda h: h[0])
            for _, idx, text in (found if check in every else [min(found)])]


def scan_texts(texts: dict[str, str], reference: dict[str, int] | None = None) -> list[ForensicSignal]:
    """Run the whole checklist on the source files of one build."""
    signals = [s for f, t in texts.items() for s in scan_file_lines(f, t)]
    signals += scan_hlsl_corpus([(f, t) for f, t in texts.items() if f.lower().endswith(SHADER_EXT)])
    return signals + scan_replacement_precision(texts, reference or {})
