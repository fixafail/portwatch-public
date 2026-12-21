## Task: Stage A triage of Console Fidelity candidates

Below are lines from a port's CURRENT source code that matched pattern rules. Most lines in a
codebase are normal. Select ONLY the lines that may represent either:

Engine and Shader Fidelity Deviations (P1 to P5):
- P1 Render, Pass & Safety Omissions: skipping draw calls, dispatches, or render passes; dropping
  draws during async PSO compilation; silent vendor-specific shader drops; disabling the game's
  watchdog or crash checks.
- P2 Shader Math & Precision Reductions: stripping HLSL `precise` qualifiers, enabling LLVM `fast`
  math (`FAST_FP`, `FAST_MUL_LEGACY`, `CLASS_CONE_MUL`), changing shadow-atlas bit positions or
  format math, aggressive negative mip-LOD bias (<= -2.0), or fixed shader loop caps with `discard`.
- P3 Forced Overrides & System Changes: swap-chain locks downsampling 4K UI overlays to lower scene
  resolution, hard-clamping or auto-reverting user settings, silent Low-VRAM downgrades,
  fixed-address game binary patches, or runtime global GPU driver profile edits (DRS).
- P4 Stubs & Placeholder Outputs: empty or no-op replacement shaders, API calls returning success
  without doing required work, or dummy textures/buffers replacing real game output.
- P5 Targeted Workarounds & Crutches: hardcoded single-hash or address special cases, infinite
  timeouts, or artificial caps hiding an underlying engine bug.

Out-of-the-Box Menu Bias (B1 to B5, tracked separately from engine fidelity):
- B1 Defaulting a launcher or profile to Xbox Series S instead of Series X.
- B2 Defaulting upscaler or render scale below retail Series X 2/3 (0.67x), e.g. 0.5x Performance.
- B3 Enabling Frame Generation by default on first launch.
- B4 Disabling ray-traced shadows or lowering quality presets by default on first launch.
- B5 Enabling auto-sharpening by default to mask lower internal resolution.

Do NOT select: log or print statements, stats counters (`skipped += 1`), parser whitespace skips,
optional diagnostic tools, unit tests, normal host feature fallbacks that keep identical output,
or zero-loss optimizations (such as removing unused debug atomics or procedural primitives).

When unsure whether a line changes console fidelity or stock defaults, select it so Stage B can
check the surrounding code context.

Answer with the IDs of the selected lines.
