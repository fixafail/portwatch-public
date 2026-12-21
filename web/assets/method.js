"use strict";
(async () => {
  try { await PW.load(); } catch (e) { /* page renders cleanly even without projects.json */ }
  document.getElementById("top").replaceWith(PW.header(document.body.dataset.page));
  document.getElementById("bottom").replaceWith(PW.footer());

  // Build sticky Wiki Table of Contents from the generated h2/h3 heading anchors
  const toc = document.getElementById("wiki-toc");
  const doc = document.querySelector(".doc");
  if (!toc || !doc) return;
  const { h } = PW;
  const headings = [...doc.querySelectorAll("h2[id], h3[id]")];
  toc.replaceChildren(
    h("div", { class: "toc-title" }, "Page Contents"),
    h("ul", { class: "toc-list" }, headings.map(el =>
      h("li", {}, h("a", {
        href: "#" + el.id,
        class: el.tagName === "H3" ? "toc-sub" : "",
      }, el.textContent)))),
    h("div", { class: "toc-links" },
      h("a", { href: "index.html" }, "<- Back to Fidelity Index")));
})();
