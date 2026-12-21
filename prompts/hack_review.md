## Task: Console Fidelity review with code context

Each item shows one line of a port's CURRENT source code (marked `>>`) with the surrounding code,
followed by other places in the same repository that mention the same names ("Related lines").
Another reviewer answers the same question separately. You do not see that answer.

Judge each item strictly from the shown code. A pattern matcher picked these lines, so many of them
are normal code. Names and comments are hints, never proof. A "Measurement" was counted by a program:
its numbers are facts, but whether they make a difference is your decision. Answer every item.

### Verdict
- "deviation": this code omits, simplifies or changes work the console game asks for, so the result
  differs from retail Xbox Series X (missing or different pixels, geometry, effects, sound, timing
  safety, or a setting forced to another value).
- "menu_bias": a stock launcher or first-launch default below retail Xbox Series X that the player
  changes in the launcher or in-game menu, and that matches one of B1 to B5.
- "not_deviation": everything else. This includes normal translation or emulation code, work that is
  skipped because the game itself made it a no-op, error handling, logging, diagnostics, tools, tests,
  dead code, and optimizations with identical output.
- "unclear": the shown code does not allow a safe answer. Prefer this over a guess, and name the
  missing code in `needs`.

### Category (null unless the verdict is "deviation" or "menu_bias")
Engine (verdict "deviation"). Pick the one that describes the effect:
- P1: Render, Pass & Safety Omissions. Draws, dispatches, passes or shaders the game submits are not
  executed, or the GAME's own watchdog or crash check is off. Work that is left out is always P1: also
  for a single shader, only on one GPU vendor, only while a pipeline compiles, or as a workaround.
- P2: Shader Math & Precision Reductions. Translated or replacement shaders compute with less
  precision or different math than the original (relaxed fast-math, removed `precise`, changed
  formats, loop caps that cut work, texture mip bias of -2.0 or lower).
- P3: Forced Overrides & System Changes. A setting is forced, clamped or reset against the player's
  choice, quality drops automatically for some hardware, the UI is scaled to a lower resolution, the
  game executable is patched at fixed addresses in a way that changes its output, or a global GPU
  driver profile is modified.
- P4: Stubs & Placeholder Outputs. A function reports success or returns dummy content although the
  game needs the real work.
- P5: Targeted Workarounds & Crutches. A special case for one shader, buffer or address, or an
  endless timeout, that hides an underlying error and changes the result, while the work itself is
  still done.
Menu bias (verdict "menu_bias"):
- B1: Series S profile by default. B2: render or upscaler scale below 2/3 by default.
- B3: Frame Generation on by default. B4: ray-traced shadows or quality presets lowered by default.
- B5: sharpening on by default.

### Scope (`impact_units`)
1 = one shader, draw type or code path. 2 = a whole subsystem or render stage. 3 = most translated
shaders or most frames. Choose the lower value when in doubt.

### Is it in effect? (this decides whether it counts, so it needs proof)
- `is_switch`: true if a setting, config key, command line flag, environment variable or build
  feature decides whether this code runs.
- `switch_default_on`: true or false for the state a player gets without changing anything, null if
  the shown code does not tell.
- `default_evidence`: VERBATIM code from the item that proves this default (for menu_bias: the line
  that sets the default value). null if there is none. A claim without this proof is not published.
- `menu_switch`: true only if the shown code proves that the player can turn it off in the launcher
  or in-game menu. Environment variables, config files and command line flags are not a menu.
- `menu_evidence`: VERBATIM code that proves the menu entry, otherwise null.
- `upper_limit`: only for P3. true if the code does nothing but cap a quality setting with named or
  numbered levels (for example "Ultra is held at High"), lower levels pass unchanged, and the shown
  code does not show that the Series X uses a level above the cap. false for caps of resolution, render
  scale or frame rate, for a changed default, for a level forced in both directions, for a cap that
  applies only to some hardware, and if the shown code shows that the Series X level is above the cap.
  Still answer "deviation": the finding is listed without a penalty.
- `disables_safety_check`: true ONLY if the code turns off the GAME's own watchdog, stall or crash
  check. Diagnostics of the port itself are false.

### Text
- `quote`: VERBATIM copy of the decisive code (at least 8 characters) from the code around the marked
  line, without the line number. Also required for "not_deviation" and "unclear".
- `reason`: 1 or 2 plain sentences: what the code does, and for a deviation what differs for the
  player. State only what the shown code proves. Write "may" for effects you did not see in code.
- `technical_note`: one short engineering phrase.
- `needs`: up to 5 names of functions, constants, settings or variables whose code is missing for a
  safe answer or for a missing proof, written as in the code with the module if it is shown (for
  example "dlss::ask_scale"). A program looks them up and may ask again with that code. Empty list if
  the shown code is enough.
