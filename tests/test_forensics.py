"""Proof tests for the deterministic checklist (portwatch/forensics.py). Lines come from tracked builds."""
import unittest

from portwatch import forensics
from portwatch.forensics import (CHECKS, precision_reference, replacement_precision, scan_file_lines,
                                 scan_hlsl_corpus, scan_replacement_precision, scan_texts)

CASES = [
    ("crates/larp-gpu/src/make.rs", 'let on = std::env::var("LARP_COMPILE_ASYNC").is_ok_and(|v| v.trim() == "1");', "draws_while_compiling"),
    ("crates/larp-gpu/src/viking_drop.rs", 'pub(crate) const SWITCH: &str = "VIKING_PIPELINE_DROP_MS";', "draws_while_compiling"),
    ("crates/larp-gpu/src/make.rs", 'crate::viking_drop::budget(std::env::var("LARP_PIPELINE_WAIT_MS").ok())', "draws_while_compiling"),
    ("launcher/bin/extra-env.defaults.txt", "LARP_COMPILE_ASYNC=1", "draws_while_compiling"),
    ("crates/vcrr-gpu/src/rt.rs", "pub(crate) fn drop_unbuilt_walk(is_amd: bool) -> bool {", "rt_unbuilt"),
    ("crates/vx-gpu/src/rt.rs", 'std::env::var("VICTORYX_DROP_UNBUILT_RT")', "rt_unbuilt"),
    ("crates/larp-gpu/src/make.rs", 'const AMD_GLASS_PREPASS: &str = "cad3ecfdcdcf2a7d";', "vendor_drop"),
    ("crates/larp-gpu/src/make.rs", "crate::vendor::policy().skip_glass(hash)", "vendor_drop"),
    ("crates/larp-gpu/src/pipeline.rs", 'let value = std::env::var("LARP_SKIP_PIPELINES").unwrap_or_default();', "pipeline_skip_list"),
    ("crates/larp-loader/src/a.rs", 'if !std::env::var("LARP_TITLE_WATCHDOG").is_ok_and(|v| v.trim() == "0") {', "title_watchdog"),
    ("crates/larp-shader/src/lower.rs", 'std::env::var("LARP_HOST_FLOAT").ok().and_then(|v| {', "host_float"),
    ("crates/vcrr-shader/src/lower.rs", 'std::env::var("VCRR_HOST_FLOAT")', "host_float"),
    ("crates/larp-shader/src/emit/mod.rs", "flags |= FAST_FP | FAST_MUL_LEGACY;", "fast_fp"),
    ("crates/larp-shader/src/emit/mod.rs", "fn parse_fast_fp_mode(raw: Option<&str>, quality: bool) -> FastFpMode {", "fast_fp"),
    ("crates/vcrr-shader/src/emit/mod.rs", 'std::env::var("VCRR_FLM3").ok()', "multiply_rules"),
    ("crates/larp-shader/src/emit/mod.rs", 'parse_env_or_opt_flag("LARP_E3_FMAD_CONTRACT", "E3-FMAD-CONTRACT", true)', "multiply_rules"),
    ("tools/patch_shaders.py", 'src = src.replace("precise ", "")', "precise_removed_by_tool"),
    ("crates/larp-gpu/src/tex.rs", "let texture_mip_bias = -4.0f32;", "mip_bias"),
    ("apps/legend-launcher/src/settings_ini.rs", "pub fn sanitize_for_stability(", "automatic_settings"),
    ("apps/legend-launcher/src/settings_ini.rs", 'fixes.push("Resolution clamped to 1920x1080 for <= 8 GB VRAM".to_owned());', "automatic_settings"),
    ("crates/larp-hle/src/settings.rs", "fn for_card(text: String, card_mb: u64) -> String {", "automatic_settings"),
    ("crates/larp-hle/src/settings.rs", "fn clamp_ultra_setting(", "automatic_settings"),
    ("crates/larp-gpu/src/nvprofile.rs", "NvAPI_DRS_SetSetting(session, profile, &setting);", "driver_profile"),
    ("crates/larp-gpu/src/host.rs", "// The scene plane sets the presentation size. Overlay planes, including", "overlay_scale"),
    ("crates/vcrr-gpu/src/output_mode.rs", "pub fn set_default_present_cap(width: u32, height: u32) {", "overlay_scale"),
    ("scripts/launch.cmd", 'if not defined VICTORY_POKE set "VICTORY_POKE=b99f876b74d4a77f@71b6330:1"', "game_patch"),
    ("apps/larp/src/hooks.rs", "pub fn turn_limit(blake3_hex: &str, base: usize) {", "game_patch"),
    ("launcher/src-tauri/src/config.rs", 'console: "series-s".into(),', "default_console"),
    ("launcher/config.json", '"console": "series-s"', "default_console"),
    ("launcher/src-tauri/src/budget.rs", '("console", "series-s"),', "default_console"),
    ("apps/legend-launcher/src/settings_ini.rs", "cfg.console = ConsoleProfile::SeriesS;", "default_console"),
    ("linux/launcher.py", '"console": ("Series S", "Series X"),', "default_console"),
    ("crates/larp-gpu/src/dlss.rs", "static ASKED_SCALE: AtomicU32 = AtomicU32::new(0x3F00_0000);", "default_scale"),
    ("crates/larp-hle/src/settings.rs", "Target::UpscalerScale => value.unwrap_or(0.5),", "default_scale"),
    ("crates/larp-gpu/src/dlss.rs", "        Console::SeriesX => 0.5,", "default_scale"),  # DEC-063
    ("launcher/bin/default-settings.ini", "frame_generation = 2x", "default_framegen"),
    ("launcher/defaults.toml", "rt_dynamic_shadows = false", "default_rt"),
    ("crates/larp-hle/src/settings.rs", "Target::Sharpening => value.unwrap_or(0.2),", "default_sharpening"),
]


