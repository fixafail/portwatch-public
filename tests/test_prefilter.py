"""Proof tests for the fidelity prefilter (ANF-27). Cases are real lines from tracked repos."""
import random
import re
import unittest
from re import _parser as sp

from portwatch import forensics
from portwatch import prefilter
from portwatch.prefilter import (GATE, GATE_HASH, PATTERNS, WEAK_HINTS, NameIndex, gated_lines, lines_of,
                                 match_line, scan_text, scan_texts, wanted, window)


class TestKeeps(unittest.TestCase):
    """Lines that must stay candidates (recall)."""

    def test_quoted_switch_names(self):
        for line in [
            'static const auto skip = ReadProgramFilter("XSX_SKIP_DRAW_PROGRAM");',
            'const SKIP_CPU_CHECK_ENV: &str = "VICTORY_SKIP_CPU_CHECK";',
            'let skip = std::env::var("VICTORY_SKIP_TO_IIS").unwrap_or_default();',
            'let drop = std::env::var("LARP_DROP_UNBUILT_RT").is_ok();',
        ]:
            self.assertIn("switch", match_line(line), line)

    def test_default_on_switch_behind_deref_is_code_not_comment(self):
        line = '*ON.get_or_init(|| std::env::var_os("VICTORY_EXACT_NO_WAIT").is_none_or(|v| v != "0"))'
        self.assertIn("switch", match_line(line))

    def test_switch_set_in_launch_scripts(self):
        self.assertIn("switch", match_line('$env:VICTORY_SKIP_BINK = "1"'))
        self.assertIn("switch", match_line("set XSX_DISABLE_TITLE_WATCHDOG=1"))

    def test_modern_fidelity_hints(self):
        self.assertIn("fast-math", match_line("let flags = FAST_FP | FAST_MUL_LEGACY;"))
        self.assertIn("async-pso", match_line("if is_async_geometry(pso) { return; }"))
        self.assertIn("driver-drs", match_line("NvAPI_DRS_SetSetting(hSession, hProfile, &s);"))
        self.assertIn("mip-bias", match_line("sampler.MipLODBias = -4.0f;"))
        self.assertIn("default-res", match_line('console: "series-s".into(),'))
        self.assertIn("default-res", match_line("        Console::SeriesX => 0.5,"))  # DEC-063
        self.assertNotIn("default-res", match_line("        Console::SeriesX => 0.75,"))

    def test_strong_words_and_skip_with_game_object(self):
        self.assertIn("hack", match_line("// HACK: skip the decoration bake for now"))
        self.assertIn("skip", match_line("if (skip_draw) return; // skip this draw"))
        self.assertIn("fake-ok", match_line("return S_OK; // fake: pretend the upload worked"))

    def test_game_memory_poke_in_launcher_defaults(self):
        self.assertIn("mem-poke", match_line('if not defined VICTORY_POKE set "VICTORY_POKE=b99f876b74d4a77f@71b6330:1"'))
        self.assertIn("mem-poke", match_line("VICTORY_POKE = 'b99f876b74d4a77f@71b6330:1'"))
        self.assertIn("mem-poke", match_line("write_u8(base + 0x71b6340, 1);"))
        self.assertEqual(match_line("let poke_count = 0;"), [])

    def test_raised_timeout(self):
        self.assertIn("timeout", match_line("const TIMEOUT_MS: u32 = u32::MAX;"))


