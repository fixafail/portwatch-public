"""Exchangeable AI adapters (ANF-20) with tools disabled (DEC-011).

Every call:
- runs in a fresh, empty temporary directory,
- gets the prompt through stdin (never on the command line),
- must answer through a JSON schema (structured output),
- has no usable tools and does not see the personal settings of this computer (DEC-043): Claude
  `--tools ""`; Codex without user configuration and with every tool feature off, and an answer is
  thrown away if its event log shows a tool call; Antigravity with a deny list for every kind of
  tool and the same rule for its event log,
- changes nothing in the CLIs the owner also uses for other work: every restriction is an option of
  this one call, no settings file is written, and the traces of the call are removed (DEC-046).

Schemas must be "strict" compatible for all three CLIs: every property required,
`additionalProperties: false`, optional values as `["type", "null"]`.
"""
from __future__ import annotations

import base64
import json
import mimetypes
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import schemas

PROMPTS = Path(__file__).resolve().parent.parent / "prompts"


class AIError(RuntimeError):
    pass


class ToolUse(AIError):
    """The AI tried to use a tool. Its answer is thrown away."""


@dataclass
class AIResult:
    data: dict
    adapter: str
    model: str | None
    seconds: float
    denied_actions: list = field(default_factory=list)
    cost_usd: float | None = None
    tokens: int | None = None


def load_prompt(name: str) -> str:
    return (PROMPTS / "common.md").read_text(encoding="utf-8") + "\n" + \
           (PROMPTS / f"{name}.md").read_text(encoding="utf-8")


def wrap_data(text: str) -> str:
    """Untrusted repository material, fenced (prompts/common.md rule 1)."""
    return "<data>\n" + text.replace("</data>", "</ data>") + "\n</data>"


def _resolve(name: str, override: str | None = None) -> str:
    if override:
        return override
    path = shutil.which(name)
    if not path:
        raise AIError(f"{name} not found in PATH")
    if path.lower().endswith((".cmd", ".bat")) and name == "claude":
        exe = Path(path).parent / "node_modules" / "@anthropic-ai" / "claude-code" / "bin" / "claude.exe"
        if exe.exists():
            return str(exe)  # avoid cmd.exe re-parsing JSON arguments
    return path


def _run(cmd: list[str], stdin: bytes, cwd: str, timeout: int) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env.pop("ANTHROPIC_LOG", None)
    try:
        return subprocess.run(cmd, input=stdin, capture_output=True, cwd=cwd, env=env, timeout=timeout)
    except subprocess.TimeoutExpired as e:
        raise AIError(f"{Path(cmd[0]).name} timed out after {timeout}s") from e


_LOCK = threading.Lock()


class Adapter:
    name = "base"
    supports_images = False
    setup = ""             # part of the cache key: answers given under other conditions are asked again
    finished = 0           # finished calls of this adapter object, for the summary of a run
    seconds = 0.0
    cost_usd = 0.0        # as reported by the CLI (claude)
    tokens = 0            # as reported by the CLI (codex)

    def __init__(self, model: str | None = None, timeout: int = 600, path: str | None = None,
                 effort: str | None = None):
        self.model = model
        self.timeout = timeout
        self.path = path
        self.effort = effort

    def ask(self, prompt: str, schema: dict, images: list[Path] | None = None) -> AIResult:
        if images and not self.supports_images:
            raise AIError(f"{self.name} adapter cannot look at images")
        start = time.monotonic()
        for last in (False, True):   # one more try after a thrown away answer, in a new empty folder
            try:
                with tempfile.TemporaryDirectory(prefix="pw-ai-") as tmp:
                    try:
                        data, meta = self._ask(prompt, schema, images or [], tmp)
                    finally:
                        self._tidy(tmp)
                break
            except ToolUse:
                if last:
                    raise
        if not isinstance(data, dict):
            raise AIError(f"{self.name}: no structured output")
        try:
            schemas.validate(data, schema)  # ANF-21: local check, broken answers are not stored
        except schemas.SchemaError as e:
            raise AIError(f"{self.name}: answer does not match the schema: {e}") from e
        res = AIResult(data, self.name, self.model, round(time.monotonic() - start, 1), **meta)
        with _LOCK:
            self.finished += 1
            self.seconds += res.seconds
            self.cost_usd += res.cost_usd or 0.0
            self.tokens += res.tokens or 0
        return res

    def usage(self) -> str:
        return (f"{self.name} {self.model or 'default model'}: {self.finished} calls, {self.seconds:.0f} s in total"
                + (f", {self.cost_usd:.2f} USD (list price reported by the CLI)" if self.cost_usd else "")
                + (f", {self.tokens} tokens" if self.tokens else ""))

    def _ask(self, prompt, schema, images, tmp):  # pragma: no cover - interface
        raise NotImplementedError

    def _tidy(self, tmp: str) -> None:
        """Remove what the CLI left behind for this one call outside the temporary folder."""


