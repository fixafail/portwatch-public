"use strict";
(async () => {
  const { h } = PW;
  let data;
  try { data = await PW.load(); } catch (e) { return PW.fail(e); }

  const app = document.getElementById("app");
  const live = data.projects || [];
  const playable = live.filter(p => !p.wip);
  const wipBuilds = live.filter(p => p.wip);
  const ranked = playable.filter(p => p.rank !== null);
  const pending = playable.filter(p => p.audit_status === "pending");
  const mirrors = playable.filter(p => p.mirror_of && p.audit_status !== "pending");

  const params = new URLSearchParams(location.search);
  const cmpParam = (params.get("compare") || "").split(",").map(s => s.trim()).filter(Boolean);
  const reqView = params.get("view");
  let view = cmpParam.length ? "compare" : (reqView === "matrix" || reqView === "compare" ? reqView : "ranking");
  let osFilter = "windows";
  let gpuFilter = "all";
  let search = "";
  let sortBy = "fidelity";

  const bySlug = new Map(live.map(p => [p.slug, p]));
  let cmpA = bySlug.has(cmpParam[0]) ? cmpParam[0] : (ranked[0] ? ranked[0].slug : "");
  let cmpB = bySlug.has(cmpParam[1]) ? cmpParam[1] : ((ranked.find(p => p.slug !== cmpA) || ranked[0] || {}).slug || "");

  // ---- top 3 KPI cards
  const stats = data.summary_stats || {};
  const leaders = stats.leaders || [];
  const leaderCard = h("div", { class: "card compact" },
    h("h2", {}, leaders.length > 1 ? `Highest Fidelity (${leaders.length} builds share #1)` : "Highest Fidelity (#1)"),
    leaders.length
      ? leaders.slice(0, 3).map(l => h("div", {},
          h("div", { class: "leader-box" },
            h("div", {},
              h("div", { class: "leader-name" }, l.name),
              h("div", { class: "leader-meta" },
                `${l.owner} | ${l.active_deviations} active deviation${l.active_deviations === 1 ? "" : "s"}`
                + ` | Menu Bias ${PW.num1(l.menu_bias)}/30`),
              PW.operatorTag(l)),
            h("div", { class: "score-top" },
              h("b", { class: "score-num score-text " + PW.tierClass(l.fidelity_score) }, PW.num1(l.fidelity_score)),
              PW.gradeBadge(l.grade, l.fidelity_score, false))),
          h("a", { class: "leader-link", href: "project.html?p=" + encodeURIComponent(l.slug) }, "Open full wiki report ->")))
      : h("p", { class: "note" }, "No build has a complete audit yet."));

  const overviewCard = h("div", { class: "card compact" },
    h("h2", {}, "Audit Overview"),
    h("div", { class: "stats" },
      h("div", {}, h("b", {}, String(stats.total_builds || 0)), h("span", {}, "ranked builds")),
      h("div", {}, h("b", {}, String(stats.total_active_deviations || 0)), h("span", {}, "active deviations")),
      h("div", {}, h("b", {}, String(stats.total_fixed_deviations || 0)), h("span", {}, "fixes verified")),
      stats.avg_fidelity !== null && stats.avg_fidelity !== undefined
        ? h("div", {}, h("b", {}, PW.num1(stats.avg_fidelity)), h("span", {}, "avg fidelity"))
        : null),
    h("p", { class: "note" }, "Every counted finding was confirmed by two different AI systems that worked separately, withstood a third one that tried to refute it, and links to its exact file, line, and commit. Source code audit only, nothing is measured on running builds."));

  const methodCard = h("div", { class: "card compact" },
    h("h2", {}, "Two-Pillar Audit"),
    h("ul", { class: "pillar-list" },
      h("li", {}, h("b", {}, "Fidelity Score (100 to 0): "), "engine & shader deviations a player cannot switch off in a menu (P1 to P5)."),
      h("li", {}, h("b", {}, "Menu Bias (0 to 30): "), "out-of-the-box defaults, tracked separately (0 score penalty)."),
      h("li", {}, h("b", {}, "Switches: "), "off by default, or switchable in a menu: listed, 0 points.")),
    h("a", { class: "leader-link", href: "methodology.html" }, "Read full glossary & rules ->"));

  // ---- DEC-070: plain words for players, right under the hero
  const guideItem = (title, text) => h("div", { class: "guide-item" }, h("b", {}, title), h("p", {}, text));
  const guideCard = h("section", { class: "card compact guide", "aria-label": "How to read this page" },
    h("h2", {}, "How to read this (for players)"),
    h("div", { class: "guide-grid" },
      guideItem("Score from 100 to 0", "100 means the audit found no shortcut against the Xbox Series X in the code. Every shortcut that is on by default and has no menu switch costs points."),
      guideItem("Boxes P1 to P5", "Five kinds of shortcut. Green: none found. Amber: up to half of the points of that kind are gone. Red: more than half."),
      guideItem("Menu Bias", "Settings that start below the console, such as a lower render scale. You can change them in the launcher or menu, so they never cost points."),
      guideItem("FPS shortcuts", "Shortcuts whose code does less work per frame than the console. They can explain a high frame rate. Information only."),
      guideItem("Not rated here", "Stability, crashes, frame pacing and real FPS. Fidelity Watch only reads the source code and never runs a build.")));

  // the same counts as the report, in plain words; the full summary stays in the tooltip
  function plainLine(p) {
    if (p.fidelity_score === null) return "Not audited yet.";
    const c = p.counts || {};
    const head = c.active
      ? `${c.active} counted shortcut${c.active === 1 ? "" : "s"}: on by default, no menu switch.`
      : "No counted shortcut found in the code.";
    const free = [];
    if (c.menu_switch) free.push(`${c.menu_switch} you can switch off in a menu`);
    if (c.opt_in) free.push(`${c.opt_in} off unless you turn ${c.opt_in === 1 ? "it" : "them"} on`);
    return head + (free.length ? ` Not counted: ${free.join(", ")}.` : "");
  }

  // ---- controls & filters
  const viewChips = [["ranking", "Fidelity Ranking"], ["matrix", "Deviation Matrix"], ["compare", "Compare Builds"]];
  const osChips = [["windows", "Windows"], ["linux", "Linux"], ["macos", "macOS"], ["all", "All OS"]];
  const gpuChips = [["all", "All GPUs"], ["nvidia", "NVIDIA"], ["amd", "AMD"], ["both", "AMD + NVIDIA"], ["low", "Low-end"]];
  const viewBar = h("div", { class: "filters", role: "tablist", "aria-label": "View" });
  const osBar = h("div", { class: "filters", role: "toolbar", "aria-label": "Filter by operating system" });
  const gpuBar = h("div", { class: "filters", role: "toolbar", "aria-label": "Filter by GPU" });
  const searchInput = h("input", {
    type: "search", class: "ctrl", placeholder: "Search build or owner...",
    "aria-label": "Search build", oninput: e => { search = e.target.value.trim().toLowerCase(); render(); },
  });
  const sortSelect = h("select", {
    class: "ctrl", "aria-label": "Sort builds",
    onchange: e => { sortBy = e.target.value; render(); },
  },
    h("option", { value: "fidelity" }, "Sort: Highest Fidelity (#1 first)"),
    h("option", { value: "bias" }, "Sort: Lowest Menu Bias"),
    h("option", { value: "fixes" }, "Sort: Most Fixes (Hall of Fixes)"),
    h("option", { value: "recent" }, "Sort: Recent Commit"));
  const controlsBar = h("div", { class: "controls" }, viewBar, searchInput, sortSelect);
  const filterBars = h("div", { class: "filter-bars" }, osBar, gpuBar);
  const stage = h("div");

  function matchesOs(p, os) {
    if (os === "all") return true;
    const plats = p.platforms || [];
    if (!plats.length) return os === "windows";
    return plats.some(pl => pl.os === os);
  }

  function matchesGpu(p, gpu) {
    if (gpu === "all") return true;
    if (gpu === "low") return p.low_end;
    if (gpu === "nvidia") return p.gpu === "nvidia" || p.gpu === "both";
    if (gpu === "amd") return p.gpu === "amd" || p.gpu === "both";
    return p.gpu === gpu;
  }

  function matchesText(p) {
    if (!search) return true;
    return p.slug.toLowerCase().includes(search);
  }

  function matches(p) {
    return matchesOs(p, osFilter) && matchesGpu(p, gpuFilter) && matchesText(p);
  }

  function sortItems(arr) {
    const out = arr.slice();
    if (sortBy === "bias") {
      out.sort((a, b) =>
        (a.menu_bias === null) - (b.menu_bias === null)
        || (a.menu_bias ?? 999) - (b.menu_bias ?? 999)
        || (b.fidelity_score ?? -1) - (a.fidelity_score ?? -1)
        || a.slug.localeCompare(b.slug));
    } else if (sortBy === "fixes") {
      out.sort((a, b) =>
        ((b.counts && b.counts.fixed) || 0) - ((a.counts && a.counts.fixed) || 0)
        || (b.fidelity_score ?? -1) - (a.fidelity_score ?? -1)
        || a.slug.localeCompare(b.slug));
    } else if (sortBy === "recent") {
      out.sort((a, b) => (b.activity.last_commit || "").localeCompare(a.activity.last_commit || "") || a.slug.localeCompare(b.slug));
    } else {
      out.sort((a, b) =>
        (a.fidelity_score === null) - (b.fidelity_score === null)
        || (b.fidelity_score ?? -1) - (a.fidelity_score ?? -1)
        || (a.menu_bias ?? 999) - (b.menu_bias ?? 999)
        || ((a.counts && a.counts.active) || 0) - ((b.counts && b.counts.active) || 0)
        || a.slug.localeCompare(b.slug));
    }
    return out;
  }

  function shortHw(hw) {
    if (!hw) return "";
    const m = hw.match(/\b((?:RTX|GTX|RX)\s*\d{3,4}(?:\s*(?:Ti|SUPER|XT|XTX|Max-Q|Laptop))?|Apple\s*M\d+(?:\s*(?:Pro|Max|Ultra))?)\b/i);
    return m ? m[1] : hw.split(",")[0].trim().slice(0, 20);
  }

  function gameplayFpsTag(p) {
    const gp = (p.fps_reports || []).filter(f => f.context === "gameplay");
    if (!gp.length) return null;
    const min = Math.min(...gp.map(f => f.fps));
    const bestEntry = gp.reduce((a, b) => (b.fps > a.fps ? b : a));
    const max = bestEntry.fps;
    const hw = shortHw(bestEntry.hardware);
    const range = min !== max ? `${min}-${max}` : String(max);
    const label = `${range} FPS` + (hw ? ` (${hw})` : "");
    return h("span", { class: "tag", title: "Self-reported gameplay FPS (info only, not measured by Fidelity Watch)" }, label);
  }

  function biasTag(bias) {
    if (bias === null || bias === undefined) return null;
    const cls = bias === 0 ? "tag ok" : (bias >= 16 ? "tag warn" : "tag");
    return h("span", { class: cls, title: "Out-of-the-Box Menu Bias (0 to 30, separate from Fidelity Score)" },
      `Menu Bias ${PW.num1(bias)}/30`);
  }

  // DEC-066: information only, never part of the score
  const PERF_TITLE = "Listed shortcuts whose code proves, for both audits, that they do less work per frame than the retail Xbox Series X. Less work can raise the frame rate. This is information only and does not change the score.";
  function perfTag(p) {
    if (!p.perf || p.fidelity_score === null) return null;
    return h("span", { class: "tag perf" + (p.perf.saves_work ? " strong" : ""), title: PERF_TITLE },
      `FPS shortcuts: ${p.perf.saves_work} of ${p.perf.listed}`);
  }

  function row(p, kind) {
    const counts = p.counts || { active: 0, own: 0, inherited: 0, fixed: 0 };
    const latestRel = p.releases && p.releases.length ? p.releases[0].ref : null;
    const tags = [
      ...PW.osTags(p.platforms),
      PW.gpuTag(p.gpu),
      PW.operatorTag(p),
      p.audit_status === "outdated" ? h("span", { class: "tag", title: "A newer commit is not audited yet" }, "newer commit pending") : null,
      p.low_end ? h("span", { class: "tag" }, "Low-end") : null,
      latestRel ? h("span", { class: "tag" }, latestRel) : null,
      gameplayFpsTag(p),
      p.activity.inactive ? h("span", { class: "tag" }, "inactive") : null,
      kind === "mirror" ? h("span", { class: "tag" }, "mirror of " + p.mirror_of.split("/")[1]) : null,
      kind === "wip" ? h("span", { class: "tag info" }, "Unverified / WIP") : null,
    ];
    const avatarEl = p.avatar
      ? h("img", { class: "avatar", src: p.avatar, alt: "", loading: "lazy" })
      : h("div", { class: "avatar avatar-fallback", "aria-hidden": "true" }, (p.name || p.owner || "?")[0].toUpperCase());

    const devText = p.fidelity_score === null
      ? "Not audited yet"
      : (counts.active === 0
        ? "0 confirmed deviations"
        : `${counts.active} deviation${counts.active === 1 ? "" : "s"}` + PW.origin(p, counts.own, counts.inherited));
    const devBadgeCls = p.fidelity_score === null ? "tag" : (counts.active === 0 ? "tag ok" : "tag bad");
    const summarySnip = p.fidelity_score !== null || p.summary ? plainLine(p) : null;

    const rowCls = "row" + (kind === "mirror" ? " mirror" : kind === "ranked" ? "" : " wip-row");

    return h("li", {}, h("a", { class: rowCls, href: "project.html?p=" + encodeURIComponent(p.slug) },
      kind === "ranked" ? h("div", { class: "pos", title: "Rank by Fidelity Score. Equal scores share a rank." }, "#" + p.rank) : null,
      avatarEl,
      h("div", { class: "who" },
        h("div", {}, h("b", {}, p.name), h("span", { class: "owner-line" }, p.owner)),
        summarySnip ? h("p", { class: "snip", title: p.summary || null }, summarySnip) : null,
        h("div", { class: "tags" }, tags)),
      h("div", { class: "fbar-wrap" },
        PW.fidelityBar(p),
        h("div", { class: "fbar-meta" },
          h("span", { class: devBadgeCls }, devText),
          counts.fixed ? h("span", { class: "tag ok" }, `${counts.fixed} fixed`) : null,
          biasTag(p.menu_bias),
          perfTag(p))),
      h("div", { class: "score-col" },
        h("div", { class: "score-top" },
          h("b", { class: "score-num score-text " + PW.tierClass(p.fidelity_score) }, PW.num1(p.fidelity_score)),
          PW.gradeBadge(p.grade, p.fidelity_score, false)),
        PW.deltaBadge(p.delta_7d),
        h("span", { class: "report-pill" }, "Full Report ->"))));
  }

  function renderRanking(filtered) {
    const items = [];
    for (const p of sortItems(filtered)) {
      items.push(row(p, "ranked"));
      for (const m of mirrors.filter(m => m.mirror_of === p.slug && matches(m))) {
        items.push(row(m, "mirror"));
      }
    }
    if (!items.length) {
      return h("div", { class: "card empty" }, "No tracked builds match the active filter yet.");
    }
    return h("ol", { class: "rank" }, ...items);
  }

  function matrixCell(p, cat) {
    if (p.fidelity_score === null) return h("td", { class: "mcell none" }, "-");
    if (cat.count === 0) return h("td", { class: "mcell clean", title: `${cat.category}: 0 confirmed deviations` }, "0");
    const cls = cat.deducted <= cat.budget * 0.5 ? "mcell mild" : "mcell heavy";
    return h("td", {
      class: cls,
      title: `${cat.category} ${cat.label}: ${cat.count} active${PW.origin(p, cat.own_count, cat.inherited_count)}, -${PW.num1(cat.deducted)} pts`,
    }, `${cat.count} (-${Math.round(cat.deducted)})`);
  }

  function renderMatrix(filtered) {
    const rows = sortItems(filtered);
    if (!rows.length) return h("p", { class: "card empty" }, "No build matches this filter.");
    const cats = data.categories || [];
    return h("section", { class: "card section matrix-wrap" },
      h("table", { class: "matrix" },
        h("thead", {}, h("tr", {},
          h("th", {}, "Build"),
          h("th", { class: "num" }, "Fidelity"),
          ...cats.map(c => h("th", { class: "mhead", title: `${c.label} (max -${c.budget})` }, c.id)),
          h("th", { class: "num" }, "Menu Bias"),
          h("th", { class: "num", title: PERF_TITLE }, "FPS Shortcuts"),
          h("th", { class: "num" }, "Fixes"),
          h("th", {}, "Wiki"))),
        h("tbody", {}, rows.map(p => h("tr", {},
          h("td", {}, h("a", { href: "project.html?p=" + encodeURIComponent(p.slug) }, h("b", {}, p.name)), " ", h("span", { class: "note" }, p.owner)),
          h("td", { class: "num" }, h("b", { class: "score-text " + PW.tierClass(p.fidelity_score) }, PW.num1(p.fidelity_score)), " ", p.grade || ""),
          ...(p.category_breakdown || []).map(cat => matrixCell(p, cat)),
          h("td", { class: "num" }, p.menu_bias !== null ? `${PW.num1(p.menu_bias)}/30` : "-"),
          h("td", { class: "num" }, p.perf ? `${p.perf.saves_work}/${p.perf.listed}` : "-"),
          h("td", { class: "num" }, String((p.counts && p.counts.fixed) || 0)),
          h("td", {}, h("a", { href: "project.html?p=" + encodeURIComponent(p.slug) }, "Report ->")))))),
      h("p", { class: "note" }, "Cells show active deviation count and deducted Fidelity points per category. Click any build to open its full source-linked wiki report."));
  }

  function renderCompare() {
    if (live.length < 2) return h("p", { class: "card empty" }, "Need at least two tracked builds to compare side by side.");
    const a = bySlug.get(cmpA) || live[0];
    const b = bySlug.get(cmpB) || live[1];
    const opts = sel => live.map(p => h("option", { value: p.slug, selected: p.slug === sel ? "selected" : false },
      `${p.slug} (${PW.num1(p.fidelity_score)} ${p.grade || ""})`));
    const selA = h("select", { class: "ctrl", "aria-label": "Build A", onchange: e => { cmpA = e.target.value; syncCompareUrl(); render(); } }, opts(a.slug));
    const selB = h("select", { class: "ctrl", "aria-label": "Build B", onchange: e => { cmpB = e.target.value; syncCompareUrl(); render(); } }, opts(b.slug));
    selA.value = a.slug;
    selB.value = b.slug;

    function syncCompareUrl() {
      const u = new URL(location.href);
      u.searchParams.set("compare", `${cmpA},${cmpB}`);
      u.searchParams.delete("view");
      history.replaceState(null, "", u);
    }

    const fmtOs = p => (p.platforms && p.platforms.length)
      ? p.platforms.map(pl => pl.os + (pl.native === false ? " (Wine)" : "")).join(", ") : "unspecified";
    const fmtGpu = p => ({ nvidia: "NVIDIA", amd: "AMD", both: "AMD + NVIDIA" }[p.gpu] || "unknown");
    const fmtDev = p => {
      const c = p.counts || {};
      return p.fidelity_score === null ? "not audited yet" : `${c.active || 0} active` + PW.origin(p, c.own || 0, c.inherited || 0);
    };
    const fmtBias = p => {
      const active = (p.bias_breakdown || []).filter(x => x.active).map(x => x.code).join(", ");
      return p.menu_bias !== null ? `${PW.num1(p.menu_bias)} / 30` + (active ? ` (${active})` : " (none confirmed)") : "-";
    };
    const fmtPerf = p => p.perf ? `${p.perf.saves_work} of ${p.perf.listed} listed shortcuts save work per frame` : "-";
    const fmtLin = p => p.lineage ? `${p.lineage.own} own, ${p.lineage.shared + p.lineage.copied} upstream, ${p.lineage.behind} behind` : "origin not determined";
    const fmtAct = p => `${p.activity.commits_7d} (7d) / ${p.activity.commits_30d} (30d) / ${p.activity.commits_total} total`;

    const cmpRows = [
      ["Fidelity Score", `${PW.num1(a.fidelity_score)} / 100 (${a.grade || "-"})`, `${PW.num1(b.fidelity_score)} / 100 (${b.grade || "-"})`],
      ["Out-of-the-Box Menu Bias", fmtBias(a), fmtBias(b)],
      ["FPS Shortcuts (information, 0 penalty)", fmtPerf(a), fmtPerf(b)],
      ["Active Engine Deviations", fmtDev(a), fmtDev(b)],
      ["Hall of Fixes (removed)", String((a.counts && a.counts.fixed) || 0), String((b.counts && b.counts.fixed) || 0)],
      ["Limited Top Quality Levels (0 penalty)", String((a.counts && a.counts.upper_limit) || 0), String((b.counts && b.counts.upper_limit) || 0)],
      ["Effect Not Shown (0 penalty)", String((a.counts && a.counts.possible) || 0), String((b.counts && b.counts.possible) || 0)],
      ["Menu-switchable Defaults (0 penalty)", String((a.counts && a.counts.menu_switch) || 0), String((b.counts && b.counts.menu_switch) || 0)],
      ["Not Counted (audits disagree / unsettled)", `${a.counts.held_back} / ${a.counts.unresolved}`, `${b.counts.held_back} / ${b.counts.unresolved}`],
      ["Opt-in Player Controls (0 penalty)", String((a.counts && a.counts.opt_in) || 0), String((b.counts && b.counts.opt_in) || 0)],
      ["Engineering Notes by the Project", String((a.fair_play || []).length), String((b.fair_play || []).length)],
      ["Platforms", fmtOs(a), fmtOs(b)],
      ["GPU target", fmtGpu(a), fmtGpu(b)],
      ["Lineage", fmtLin(a), fmtLin(b)],
      ["Commit activity", fmtAct(a), fmtAct(b)],
      ...(a.category_breakdown || []).map((ca, idx) => {
        const cb = (b.category_breakdown || [])[idx] || { count: 0, deducted: 0, budget: ca.budget };
        const fmtCat = c => c.count === 0 ? "0 confirmed" : `${c.count} active (-${PW.num1(c.deducted)} / ${c.budget} pts)`;
        return [`${ca.category}: ${ca.label}`, fmtCat(ca), fmtCat(cb)];
      }),
    ];

    return h("section", { class: "card section" },
      h("div", { class: "cmp-pick" }, selA, h("span", { class: "note" }, "vs"), selB),
      h("table", { class: "cmp-table" },
        h("thead", {}, h("tr", {},
          h("th", {}, "Metric"),
          h("th", {}, h("a", { href: "project.html?p=" + encodeURIComponent(a.slug) }, a.slug + " ->")),
          h("th", {}, h("a", { href: "project.html?p=" + encodeURIComponent(b.slug) }, b.slug + " ->")))),
        h("tbody", {}, cmpRows.map(([k, va, vb]) => h("tr", {}, h("td", {}, h("b", {}, k)), h("td", {}, va), h("td", {}, vb))))));
  }

  function render() {
    viewBar.replaceChildren(...viewChips.map(([k, label]) =>
      h("button", {
        class: "chip" + (view === k ? " on" : ""), role: "tab", "aria-selected": String(view === k),
        onclick: () => {
          view = k;
          const u = new URL(location.href);
          if (view === "ranking") { u.searchParams.delete("view"); u.searchParams.delete("compare"); }
          else if (view === "matrix") { u.searchParams.set("view", "matrix"); u.searchParams.delete("compare"); }
          else { u.searchParams.set("compare", `${cmpA},${cmpB}`); u.searchParams.delete("view"); }
          history.replaceState(null, "", u);
          render();
        },
      }, label)));

    const basePool = ranked.filter(matchesText);
    osBar.replaceChildren(...osChips.map(([k, label]) => {
      const cnt = basePool.filter(p => matchesOs(p, k) && matchesGpu(p, gpuFilter)).length;
      return h("button", { class: "chip" + (osFilter === k ? " on" : ""), "aria-pressed": String(osFilter === k),
        onclick: () => { osFilter = k; render(); } }, `${label} (${cnt})`);
    }));
    gpuBar.replaceChildren(...gpuChips.map(([k, label]) => {
      const cnt = basePool.filter(p => matchesOs(p, osFilter) && matchesGpu(p, k)).length;
      return h("button", { class: "chip" + (gpuFilter === k ? " on" : ""), "aria-pressed": String(gpuFilter === k),
        onclick: () => { gpuFilter = k; render(); } }, `${label} (${cnt})`);
    }));

    const showFilters = view !== "compare";
    filterBars.hidden = !showFilters;
    searchInput.hidden = !showFilters;
    sortSelect.hidden = !showFilters;

    const filtered = ranked.filter(matches);
    if (view === "matrix") stage.replaceChildren(renderMatrix(filtered));
    else if (view === "compare") stage.replaceChildren(renderCompare());
    else stage.replaceChildren(renderRanking(filtered));
  }
  render();

  const wipSection = wipBuilds.length ? h("section", { class: "section" },
    h("div", { class: "kicker" }, "Unverified / WIP Builds (excluded from main ranking)"),
    h("ol", { class: "rank" }, wipBuilds.map(p => row(p, "wip")))) : null;

  const pendingSection = pending.length ? h("section", { class: "section" },
    h("div", { class: "kicker" }, "Audit Pending (no score, no rank)"),
    h("ol", { class: "rank" }, pending.map(p => row(p, "pending")))) : null;

  // ---- DEC-071: what Fidelity Watch does and does not do, below the ranking, in the same words as the methodology
  const site = data.site || {};
  const opBuild = live.find(p => p.operator_build);
  const scopeCard = h("section", { class: "card section scope", id: "scope" },
    h("h2", {}, "What Fidelity Watch does and does not do"),
    h("div", { class: "scope-grid" },
      h("div", {},
        h("h3", {}, "It does"),
        h("ul", {},
          h("li", {}, "Read the public source code of every build. It never builds, runs or installs a build."),
          h("li", {}, "Compare what the code does with the retail Xbox Series X."),
          h("li", {}, "Count a finding only if two AIs from different companies agree on it, a third AI tries to prove it wrong, and a program checks that every quote really is in the code."),
          h("li", {}, "Link every finding to its file, line and commit, so you can check it yourself."),
          h("li", {}, "Take off points only for shortcuts that are on by default and that no menu can switch off. Menu switches and things you turn on yourself are listed with 0 points."),
          h("li", {}, "Mark shortcuts whose code does less work per frame than the console as \"can raise FPS\". Information only, no points."),
          h("li", {}, `Use the same rules for every build, including the site operator's own build${opBuild ? ` (${opBuild.name})` : ""}. Manual corrections are disabled for it.`),
          h("li", {}, "Publish its method and its code: ",
            h("a", { href: "methodology.html" }, "Glossary & Rules"),
            site.source ? [" and ", PW.ext(site.source, "source code on GitHub ->")] : null))),
      h("div", {},
        h("h3", {}, "It does not"),
        h("ul", {},
          h("li", {}, "Measure FPS, stability, crashes or frame pacing. It reads code and never plays the game. FPS numbers on this site are the developers' own reports. For real performance, look at benchmarks and videos."),
          h("li", {}, "Say which build is the most fun or the best. It says how close a build stays to the console."),
          h("li", {}, "See code that is not public. Each report names the audited commit, and newer changes count only after the next audit.")),
        h("h3", {}, "Found a wrong finding?"),
        h("p", {}, site.contact ? PW.h("a", { href: site.contact, target: "_blank", rel: "noopener noreferrer" }, "Dispute it") : "Dispute it",
          " and name the build, the file and the line. A confirmed error is corrected in public, with its reason. For the operator's own build only the rules can change, for all builds at once. ",
          h("a", { href: "methodology.html#dispute" }, "How disputes work ->")))));

  app.replaceChildren(
    PW.header("ranking"),
    h("main", { class: "wrap" },
      h("section", { class: "hero" },
        h("h1", {}, "GTA VI on PC: ", h("span", { class: "glow" }, "Console Fidelity Index")),
        h("p", {}, "Where the public source code of each build deviates from retail Xbox Series X rendering, shader precision, and engine behaviour. The build with the fewest confirmed deviations ranks first. Click a build for its full report with file and line evidence.")),
      guideCard,
      h("div", { class: "grid3" }, leaderCard, overviewCard, methodCard),
      h("div", { class: "kicker" }, "Fidelity Leaderboard (Highest Fidelity at #1)"),
      controlsBar, filterBars, stage, pendingSection, wipSection, scopeCard),
    PW.footer());
})();