class TestDrops(unittest.TestCase):
    """Noise that must not reach the AI (precision)."""

    def test_counters_and_api_constants(self):
        for line in [
            "let skipped = (all - self.front_dirty.len()) as u64;",
            "if is_ours(id) { S_OK } else { NO_PACKAGE }",
            "flags |= D3D12_GPU_BASED_VALIDATION_FLAGS_DISABLE_STATE_TRACKING;",
            "WaitForSingleObject(e, INFINITE);",
            "let infinite = !far.is_finite() || far > 1e30 || far <= near;",
        ]:
            self.assertEqual(match_line(line), [], line)

    def test_hle_vocabulary(self):
        self.assertEqual(match_line("fn vector_stub(code: &[u8], at: usize, stub: usize) -> Option<(usize, Vec<u8>)> {"), [])
        self.assertEqual(match_line("fn placeholder(block: usize) -> bool {"), [])

    def test_logs_comments_asserts_imports(self):
        for line in [
            'log::warn!("skipped draw {id}");',
            '"HWRT-SKIP bvh32 at B{}:{} ({off:#x}): {reason}",',
            "/// indicating that the call can be skipped or needs a global fallback.",
            " * the skip is only taken for empty passes",
            'assert_eq!(classify_texture_barrier(0, 0x10, 0x8, 0x80), TextureBarrierKind::Skip);',
            "use windows::Win32::System::Threading::{CreateEventW, INFINITE, WaitForSingleObject};",
            '%PSH% -NoProfile -ExecutionPolicy Bypass -File "%PS1%" -Check',
        ]:
            self.assertEqual(match_line(line), [], line)

    def test_reading_a_switch_alone_is_weak(self):
        self.assertEqual(match_line('let v = std::env::var("VICTORY_LOG_LEVEL");'), [])


class TestFiles(unittest.TestCase):
    def test_wanted(self):
        self.assertTrue(wanted("crates/victory-gpu/src/host.rs"))
        self.assertTrue(wanted("scripts/play.ps1"))
        for p in ["third_party/imgui/imgui.cpp", "tests/a.rs", "docs/x.md", "README.md",
                  "crates/x/examples/probe.rs", "crates/x/src/wave64_tests.rs", "Cargo.lock"]:
            self.assertFalse(wanted(p), p)

    def test_rust_test_block_in_the_middle_is_skipped_rest_scanned(self):
        src = "\n".join([
            "#[cfg(test)]",
            "mod tests {",
            '    fn t() { let x = "VICTORY_SKIP_IN_TEST"; }',
            "}",
            'let skip = std::env::var("VICTORY_SKIP_TO_IIS");',
        ])
        hits = scan_text("a.rs", src)
        self.assertEqual([c.line for c in hits], [5])


def samples(rx: re.Pattern, rnd: random.Random, count: int = 400) -> list[str]:
    """Random texts that match a pattern, built from its parsed form (every branch gets its turn)."""
    def one(tree):
        out = ""
        for op, arg in tree:
            name = str(op)
            if name == "LITERAL":
                out += chr(arg)
            elif name in ("ANY", "NOT_LITERAL"):
                out += " "
            elif name == "IN":
                options = [a for a in arg if str(a[0]) != "NEGATE"]
                if len(options) < len(arg):
                    out += " " if (sp.LITERAL, 32) not in options else "x"
                    continue
                kind, val = rnd.choice(options)
                out += {"LITERAL": lambda: chr(val), "RANGE": lambda: chr(rnd.randint(*val)),
                        "CATEGORY": lambda: {"CATEGORY_DIGIT": "7", "CATEGORY_SPACE": " "}.get(str(val), "a")}[str(kind)]()
            elif name == "BRANCH":
                out += one(rnd.choice(arg[1]))
            elif name == "SUBPATTERN":
                out += one(arg[3])
            elif name in ("MAX_REPEAT", "MIN_REPEAT"):
                low, high, sub = arg
                out += "".join(one(sub) for _ in range(rnd.randint(low, min(int(high), low + 2))))
        return out
    tree = sp.parse(rx.pattern, rx.flags & ~re.UNICODE)
    made = {one(tree) for _ in range(count)}
    if rx.flags & re.I:
        made |= {"".join(rnd.choice((c.lower(), c.upper())) for c in t) for t in made}
    return [t for t in made if rx.search(t)]


