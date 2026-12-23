"""JSON schemas for Portwatch v2 AI answers ("strict" style: all properties required, no extras)."""
from __future__ import annotations

from .score import BIAS_IDS, CATEGORY_IDS

ALL_FINDING_CATS = CATEGORY_IDS + BIAS_IDS


def obj(props: dict) -> dict:
    return {"type": "object", "additionalProperties": False,
            "required": list(props), "properties": props}


TRIAGE = obj({"selected": {"type": "array", "items": {"type": "string"}}})

REVIEW = obj({"items": {"type": "array", "items": obj({
    "id": {"type": "string"},
    "verdict": {"type": "string", "enum": ["deviation", "menu_bias", "not_deviation", "unclear"]},
    "category": {"type": ["string", "null"], "enum": ALL_FINDING_CATS + [None]},
    "impact_units": {"type": "integer", "enum": [1, 2, 3]},
    "is_switch": {"type": "boolean"},
    "switch_default_on": {"type": ["boolean", "null"]},
    "default_evidence": {"type": ["string", "null"]},  # verbatim code that proves the default state
    "menu_switch": {"type": "boolean"},             # the player can turn it off in a launcher / game menu
    "menu_evidence": {"type": ["string", "null"]},  # verbatim code that proves the menu entry
    "upper_limit": {"type": "boolean"},             # only caps a quality level, not shown to be below Series X
    "disables_safety_check": {"type": "boolean"},   # DEC-017: game watchdog / crash check off -> always P1
    "quote": {"type": "string"},
    "reason": {"type": "string"},                   # 1-2 neutral, player-readable sentences
    "technical_note": {"type": "string"},           # brief factual engineering summary
    "needs": {"type": "array", "items": {"type": "string"}},  # code that is missing for a safe answer
})}})

CHECK = obj({"items": {"type": "array", "items": obj({
    "id": {"type": "string"},
    "refuted": {"type": "boolean"},
    "ground": {"type": ["string", "null"],
               "enum": ["not_in_effect", "same_result", "console_does_the_same", "misread", None]},
    "quote": {"type": "string"},                    # verbatim code that proves the refutation
    "reason": {"type": "string"},
})}})

EQUAL = obj({"items": {"type": "array", "items": obj({
    "id": {"type": "string"},
    "result": {"type": "string", "enum": ["applies", "differs", "wrong", "unclear"]},
    "quote": {"type": "string"},                    # verbatim code of this build
    "default_evidence": {"type": ["string", "null"]},
    "reason": {"type": "string"},
    "needs": {"type": "array", "items": {"type": "string"}},    # names whose code is missing
})}})
MENU = obj({"items": {"type": "array", "items": obj({
    "id": {"type": "string"},
    "menu": {"type": "string", "enum": ["yes", "no"]},
    "quote": {"type": "string"},                    # the menu entry
    "path_quote": {"type": "string"},               # where the chosen value is read (DEC-063)
    "default": {"type": "string", "enum": ["on", "off"]},   # off: the build itself switches the effect off
    "default_quote": {"type": "string"},
    "reason": {"type": "string"},
    "needs": {"type": "array", "items": {"type": "string"}},
})}})

# DEC-064: the menu check before DEC-063, kept only to find its stored answers
MENU_V1 = obj({"items": {"type": "array", "items": obj({
    "id": {"type": "string"},
    "menu": {"type": "string", "enum": ["yes", "no"]},
    "quote": {"type": "string"},
    "default": {"type": "string", "enum": ["on", "off"]},
    "default_quote": {"type": "string"},
    "reason": {"type": "string"},
    "needs": {"type": "array", "items": {"type": "string"}},
})}})

EFFECT = obj({"items": {"type": "array", "items": obj({
    "id": {"type": "string"},
    "effect": {"type": "string", "enum": ["shown", "not_shown"]},
    "default_proof": {"type": "string", "enum": ["fits", "wrong", "none"]},
    "quote": {"type": "string"},                    # verbatim code that decides the effect
    "reason": {"type": "string"},
})}})

