# Code Evolution

The listed builds are related. This page measures how much code they share and how much each of them has
that no other listed build has. It has **no influence on the score or the rank**.

{{STATE}}

## 1. Shared and unique code {#shares}

{{BUILDS}}

- **Compared lines:** different code lines of the build after the clean-up described in section 6.
- **In every build:** share of these lines that all listed builds contain. This is the common base.
- **In some builds:** share that at least one other listed build contains, but not all of them.
- **Only here:** share that no other listed build contains.
- **Closest build:** the build that contains the largest share of these lines.

The builds are in alphabetical order. This table is not a ranking.

## 2. Where the unique code is {#areas}

Number of lines that only this build has, by the folder they are in.

{{AREAS}}

## 3. Relationship between the builds {#matrix}

Each cell shows how much of the code of the build in the **row** the build in the **column** also contains.
The two directions differ because the builds have different sizes.

{{MATRIX}}

## 4. How many people commit code {#people}

{{PERIOD}}

{{PEOPLE}}

- **Names** counts the different author names in the commits. Entries with the same name or the same mail
  address count once. AI systems and bots are left out.
- **This is a lower limit, not the size of a team.** If one person uploads the work of others, only one
  name appears. Testing, support, and design leave no commits. One person can also use several names.
- **The number of commits says little about the amount of work.** Some projects commit every small step, others
  publish a finished version as one commit.
- This site does not publish the names. Anyone can enter any name in Git, and they are not verified. The link
  leads to the list on the project's own page.

## 5. What this does not show {#limits}

- **Who wrote it first.** Equal code proves a relationship. It does not prove a direction. The original source
  is not public, and some builds published their code without the earlier history.
- **A low value under "Only here" is not a sign of little work.** If another build takes over code, it is
  no longer unique to the build that wrote it.
- **Quality.** More unique code does not make a build faster, more stable, or closer to the console.
  Rewritten or moved code counts as well. For deviations from the console see the
  [ranking](index.html) and the [rules](methodology.html).
- **Performance.** Fidelity Watch reads source code. It does not run or measure the builds.

## 6. How it is measured {#method}

1. A program reads each build at the commit that was audited, listed below. Folders that are not part of the
   release are left out, as in the audit.
2. It keeps program code (mainly Rust). Comments, imports, tests, bundled libraries, lines under 20 characters,
   and lines that hold only data are left out. Replacement shader files (HLSL) are left out too, because they
   are long listings that many builds share.
3. Spacing is ignored, and the project's own name in front of switches and crates is replaced. `LARP_TURN_LIMIT` and
   `VCRR_TURN_LIMIT` are therefore the same.
4. Each different line counts once for each build. Then the sets of lines are compared. A line that was changed
   by one character counts as different.

No AI is involved. The code is public: [evolution.py](SOURCE_URL/blob/main/portwatch/evolution.py).

{{COMMITS}}
