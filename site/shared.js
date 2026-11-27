// Helpers for the queue page.

export const $ = (id) => document.getElementById(id);
export const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

function applyThemeLabel() {
  const dark = document.documentElement.dataset.theme === "dark";
  $("theme").setAttribute("aria-label", dark ? "Switch to light mode" : "Switch to dark mode");
  $("theme").title = dark ? "Light mode" : "Dark mode";
}

let themeTimer = 0;
function setTheme(theme, save) {
  const root = document.documentElement;
  root.classList.add("theming");
  root.dataset.theme = theme;
  if (save) {
    try {
      localStorage.setItem("pq-theme", theme);
    } catch {}
  }
  applyThemeLabel();
  clearTimeout(themeTimer);
  themeTimer = setTimeout(() => root.classList.remove("theming"), 400);
  document.dispatchEvent(new CustomEvent("themechange"));
}

export function setupTheme() {
  applyThemeLabel();
  $("theme").addEventListener("click", () =>
    setTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark", true),
  );
  // Follow the system theme until the visitor picks one.
  window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", (e) => {
    let saved = null;
    try {
      saved = localStorage.getItem("pq-theme");
    } catch {}
    if (!saved) setTheme(e.matches ? "dark" : "light", false);
  });
}
