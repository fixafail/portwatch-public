# Fidelity Watch: Console Fidelity Index

Fidelity Watch reads the public source code of GTA VI PC builds and lists where they deviate from the retail
Xbox Series X version in rendering, shader precision, and engine behaviour. The results are published at
[fidelitywatch.fixafail.dev](https://fidelitywatch.fixafail.dev). The project was first called Portwatch; this
repository and the code package `portwatch` keep that name, and the old address forwards to the new one.

**Conflict of interest:** Fidelity Watch is operated by the developer of **Legend**, one of the ranked builds.
Legend passes the same audit, is marked as the operator's build, and cannot be corrected by hand.
See [How it works](docs/HOW_IT_WORKS.md) and the [rules](docs/METHODOLOGY.md).

## What to check first

| Question | File |
|---|---|
| Which mechanisms are searched for in every build? | [portwatch/forensics.py](portwatch/forensics.py), [portwatch/prefilter.py](portwatch/prefilter.py) |
| What are the AI systems asked? | [prompts/](prompts) |
| When does a finding count? | [portwatch/judge.py](portwatch/judge.py) |
| How are the points calculated? | [portwatch/score.py](portwatch/score.py) |
| What was corrected by hand? | [overrides.toml](overrides.toml) |
| Which builds, models, and left-out folders are configured? | [config.toml](config.toml) |

In short: every build starts at 100 points. Two AI systems from different vendors review the same code
without seeing each other's answer. A deviation costs points only if both confirm it and copy the code
that proves it. A third system then tries to refute each finding and can only clear it. Disagreement
costs nothing and is shown.

Fidelity Watch never builds or runs code of the tracked projects. It does not measure image quality, frame
rate, or stability.

## Run it yourself

You need Python 3.11 or newer (no packages), Git, and the `claude`, `codex`, and `agy` (Antigravity)
command line tools with your own accounts. Fidelity Watch passes its restrictions as options of each call and
does not change the settings of these tools.

```
python -m unittest discover -s tests -t .      offline tests, no AI account needed
python -m tests.live_ai_check                  checks that the AI systems cannot reach local files
python -m portwatch crawl                      copies the public repositories listed in config.toml
python -m portwatch evaluate                   audits all builds (uses your AI accounts)
python -m portwatch build                      writes the website to data/site
python -m portwatch review                     lists what changed since the last upload
python -m portwatch approve ID                 releases exactly this version for upload
```

AI answers vary, so single findings can differ between two runs.

`python -m portwatch upload` needs a local `.env` with `PORTWATCH_SSH_HOST` and `PORTWATCH_REMOTE_DIR`.
This file is never committed.

## Documents

- [How it works](docs/HOW_IT_WORKS.md), [Glossary & Rules](docs/METHODOLOGY.md), and [Code Evolution](docs/EVOLUTION.md): the pages of the website.
  `SOURCE_URL` in the first one is replaced with the address of this repository.
- [KONZEPT.md](docs/KONZEPT.md), [entscheidungen.md](docs/entscheidungen.md):
  concept and decisions, in German.

Fan-made project. Not affiliated with or endorsed by Rockstar Games, Take-Two Interactive, or Microsoft.
No game files, keys, or executables are hosted or linked.
