"""Load config.toml and .env (stdlib only, DEC-005)."""
from __future__ import annotations

import os
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parent.parent
SLUG = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
GPU_VALUES = {"amd", "nvidia", "both", "unknown"}
OS_VALUES = {"windows", "linux", "macos"}
GONE_KINDS = {"not_found", "dmca"}
HOST_TYPES = {"github", "gitea", "gitlab"}
AI_ROLES = {"primary", "triage", "reviewer", "checker", "history", "images"}
ADAPTER_EFFORTS = {
    "claude": {"low", "medium", "high", "xhigh", "max"},
    "codex": {"low", "medium", "high", "xhigh", "max", "ultra"},
    "antigravity": {"low", "medium", "high", "xhigh", "max"},
}
# parallel work (DEC-038): builds at once, and AI calls at once per CLI across all builds
PARALLEL_DEFAULTS = {"builds": 4, "claude": 4, "codex": 4, "antigravity": 2}
ALL_EFFORTS = set().union(*ADAPTER_EFFORTS.values())


@dataclass
class RepoCfg:
    slug: str
    upstream: str | None = None
    gpu: str = "unknown"
    os: list[str] = field(default_factory=list)
    low_end: bool = False
    wip: bool = False
    operator_build: bool = False   # developed by the operator of this site: disclosed, no overrides (DEC-041)
    not_shipped: tuple[str, ...] = ()   # folders that are not part of the released package (DEC-042)
    not_shipped_note: str = ""          # public reason, required with not_shipped
    status: str = "active"
    web_url_override: str | None = None
    host_type_override: str | None = None
    gone_kind: str | None = None
    gone_since: str | None = None

    @property
    def web_url(self) -> str:
        if self.web_url_override:
            u = self.web_url_override.rstrip("/")
            return u[:-4] if u.endswith(".git") else u
        return f"https://github.com/{self.slug}"

    @property
    def is_github(self) -> bool:
        return self.web_url.startswith("https://github.com/")

    @property
    def host_type(self) -> str:
        if self.host_type_override:
            return self.host_type_override
        if self.is_github:
            return "github"
        if "gitlab." in self.web_url:
            return "gitlab"
        return "gitea"  # Forgejo / Gitea (e.g. git.gtahub.st, codefloe.com)

    @property
    def url(self) -> str:
        return f"{self.web_url}.git"

    def blob_url(self, rev: str | None, path: str, line: int | None = None) -> str:
        if not rev:
            return self.web_url
        safe_path = quote(path.lstrip("/"), safe="/")
        anchor = f"#L{line}" if line else ""
        if self.host_type == "github":
            return f"{self.web_url}/blob/{rev}/{safe_path}{anchor}"
        if self.host_type == "gitlab":
            return f"{self.web_url}/-/blob/{rev}/{safe_path}{anchor}"
        return f"{self.web_url}/src/commit/{rev}/{safe_path}{anchor}"

    @property
    def contributors_url(self) -> str:
        """Page of the hoster that lists the contributors."""
        page = {"github": "/graphs/contributors", "gitlab": ""}.get(self.host_type, "/activity/contributors")
        return self.web_url + page

    def commit_url(self, sha: str | None) -> str | None:
        if not sha:
            return None
        if self.host_type == "gitlab":
            return f"{self.web_url}/-/commit/{sha}"
        return f"{self.web_url}/commit/{sha}"


@dataclass
class AiCfg:
    primary: str = "claude"         # Stage B fidelity review + repo report
    reviewer: str | None = "codex"  # second audit, always another AI than primary
    checker: str | None = "antigravity"  # tries to refute confirmed findings, a third AI (DEC-047)
    triage: str | None = None       # Stage A candidate pre-sort (defaults to primary)
    history: str | None = None      # legacy/optional
    images: str = "claude"          # legacy/optional
    models: dict = field(default_factory=dict)
    efforts: dict = field(default_factory=dict)
    timeout: int = 600

    def adapter_for(self, role: str) -> str | None:
        if role in ("reviewer", "checker"):
            return getattr(self, role)
        return getattr(self, role, None) or self.primary

    def model_for(self, role: str) -> str | None:
        name = self.adapter_for(role)
        return self.models.get(role) or (self.models.get(name) if name else None)

    def effort_for(self, role: str) -> str | None:
        name = self.adapter_for(role)
        return self.efforts.get(role) or (self.efforts.get(name) if name else None)


@dataclass
class Config:
    data_dir: Path
    repos: list[RepoCfg] = field(default_factory=list)
    ai: AiCfg = field(default_factory=AiCfg)
    site: dict = field(default_factory=dict)
    parallel: dict = field(default_factory=lambda: dict(PARALLEL_DEFAULTS))


def _not_shipped(r: dict) -> tuple[str, ...]:
    """Folders left out of the audit. Published with the reason, never allowed for the operator's own build."""
    dirs = r.get("not_shipped", [])
    if not isinstance(dirs, list) or any(
            not isinstance(d, str) or not d.endswith("/") or d.startswith("/") or ".." in d or "\\" in d or d == "./"
            for d in dirs):
        raise ValueError(f"{r['slug']}: not_shipped must be a list of folders like \"old/engine/\"")
    if dirs and not str(r.get("not_shipped_note", "")).strip():
        raise ValueError(f"{r['slug']}: not_shipped needs a public reason in not_shipped_note")
    if dirs and r.get("operator_build"):
        raise ValueError(f"{r['slug']}: not_shipped is not allowed for the operator's own build (DEC-041)")
    return tuple(dirs)


