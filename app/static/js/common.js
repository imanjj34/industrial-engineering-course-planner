// Small behaviours that used to be inline handlers (blocked by the CSP).
(() => {
  const themeToggle = document.getElementById("theme-toggle");
  function updateThemeButton() {
    if (!themeToggle) return;
    const dark = document.documentElement.dataset.theme === "dark";
    themeToggle.textContent = dark ? "حالت روز" : "حالت شب";
    themeToggle.setAttribute("aria-pressed", String(dark));
  }
  updateThemeButton();
  if (themeToggle) {
    themeToggle.addEventListener("click", () => {
      const theme = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
      document.documentElement.dataset.theme = theme;
      try {
        localStorage.setItem("theme", theme);
      } catch (_error) {}
      updateThemeButton();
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