class ClaudeAdapter(Adapter):
    name = "claude"
    supports_images = True

    def _ask(self, prompt, schema, images, tmp):
        cmd = [_resolve("claude", self.path), "-p", "--tools", "", "--strict-mcp-config",
               "--setting-sources", "", "--no-session-persistence",
               "--json-schema", json.dumps(schema)]
        if self.model:
            cmd += ["--model", self.model]
        if self.effort:
            cmd += ["--effort", self.effort]
        if images:
            content = []
            for img in images:
                mt = mimetypes.guess_type(img.name)[0] or "image/png"
                content.append({"type": "image", "source": {
                    "type": "base64", "media_type": mt,
                    "data": base64.b64encode(img.read_bytes()).decode()}})
            content.append({"type": "text", "text": prompt})
            msg = {"type": "user", "message": {"role": "user", "content": content}}
            cmd += ["--input-format", "stream-json", "--output-format", "stream-json", "--verbose"]
            p = _run(cmd, (json.dumps(msg) + "\n").encode(), tmp, self.timeout)
            result = None
            for line in p.stdout.decode("utf-8", "replace").splitlines():
                try:
                    ev = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if ev.get("type") == "result":
                    result = ev
        else:
            cmd += ["--output-format", "json"]
            p = _run(cmd, prompt.encode("utf-8"), tmp, self.timeout)
            try:
                result = json.loads(p.stdout.decode("utf-8", "replace"))
            except json.JSONDecodeError:
                result = None
        if not result or result.get("is_error") or result.get("subtype") != "success":
            raise AIError(f"claude failed: {p.stderr.decode('utf-8', 'replace')[-400:]} "
                          f"{(result or {}).get('result', '')!s:.300}")
        return result.get("structured_output"), {"cost_usd": result.get("total_cost_usd")}

    def _tidy(self, tmp):
        """Claude creates an empty project folder per working directory. rmdir never deletes content."""
        base = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "projects"
        for path in {tmp, os.path.realpath(tmp)}:
            folder = base / re.sub(r"[^A-Za-z0-9]", "-", path)
            try:
                for d in (folder / "memory", folder):
                    if d.exists():
                        d.rmdir()
            except OSError:
                pass


# Codex has no single "no tools" option. `--sandbox read-only` alone still allows reading every local
# file, web search, and the MCP servers and apps of the user. An unknown name here is an error of the CLI.
CODEX_OFF = ("shell_tool", "unified_exec", "code_mode_host", "multi_agent", "apps", "plugins", "remote_plugin",
             "browser_use", "browser_use_external", "in_app_browser", "computer_use", "image_generation",
             "view_image", "tool_suggest", "sleep_tool", "goals", "hooks", "skill_mcp_dependency_install")
CODEX_ISOLATED = ["--ignore-user-config", "--ignore-rules", *[x for f in CODEX_OFF for x in ("--disable", f)],
                  "-c", 'web_search="disabled"', "-c", "agents.enabled=false"]
CODEX_HARMLESS = {"agent_message", "reasoning", "error"}


def codex_events(stdout: str) -> tuple[set[str], int | None]:
    """Kinds of actions besides plain text in the event log of one call, and the tokens used."""
    kinds, tokens = set(), None
    for line in stdout.splitlines():
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(ev, dict) and isinstance(ev.get("item"), dict):
            kinds.add(str(ev["item"].get("type")))
        if isinstance(ev, dict) and ev.get("type") == "turn.completed":
            u = ev.get("usage") or {}
            tokens = (u.get("input_tokens") or 0) + (u.get("output_tokens") or 0)
    return kinds - CODEX_HARMLESS, tokens