def load(path: Path | None = None) -> Config:
    path = path or ROOT / "config.toml"
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    data_dir = ROOT / raw.get("data_dir", "data")
    repos = []
    for r in raw.get("repo", []):
        raw_os = r.get("os", [])
        if isinstance(raw_os, str) or not isinstance(raw_os, list):
            raise ValueError(f"{r['slug']}: os must be a list of {sorted(OS_VALUES)}")
        os_list = list(dict.fromkeys(str(x).strip().lower() for x in raw_os if str(x).strip()))
        if any(x not in OS_VALUES for x in os_list):
            raise ValueError(f"{r['slug']}: os must only contain {sorted(OS_VALUES)}")
        raw_url = r.get("url")
        if raw_url is not None and (not isinstance(raw_url, str) or not raw_url.startswith("https://")):
            raise ValueError(f"{r['slug']}: url must be an https:// URL")
        host_type = r.get("host_type")
        if host_type is not None and host_type not in HOST_TYPES:
            raise ValueError(f"{r['slug']}: host_type must be one of {sorted(HOST_TYPES)}")
        gone_kind = r.get("gone_kind")
        if gone_kind is not None and gone_kind not in GONE_KINDS:
            raise ValueError(f"{r['slug']}: gone_kind must be one of {sorted(GONE_KINDS)}")
        cfg = RepoCfg(
            slug=r["slug"], upstream=r.get("upstream"), gpu=r.get("gpu", "unknown"),
            os=os_list, low_end=bool(r.get("low_end", False)), wip=bool(r.get("wip", False)),
            operator_build=bool(r.get("operator_build", False)),
            not_shipped=_not_shipped(r), not_shipped_note=str(r.get("not_shipped_note", "")).strip(),
            status=r.get("status", "active"), web_url_override=raw_url,
            host_type_override=host_type, gone_kind=gone_kind, gone_since=r.get("gone_since"),
        )
        for s in filter(None, [cfg.slug, cfg.upstream]):
            if not SLUG.match(s):
                raise ValueError(f"invalid repo slug {s!r} (expected owner/name)")
        if cfg.gpu not in GPU_VALUES:
            raise ValueError(f"{cfg.slug}: gpu must be one of {sorted(GPU_VALUES)}")
        repos.append(cfg)
    a = raw.get("ai", {})
    if unknown := a.keys() - AI_ROLES - {"timeout", "models", "efforts"}:
        raise ValueError(f"ai: unknown keys {sorted(unknown)}")
    efforts = {k: str(v).strip().lower() for k, v in dict(a.get("efforts", {})).items() if str(v).strip()}
    aicfg = AiCfg(
        primary=a.get("primary", "claude"),
        reviewer=a.get("reviewer", "codex") or None,
        checker=a.get("checker", "antigravity") or None,
        triage=a.get("triage") or None,
        history=a.get("history") or None,
        images=a.get("images", "claude"),
        models=dict(a.get("models", {})),
        efforts=efforts,
        timeout=int(a.get("timeout", 600)),
    )
    for role in sorted(AI_ROLES):  # ANF-20: a typo stops here, before the first paid call
        if (name := getattr(aicfg, role)) is not None and name not in ADAPTER_EFFORTS:
            raise ValueError(f"ai.{role}: unknown AI {name!r}, use one of {sorted(ADAPTER_EFFORTS)}")
    for key, level in efforts.items():
        if key in ADAPTER_EFFORTS:
            allowed = ADAPTER_EFFORTS[key]
        elif key in AI_ROLES:
            target = aicfg.adapter_for(key)
            allowed = ADAPTER_EFFORTS.get(target, ALL_EFFORTS) if target else ALL_EFFORTS
        else:
            raise ValueError(f"ai.efforts.{key}: unknown role or adapter")
        if level not in allowed:
            raise ValueError(f"ai.efforts.{key}: must be one of {sorted(allowed)}")
    if not aicfg.reviewer or aicfg.reviewer == aicfg.primary:
        raise ValueError("ai.reviewer must be a different AI than ai.primary (two separate audits)")
    if not aicfg.checker or aicfg.checker in (aicfg.primary, aicfg.reviewer):
        raise ValueError("ai.checker must be a third AI, different from ai.primary and ai.reviewer")
    parallel = {**PARALLEL_DEFAULTS, **raw.get("parallel", {})}
    for key, n in parallel.items():
        if key not in PARALLEL_DEFAULTS or type(n) is not int or not 1 <= n <= 16:
            raise ValueError(f"parallel.{key}: known keys are {sorted(PARALLEL_DEFAULTS)}, values 1 to 16")
    return Config(data_dir=data_dir, repos=repos, ai=aicfg, site=dict(raw.get("site", {})), parallel=parallel)


def load_env(path: Path | None = None) -> None:
    """Read KEY=VALUE lines from .env into os.environ (existing values win)."""
    path = path or ROOT / ".env"
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"'))
