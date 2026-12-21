// Shared helpers. All repository data is untrusted: inserted only via textContent,
// never as HTML, and external links are restricted to https URLs.
"use strict";

const PW = {
  data: null,

  async load() {
    if (this.data) return this.data;
    const r = await fetch("data/projects.json", { cache: "no-cache" });
    if (!r.ok) throw new Error("projects.json: HTTP " + r.status);
    this.data = await r.json();
    return this.data;
  },

  // h("div", {class: "x"}, "text", child, ...)
  h(tag, attrs, ...children) {
    const el = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v === null || v === undefined || v === false) continue;
      if (k === "class") el.className = v;
      else if (k === "href") { const u = PW.safeUrl(v); if (u) el.setAttribute("href", u); }
      else if (k === "src") { const u = PW.safeUrl(v); if (u) el.setAttribute("src", u); }
      else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
      else el.setAttribute(k, v);
    }
    for (const c of children.flat()) {
      if (c === null || c === undefined || c === false) continue;
      el.append(c instanceof Node ? c : document.createTextNode(String(c)));
    }
    return el;
  },

  safeUrl(u) {
    if (typeof u !== "string") return null;
    // a page of this site: a plain file name, so no scheme, host or path can get in
    if (u.startsWith("#") || /^[a-z-]+\.html(?:[?#].*)?$/.test(u)) return u;
    try {
      const url = new URL(u);
      return url.protocol === "https:" ? url.href : null;
    } catch { return null; }
  },

  ext(href, text) {
    return PW.h("a", { href, target: "_blank", rel: "noopener noreferrer nofollow" }, text);
  },

  // search engines: every build report is a page of its own (DEC-061)
  describe(domain, path, title, text) {
    if (!domain) return;
    const url = `https://${domain}/${path}`;
    const words = text.length > 160 ? text.slice(0, 157).replace(/\s+\S*$/, "") + "..." : text;
    document.head.append(PW.h("link", { rel: "canonical", href: url }));
    for (const [sel, value] of [['meta[name="description"]', words], ['meta[property="og:description"]', words],
      ['meta[property="og:title"]', title], ['meta[property="og:url"]', url]]) {
      const m = document.querySelector(sel);
      if (m) m.setAttribute("content", value);
    }
  },

  num1(v) { return v === null || v === undefined ? "-" : (Math.round(v * 10) / 10).toFixed(1); },

  tierClass(score) {
    if (score === null || score === undefined) return "tier-none";
    if (score >= 90) return "tier-a";
    if (score >= 80) return "tier-b";
    if (score >= 65) return "tier-c";
    if (score >= 45) return "tier-d";
    return "tier-f";
  },

  gradeBadge(grade, score, big) {
    const cls = "grade " + PW.tierClass(score) + (big ? " big" : "");
    return PW.h("span", { class: cls, title: "Console Fidelity Grade (A+ = highest fidelity)" }, grade || "-");
  },

  deltaBadge(delta) {
    if (delta === null || delta === undefined) return null;
    if (delta > 0) return PW.h("span", { class: "delta up", title: "7-day Fidelity Score change" }, "+" + PW.num1(delta));
    if (delta < 0) return PW.h("span", { class: "delta down", title: "7-day Fidelity Score change" }, PW.num1(delta));
    return PW.h("span", { class: "delta flat", title: "No Fidelity Score change over 7 days" }, "0.0 (7d)");
  },

  date(iso) {
    if (!iso) return "-";
    const d = new Date(iso);
    return d.toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" });
  },

  ago(iso) {
    if (!iso) return "-";
    const s = (Date.now() - new Date(iso).getTime()) / 1000;
    if (s < 3600) return Math.max(1, Math.round(s / 60)) + " min ago";
    if (s < 86400) return Math.round(s / 3600) + " h ago";
    return Math.round(s / 86400) + " days ago";
  },

  gpuTag(gpu) {
    const label = { nvidia: "NVIDIA", amd: "AMD", both: "AMD + NVIDIA" }[gpu];
    return label ? PW.h("span", { class: "tag " + gpu, title: "GPU target (info only, not scored)" }, label) : null;
  },

  osTags(platforms) {
    const label = { windows: "Windows", linux: "Linux", macos: "macOS" };
    return (platforms || []).map(pl => {
      const text = (label[pl.os] || pl.os) + (pl.native === false ? " (Wine)" : "");
      const title = pl.native === false
        ? "Runs via Wine/Proton (info only, not scored)"
        : "Target operating system (info only, not scored)";
      return PW.h("span", { class: "tag os " + pl.os, title }, text);
    });
  },

  // own / inherited is only stated when the upstream source could be compared
  origin(p, own, inherited) {
    return p.origin_known ? ` (${own} own, ${inherited} inherited)` : "";
  },

  operatorTag(p) {
    return p.operator_build ? PW.h("a", { class: "tag warn", href: "methodology.html#operator",
      title: "The developer of this build also operates Portwatch" }, "site operator's build") : null;
  },

  fidelityBar(p) {
    const cats = p.category_breakdown || [];
    const segs = cats.map(c => {
      let cls = "seg-none";
      if (p.fidelity_score !== null && p.fidelity_score !== undefined) {
        if (c.count === 0) cls = "seg-clean";
        else if (c.deducted <= c.budget * 0.5) cls = "seg-mild";
        else cls = "seg-heavy";
      }
      const tip = cls === "seg-none" ? `${c.category} ${c.label}: not audited yet` : `${c.category} ${c.label}: ${c.count} active${PW.origin(p, c.own_count, c.inherited_count)}, -${PW.num1(c.deducted)} / ${c.budget} pts`;
      return PW.h("span", { class: cls, title: tip }, c.category);
    });
    return PW.h("div", { class: "fbar", "aria-label": "Fidelity category breakdown P1 to P5" }, segs);
  },

  header(active) {
    const d = PW.data || {};
    const contact = d.site && d.site.contact;
    return PW.h("header", { class: "top" }, PW.h("div", { class: "wrap" },
      PW.h("a", { class: "brand", href: "index.html" },
        PW.h("span", {}, "PORT", PW.h("b", {}, "WATCH")),
        PW.h("span", { class: "brand-sub" }, "FIDELITY")),
      PW.h("nav", { class: "nav" },
        PW.h("a", { href: "index.html", class: active === "ranking" ? "on" : "" }, "Fidelity Index"),
        PW.h("a", { href: "methodology.html", class: active === "method" ? "on" : "" }, "Glossary & Rules"),
        PW.h("a", { href: "how-it-works.html", class: active === "how" ? "on" : "" }, "How it works"),
        PW.h("a", { href: "code-evolution.html", class: active === "evolution" ? "on" : "" }, "Code evolution"),
        contact ? PW.h("a", { href: contact, class: "cta", target: "_blank", rel: "noopener noreferrer" }, "Submit a build / dispute a finding") : null)));
  },

  footer() {
    const d = PW.data || {};
    return PW.h("footer", {}, PW.h("div", { class: "wrap" },
      PW.h("span", {}, "Fan-made Console Fidelity index. The operator also develops one of the listed builds, which is marked as such. Not affiliated with or endorsed by Rockstar Games, Take-Two Interactive, or Microsoft. No game files, keys, or executables are hosted or linked."),
      PW.h("span", {}, PW.h("a", { href: "how-it-works.html" }, "How it works"),
        d.site && d.site.source ? [" | ", PW.ext(d.site.source, "Source code on GitHub ->")] : null,
        " | ", PW.h("a", { href: "privacy.html" }, "Privacy"),
        " | ", PW.h("button", { type: "button", class: "linklike", onclick: () => { if (typeof PWConsent !== "undefined") PWConsent.ask(); } }, "Analytics choice")),
      PW.h("span", {}, d.generated_at ? "Data updated " + PW.ago(d.generated_at) : "")));
  },

  fail(e) {
    document.body.append(PW.h("div", { class: "wrap" }, PW.h("p", { class: "card" }, "Could not load data: " + e.message)));
  },
};
