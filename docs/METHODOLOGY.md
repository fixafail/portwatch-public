# Fidelity Watch Glossary & Methodology

Fidelity Watch reads the public source code of GTA VI PC builds and lists where they deviate from the
retail Xbox Series X version in rendering, shader precision, and engine behaviour. The build with
the fewest confirmed deviations ranks first. Every counted finding links to the exact file, line,
and commit.

It is a source code audit. Fidelity Watch does not run any build, so it does not measure image quality,
frame rate, or stability. A high score means that few deviations were confirmed in the code. It is
no proof that none exist (see [Limits](#limits)).

The scoring rules below are implemented as pure functions in `portwatch/score.py` and
`portwatch/judge.py` and verified by `tests/test_score.py` and `tests/test_judge.py`.

## 1. Two-Pillar Audit Model {#two-pillars}

Engine behaviour that a player cannot change is separated from defaults that a player can change:

1. **Console Fidelity Score (100 to 0, ranked):** engine, shader, and pipeline deviations that are in
   effect without the player doing anything and that no menu can switch off.
2. **Out-of-the-Box Menu Bias (0 to 30, shown separately):** launcher or first-launch defaults below
   retail Series X settings (for example Series S profile, 0.5x render scale, or 2x Frame
   Generation). Menu Bias **never deducts from the Fidelity Score** and never decides a rank.
3. **Switches (0 points, listed):** a deviation that is off by default costs nothing. A deviation
   that is on by default costs nothing if the code proves that the player can switch it off in the
   launcher or in-game menu. Switches that only exist as an environment variable, command line flag,
   or hidden config key do not count as a menu, so these deviations count in full.
4. **Limited top levels (0 points, listed):** some builds cap a graphics setting, for example "Ultra is
   held at High". The reference is the Series X, and the source of a build rarely shows which level the
   Series X uses. Such a cap costs nothing unless the code shows that the Series X level is above it.
   Caps of resolution, render scale, or frame rate, and caps for some hardware only, count normally.

## 2. Engine Fidelity Categories (P1 to P5) {#categories}

Every build starts at **100.0**. Each of the five categories carries a fixed point budget, and the
budgets add up to 100. Within a category the first unit deducts the base penalty and each further
unit adds a fixed step until the budget is used up, so one category alone cannot take a score to
zero.

**One shortcut counts once.** Several code sites often implement the same shortcut, for example the
flag, the place that reads it, and the draw call it skips. Both audits sort the confirmed code sites
into shortcuts. Two sites count separately only if both audits keep them apart. The report still
lists every site as evidence.

| Category | Focus | Budget | 1st Unit | Each Extra Unit |
|---|---|---|---|---|
| **P1** | Render, Pass & Safety Omissions | 35 | -14 | -7 |
| **P2** | Shader Math & Precision Reductions | 30 | -12 | -6 |
| **P3** | Forced Overrides & System Changes | 20 | -8 | -4 |
| **P4** | Stubs & Placeholder Outputs | 10 | -4 | -2 |
| **P5** | Targeted Workarounds & Crutches | 5 | -2 | -1 |

### P1: Render, Pass & Safety Omissions {#p1}

Non-optional code that drops rendering work or disables the game's own safety mechanisms:
- Skipping draw calls, dispatches, or render passes (including async PSO compilation draw drops
  such as `LARP_COMPILE_ASYNC` or `DROP_UNBUILT_RT`).
- Silent GPU-vendor shader or pass blacklists that omit geometry, glass, or lighting on specific
  cards, also if only one shader is affected or the omission avoids a crash.
- Disabling the game's own watchdog, stall detector, or crash checks by default (always classified
  as P1).

### P2: Shader Math & Precision Reductions {#p2}

Alterations to translated or replacement shaders that trade mathematical accuracy for speed:
- Mass stripping of HLSL `precise` qualifiers across replacement shaders.
- Enabling LLVM `fast` math flags (`0x1f`, `FAST_FP`, `FAST_MUL_LEGACY`, `CLASS_CONE_MUL`,
  `HOST_FLOAT`) where console shaders rely on IEEE-exact arithmetic.
- Shadow-atlas bit-position swaps, format mismatches, or brightening curves (`sqrt`) altering local
  shadows.
- Hard shader loop caps, if the code shows that a loop of the game reaches them, or excessive negative texture mip-LOD bias
  (<= -2.0).

### P3: Forced Overrides & System Changes {#p3}

Engine-level or system-level overrides that players cannot disable from normal menus:
- Hardcoded swap-chain presentation locks that downsample 4K UI overlays to lower scene resolution.
- Auto-migrations or hard clamps that silently overwrite user-chosen graphics settings on startup
  (a cap of a top quality level is listed without a penalty, see [Two-Pillar Audit Model](#two-pillars)).
- Silent Low-VRAM or card-specific automatic quality downgrades.
- Fixed-address binary patches into the game executable, or runtime edits to global GPU driver
  profiles (such as NvAPI DRS / `nvprofile`).

### P4: Stubs & Placeholder Outputs {#p4}

Replacement code that omits real work behind a dummy result:
- Empty or no-op replacement HLSL shaders.
- HLE/API functions returning success (`S_OK`, `true`, `0`) without performing required work.
- Blank or dummy textures, pipelines, or buffers substituted for real game resources.

### P5: Targeted Workarounds & Crutches {#p5}

Narrow workarounds that mask an underlying translation bug, while the work itself is still done:
- Special-case branches keyed to a single shader hash, buffer size, or memory address.
- Infinite timeouts (`u32::MAX`, `0x7fffffff`) or artificial caps hiding synchronization bugs.

## 3. Out-of-the-Box Menu Bias (B1 to B5) {#menu-bias}

Menu Bias tracks stock defaults that differ from retail Xbox Series X (`3840x2160` target with
`2/3` internal scale = `2560x1440`, Frame Generation off, full Series X settings). Each active
factor is counted once (regardless of how many launcher scripts set it), for a maximum of 30.
Menu Bias is informational only and costs **0 Fidelity Score points**.

**Values in a preset file:** a stock default is what a player gets who changes nothing. A value
that only a preset file sets counts only if both audits quote the code that applies this preset without the
player choosing it, for example at the first start. A preset that the player has to pick or load is listed
like a switch that is off (0 points).

| Code | Stock Default Compared to Retail Series X | Bias Points |
|---|---|---|
| **B1** | Console profile defaults to Xbox Series S (1080p, 24 lowered settings) | +10 |
| **B2** | Default upscaler / render scale below Series X 2/3 (e.g. 0.5x Performance) | +8 |
| **B3** | Frame Generation enabled by default on first launch (e.g. 2x FG) | +6 |
| **B4** | Ray-traced shadows or quality presets lowered by default | +4 |
| **B5** | Auto-sharpening enabled by default to mask lower render scale | +2 |

### B1: Series S Console Profile Default {#b1}
Launcher or config defaults to the Xbox Series S profile rather than Series X, reducing internal
resolution targets and 24 engine settings until the player switches back to Series X.

### B2: Sub-Console Default Render Scale {#b2}
Default upscaler scale starts below retail Series X's `2/3` (`0.667`) baseline, such as `0.5`
(50% Performance mode, IEEE float `0x3F00_0000`). This also applies when the default is chosen per console
profile, for example `Console::SeriesX => 0.5`.

### B3: Default Frame Generation {#b3}
Frame Generation (`2x` or higher) is switched on automatically on first launch rather than being
left opt-in for the player.

### B4: Lowered Default RT or Shadow Presets {#b4}
Ray-traced shadows or core visual presets are disabled or lowered automatically on first launch.

### B5: Default Auto-Sharpening {#b5}
Post-upscale sharpening (such as RCAS) is enabled automatically by default to disguise lower
internal resolution.

## 4. Scoring Formula & Fidelity Grades {#scoring-formula}

```
scope(shortcut)     = 1 (one shader, draw type or code path) | 2 (a subsystem or render stage)
                      | 3 (most translated shaders or most frames); the lower of both audits
units(cat)          = sum of scope of the confirmed shortcuts in category cat
deducted(cat)       = 0                                        if units == 0
                      min(budget, base + (units - 1) * step)   if units >= 1
fidelity_score      = 100.0 - sum(deducted(P1..P5))
menu_bias           = min(30.0, sum of unique active bias factors B1..B5)
```

| Grade | Fidelity Score | Meaning |
|---|---|---|
| **A+** | 95.0 to 100.0 | Near-Reference |
| **A** | 90.0 to 94.9 | High Fidelity |
| **B** | 80.0 to 89.9 | Minor Deviations |
| **C** | 65.0 to 79.9 | Moderate Deviations |
| **D** | 45.0 to 64.9 | Heavy Deviations |
| **F** | 0.0 to 44.9 | Extensive Deviations |

**Ranks:** builds with the same score share a rank. Menu Bias, activity, and stars never break a tie.
A build without a complete audit has no score and no rank.

### FPS shortcuts {#fps-shortcuts}

For every listed shortcut (counted, menu switch, off by default, top level only, stock default) both audits
answer one more question: does its code make the computer do less work per frame than the retail Xbox
Series X? Examples are a skipped pass, a lower resolution, fewer samples or rays, a lower level of detail or
cheaper math. Less work per frame is what can raise the frame rate.

- A shortcut is shown as an **FPS shortcut** only if both audits say so and both quote the code that leaves
  the work out. A program checks every quote against the source. If one audit doubts it, it is not shown.
- Code cannot show by how much the frame rate rises. A number appears only where the developer reported a
  measured frame rate or frame time in the commit that added the code. It is quoted word for word with a
  link to that commit. Fidelity Watch never runs a build and measures nothing itself.
- One shortcut with several code sites is asked once.
- Equal code gets the same answer in every build. If both audits prove a saving for a line in one build, it
  holds for the same line in another build whose source contains the quoted code too, and the page names
  that build. A shortcut is one answer, so the proof covers all its code sites. If both audits prove a saving in one build and both prove none in another, it stays open everywhere.
- This is information. It never changes the Fidelity Score, the grade or the rank.

## 5. Verification & Fairness {#verification}

- **Same checklist for every build:** a program searches the complete source of each build for the
  same list of mechanisms, for example draws left out while a pipeline compiles, relaxed shader math,
  shaders left out on one GPU vendor, settings changed automatically, and launcher defaults. The rules
  look for the part of a name that all variants share, because each project renames its switches. The
  result of every checklist entry is shown on each report. Further lines are found by general word
  patterns. They are dropped only if two AI systems both consider them normal code.
- **Every switch:** the word patterns would miss a switch with an unusual name. A program therefore lists
  every environment switch that the code reads. Two AI systems see each one with its comment and
  the code around it, without the project name. A switch goes to the full audit unless both consider it
  irrelevant for the picture, the sound, and the defaults.
- **Two separate audits:** two AI systems from different vendors (Anthropic Claude and OpenAI Codex)
  get exactly the same code, the same related lines from other files, and the same questions. Neither
  learns the other's answer. All systems run without usable tools, and an answer is thrown away if the
  system tried to use one.
- **Proof or no penalty:** each audit must copy the decisive code. A program checks that the copy
  stands in the shown source, ignoring only spacing. For a switch, the code that sets its default must
  be quoted too, and for a menu switch the code of the menu entry. A claim without a matching quote
  does not count.
- **Second look:** if a line stays unsettled, for example because the shown part does not contain a
  called function or a default value, each audit names the missing code. A program looks it up in the
  same source, and both audits answer once more. Both get the same added code and do not learn the
  other's answer or that there was a disagreement. If only the proof for a possible penalty is still
  missing after that, this step is repeated once.
- **Third check:** a third AI system from another vendor (Google Gemini, through the Antigravity
  program) gets every finding that would cost points or count as Menu Bias, with the same code and both
  explanations. Its only task is to refute the finding. If it copies code that proves the error, the
  finding costs nothing and is listed as "not counted" with the reason. It cannot add a finding or raise
  a penalty.
- **The effect must be shown:** code that could change something is not enough. Before a finding costs
  points, both audits answer once more whether the shown code proves a difference in the game. It counts
  if the difference appears whenever the code runs or in ordinary use, for example on a named GPU, while
  a shader still compiles, or for ordinary numbers. It does not count if it needs a value or an event that nobody
  has shown, for example a loop that reaches a limit, an infinite number, or an earlier crash. Such a finding
  is listed as "effect not shown" and costs nothing. The game's own watchdog is the exception: switching it
  off is itself the deviation. In the same step both audits check that the quoted default belongs to this switch.
- **Equal code, equal result:** blind audits can answer differently about the same code. After all builds are
  audited, each counted line is searched in the other builds: same text in the same function, without
  the project's own name prefix, or the place where the same switch is read. Where it does not count yet, both audits decide again and see the finding of the other build together
  with the code of this one. It is added only if both confirm it with a quote from this build, including the default of
  a switch, and the third check does not refute it. If both show that the finding is wrong, it is
  taken back in every build. If both show that it does not hold for the same line of another build, the build
  where it counts is asked again with that reason. If equal code or the same switch was filed in different
  categories, the lowest filing counts for all. Code sites that are one shortcut in one build are one shortcut
  in every build. An audit always covers all builds for this reason.
- **Menu entries:** for every finding that still counts, and for every menu entry that an audit named, a program
  collects the places in the launcher, settings, and menu code that mention the same names. If one of the two
  audits proves with a quote that a menu entry brings the original behavior back, the finding is listed with 0 points.
  An entry that covers only a part of the finding does not count, and neither does a free number or a list of
  sizes in which no value is marked as the game's own. The label of an entry is a claim of the build: the proof
  quotes the entry and, in a second quote, the code that reads the chosen value and with it leaves the effect out.
  If that code treats the value like one that keeps the effect, the entry does not count. When an audit asks for
  code that is not shown, the next round also shows where the names it asked for are defined in the whole
  source of the build, because the path from a menu value to the finding often runs through engine code.
  This second quote became a requirement on 2026-12-22. Answers of the earlier check that found no entry were
  kept, because a stricter rule cannot turn them into a menu entry. Every earlier menu entry was checked again.
- **Values set by the build itself:** a build can set its own switches at the start, for example in a list of
  defaults or in the launcher. A program shows these places with their conditions to both audits. If they prove
  that the build switches the effect off for everyone, the finding costs nothing.
- **Doubt never costs points:** a deviation counts only if both audits confirm it. If they file it in
  different categories, the lower penalty applies. If only one audit sees a deviation, the finding is
  listed as "not counted" together with both answers. Lines that neither audit could settle are
  reported as a number.
- **No partial results:** an audit is published only if every selected line was answered by both
  systems and every finding went through the third check. Until then the last complete audit stays online and the report says which commit it covers.
- **Release by hand:** the program never publishes on its own. Before an update goes online, new and
  removed findings and large score changes are compared with the last version. Equal code lines with
  different results in two builds are listed and read in the source. See
  [How it works](how-it-works.html#release).
- **Fixes:** a deviation is listed as fixed only if the confirmed code is gone from the whole source.
  Renamed files, edited lines, changed verdicts, and corrections are not counted as fixes.
- **`precise` in replacement shaders:** builds share many replacement shader files. Fidelity Watch counts
  `precise` in each file and compares it with the same file in the other listed builds. The numbers
  and the compiler option for strict math (`-Gis`) are given to both audits and printed in the report.
- **Engineering notes:** improvements that a project describes in its README, releases, or commits are
  quoted as its own statements. The quote is checked, the effect is not. They never change the score.
- **Origin:** many builds started as copies of earlier projects, and several of those sources are no
  longer public. Findings are split into own and inherited code only if the upstream source is
  available for comparison. Otherwise the report says that the origin is not determined. Inherited
  deviations count in full, because they affect the player in the same way.
- **Operator corrections:** a manual correction in `overrides.toml` is shown on the affected report
  with its reason and is marked as an operator decision. It never looks like an audit result.

### Conflict of interest {#operator}

Fidelity Watch is operated by the developer of **Legend**, which is one of the ranked builds. To keep this
visible and to limit its influence:

- Legend is marked as the site operator's build on the start page and on its report.
- It passes the same checklist, prompts, and rules as every other build.
- Manual corrections are disabled for it in the code, so its result cannot be edited by hand.
- If it has the same score as another build, it is listed after that build.

These rules do not make Fidelity Watch a neutral third party. The source of every counted finding is
linked so that anyone can check the result for themselves.

### Dispute a finding {#dispute}

If a finding is wrong or a deviation is missing, use the Fluxer link at the top of the page and name
the build, the file, and the line. A confirmed error is corrected publicly with a reason. For the
operator's own build the audit rules themselves have to be corrected, for all builds at once.

## 6. Lineage, Mirrors & Availability {#lineage}

- **Lineage (info only):** For forks with a configured upstream, Fidelity Watch computes own commits,
  lines changed, merges, cherry-picked/shared commits (via `git patch-id --stable`), and how far
  behind upstream the build sits. Lineage never changes the Fidelity Score.
- **Near-copies (mirrors):** A fork with fewer than 10 own commits and a Fidelity Score no higher
  than its upstream is nested under its upstream instead of taking a separate ranking slot.
- **Unverified / WIP builds:** Builds marked as unfinished by the operator are listed in a separate
  section below the ranking, because unfinished code has fewer places to deviate.
- **Unavailable repos:** A repository that answers 404 or 451 three consecutive times is no longer
  listed. Its audit data is kept, and the build returns to the ranking once its source is public
  again. Network errors never count.

## 7. Security & Limits {#limits}

Fidelity Watch reads **public source text only** from bare git mirrors. It never builds or executes
code from tracked repositories, never downloads executables, and never hosts or links game files,
keys, or copyrighted artwork. Every step and the public source code are on
[How it works](how-it-works.html).

What this audit cannot show:

- **Text only.** Behaviour that only appears at run time, in release binaries, or in drivers is not
  visible. A released package can differ from the public source.
- **Missed deviations.** Code that matches neither the checklist nor a word pattern is never
  reviewed. A better commented code base can show more matches than an uncommented one.
- **AI errors.** Two systems can make the same mistake. Quotes prove that the code exists, not that
  its interpretation is right.
- **Skipped folders.** Bundled third-party code, tests, documentation, examples, translations, and CI
  files are not reviewed (`vendor`, `third_party`, `external`, `deps`, `tests`, `docs`, `examples`,
  `benches`, `locales`, `.github`, and similar names).
- **Several versions in one repository.** All of them are read, unless the released package shows
  that a folder is not part of it. Such a folder is left out, and the report names the folder and
  the reason. This is not allowed for the site operator's own build.
- **No original source.** The Series X version is not public. The reference is what the port's own
  code shows about the work the game asks for.
- **Changing models.** When a prompt or an AI model changes, all lines are judged again, so a score
  can change without a change in the build.

*Fan-made Console Fidelity index. Not affiliated with or endorsed by Rockstar Games,
Take-Two Interactive, or Microsoft.*
