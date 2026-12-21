"""ANF-21: AI answers are checked against strict Portwatch v2 schemas locally."""
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from portwatch import ai, schemas


SIMPLE = schemas.obj({"verdict": {"type": "string", "enum": ["agree", "disagree"]}, "reason": {"type": "string"}})


class TestValidate(unittest.TestCase):
    good = {"verdict": "agree", "reason": "Confirmed in context."}

    def test_good_answer_passes(self):
        schemas.validate(self.good, SIMPLE)

    def test_bad_answers_rejected(self):
        for bad in [
            {"verdict": "agree"},
            {"verdict": "maybe", "reason": ""},
            {"verdict": "agree", "reason": "x", "score": 100},
            {"verdict": 1, "reason": "x"},
        ]:
            with self.assertRaises(schemas.SchemaError, msg=bad):
                schemas.validate(bad, SIMPLE)

    def test_review_schema_validation(self):
        good = {"items": [{
            "id": "L0", "verdict": "deviation", "category": "P2", "impact_units": 3,
            "is_switch": False, "switch_default_on": None, "default_evidence": None,
            "menu_switch": False, "menu_evidence": None, "upper_limit": False, "disables_safety_check": False,
            "quote": "flags |= FAST_FP;", "reason": "Enables fast-math in shader compilation.",
            "technical_note": "Sets FAST_FP in shader emitter.", "needs": [],
        }]}
        schemas.validate(good, schemas.REVIEW)
        good["items"][0]["impact_units"] = 9
        with self.assertRaises(schemas.SchemaError):
            schemas.validate(good, schemas.REVIEW)
        good["items"][0]["impact_units"] = 1
        good["items"][0]["category"] = "H1"
        with self.assertRaises(schemas.SchemaError):
            schemas.validate(good, schemas.REVIEW)

    def test_repo_report_schema_validation(self):
        ans = {
            "fair_play": [{
                "area": "async_compute", "detail": "Moves RT work to async compute queue.",
                "source": "D1", "quote": "Async compute queue enabled.",
            }],
            "gpu": {"value": "both", "source": "D1", "quote": "Supports AMD and NVIDIA."},
            "platforms": [{"os": "windows", "native": True, "source": "D1", "quote": "Runs on Windows 11."}],
            "visual_issues": [{"area": "ray_tracing", "detail": "Water shimmer", "source": "D1", "quote": "Water shimmer."}],
            "fps_reports": [{"fps": 42, "hardware": "RTX 5080", "context": "gameplay", "source": "D1", "quote": "42 fps gameplay"}],
            "injection_attempt": False,
        }
        schemas.validate(ans, schemas.REPO_REPORT)
        with self.assertRaises(schemas.SchemaError):  # no AI-written summary or score
            schemas.validate({**ans, "summary": "Best build."}, schemas.REPO_REPORT)
        ans["platforms"] = [{"os": "solaris", "native": True, "source": "D1", "quote": "x"}]
        with self.assertRaises(schemas.SchemaError):
            schemas.validate(ans, schemas.REPO_REPORT)
        ans["platforms"] = []
        ans["fps_reports"] = [{"fps": 30, "hardware": None, "context": "lobby", "source": "D1", "quote": "30 fps"}]
        with self.assertRaises(schemas.SchemaError):
            schemas.validate(ans, schemas.REPO_REPORT)

    def test_adapter_rejects_broken_answer(self):
        class Broken(ai.Adapter):
            name = "broken"
            def _ask(self, prompt, schema, images, tmp):
                return {"verdict": "yes please"}, {}
        with self.assertRaises(ai.AIError):
            Broken().ask("p", SIMPLE)


