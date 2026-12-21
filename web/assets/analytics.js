// Google Tag Manager, loaded only after the visitor allowed it (DEC-062).
"use strict";

const PWConsent = (() => {
  const KEY = "portwatch-analytics";   // "yes" or "no", stored in this browser only
  let started = false;

  const read = () => { try { return localStorage.getItem(KEY); } catch { return null; } };
  const save = v => { try { localStorage.setItem(KEY, v); } catch { /* asked again on the next page */ } };

  function start() {
    if (started) return;
    started = true;
    window.dataLayer = window.dataLayer || [];
    function gtag() { window.dataLayer.push(arguments); }
    gtag("js", new Date());
    const s = document.createElement("script");
    s.async = true;
    s.src = "https://www.googletagmanager.com/gtm.js?id=GTM-T9R3TF95";
    document.head.append(s);
  }

  function removeCookies() {
    const parts = location.hostname.split(".");
    const domains = ["", ...parts.map((_, i) => "; domain=." + parts.slice(i).join("."))];
    for (const name of document.cookie.split(";").map(c => c.split("=")[0].trim())) {
      if (!/^_ga(_|$)/.test(name)) continue;
      for (const d of domains) document.cookie = `${name}=; max-age=0; path=/${d}`;
    }
  }

  function choose(yes) {
    document.getElementById("consent").remove();
    save(yes ? "yes" : "no");
    if (yes) return start();
    removeCookies();
    if (started) location.reload();   // the only way to unload a script that already runs
  }

  function ask() {
    if (document.getElementById("consent")) return;
    const { h } = PW;
    const box = h("section", { id: "consent", class: "consent", "aria-label": "Analytics choice" },
      h("p", {}, h("b", {}, "May we count your visit? "),
        "Google Analytics sets cookies and shows which pages are read. Nothing is sent to Google Analytics unless you allow it. ",
        h("a", { href: "privacy.html" }, "Privacy")),
      h("div", { class: "consent-buttons" },
        h("button", { type: "button", onclick: () => choose(false) }, "Decline"),
        h("button", { type: "button", onclick: () => choose(true) }, "Allow")));
    document.body.append(box);
  }

  const answer = read();
  if (answer === "yes") start();
  else if (answer !== "no") ask();
  return { ask };
})();