class TestLineChecks(unittest.TestCase):
    def test_known_variants_are_found(self):
        for path, line, check in CASES:
            with self.subTest(line):
                self.assertIn(check, [h.detector for h in scan_file_lines(path, "x\n" + line + "\n")])

    def test_every_rule_has_a_public_label_and_a_case(self):
        rules = {r[0] for r in forensics._LINE_RULES}
        self.assertLessEqual(rules, CHECKS.keys())
        self.assertEqual(rules - {c for _, _, c in CASES} - {"shadow_atlas"}, set())

    def test_same_mechanism_is_found_whatever_the_build_calls_it(self):
        """The operator's build and the others must be treated alike (audit B, findings 2 and 4)."""
        for prefix in ("LARP", "VCRR", "CLANCY", "VICTORYX", "LEGEND"):
            for name, check in (("HOST_FLOAT", "host_float"), ("PIPELINE_WAIT_MS", "draws_while_compiling"),
                                ("AMD_GLASS_PREPASS", "vendor_drop"), ("DROP_UNBUILT_RT", "rt_unbuilt")):
                hits = scan_file_lines("a/src/x.rs", f'let v = std::env::var("{prefix}_{name}").ok();')
                self.assertEqual([h.detector for h in hits], [check], prefix + name)

    def test_the_line_with_the_default_is_shown_not_the_first_mention(self):
        src = "use_it(HOST_FLOAT);\nfn host_float_bits() -> u32 {\n  std::env::var(\"LARP_HOST_FLOAT\")\n"
        self.assertEqual([h.line for h in scan_file_lines("a.rs", src)], [3])

    def test_two_mechanisms_of_one_check_in_one_file_do_not_hide_each_other(self):
        """clancy-larp: the glass prepass was never reviewed because another AMD rule stands in the same file."""
        src = ('const AMD_GLASS_PREPASS: &str = "cad3ecfdcdcf2a7d";\nlet out = std::env::var("X_AMD_GLASS_PREPASS");\n'
               'let list = std::env::var("X_AMD_SKIP_LIST");\n')
        self.assertEqual([(h.line, h.detector) for h in scan_file_lines("make.rs", src)],
                         [(2, "vendor_drop"), (3, "vendor_drop")])

    def test_ordinary_code_logs_comments_and_rust_tests_ignored(self):
        src = "\n".join([
            '"LARP_CORES": "fast",', 'cores == "fast"', '"Reset to default"',
            'log::info!("FAST_FP enabled for benchmark");', "// FAST_FP disabled on older AMD cards",
            "#[cfg(test)]", "mod tests {", "    fn t() { let x = FAST_FP; }", "}",
        ])
        self.assertEqual(scan_file_lines("launcher/src/settings.rs", src), [])

    def test_translations_tests_and_bundled_libraries_are_not_read(self):
        from portwatch.prefilter import is_settings_file, wanted
        for path in ("launcher/src/locales/de.ts", "crates/a/third-party/x.hlsl", "crates/a/src/tests.rs",
                     "launcher/src/process/tests_launch.rs", "vendor/a/config.json"):
            self.assertFalse(wanted(path) or is_settings_file(path), path)
        self.assertTrue(is_settings_file("launcher/bin/extra-env.defaults.txt"))


