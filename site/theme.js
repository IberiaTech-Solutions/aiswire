// SPDX-License-Identifier: AGPL-3.0-or-later
// Light or dark. The site follows the system setting until the visitor flips the switch in the header; the choice is
// kept in this browser only (localStorage, never sent). Loaded in <head>, before the page paints, so no flash.
(() => {
  const root = document.documentElement, KEY = "aiswire-theme", dark = matchMedia("(prefers-color-scheme: dark)");
  let saved = null;
  try { saved = localStorage.getItem(KEY); } catch {}
  if (saved === "light" || saved === "dark") root.dataset.theme = saved;
  const current = () => root.dataset.theme || (dark.matches ? "dark" : "light");
  const label = (b) => {
    const next = current() === "dark" ? "light" : "dark";
    b.setAttribute("aria-label", `Switch to the ${next} theme`);
    b.title = `Switch to the ${next} theme`;
    b.dataset.shows = current();
  };
  addEventListener("DOMContentLoaded", () => {
    const b = document.querySelector(".theme-toggle");
    if (!b) return;
    b.hidden = false;
    label(b);
    b.addEventListener("click", () => {
      root.dataset.theme = current() === "dark" ? "light" : "dark";
      try { localStorage.setItem(KEY, root.dataset.theme); } catch {}
      label(b);
      document.dispatchEvent(new Event("aiswire-theme"));
    });
    dark.addEventListener("change", () => label(b));
  });
})();
