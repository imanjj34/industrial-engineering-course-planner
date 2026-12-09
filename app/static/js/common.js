// Small behaviours that used to be inline handlers (blocked by the CSP).
(() => {
  const themeToggle = document.getElementById("theme-toggle");
  const themeKey = "course-planner-theme";
  const applyTheme = (theme) => {
    document.documentElement.dataset.theme = theme;
    if (themeToggle) themeToggle.textContent = theme === "dark" ? "حالت روشن" : "حالت تاریک";
  };
  let savedTheme = "light";
  try { savedTheme = localStorage.getItem(themeKey) || "light"; } catch (_error) {}
  applyTheme(savedTheme === "dark" ? "dark" : "light");
  if (themeToggle) {
    themeToggle.addEventListener("click", () => {
      const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
      applyTheme(next);
      try { localStorage.setItem(themeKey, next); } catch (_error) {}
    });
  }

  // <form data-confirm="..."> and <button data-confirm="...">: ask before submitting
  document.addEventListener("submit", (event) => {
    const message = event.target.dataset && event.target.dataset.confirm;
    if (message && !window.confirm(message)) event.preventDefault();
  });
  document.addEventListener("click", (event) => {
    const button = event.target.closest("button[data-confirm]");
    if (button && !window.confirm(button.dataset.confirm)) event.preventDefault();
    if (event.target.closest("[data-print]")) {
      const run = () => window.print();
      if (document.fonts && document.fonts.ready) document.fonts.ready.then(run);
      else run();
    }
  });
})();