class TestReplacementShaders(unittest.TestCase):
    MANY = "void main() {\n" + "  precise float a = b;\n" * 60 + "}\n"
    NONE = MANY.replace("precise ", "")

    def build(self, body, folder="shaders/replace", n=5):
        return {f"{folder}/{i:016x}.compute.hlsl": body for i in range(n)}

    def test_only_the_build_that_lost_precise_is_reported_with_numbers(self):
        full, stripped = self.build(self.MANY), self.build(self.NONE, "runtime/shaders/replace")
        ref = precision_reference([replacement_precision(t) for t in (full, stripped)])
        self.assertEqual(scan_replacement_precision(full, ref), [])
        hit, = scan_replacement_precision(stripped, ref)
        self.assertEqual((hit.detector, hit.line, hit.text), ("replacement_precise", 1, "void main() {"))
        self.assertIn("5 shader files in runtime/shaders/replace/ contain 0 `precise`", hit.measurement)
        self.assertIn("up to 300 in other tracked builds", hit.measurement)
        self.assertIn("No compiler option for strict IEEE math", hit.measurement)

    def test_strict_compiler_option_is_part_of_the_measurement(self):
        ref = precision_reference([replacement_precision(self.build(self.MANY))])
        texts = self.build(self.NONE) | {"build.rs": '// "-Gis" explained\n  "-Gis",\n'}
        self.assertIn("(-Gis) appears at build.rs:2.", scan_replacement_precision(texts, ref)[0].measurement)

    def test_other_hlsl_without_precise_is_no_signal(self):
        """The old rule blamed builds that have no replacement shaders at all (audit B, finding 1)."""
        ref = precision_reference([replacement_precision(self.build(self.MANY))])
        self.assertEqual(scan_texts(self.build(self.NONE, "shaders/hdr/renodx", 30), ref), [])

    def test_empty_shader_and_loop_cap_with_discard(self):
        stub = "[numthreads(8, 8, 1)]\nvoid main(uint3 tid : SV_DispatchThreadID)\n{\n    // skipped\n    return;\n}\n"
        loop = "float4 PSMain() : SV_Target {\n  for (int i = 0; i < 128; i++) {\n    if (i > 64) discard;\n  }\n  return float4(1,1,1,1);\n}\n"
        hits = scan_hlsl_corpus([("replace/a.hlsl", stub), ("replace/b.hlsl", loop)])
        self.assertEqual([(h.detector, h.line) for h in hits], [("empty_shader", 2), ("shader_loop_discard", 3)])


if __name__ == "__main__":
    unittest.main()
