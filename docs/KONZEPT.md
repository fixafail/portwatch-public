# Portwatch v2 – Konzept (Console Fidelity Index, Stand 2026-12-21)

Sachliches Console-Fidelity-Wiki und Ranking für öffentliche GTA-VI-PC-Builds unter
**https://portwatch.fixafail.dev**.

Ziel: Nachvollziehbar und faktenbasiert dokumentieren, wie nah öffentliche PC-Builds am Rendering,
an der Shader-Präzision und am Engine-Verhalten der Retail-Xbox-Series-X bleiben. **Der Build
mit den wenigsten bestätigten Abweichungen steht auf Platz #1.** Jeder gezählte Befund ist von zwei
getrennt arbeitenden KIs bestätigt und mit Datei, Zeile, wörtlichem Zitat und Commit-Link belegt.
Der Betreiber entwickelt selbst einen der Builds (Legend); das wird überall offengelegt (DEC-041).

## 1. Kernentscheidungen (v2)

| Thema | Entscheidung |
|---|---|
| Hauptthema | **Console Fidelity** gegenüber Retail Xbox Series X (sachlich berichtend, ohne Spott oder Anklage) |
| Ranking-Richtung | Start bei `100.0` (Grade `A+` bis `F`), wenigste Abweichungen auf **#1**; gleiche Punktzahl = gleicher Rang (DEC-041) |
| Zwei-Säulen-Modell | **Säule 1:** Fidelity Score (`100 -> 0`, nicht abwählbarer Engine-/Shader-Pfusch `P1`–`P5`). **Säule 2:** Out-of-the-Box Menu Bias (`0 -> 30`, `B1`–`B5`, separat ausgewiesen, **0 Abzug** im Fidelity Score). Ab Werk aus oder im Menü abschaltbar = **0 Abzug**, wird gelistet (DEC-040). Eine Abkürzung zählt einmal, egal an wie vielen Codestellen. |
| Kuratierte Repos | Manuelle Pflege in `config.toml` (`discover` und `blocklist.toml` entfernt, DEC-034); volle Unterstützung für GitHub **und** alternative Git-Hoster (`git.gtahub.st`, `codefloe.com`, GitLab); nicht mehr öffentliche Builds werden nicht gelistet, Daten bleiben (DEC-039) |
| Spielbarkeit | Alle eingetragenen Builds sind standardmäßig spielbar; optional `wip = true` für separaten Bereich „Unverified / WIP“ unterhalb des Rankings (keine M1–M9-Leiter, keine Screenshot-KI) |
| Prüfverfahren | Feste Prüfliste gleicher Mechanismen für alle Builds (`forensics.py`) + Wortmuster (`prefilter.py`) → Vorsortierung (eine Zeile fällt nur weg, wenn beide KIs sie verwerfen) → zwei getrennte Prüfungen mit identischem Material (`claude-opus-5-5` und `gpt-6.3-astra`, je `high`) → `judge.py` veröffentlicht nur, was beide bestätigen und wörtlich belegen; Zweifel kostet 0 Punkte und wird gezeigt (DEC-040) |
| Veröffentlichung | Automatisch, aber nur vollständige Prüfungen; sonst bleibt der letzte vollständige Stand online. Öffentliche Korrekturen über `overrides.toml`, nie für den Betreiber-Build (DEC-041) |
| Sprachstil | Sachliches, natürliches Englisch (Digital-Foundry-/Wiki-Stil), explizite Anti-KI-Stilregeln in `prompts/common.md` (keine Gedankenstriche `—`/`–`, keine KI-Floskeln) + deterministischer Prose-Sanitizer |
| Website-Aufbau | **Startseite:** Dark Forensic Hub (Hero, 3 Audit-KPIs, umgekehrtes Fidelity-Ranking, Matrix, Side-by-Side Compare). **Build-Seiten:** 2-spaltige Wiki-Reports mit Inhaltsverzeichnis, Infobox, P1–P5-Aufschlüsselung, Menu-Bias-Check, filterbaren Nachweisen, Hall of Fixes, Prüfliste, Eigenangaben des Projekts, Lineage & Historie. **Glossar:** `methodology.html` mit klickbaren Kategorie-Ankern (`#p1`–`#p5`, `#b1`–`#b5`), Interessenkonflikt, Anfechtung, Grenzen. **Spielerschicht (DEC-070):** Kasten „How to read this“ auf der Startseite, einfacher Satz je Ranglistenzeile, Kasten „What this means for you“ oben auf jeder Build-Seite; nur aus vorhandenen Audit-Daten. **Unter der Rangliste (DEC-071):** Kasten „What Fidelity Watch does and does not do“ mit Weg zur Anfechtung. |

## 2. Kategorien & Budgets (P1 bis P5 = 100 Punkte)

| Kat. | Bereich | Budget | 1. Einheit | Jede weitere |
|---|---|---|---|---|
| `P1` | Render, Pass & Safety Omissions | 35 | -14 | -7 |
| `P2` | Shader Math & Precision Reductions | 30 | -12 | -6 |
| `P3` | Forced Overrides & System Changes | 20 | -8 | -4 |
| `P4` | Stubs & Placeholder Outputs | 10 | -4 | -2 |
| `P5` | Targeted Workarounds & Crutches | 5 | -2 | -1 |

Umfangsgewicht (`impact_units`): `1` = ein Shader, Draw-Typ oder Codepfad, `2` = Subsystem oder Render-Stufe, `3` = die meisten Shader oder Frames. Es gilt der niedrigere Wert beider Prüfungen.

## 3. Out-of-the-Box Menu Bias (B1 bis B5 = max. 30, separat)

- `B1` (+10): Series-S-Profil als Standard statt Series X
- `B2` (+8): Render-/Upscaler-Scale unterhalb Series X `2/3` (`0.67x`), z. B. `0.5x` Performance
- `B3` (+6): Frame Generation ab Werk aktiv
- `B4` (+4): RT-Schatten oder Qualitäts-Presets ab Werk reduziert
- `B5` (+2): Auto-Sharpening ab Werk aktiv

Jeder Faktor `B1`–`B5` zählt pro Build höchstens einmal und zieht **0 Punkte** vom Fidelity Score ab.

## 4. Sicherheit & Betrieb

- Unverändert strikte Sicherheitsgarantien (`ANF-29`, `DEC-011`): Bare-Git-Mirrors ohne Checkout, kein Bauen oder Ausführen fremden Codes, KI-CLIs ohne Werkzeuge, `<data>`-Fencing, wörtliche Zitatprüfung (`ANF-22`), XSS-freies DOM (`textContent` only, strikte CSP), atomarer SSH-Upload, keine Rockstar-/Take-Two-Logos, keine Spieldateien/Keys.
- `.env` bleibt strikt lokal und außerhalb von Git.