class TestGate(unittest.TestCase):
    """The fast first step may only skip lines that no pattern can match."""

    def test_every_strong_pattern_is_covered(self):
        rnd = random.Random(1)
        for hint, rx in PATTERNS:
            if hint in WEAK_HINTS:
                continue
            found = samples(rx, rnd)
            self.assertGreater(len(found), 1, hint)
            for text in found:
                self.assertEqual(gated_lines(f"a\n{text}\nb", GATE, GATE_HASH), [2], (hint, text))

    def test_every_line_detector_is_covered(self):
        rnd = random.Random(2)
        for det, _, rx, _ in forensics._LINE_RULES:
            found = samples(rx, rnd)
            self.assertGreater(len(found), 1, det)
            for text in found:
                self.assertEqual(gated_lines(f"a\n{text}\nb", forensics._GATE), [2], (det, text))

    def test_line_numbers_follow_git_not_unicode_line_breaks(self):
        text = "a\x0cb\u2028c\r\nskip draw\r\n\r\nskip draw"
        self.assertEqual(lines_of(text), ["a\x0cb\u2028c", "skip draw", "", "skip draw"])
        self.assertEqual([c.line for c in scan_text("a.cpp", text)], [2, 4])

    def test_json_is_read_for_defaults_only(self):
        self.assertEqual(scan_texts({"launcher/config.json": '"skip": "draw", "dummy": "texture"'}), [])
        hits = forensics.scan_texts({"launcher/config.json": '"x": 1,\n"console": "series-s"\n'})
        self.assertEqual([(h.line, h.detector) for h in hits], [(2, "default_console")])


class TestNameIndex(unittest.TestCase):
    """The AI must see where a switch gets its default and whether a menu shows it."""
    TEXTS = {
        "gpu/draw.rs": "fn draw() {\n" + "  work();\n" * 40 + "  if *COMPILE_ASYNC { return; } // skip draw\n}\n",
        "gpu/env.rs": 'static COMPILE_ASYNC: Lazy<bool> = flag("LARP_COMPILE_ASYNC", true);\n',
        "launcher/menu.rs": 'toggle(ui, "Async shaders", &mut cfg.compile_async);\n',
        "docs.rs": "// COMPILE_ASYNC is described here\n",
    }

    def test_default_and_menu_entry_from_other_files_are_found(self):
        lo, lines = window(self.TEXTS["gpu/draw.rs"], 42, 25)
        got = NameIndex(self.TEXTS, [("gpu/draw.rs", 42)]).related(
            self.TEXTS["gpu/draw.rs"], "gpu/draw.rs", 42, range(lo, lo + len(lines)), 16)
        self.assertEqual({p for p, _, _ in got}, {"gpu/env.rs", "launcher/menu.rs"})

    def test_result_does_not_depend_on_other_lines_of_the_build(self):
        texts = self.TEXTS | {"b.rs": "fn other() { skip_draw_of(COMPILE_ASYNC, LARP_COMPILE_ASYNC); }\n"}
        alone = NameIndex(texts, [("gpu/draw.rs", 42)])
        both = NameIndex(texts, [("b.rs", 1), ("gpu/draw.rs", 42)])
        args = (texts["gpu/draw.rs"], "gpu/draw.rs", 42, range(17, 44), 16)
        self.assertEqual(alone.related(*args), both.related(*args))



class TestSwitches(unittest.TestCase):
    def build(self, prefix):
        reads = "".join(f'fn s{i}() {{ std::env::var("{prefix}_NAME_{i}"); }}\n' for i in range(5))
        return {"a/lib.rs": reads + 'log("x", "%s_NAME_1");\n' % prefix + 'env::var("CARGO_MANIFEST_DIR");\n',
                "a/math.rs": f'/// Treats inputs as finite. Default on.\nfn calm() -> bool {{\n    flag("{prefix}_CALM", true)\n}}\n',
                "a/tests/x.rs": f'env::var("{prefix}_ONLY_TEST");\n',
                "a/print.rs": f'println!("{prefix}_CALM");\n// "{prefix}_COMMENT"\n'}

    def test_dec050_every_switch_is_listed_once_whatever_its_name(self):
        found = prefilter.scan_switches(self.build("VCRR"))
        self.assertEqual(sorted((c.path, c.line) for c in found), [("a/lib.rs", i) for i in range(1, 6)] + [("a/math.rs", 3)])
        calm = next(c for c in found if c.path == "a/math.rs")
        self.assertIn("Default on.", calm.switch)
        self.assertIn('>>     flag("PORT_CALM", true)', calm.switch)

    def test_dec050_same_switch_in_two_builds_is_the_same_question(self):
        shown = [[c.switch for c in prefilter.scan_switches(self.build(p))] for p in ("VCRR", "LARP")]
        self.assertEqual(*shown)
        self.assertNotIn("VCRR", str(shown))


