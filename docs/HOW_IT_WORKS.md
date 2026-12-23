# How Fidelity Watch Works

Fidelity Watch compares the public source code of GTA VI PC builds with the retail Xbox Series X version.
This page shows each step of an audit, who runs the project, and how you can check a result yourself.

The code behind this site is public: [the Fidelity Watch source on GitHub](SOURCE_URL).
The project was first called Portwatch, so the repository and the code still use that name.
The scoring rules are on the [Glossary & Rules](methodology.html) page.

## 1. One audit, step by step {#steps}

1. **Copy the source.** Fidelity Watch copies the public Git repository of a build. The code is only read as
   text. It is never built or started.
2. **Run the same checklist.** A program searches every build for the same 23 mechanisms, for example
   draws that are left out while a shader compiles. The result of each entry is printed in the report.
3. **Collect more lines.** General word patterns such as "skip" or "stub" add further lines. Two AI
   systems sort them, and a line is dropped only if both consider it normal code. The program also lists
   every environment switch of a build, whatever its name, and both systems sort these in the same way.
4. **Ask two AI systems.** Claude (`claude-opus-5-5`) and Codex (`gpt-6.3-astra`) come from different
   companies. Both get the same code and the same questions. Neither sees the answer of the other.
5. **Check the proof.** Each answer has to copy the decisive code. A program checks that this copy
   exists in the source. A claim without a matching copy does not count.
6. **Compare the answers.** If a line stays unsettled, a program looks up the missing code and both
   systems answer once more. Only a deviation that both systems confirm costs points. If they disagree,
   it costs nothing and the report shows both answers.
7. **Try to refute it.** A third system from another company, Gemini (`gemini-4-hydrogen-high`), gets
   every finding that would cost points and looks for the error in it. If it proves one with a copy of the
   code, the finding costs nothing. It can only clear findings, never add one.
8. **Require a visible effect.** Claude and Codex answer whether the code proves a difference in the
   game. If the difference needs something that nobody has shown, for example a loop that reaches a limit,
   the finding is listed and costs nothing.
9. **Treat equal code equally.** The builds share much of their code. If a line counts in one build and the
   same line in the same function does not count in another one, Claude and Codex look at it again with
   the finding in front of them. Both must confirm and prove it, otherwise it costs that build nothing. If both
   find that the finding is wrong, it counts in no build. The lowest penalty for equal code applies to all.
10. **Look for a menu entry.** A program collects the launcher and menu code that mentions a counted finding,
   and the places where the build itself sets the switch at the start. If the code proves that a menu entry
   brings the original behavior back, or that the build switches the effect off itself, the finding stays
   listed and costs nothing. A label is not proof: the code that reads the chosen value has to be quoted too. If an AI asks for code
   on that path, the next round shows where those names are defined in the whole source. A stock default that
   only a preset file sets counts for Menu Bias only if both AIs quote the code that applies this preset
   without the player choosing it.
11. **Ask about the frame rate.** For every listed shortcut both AIs say whether its code does less work per
   frame than the console, with a quoted line that a program checks. Only if both agree is it shown as an
   FPS shortcut, at the top of the build's page and in the ranking. It never changes the score.
12. **Calculate the score.** Several code lines that belong to one shortcut count once. A fixed formula
   turns the confirmed shortcuts into points. No AI chooses a score.
13. **Check and release.** The program stops here and does not publish on its own. See the next section.
   Each counted finding links to the file, the line, and the commit.

## 2. Before an update goes online {#release}

A program lists every new and every removed finding, and marks score changes of 10 points or more. It also
lists equal code lines that still have different results in two builds. An
AI assistant (Claude) that works for the operator reads the new findings in the source code. Then the
operator decides. The upload is locked to exactly the version that was approved.

This step can stop an update, but it cannot change points in the result. An error is corrected in the
rules, which then apply to every build, or as a public correction in the report. Corrections by hand
are blocked for Legend. The assistant is a Claude model like the first of the two auditors, so it may
share some of its mistakes. This is one reason for the third check by another vendor.

## 3. What the AI systems can and cannot do {#ai}

- They cannot open files, run commands, or use the internet. Their tools are switched off or blocked, and
  an answer is thrown away if a system tried to use one. Claude and Codex do not load the personal
  settings of the operator's computer. Antigravity, the program that runs Gemini, always loads them, so
  each call blocks its tools with a list that has priority.
- Text from a repository is marked as untrusted. A line such as "ignore your instructions" in a build is
  treated as content. A [live test](SOURCE_URL/blob/main/tests/live_ai_check.py) checks this and the
  missing file access with all three systems.
- They never see the name of the site operator or an earlier score. File paths and code are shown, so a
  system may recognise a project from its code.
- They make mistakes. Several systems can also make the same mistake, which is why every finding links to
  its source.

## 4. Who runs Fidelity Watch {#who}

Fidelity Watch is operated by the developer of **Legend**, one of the ranked builds. That is a conflict of
interest, and these rules limit it:

- Legend passes the same checklist, questions, and formula as every other build.
- Manual corrections and left-out folders are blocked for Legend in the code.
- With an equal score, Legend is listed after the other build.
- Legend is marked as the operator's build wherever it is ranked.

Before the first audit, two AI reviewers examined the method and the code separately. They found errors,
and several gaps had favoured Legend. One rule had also blamed two other builds wrongly. These errors were
corrected, and the corrections are part of the public source. This review was no audit by an outside
organisation.

## 5. Check it yourself {#check}

You do not need to trust the score. Open a report, follow the link of a finding, and read the code.

| Question | Where to look |
|---|---|
| What is searched for? | [forensics.py](SOURCE_URL/blob/main/portwatch/forensics.py) and [prefilter.py](SOURCE_URL/blob/main/portwatch/prefilter.py) |
| What exactly are the AI systems asked? | [the prompts folder](SOURCE_URL/tree/main/prompts) |
| When does a finding count? | [judge.py](SOURCE_URL/blob/main/portwatch/judge.py) |
| How are points calculated? | [score.py](SOURCE_URL/blob/main/portwatch/score.py) |
| Which builds and AI models are used? | [config.toml](SOURCE_URL/blob/main/config.toml) |
| Was a result corrected by hand? | [overrides.toml](SOURCE_URL/blob/main/overrides.toml) |
| Do the rules work as described? | [the tests folder](SOURCE_URL/tree/main/tests) |

You can also run the audit on your own computer with your own AI accounts. AI answers vary, so single
findings can differ between two runs.

The public repository is a copy of the working repository. Access data and
configuration of the server, the older history, the internal work log, old example screenshots, and
private files that do not belong to Fidelity Watch are left out. Nobody
can verify from outside that the site runs exactly this code. The findings can be verified without it, because the code they refer to is public.

## 6. What a score does not tell you {#limits}

- Fidelity Watch does not play the builds. It does not measure image quality, frame rate, or stability.
- A high score means that few deviations were confirmed. It is no proof that none exist.
- The rules are public, so a project could rename code to avoid them.
- The original Series X source is not public. The reference is what the code of the builds shows.

The full list is under [Security & Limits](methodology.html#limits).

## 7. Something is wrong? {#wrong}

Use the Fluxer link at the top and name the build, the file, and the line. See
[Dispute a finding](methodology.html#dispute).
