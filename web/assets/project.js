"use strict";
(async () => {
  const { h } = PW;
  let data;
  try { data = await PW.load(); } catch (e) { return PW.fail(e); }

  const slug = new URLSearchParams(location.search).get("p");
  const p = (data.projects || []).find(x => x.slug === slug);
  const app = document.getElementById("app");
  if (!p) {
    app.replaceChildren(PW.header(""), h("main", { class: "wrap" },
      h("p", { class: "card section" }, "Unknown build. ", h("a", { href: "index.html" }, "Back to Fidelity Index"))), PW.footer());
    return;
  }
  document.title = `${p.name} Fidelity Report | Fidelity Watch`;
  PW.describe(data.site && data.site.domain, "project.html?p=" + encodeURIComponent(p.slug), document.title,
    `${p.name} by ${p.owner}: Console Fidelity report of this GTA VI PC build. ${p.summary || ""}`);

  const CAT_LABELS = Object.fromEntries((data.categories || []).map(c => [c.id, c]));
  const BIAS_LABELS = Object.fromEntries((data.bias_factors || []).map(b => [b.code, b]));
  const SCOPE_LABEL = { 1: "Single site", 2: "Subsystem", 3: "Broad / corpus" };
  const AREA_FP = {
    cpu_threading: "CPU / Threading", memory_allocator: "Memory Allocator",
    shader_accuracy: "Shader Accuracy", async_compute: "Async Compute",
    command_submission: "Command Submission", streaming_io: "Streaming / IO",
    bugfix_cleanup: "Cleanup / Fix", other: "Engineering",
  };
  const AREA_VIS = {
    ray_tracing: "Ray tracing", lighting_shadows: "Lighting / shadows",
    textures_shaders: "Textures / shaders", glitches: "Visual glitches", other: "Visual issue",
  };
  const CTX_LABEL = { gameplay: "gameplay", menu: "menu", cutscene: "cutscene", unknown: "context unclear" };

  const card = (id, title, ...body) => h("section", { class: "card section", id }, h("h2", {}, title), ...body);
  const peer = (data.projects || []).find(x => x.slug !== p.slug);
  const compareHref = peer ? `index.html?compare=${encodeURIComponent(p.slug)},${encodeURIComponent(peer.slug)}` : "index.html?view=compare";
  const latestRel = p.releases && p.releases.length ? p.releases[0].ref : null;
  // Without a complete audit nothing was checked: show "-", never a zero that reads like "nothing found".
  const audited = p.fidelity_score !== null;
  const ifAudited = v => audited ? v : "-";
  const counts = p.counts || { active: 0, own: 0, inherited: 0, fixed: 0, opt_in: 0, held_back: 0, menu_bias_items: 0 };

  const repoHost = (() => {
    try { const u = new URL(p.url); return u.hostname === "github.com" ? "GitHub" : u.hostname; }
    catch { return "Repository"; }
  })();

  // ---- Wiki Header + Infobox (summary lives directly in hero card so top fold is dense and balanced)
  const osLabel = { windows: "Windows", linux: "Linux", macos: "macOS" };
  const platNote = (p.platforms || []).map(pl =>
    (osLabel[pl.os] || pl.os) + (pl.native === false ? " (via Wine/Proton)" : "")
    + (pl.quote ? `: "${pl.quote}"` : "")
  ).join(" | ");

  const avatarEl = p.avatar
    ? h("img", { class: "avatar", src: p.avatar, alt: "" })
    : h("div", { class: "avatar avatar-fallback", "aria-hidden": "true" }, (p.name || p.owner || "?")[0].toUpperCase());

  const heroCard = h("section", { class: "card wiki-hero-card", id: "overview" },
    h("div", {},
      h("div", { class: "wiki-title-row" },
        avatarEl,
        h("div", {},
          h("div", { class: "kicker" }, p.owner + (p.wip ? " | Unverified / WIP" : " | Console Fidelity Report")),
          h("h1", {}, p.name))),
      h("div", { class: "tags" },
        ...PW.osTags(p.platforms),
        PW.gpuTag(p.gpu),
        PW.operatorTag(p),
        p.low_end ? h("span", { class: "tag" }, "Low-end") : null,
        latestRel ? h("span", { class: "tag" }, latestRel) : null,
        p.activity.inactive ? h("span", { class: "tag" }, "inactive") : null,
        p.mirror_of ? h("span", { class: "tag" }, "mirror of " + p.mirror_of) : null),
      p.summary ? h("p", {}, p.summary) : h("p", { class: "empty" }, "This build has no complete audit yet. It has no score and no rank."),
      p.audit_status === "outdated" ? h("p", { class: "note" }, "A newer commit exists that is not audited yet. Everything on this page refers to the audited commit shown on the right.") : null,
      p.operator_build ? h("p", { class: "note" }, h("b", {}, "Disclosure: "), "the developer of this build also operates Fidelity Watch. It passes the same automatic audit as every other build, and manual corrections are disabled for it. ",
        h("a", { href: "methodology.html#operator" }, "Details ->")) : null,
      p.not_audited ? h("p", { class: "note" }, h("b", {}, "Audited part: "), p.not_audited.reason, " Not audited: ",
        h("span", { class: "mono" }, p.not_audited.folders.join(", ")), ". ",
        h("a", { href: "methodology.html#limits" }, "Details ->")) : null,
      platNote ? h("p", { class: "note" }, "Target platforms: " + platNote) : null,
      p.upstream ? h("p", { class: "note" }, "Tracked upstream: ",
        h("a", { href: "project.html?p=" + encodeURIComponent(p.upstream) }, p.upstream),
        " (inherited deviations count fully in the Fidelity Score).") : null),
    h("div", { class: "tags" },
      PW.ext(p.url, `Source repository (${repoHost}) ->`),
      h("span", { class: "note" }, "|"),
      h("a", { href: compareHref }, "Compare side by side"),
      h("span", { class: "note" }, "|"),
      h("a", { href: "methodology.html" }, "Fidelity Glossary")));

  const infobox = h("aside", { class: "wiki-infobox", "aria-label": "Audit summary facts" },
    h("div", { class: "kicker" }, "Fidelity Infobox"),
    h("div", { class: "infobox-score" },
      h("div", {},
        h("div", { class: "bigscore score-text " + PW.tierClass(p.fidelity_score) },
          p.fidelity_score !== null ? [PW.num1(p.fidelity_score), h("small", {}, "/100")] : "-"),
        h("div", { class: "note" }, p.grade_label || "Not audited yet")),
      h("div", { class: "score-col" },
        PW.gradeBadge(p.grade, p.fidelity_score, true),
        PW.deltaBadge(p.delta_7d))),
    PW.fidelityBar(p),
    h("div", { class: "infobox-grid" },
      h("div", { class: "infobox-cell" }, h("span", {}, "Active Deviations"), h("b", {}, ifAudited(`${counts.active}` + PW.origin(p, counts.own, counts.inherited)))),
      h("div", { class: "infobox-cell" }, h("span", {}, "Menu Bias (separate)"), h("b", {}, p.menu_bias !== null ? `${PW.num1(p.menu_bias)} / 30` : "-")),
      h("div", { class: "infobox-cell" }, h("span", {}, "FPS Shortcuts"), h("b", { title: "Listed shortcuts that do less work per frame than the console (information only)" },
        p.perf ? h("a", { href: "#fps-shortcuts" }, `${p.perf.saves_work} of ${p.perf.listed}`) : "-")),
      h("div", { class: "infobox-cell" }, h("span", {}, "Hall of Fixes"), h("b", {}, ifAudited(String(counts.fixed)))),
      h("div", { class: "infobox-cell" }, h("span", {}, "Not Counted"), h("b", { title: "Audits disagree / neither audit could settle the line" }, ifAudited(`${counts.held_back} disputed / ${counts.unresolved} unsettled`))),
      h("div", { class: "infobox-cell" }, h("span", {}, "Audited Commit"),
        h("b", {}, p.audited_sha ? (p.audited_url ? PW.ext(p.audited_url, p.audited_sha.slice(0, 8)) : p.audited_sha.slice(0, 8)) : "-")),
      h("div", { class: "infobox-cell" }, h("span", {}, "Last Audit"), h("b", {}, PW.ago(p.audited_at)))));

  const wikiHead = h("div", { class: "wiki-head" }, heroCard, infobox);

  // DEC-066: whether a shortcut does less work per frame than the console; information only
  const HOW_LABEL = { skips_work: "skips work", lower_resolution: "lower resolution", fewer_samples: "fewer samples",
    lower_detail: "lower detail", cheaper_math: "cheaper math", less_cpu_work: "less CPU work", other: "less work" };
  const perfOf = f => (f.perf && f.perf.verdict) || "not_shown";
  const fromNote = x => x && x.from_build ? h("p", { class: "note" }, "Same code as in ",
    h("a", { href: "project.html?p=" + encodeURIComponent(x.from_build) + "#fps-shortcuts" }, x.from_build.split("/")[1]),
    ", where both audits proved the saving.") : null;

  // ---- FPS shortcuts (DEC-066): right below the overview, so that it cannot be missed
  const perf = p.perf;
  const STATE_LABEL = { active: "counted", menu_switch: "menu switch", opt_in: "off by default", upper_limit: "top level only",
    menu_bias: "stock default" };
  const perfCard = h("section", { class: "card section perf-card", id: "fps-shortcuts" },
    h("h2", {}, perf ? `FPS Shortcuts: ${perf.saves_work} of ${perf.listed} listed shortcuts save work per frame` : "FPS Shortcuts"),
    h("p", { class: "note" }, "For every listed shortcut both audits answer whether its code does less work per frame than the retail Xbox Series X, for example by skipping a pass or rendering at a lower resolution. Less work can raise the frame rate. Code cannot show by how much, so a number appears only where the developer measured one in the commit that added the code. This is information only and does not change the score. ",
      h("a", { href: "methodology.html#fps-shortcuts" }, "How it is checked ->")),
    !perf ? h("p", { class: "empty" }, "Not audited yet.")
      : perf.shortcuts.length ? perf.shortcuts.map(s => h("div", { class: "item" },
        h("div", { class: "meta" },
          h("span", { class: "tag perf strong" }, HOW_LABEL[s.how] || "less work"),
          h("span", { class: "tag" }, s.category),
          h("span", { class: "tag" }, s.category && s.category[0] === "B" && s.state === "active" ? "stock default" : STATE_LABEL[s.state] || s.state),
          PW.ext(s.url, `${s.path}:${s.line} ->`)),
        h("p", {}, s.reason || ""),
        fromNote(s),
        h("blockquote", { class: "mono" }, s.quote || ""),
        s.fps_quote ? h("p", { class: "note" }, h("b", {}, "Measured by the developer: "), `"${s.fps_quote}"`,
          s.fps_url ? [" ", PW.ext(s.fps_url, "commit ->")] : null) : null))
      : h("p", { class: "note" }, "The code of no listed shortcut proves that it does less work per frame."),
    perf && perf.no_saving ? h("p", { class: "note" }, `${perf.no_saving} listed shortcut${perf.no_saving === 1 ? "" : "s"} keep the amount of work, as both audits show. For the rest the audits did not both prove a saving.`) : null);

  // ---- 2. Score Breakdown (P1..P5)
  const breakdownRows = (p.category_breakdown || []).map(c => h("tr", {},
    h("td", {},
      h("a", { class: "tag " + (!audited ? "" : c.count === 0 ? "ok" : (c.deducted <= c.budget * 0.5 ? "warn" : "bad")),
        href: "methodology.html#" + c.anchor }, c.category),
      " ", h("b", {}, c.label)),
    h("td", { class: "num" }, ifAudited(String(c.count) + PW.origin(p, c.own_count, c.inherited_count))),
    h("td", { class: "num" }, String(c.budget)),
    h("td", { class: "num" }, ifAudited(c.deducted > 0 ? "-" + PW.num1(c.deducted) : "0.0")),
    h("td", { class: "num" }, ifAudited(PW.num1(c.remaining)))));
  const totalDed = (p.category_breakdown || []).reduce((s, c) => s + c.deducted, 0);
  const breakdown = card("score-breakdown", `2. Fidelity Score Breakdown (${PW.num1(p.fidelity_score)} / 100)`,
    h("table", {},
      h("thead", {}, h("tr", {},
        h("th", {}, "Category (click for glossary)"),
        h("th", { class: "num" }, "Active Shortcuts"),
        h("th", { class: "num" }, "Budget"),
        h("th", { class: "num" }, "Deducted"),
        h("th", { class: "num" }, "Remaining"))),
      h("tbody", {},
        ...breakdownRows,
        h("tr", {},
          h("td", {}, h("b", {}, "Total Console Fidelity Score")),
          h("td", { class: "num" }, h("b", {}, ifAudited(String(counts.active)))),
          h("td", { class: "num" }, h("b", {}, "100")),
          h("td", { class: "num" }, h("b", {}, ifAudited(totalDed > 0 ? "-" + PW.num1(totalDed) : "0.0"))),
          h("td", { class: "num" }, h("b", {}, PW.num1(p.fidelity_score)))))),
    h("p", { class: "note" }, "Every build starts at 100.0 (retail Xbox Series X reference). Each category deducts a base penalty plus stepped increments capped at its budget. ",
      h("a", { href: "methodology.html#scoring-formula" }, "Full formula ->")));

  // ---- 3. Out-of-the-Box Menu Bias (separate pillar)
  const biasTableRows = (p.bias_breakdown || []).map(b => h("tr", {},
    h("td", {},
      h("a", { class: "tag " + (!audited ? "" : b.active ? "warn" : "ok"), href: "methodology.html#" + b.anchor }, b.code),
      " ", b.label),
    h("td", { class: "num" }, ifAudited(b.active ? `+${b.points}` : "0")),
    h("td", { class: "num" }, !audited ? "not audited yet" : b.active ? `${b.count} site${b.count === 1 ? "" : "s"}` : "not confirmed")));

  function perfBadge(f) {
    if (perfOf(f) === "saves_work") return h("span", { class: "tag perf strong", title: "Both audits quote code that does less work per frame than the console" },
      "FPS shortcut: " + (HOW_LABEL[f.perf.how] || "less work"));
    if (perfOf(f) === "no_saving") return h("span", { class: "tag", title: "Both audits quote code that keeps the amount of work" }, "no work saved");
    return h("span", { class: "tag", title: "The audits did not both prove a saving of work" }, "work saving not shown");
  }
  function perfProof(f) {
    if (perfOf(f) !== "saves_work") return null;
    return h("div", { class: "perf-proof" },
      h("p", { class: "note" }, h("b", {}, "Why it can raise FPS: "), f.perf.reason || ""),
      fromNote(f.perf),
      f.perf.quote ? h("blockquote", { class: "mono" }, f.perf.quote) : null,
      f.perf.fps_quote ? h("p", { class: "note" }, h("b", {}, "Measured by the developer: "), `"${f.perf.fps_quote}"`,
        f.perf.fps_url ? [" ", PW.ext(f.perf.fps_url, "commit ->")] : null) : null);
  }

  function renderFindingItem(f, isFix, id) {
    const catMeta = CAT_LABELS[f.category] || BIAS_LABELS[f.category];
    const anchor = catMeta ? catMeta.anchor : "categories";
    const catCls = isFix ? "ok" : (f.pillar === "menu_bias" ? "warn" : "bad");
    return h("div", { class: "item", id: id || null },
      h("div", { class: "meta" },
        h("a", { class: "tag " + catCls, href: "methodology.html#" + anchor, title: "Open category definition in glossary" },
          f.category + (catMeta ? " " + catMeta.label : "")),
        f.impact_units > 1 ? h("span", { class: "tag" }, SCOPE_LABEL[f.impact_units] || ("Scope " + f.impact_units)) : null,
        f.decided_by === "operator" ? h("span", { class: "tag warn" }, "operator decision, not confirmed by the audits") : null,
        f.decided_by === "both" && f.state !== "held_back" ? h("span", { class: "tag ok" }, "confirmed by both audits") : null,
        f.state === "held_back" ? h("span", { class: "tag warn" }, "not counted (0 pts)") : null,
        f.state === "possible" ? h("span", { class: "tag" }, "effect in the game not shown (0 pts)") : null,
        f.state === "opt_in" ? h("span", { class: "tag ok" }, "off by default (0 pts)") : null,
        f.state === "upper_limit" ? h("span", { class: "tag ok" }, "limits a top level only (0 pts)") : null,
        f.state === "menu_switch" ? h("span", { class: "tag ok" }, "on by default, menu switch (0 pts)") : null,
        f.safety_check ? h("span", { class: "tag bad" }, "game safety check off") : null,
        p.origin_known ? h("span", { class: "tag" }, f.inherited ? "inherited from upstream" : "own code") : null,
        f.removed_in ? h("span", { class: "tag ok" }, "fixed in " + f.removed_in.slice(0, 8)) : null,
        !isFix && ["active", "menu_switch", "opt_in", "upper_limit"].includes(f.state) ? perfBadge(f) : null),
      h("p", {}, f.reason || ""),
      isFix ? null : perfProof(f),
      f.technical_note ? h("div", { class: "tech-note" }, f.technical_note) : null,
      f.measurement ? h("p", { class: "note" }, h("b", {}, "Measured: "), f.measurement) : null,
      f.audit_note ? h("p", { class: "note" }, f.audit_note) : null,
      f.second_reason ? h("p", { class: "note" }, h("b", {}, "Other audit: "), f.second_reason) : null,
      h("div", { class: "meta" },
        PW.ext(f.url, `${f.path}:${f.line} ->`),
        f.quote_url ? [h("span", {}, "|"), PW.ext(f.quote_url, `quoted code in line ${f.quote_line} ->`)] : null,
        f.introduced_in && f.introduced_url ? [h("span", {}, "|"), PW.ext(f.introduced_url, "introduced " + f.introduced_in.slice(0, 8))] : null,
        f.removed_in && f.removed_url ? [h("span", {}, "|"), PW.ext(f.removed_url, "removed " + f.removed_in.slice(0, 8))] : null),
      h("blockquote", { class: "mono" + (isFix ? " fix-quote" : "") }, f.quote || ""),
      f.default_evidence ? [h("p", { class: "note" }, "Proof of the default state:"), h("blockquote", { class: "mono" }, f.default_evidence)] : null,
      f.state === "menu_switch" && f.menu_evidence ? [h("p", { class: "note" }, "Proof of the menu entry:"), h("blockquote", { class: "mono" }, f.menu_evidence)] : null,
      (f.more_sites || []).length ? h("details", { class: "drawer" },
        h("summary", {}, `${f.more_sites.length} more code site${f.more_sites.length === 1 ? "" : "s"} of the same shortcut (counted once)`),
        ...f.more_sites.map(s => h("div", {},
          h("div", { class: "meta" }, PW.ext(s.url, `${s.path}:${s.line} ->`),
            s.quote_url ? [h("span", {}, "|"), PW.ext(s.quote_url, `quoted code in line ${s.quote_line} ->`)] : null),
          h("blockquote", { class: "mono" }, s.quote || "")))) : null);
  }

  const biasItems = p.menu_bias_findings || [];
  const menuBiasCard = card("menu-bias", `3. Out-of-the-Box Menu Bias (${PW.num1(p.menu_bias)} / 30, 0 Score Penalty)`,
    h("p", { class: "note" }, "Tracks launcher and first-launch defaults that differ from retail Xbox Series X (for example Series S profile, 0.5x scale, or auto Frame Generation). Players can change these settings in the launcher or menu, so they never deduct from the Fidelity Score."),
    h("table", {},
      h("thead", {}, h("tr", {},
        h("th", {}, "Default Bias Factor"),
        h("th", { class: "num" }, "Points"),
        h("th", { class: "num" }, "Status"))),
      h("tbody", {}, biasTableRows)),
    biasItems.length
      ? [h("h3", {}, "Stock Default Evidence"), ...biasItems.map(f => renderFindingItem(f, false))]
      : h("p", { class: "note" }, p.fidelity_score === null ? "Not audited yet." : "No stock default below Series X was confirmed in the audited code."));

  // ---- 4. Proven Engine & Shader Deviations (interactive filter bar!)
  const engineFindings = p.findings || [];
  let devFilter = "all";
  const devFilterBar = h("div", { class: "filters" });
  const devListWrap = h("div");

  function renderDeviations() {
    const chips = [
      ["all", `All (${engineFindings.length})`],
      ...(p.origin_known ? [
        ["own", `Own (${engineFindings.filter(f => !f.inherited).length})`],
        ["inherited", `Inherited (${engineFindings.filter(f => f.inherited).length})`]] : []),
      ...["P1", "P2", "P3", "P4", "P5"]
        .filter(c => engineFindings.some(f => f.category === c))
        .map(c => [c, `${c} (${engineFindings.filter(f => f.category === c).length})`]),
    ];
    devFilterBar.replaceChildren(...chips.map(([k, lbl]) => h("button", {
      class: "chip" + (devFilter === k ? " on" : ""), type: "button",
      onclick: () => { devFilter = k; renderDeviations(); },
    }, lbl)));
    const shown = engineFindings.filter(f => {
      if (devFilter === "own") return !f.inherited;
      if (devFilter === "inherited") return f.inherited;
      if (devFilter.startsWith("P")) return f.category === devFilter;
      return true;
    });
    devListWrap.replaceChildren(...(shown.length
      ? shown.map(f => renderFindingItem(f, false, "dev-" + engineFindings.indexOf(f)))
      : [h("p", { class: "empty" }, engineFindings.length ? "No findings match this filter." : p.fidelity_score === null ? "Not audited yet." : "No active deviation was confirmed in the audited code. This is no proof that none exists.")]));
  }
  renderDeviations();

  const optIn = p.opt_in_controls || [];
  const optInDrawer = optIn.length ? h("details", { class: "drawer" },
    h("summary", {}, `Off by default (${optIn.length}, 0 Fidelity penalty)`),
    ...optIn.map(f => renderFindingItem(f, false))) : null;

  const RESULT = {
    active: ["warn", "confirmed, counts"], menu_switch: ["ok", "on by default, menu switch"],
    upper_limit: ["ok", "limits a top level only, not counted"],
    possible: ["", "effect in the game not shown, not counted"],
    opt_in: ["ok", "off by default"], held_back: ["warn", "audits disagree, not counted"],
    unclear: ["", "not settled, not counted"], clear: ["ok", "found, no deviation"], no_match: ["", "no matching code"],
  };
  const checksDrawer = (p.checks || []).length ? h("details", { class: "drawer" },
    h("summary", {}, `Checklist: the same ${p.checks.length} mechanisms are looked for in every build`),
    h("table", { class: "table" }, h("tbody", {}, p.checks.map(c => h("tr", {},
      h("td", {}, c.label),
      h("td", {}, h("span", { class: "tag " + RESULT[c.result][0] }, RESULT[c.result][1]))))))) : null;

  const menuSw = p.menu_switches || [];
  const menuSwDrawer = menuSw.length ? h("details", { class: "drawer" },
    h("summary", {}, `On by default, but switchable in a menu (${menuSw.length}, 0 Fidelity penalty)`),
    ...menuSw.map(f => renderFindingItem(f, false))) : null;

  const upper = p.upper_limits || [];
  const upperDrawer = upper.length ? h("details", { class: "drawer" },
    h("summary", {}, `Limits a quality level, not shown to be below Series X (${upper.length}, 0 Fidelity penalty)`),
    ...upper.map(f => renderFindingItem(f, false))) : null;

  const possible = p.possible_findings || [];
  const possibleDrawer = possible.length ? h("details", { class: "drawer" },
    h("summary", {}, `Confirmed code, but no proof that it changes the game (${possible.length}, 0 Fidelity penalty)`),
    ...possible.map(f => renderFindingItem(f, false))) : null;

  const heldBack = p.held_back_findings || [];
  const heldBackDrawer = heldBack.length ? h("details", { class: "drawer" },
    h("summary", {}, `Not counted: the audits disagree, a proof does not fit, or the third check refuted it (${heldBack.length}, 0 Fidelity penalty)`),
    ...heldBack.map(f => renderFindingItem(f, false))) : null;

  const deviationsCard = card("deviations", `4. Confirmed Engine & Shader Deviations (${ifAudited(engineFindings.length)})`,
    engineFindings.length ? devFilterBar : null,
    devListWrap,
    checksDrawer,
    menuSwDrawer,
    upperDrawer,
    possibleDrawer,
    optInDrawer,
    heldBackDrawer);

  // ---- DEC-070: what the report means for a player, in plain words, from the same data as the sections below
  const PLAIN_CAT = {
    P1: "Leaves out rendering work or a safety check", P2: "Less exact shader math",
    P3: "Forces a setting or changes the system", P4: "Dummy result instead of the real work",
    P5: "Narrow workaround that hides a bug",
  };
  const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;
  function statusBar(parts) {
    const total = parts.reduce((s, [, n]) => s + n, 0);
    if (!total) return null;
    const shown = parts.filter(([, n]) => n > 0);
    return h("div", {},
      h("div", { class: "status-bar", role: "img",
        "aria-label": shown.map(([label, n]) => `${label}: ${n}`).join(", ") },
        shown.map(([label, n, cls]) => {
          const seg = h("span", { class: cls, title: `${label}: ${n}` }, String(n));
          seg.style.flexGrow = String(n);    // CSSOM: allowed under style-src 'self', a style attribute is not
          return seg;
        })),
      h("div", { class: "status-legend" },
        shown.map(([label, n, cls]) => h("span", {}, h("i", { class: cls, "aria-hidden": "true" }), `${label} (${n})`))));
  }
  function forYouCard() {
    if (!audited) return null;
    const menuN = (p.menu_switches || []).length, optN = (p.opt_in_controls || []).length;
    const upN = (p.upper_limits || []).length, possN = (p.possible_findings || []).length;
    const bias = (p.bias_breakdown || []).filter(b => b.active);
    const jump = () => { if (devFilter !== "all") { devFilter = "all"; renderDeviations(); } };
    const lines = [
      engineFindings.length
        ? `Out of the box, this build does ${plural(engineFindings.length, "thing", "things")} differently from the Xbox Series X that no menu can switch off. Only these cost points.`
        : "The audit found nothing in the code that is on by default and differs from the Xbox Series X. This is no proof that nothing exists.",
      menuN ? `${plural(menuN, "more shortcut is", "more shortcuts are")} on by default, but you can switch ${menuN === 1 ? "it" : "them"} off in the launcher or in the game menu.` : null,
      optN ? `${plural(optN, "more shortcut runs", "more shortcuts run")} only if you turn ${optN === 1 ? "it" : "them"} on.` : null,
      bias.length ? `${plural(bias.length, "setting starts", "settings start")} below the console, you can change ${bias.length === 1 ? "it" : "them"} in the launcher or menu: ${bias.map(b => b.label).join("; ")}.` : null,
      p.perf && p.perf.saves_work ? `${plural(p.perf.saves_work, "listed shortcut does", "listed shortcuts do")} less work per frame than the console, which can raise the frame rate.` : null,
    ].filter(Boolean);
    return h("section", { class: "card section for-you", id: "for-you" },
      h("h2", {}, "What this means for you"),
      ...lines.map(t => h("p", {}, t)),
      statusBar([
        ["Counted, no menu switch", engineFindings.length, "st-bad"],
        ["Switch in a menu", menuN, "st-menu"],
        ["Off unless you turn it on", optN, "st-ok"],
        ["Caps a top level only", upN, "st-muted"],
        ["Effect in the game not shown", possN, "st-muted2"],
      ]),
      engineFindings.length ? [
        h("h3", {}, "The counted shortcuts"),
        h("ol", { class: "for-you-list" }, engineFindings.map((f, i) => h("li", {},
          h("div", { class: "meta" },
            h("span", { class: "tag bad" }, PLAIN_CAT[f.category] || f.category),
            perfOf(f) === "saves_work" ? h("span", { class: "tag perf strong" }, "can raise FPS") : null,
            h("a", { href: "#dev-" + i, onclick: jump }, "Proof in the code ->")),
          h("p", {}, f.reason || "")))),
      ] : null,
      h("p", { class: "note" }, h("b", {}, "Not rated here: "), "stability, crashes, frame pacing and real FPS. Fidelity Watch only reads the source code and never runs a build. For those, look at benchmarks and videos."));
  }
  const forYou = forYouCard();

  // ---- 5. Hall of Fixes
  const fixes = p.hall_of_fixes || [];
  const fixesCard = card("hall-of-fixes", `5. Hall of Fixes: Restored Fidelity (${ifAudited(fixes.length)})`,
    fixes.length
      ? [
          h("p", { class: "note" }, "Confirmed deviations whose code is gone from the audited source. They cost 0 points. The code link shows the last audited commit that still contained the line."),
          ...fixes.map(f => renderFindingItem(f, true)),
        ]
      : h("p", { class: "empty" }, audited ? "No previously flagged deviations have been removed yet." : "Not audited yet."));

  // ---- 6. Fair Play: Zero-Loss Engineering
  const fairPlay = p.fair_play || [];
  const fairPlayCard = card("fair-play", `6. Engineering Notes by the Project (${ifAudited(fairPlay.length)})`,
    fairPlay.length
      ? [
          h("p", { class: "note" }, "Improvements the project describes in its own README, releases, or commits. The quotes are checked, the effect is not verified by Fidelity Watch."),
          ...fairPlay.map(fp => h("div", { class: "item" },
            h("div", { class: "meta" },
              h("span", { class: "tag ok" }, AREA_FP[fp.area] || fp.area),
              fp.source_url ? PW.ext(fp.source_url, "source ->") : null),
            h("p", {}, fp.detail || ""),
            h("blockquote", { class: "fix-quote" }, fp.quote || ""))),
        ]
      : h("p", { class: "empty" }, audited ? "No quoted engineering notes yet." : "Not audited yet."));

  // ---- 7. Documented Visual Issues & Reported FPS (info only)
  const vis = p.visual_issues || [];
  const visualBlock = h("div", {},
    h("h3", {}, "Documented Visual Issues (info only)"),
    vis.length
      ? vis.map(v => h("div", { class: "item" },
          h("div", { class: "meta" },
            h("span", { class: "tag warn" }, AREA_VIS[v.area] || v.area),
            v.source_url ? PW.ext(v.source_url, "source ->") : null),
          h("p", {}, v.detail || ""),
          h("blockquote", {}, v.quote || "")))
      : h("p", { class: "empty" }, audited ? "No open visual issues quoted in recent docs." : "Not audited yet."));

  const fpsList = p.fps_reports || [];
  const fpsBlock = h("div", {},
    h("h3", {}, "Self-Reported Frame Rates (not measured)"),
    fpsList.length
      ? h("table", {}, h("tbody", {}, fpsList.map(f => h("tr", {},
          h("td", { class: "num" }, f.fps + " FPS"),
          h("td", {}, h("span", { class: "tag" + (f.context === "gameplay" ? " ok" : "") }, CTX_LABEL[f.context] || "unknown")),
          h("td", {}, f.hardware || "hardware not stated"),
          h("td", {}, h("span", { class: "note" }, '"' + f.quote + '"'))))))
      : h("p", { class: "empty" }, audited ? "No frame rates quoted in recent docs." : "Not audited yet."));

  const runtimeCard = card("runtime-notes", "7. Visual Issues & Reported FPS (Info Only)",
    h("div", { class: "split" }, visualBlock, fpsBlock));

  // ---- 8. Fidelity History, Activity & Lineage
  function spark(hist) {
    const ns = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(ns, "svg");
    svg.setAttribute("class", "spark"); svg.setAttribute("viewBox", "0 0 300 90"); svg.setAttribute("preserveAspectRatio", "none");
    if (hist.length < 2) return h("p", { class: "empty" }, "History chart appears after two or more audits.");
    const t0 = new Date(hist[0].at).getTime(), t1 = new Date(hist[hist.length - 1].at).getTime() || t0 + 1;
    const pts = hist.map(x => [
      ((new Date(x.at).getTime() - t0) / Math.max(1, t1 - t0)) * 296 + 2,
      86 - ((x.fidelity_score || 0) / 100) * 82,
    ]);
    const line = document.createElementNS(ns, "polyline");
    line.setAttribute("points", pts.map(([x, y]) => x.toFixed(1) + "," + y.toFixed(1)).join(" "));
    line.setAttribute("fill", "none"); line.setAttribute("stroke", "#34d399"); line.setAttribute("stroke-width", "2.2");
    line.setAttribute("vector-effect", "non-scaling-stroke");
    svg.append(line);
    return svg;
  }

  function commitPulse(weekly) {
    const w = weekly || [];
    if (!w.some(n => n > 0)) return h("p", { class: "empty" }, "No commits in the last 12 weeks.");
    const ns = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(ns, "svg");
    svg.setAttribute("class", "spark pulse"); svg.setAttribute("viewBox", "0 0 300 60"); svg.setAttribute("preserveAspectRatio", "none");
    const mx = Math.max(1, ...w);
    w.forEach((n, i) => {
      const barH = n > 0 ? Math.max(4, (n / mx) * 52) : 2;
      const rect = document.createElementNS(ns, "rect");
      rect.setAttribute("x", String(i * 25 + 2));
      rect.setAttribute("y", String(58 - barH));
      rect.setAttribute("width", "19");
      rect.setAttribute("height", String(barH.toFixed(1)));
      rect.setAttribute("rx", "2");
      if (n === 0) rect.setAttribute("class", "zero");
      const title = document.createElementNS(ns, "title");
      title.textContent = `${11 - i}w ago: ${n} commits`;
      rect.append(title);
      svg.append(rect);
    });
    return svg;
  }

  const a = p.activity || {};
  const histBlock = h("div", {},
    h("h3", {}, "Fidelity Score History"),
    spark(p.history || []),
    h("p", { class: "note" }, p.history && p.history.length ? `${p.history.length} audits since ${PW.date(p.history[0].at)}` : ""),
    h("h3", {}, "Weekly Commit Pulse (12 Weeks)"),
    commitPulse(a.weekly_12),
    h("table", {}, h("tbody", {},
      h("tr", {}, h("td", {}, "Last commit"), h("td", { class: "num" }, PW.date(a.last_commit))),
      h("tr", {}, h("td", {}, "Commits (7d / 30d / total)"), h("td", { class: "num" }, `${a.commits_7d || 0} / ${a.commits_30d || 0} / ${a.commits_total ?? "-"}`)),
      h("tr", {}, h("td", {}, "Contributors"), h("td", { class: "num" }, String(a.authors ?? "-"))),
      h("tr", {}, h("td", {}, "Code changed (30d)"), h("td", { class: "num" }, `+${a.insertions_30d || 0} / -${a.deletions_30d || 0}`)),
      h("tr", {}, h("td", {}, "Stars"), h("td", { class: "num" }, p.stars === null ? "-" : String(p.stars))))));

  const rels = p.releases || [];
  const warns = p.warnings || [];
  const lineageBlock = h("div", {},
    p.lineage
      ? [
          h("h3", {}, "Upstream Lineage"),
          h("p", { class: "note" }, "Builds on ", h("a", { href: "project.html?p=" + encodeURIComponent(p.upstream) }, p.upstream), " (info only)."),
          h("table", {}, h("tbody", {},
            h("tr", {}, h("td", {}, "Own commits"), h("td", { class: "num" }, `${p.lineage.own} (+${p.lineage.own_insertions} / -${p.lineage.own_deletions})`)),
            h("tr", {}, h("td", {}, "Merge commits"), h("td", { class: "num" }, String(p.lineage.merges))),
            h("tr", {}, h("td", {}, "Taken from upstream"), h("td", { class: "num" }, `${p.lineage.shared + p.lineage.copied} (${p.lineage.copied} cherry-picked)`)),
            h("tr", {}, h("td", {}, "Behind upstream"), h("td", { class: "num" }, String(p.lineage.behind))),
            h("tr", {}, h("td", {}, "Last upstream sync"), h("td", { class: "num" }, PW.date(p.lineage.last_sync))))),
        ]
      : [h("h3", {}, "Upstream Lineage"), h("p", { class: "empty" }, p.upstream ? "The upstream source is not available for comparison." : "Origin not determined. Many builds share code from common ancestors whose source is not available for comparison, so findings are not split into own and inherited.")],
    rels.length ? [
      h("h3", {}, "Recent Releases"),
      h("table", {}, h("tbody", {}, rels.map(r => h("tr", {},
        h("td", {}, h("span", { class: "mono" }, r.ref)),
        h("td", {}, r.url ? PW.ext(r.url, r.title || r.ref) : (r.title || r.ref)),
        h("td", { class: "num" }, PW.date(r.at)))))),
    ] : null,
    warns.length ? [
      h("h3", {}, "Commit Reverts (within 7 days)"),
      ...warns.map(w => h("div", { class: "item" },
        h("div", { class: "meta" }, h("span", { class: "tag" }, "revert"),
          w.url ? PW.ext(w.url, (w.sha || "").slice(0, 8) + " ->") : null),
        h("p", {}, w.detail))),
    ] : null);

  const lineageHistoryCard = card("lineage-history", "8. Fidelity History, Activity & Lineage",
    h("div", { class: "split" }, histBlock, lineageBlock));

  // ---- 9. Operator Corrections
  const corrs = p.corrections || [];
  const correctionsCard = corrs.length ? card("corrections", `9. Operator Corrections (${corrs.length})`,
    corrs.map(c => h("div", { class: "item" },
      h("div", { class: "meta" },
        h("span", { class: "tag ok" }, c.verdict === "not_deviation" ? "not a deviation" : ("override: " + (c.category || c.verdict))),
        h("span", { class: "mono" }, c.path)),
      h("blockquote", { class: "mono" }, c.match),
      h("p", {}, c.reason)))) : null;

  // ---- Left Sticky Wiki Table of Contents
  const tocEntries = [
    ["overview", "1. Overview", null],
    forYou ? ["for-you", "What it means for you", null] : null,
    ["fps-shortcuts", "FPS Shortcuts", p.perf ? `${p.perf.saves_work}/${p.perf.listed}` : null],
    ["score-breakdown", "2. Score Breakdown", `${PW.num1(p.fidelity_score)}`],
    ["menu-bias", "3. Menu Bias", ifAudited(`${PW.num1(p.menu_bias)}/30`)],
    ["deviations", "4. Confirmed Deviations", ifAudited(String(engineFindings.length))],
    ["hall-of-fixes", "5. Hall of Fixes", ifAudited(String(fixes.length))],
    ["fair-play", "6. Engineering Notes", ifAudited(String(fairPlay.length))],
    ["runtime-notes", "7. Visuals & FPS", null],
    ["lineage-history", "8. History & Lineage", null],
    corrs.length ? ["corrections", "9. Overrides", String(corrs.length)] : null,
  ].filter(Boolean);

  const toc = h("aside", { class: "wiki-toc", "aria-label": "Report contents" },
    h("div", { class: "toc-title" }, "Report Contents"),
    h("ul", { class: "toc-list" }, tocEntries.map(([id, label, badge]) =>
      h("li", {}, h("a", { href: "#" + id },
        h("span", {}, label),
        badge !== null ? h("span", { class: "toc-count" }, badge) : null)))),
    h("div", { class: "toc-links" },
      h("a", { href: "index.html" }, "<- Back to Fidelity Index"),
      h("a", { href: compareHref }, "Compare with another build"),
      h("a", { href: "methodology.html" }, "Fidelity Glossary & Rules")));

  app.replaceChildren(
    PW.header(""),
    h("main", { class: "wrap" },
      h("div", { class: "wiki-layout" },
        toc,
        h("article", { class: "wiki-main" },
          wikiHead, forYou, perfCard, breakdown, menuBiasCard, deviationsCard,
          fixesCard, fairPlayCard, runtimeCard, lineageHistoryCard, correctionsCard))),
    PW.footer());
})();