class TestAdapterFlags(unittest.TestCase):
    def test_model_and_effort_passed_to_cli(self):
        seen = []
        events = (b'{"type":"item.completed","item":{"type":"agent_message"}}\n'
                  b'{"type":"turn.completed","usage":{"input_tokens":14000,"output_tokens":101}}\n')

        def fake_run(cmd, stdin, cwd, timeout):
            seen.append(cmd)
            if "codex" in cmd[0]:
                out = Path(cmd[cmd.index("-o") + 1])
                out.write_text(json.dumps({"verdict": "agree", "reason": "ok"}), encoding="utf-8")
                return subprocess.CompletedProcess(cmd, 0, events, b"")
            if "agy" in cmd[0]:
                payload = json.dumps({"event": "result", "result": {
                    "status": "SUCCESS", "structured_output": {"verdict": "agree", "reason": "ok"}}})
                return subprocess.CompletedProcess(cmd, 0, payload.encode("utf-8"), b"")
            payload = json.dumps({"is_error": False, "subtype": "success", "total_cost_usd": 0.05,
                                  "structured_output": {"verdict": "agree", "reason": "ok"}})
            return subprocess.CompletedProcess(cmd, 0, payload.encode("utf-8"), b"")

        with mock.patch("portwatch.ai._resolve", side_effect=lambda name, o=None: name), \
                mock.patch("portwatch.ai._run", side_effect=fake_run):
            first, second = ai.make("claude", model="claude-opus-5-5", effort="high"), ai.make(
                "codex", model="gpt-6.3-astra", effort="high")
            first.ask("p", SIMPLE)
            second.ask("p", SIMPLE)
            ai.make("antigravity", model="gemini-4-hydrogen-medium", effort="medium").ask("p", SIMPLE)

        self.assertEqual(seen[0][seen[0].index("--model") + 1], "claude-opus-5-5")
        self.assertEqual(seen[0][seen[0].index("--effort") + 1], "high")
        self.assertEqual(seen[1][seen[1].index("-m") + 1], "gpt-6.3-astra")
        self.assertIn('model_reasoning_effort="high"', seen[1])
        self.assertEqual(seen[2][seen[2].index("--model") + 1], "gemini-4-hydrogen-medium")
        self.assertEqual(seen[2][seen[2].index("--effort") + 1], "medium")
        self.assertEqual((first.finished, first.cost_usd, second.finished, second.tokens), (1, 0.05, 1, 14101))
        self.assertIn("0.05 USD", first.usage())

    def test_dec043_codex_runs_isolated_and_an_answer_with_a_tool_call_is_thrown_away(self):
        def run_with(kind):
            def fake_run(cmd, stdin, cwd, timeout):
                self.assertIn("--ignore-user-config", cmd)
                self.assertIn("--json", cmd)
                for f in ("shell_tool", "unified_exec", "code_mode_host", "apps", "plugins", "view_image"):
                    self.assertEqual(cmd[cmd.index(f) - 1], "--disable")
                for setting in ('web_search="disabled"', "agents.enabled=false"):
                    self.assertEqual(cmd[cmd.index(setting) - 1], "-c")
                Path(cmd[cmd.index("-o") + 1]).write_text('{"verdict": "agree", "reason": "ok"}', encoding="utf-8")
                event = json.dumps({"type": "item.completed", "item": {"type": kind}})
                return subprocess.CompletedProcess(cmd, 0, event.encode(), b"")
            with mock.patch("portwatch.ai._resolve", side_effect=lambda name, o=None: name), \
                    mock.patch("portwatch.ai._run", side_effect=fake_run):
                return ai.make("codex").ask("p", SIMPLE)

        self.assertEqual(run_with("reasoning").data["verdict"], "agree")
        for kind in ("command_execution", "mcp_tool_call", "web_search", "file_change", "tool_call"):
            with self.assertRaises(ai.AIError, msg=kind):
                run_with(kind)

    def test_antigravity_answer_is_thrown_away_after_a_tool_step_and_its_chat_is_removed(self):
        conv = "54f1f203-067c-4ad9-bd57-4fa8bc1420fc"

        def run_with(kind):
            cleaned = []

            def fake_run(cmd, stdin, cwd, timeout):
                if "conversations" in cmd:
                    cleaned.append(cmd[1:])
                    return subprocess.CompletedProcess(cmd, 0, b"", b"")
                deny = json.loads(cmd[cmd.index("--settings") + 1])["permissions"]["deny"]
                for tool in ("read_file(*)", "command(*)", "write_file(*)", "search_web(*)", "mcp(*)"):
                    self.assertIn(tool, deny)
                self.assertIn("--no-server", cmd)
                events = [{"event": "step_update", "step_update": {"conversation_id": conv, "step_type": k}}
                          for k in ("user_input", kind, "agent_response")]
                events.append({"event": "result", "result": {
                    "conversation_id": conv, "status": "SUCCESS", "usage": {"total_tokens": 7},
                    "structured_output": {"verdict": "agree", "reason": "ok"}}})
                return subprocess.CompletedProcess(cmd, 0, "\n".join(map(json.dumps, events)).encode(), b"")
            with mock.patch("portwatch.ai._resolve", side_effect=lambda name, o=None: name), \
                    mock.patch("portwatch.ai._run", side_effect=fake_run):
                try:
                    res = ai.make("antigravity").ask("p", SIMPLE)
                except ai.ToolUse:
                    res = None
            for cmd in cleaned:   # exactly the chat of this call, never "all" or "older than"
                self.assertEqual(cmd, ["conversations", "clean", "--yes", conv])
            return res, len(cleaned)

        res, cleaned = run_with("finish")
        self.assertEqual((res.data["verdict"], res.tokens, cleaned), ("agree", 7, 1))
        for kind in ("tool", "subagent", "something_new"):
            self.assertEqual(run_with(kind), (None, 2), kind)

    def test_claude_leftovers_are_removed_only_when_empty(self):
        with tempfile.TemporaryDirectory() as home, mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": home}):
            empty = Path(home) / "projects" / "C--Temp-pw-ai-1" / "memory"
            used = Path(home) / "projects" / "C--Temp-pw-ai-2" / "memory"
            empty.mkdir(parents=True)
            used.mkdir(parents=True)
            (used / "note.md").write_text("x", encoding="utf-8")
            for n in ("1", "2"):
                ai.make("claude")._tidy(rf"C:\Temp\pw-ai-{n}")
            self.assertFalse(empty.parent.exists())
            self.assertTrue((used / "note.md").exists())


if __name__ == "__main__":
    unittest.main()