PERF = obj({"items": {"type": "array", "items": obj({     # DEC-066: information only, never points
    "id": {"type": "string"},
    "saves_work": {"type": "string", "enum": ["yes", "no", "unclear"]},
    "how": {"type": "string", "enum": ["skips_work", "lower_resolution", "fewer_samples", "lower_detail",
                                       "cheaper_math", "less_cpu_work", "other", "none"]},
    "quote": {"type": "string"},                    # verbatim code that leaves the work out or keeps it
    "fps_quote": {"type": "string"},                # a measured number from the commit message, or empty
    "reason": {"type": "string"},
})}})

PRESET = obj({"items": {"type": "array", "items": obj({   # DEC-069: a Menu Bias value set only by a preset file
    "id": {"type": "string"},
    "applied": {"type": "string", "enum": ["yes", "no", "unclear"]},
    "quote": {"type": "string"},                    # verbatim code that applies the preset, or shows the choice
    "reason": {"type": "string"},
})}})

GROUPS = obj({"groups": {"type": "array", "items": {"type": "array", "items": {"type": "string"}}}})

_SOURCED = {"source": {"type": "string"}, "quote": {"type": "string"}}

REPO_REPORT = obj({
    "fair_play": {"type": "array", "items": obj({
        "area": {"type": "string", "enum": [
            "cpu_threading", "memory_allocator", "shader_accuracy", "async_compute",
            "command_submission", "streaming_io", "bugfix_cleanup", "other",
        ]},
        "detail": {"type": "string"},
        **_SOURCED,
    })},
    "gpu": obj({
        "value": {"type": "string", "enum": ["amd", "nvidia", "both", "unknown"]},
        "source": {"type": ["string", "null"]},
        "quote": {"type": ["string", "null"]},
    }),
    "platforms": {"type": "array", "items": obj({
        "os": {"type": "string", "enum": ["windows", "linux", "macos"]},
        "native": {"type": "boolean"},
        **_SOURCED,
    })},
    "visual_issues": {"type": "array", "items": obj({
        "area": {"type": "string", "enum": [
            "ray_tracing", "lighting_shadows", "textures_shaders", "glitches", "other",
        ]},
        "detail": {"type": "string"},
        **_SOURCED,
    })},
    "fps_reports": {"type": "array", "items": obj({
        "fps": {"type": "number"},
        "hardware": {"type": ["string", "null"]},
        "context": {"type": "string", "enum": ["gameplay", "menu", "cutscene", "unknown"]},
        **_SOURCED,
    })},
    "injection_attempt": {"type": "boolean"},
})


class SchemaError(ValueError):
    pass


def validate(value, schema: dict, path: str = "$") -> None:
    """Small local validator (ANF-21): type, enum, required, additionalProperties=false,
    items, anyOf. CLIs enforce the schema too; this is the local second line of defence."""
    if "anyOf" in schema:
        errors = []
        for sub in schema["anyOf"]:
            try:
                validate(value, sub, path)
                return
            except SchemaError as e:
                errors.append(str(e))
        raise SchemaError(f"{path}: no anyOf branch matched ({'; '.join(errors)})")
    types = schema.get("type")
    if types is not None:
        types = types if isinstance(types, list) else [types]
        checks = {
            "object": lambda v: isinstance(v, dict),
            "array": lambda v: isinstance(v, list),
            "string": lambda v: isinstance(v, str),
            "boolean": lambda v: isinstance(v, bool),
            "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
            "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
            "null": lambda v: v is None,
        }
        if not any(checks[t](value) for t in types):
            raise SchemaError(f"{path}: expected {types}, got {type(value).__name__}")
    if "enum" in schema and value not in schema["enum"]:
        raise SchemaError(f"{path}: {value!r} not in {schema['enum']}")
    if isinstance(value, dict) and "properties" in schema:
        for k in schema.get("required", []):
            if k not in value:
                raise SchemaError(f"{path}: missing {k!r}")
        if schema.get("additionalProperties") is False:
            extra = set(value) - set(schema["properties"])
            if extra:
                raise SchemaError(f"{path}: unexpected {sorted(extra)}")
        for k, v in value.items():
            if k in schema["properties"]:
                validate(v, schema["properties"][k], f"{path}.{k}")
    if isinstance(value, list) and "items" in schema:
        for i, v in enumerate(value):
            validate(v, schema["items"], f"{path}[{i}]")