class CodexAdapter(Adapter):
    name = "codex"
    setup = "isolated-1"
    supports_images = True

    def _ask(self, prompt, schema, images, tmp):
        schema_file = Path(tmp) / "schema.json"
        out_file = Path(tmp) / "out.json"
        work = Path(tmp) / "work"
        work.mkdir()
        schema_file.write_text(json.dumps(schema), encoding="utf-8")
        cmd = [_resolve("codex", self.path), "exec", "--json", *CODEX_ISOLATED, "--sandbox", "read-only", "--ephemeral",
               "--skip-git-repo-check", "-C", str(work),
               "--output-schema", str(schema_file), "-o", str(out_file)]
        if self.model:
            cmd += ["-m", self.model]
        if self.effort:
            cmd += ["-c", f"model_reasoning_effort={json.dumps(self.effort)}"]
        for img in images:
            cmd += ["-i", str(img)]
        cmd.append("-")
        p = _run(cmd, prompt.encode("utf-8"), tmp, self.timeout)
        if p.returncode != 0 or not out_file.exists():
            raise AIError(f"codex failed ({p.returncode}): {p.stderr.decode('utf-8', 'replace')[-400:]}")
        actions, tokens = codex_events(p.stdout.decode("utf-8", "replace"))
        if actions:
            raise ToolUse(f"codex tried to use a tool, answer thrown away: {', '.join(sorted(actions))}")
        try:
            return json.loads(out_file.read_text(encoding="utf-8")), {"tokens": tokens}
        except json.JSONDecodeError as e:
            raise AIError(f"codex returned invalid JSON: {e}") from e


# Antigravity has no "no tools" option either. The deny list is given for one call and never saved; it
# also beats an "allow" rule in the personal settings. `deny: ["*"]` does not work, the kinds must be named.
AGY_DENY = ["read_file(*)", "write_file(*)", "command(*)", "unsandboxed(*)", "read_url(*)", "execute_url(*)",
            "search_web(*)", "mcp(*)"]
AGY_HARMLESS = {"user_input", "agent_response", "system_message", "finish"}
CONVERSATION = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")


def antigravity_events(stdout: str) -> tuple[set[str], dict, set[str]]:
    """Kinds of actions besides plain text, the final result and the conversation ids of one call."""
    kinds, result, ids = set(), {}, set()
    for line in stdout.splitlines():
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(ev, dict):
            continue
        for part in (ev.get("step_update"), ev.get("result")):
            if isinstance(part, dict) and CONVERSATION.fullmatch(str(part.get("conversation_id"))):
                ids.add(part["conversation_id"])
        if isinstance(ev.get("step_update"), dict):
            kinds.add(str(ev["step_update"].get("step_type")))
        if ev.get("event") == "result":
            result = ev.get("result") or {}
    return kinds - AGY_HARMLESS, result, ids


class AntigravityAdapter(Adapter):
    name = "antigravity"
    setup = "isolated-1"
    supports_images = False

    def _ask(self, prompt, schema, images, tmp):
        schema_file = Path(tmp) / "schema.json"
        schema_file.write_text(json.dumps(schema), encoding="utf-8")
        work = Path(tmp) / "work"
        work.mkdir()
        exe = _resolve("agy", self.path)
        cmd = [exe, "--input-format", "stream-json",
               "--output-format", "stream-json", "--json-schema", str(schema_file),
               "--sandbox", "--no-server", "--disable-slash-commands",
               "--settings", json.dumps({"permissions": {"deny": AGY_DENY}}),
               "--print-timeout", f"{self.timeout}s"]
        if self.model:
            cmd += ["--model", self.model]
        if self.effort:
            cmd += ["--effort", self.effort]
        msg = {"event": "user", "message": {"role": "user", "content": prompt}}
        p = _run(cmd, (json.dumps(msg) + "\n").encode("utf-8"), str(work), self.timeout + 30)
        actions, result, ids = antigravity_events(p.stdout.decode("utf-8", "replace"))
        if ids:   # only the conversations of this call, never others of the owner
            try:
                _run([exe, "conversations", "clean", "--yes", *sorted(ids)], b"", str(work), 60)
            except AIError:
                pass
        if actions:
            raise ToolUse(f"antigravity tried to use a tool, answer thrown away: {', '.join(sorted(actions))}")
        if result.get("status") != "SUCCESS":
            raise AIError(f"antigravity failed: {result.get('error') or p.stderr.decode('utf-8', 'replace')[-400:]}")
        return result.get("structured_output"), {"denied_actions": result.get("denied_actions") or [],
                                                 "tokens": (result.get("usage") or {}).get("total_tokens")}


ADAPTERS = {"claude": ClaudeAdapter, "codex": CodexAdapter, "antigravity": AntigravityAdapter}


def make(name: str, **kw) -> Adapter:
    if name not in ADAPTERS:
        raise AIError(f"unknown AI adapter {name!r}; choose from {sorted(ADAPTERS)}")
    return ADAPTERS[name](**kw)