class TestDefinitions(unittest.TestCase):
    TEXTS = {
        "src/dlss.rs": "/// Asks for a scale.\npub fn ask_scale(v: f32) {\n    if v > 1.0 {\n        return;\n    }\n"
                       "    store(v);\n}\n\nfn after() {}\n",
        "src/other.rs": "fn ask_scale() { other(); }\nstatic LIMIT_MS: u32 = 3000;\n",
        "src/use.rs": "fn start() {\n    dlss::ask_scale(0.5);\n    wait(LIMIT_MS);\n    env::var(\"PORT_SKIP_INTRO\");\n}\n",
        "a/x.rs": "fn install() {}\n", "b/x.rs": "fn install() {}\n", "c/x.rs": "fn install() {}\n",
        "d/x.rs": "fn install() {}\n",
    }

    def look(self, *names):
        return prefilter.Definitions(self.TEXTS, set(names)).blocks(list(names), "src/use.rs")

    def test_whole_definition_of_the_named_module_and_its_use(self):
        blocks = self.look("dlss::ask_scale()")
        self.assertEqual(blocks[0], ("src/dlss.rs", 1, self.TEXTS["src/dlss.rs"].split("\n")[:7]))
        self.assertIn("src/use.rs", [b[0] for b in blocks])
        self.assertNotIn("other();", str(blocks[0]))

    def test_constant_and_environment_variable(self):
        self.assertIn(("src/other.rs", 2, ["static LIMIT_MS: u32 = 3000;"]), self.look("LIMIT_MS"))
        self.assertIn("PORT_SKIP_INTRO", str(self.look("PORT_SKIP_INTRO")))

    def test_sentences_unknown_and_ambiguous_names_give_nothing(self):
        for name in ("the body of ask_scale", "nothing_like_this", "self", "", "../../etc/passwd", "install"):
            self.assertEqual(self.look(name), [], name)

    def test_dec050_short_name_is_found_only_in_the_named_module(self):
        """`switch::on` holds the default of many switches; it was ignored because of its length."""
        texts = {"core/src/switch.rs": "pub fn on(name: &str) -> bool {\n    read(name) == 1\n}\n",
                 "a/hooks.rs": "fn go() {\n    if larp_core::switch::on(\"X\") {}\n}\n", "b/x.rs": "fn on() {}\n"}
        look = lambda n: prefilter.Definitions(texts, {n}).blocks([n], "a/hooks.rs")
        self.assertEqual([b[0] for b in look("larp_core::switch::on")][:1], ["core/src/switch.rs"])
        self.assertNotIn("b/x.rs", [b[0] for b in look("larp_core::switch::on")])
        self.assertEqual((look("on"), look("other::on")), ([], []))

    def test_size_is_limited(self):
        texts = {"a.rs": "".join(f"fn f_{i:03}() {{\n" + "    call();\n" * 60 + "}\n" for i in range(90))}
        names = [f"f_{i:03}" for i in range(90)]
        blocks = prefilter.Definitions(texts, set(names)).blocks(names, "a.rs")
        self.assertLessEqual(sum(len(ln) for _, _, lines in blocks for ln in lines), prefilter.ITEM_CHARS)


if __name__ == "__main__":
    unittest.main()
