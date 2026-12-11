// Behaviours that used to be inline handlers (blocked by the CSP) + theme and menu.
(() => {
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

  // ----- day / night theme (the first paint is set by an inline script in <head>) -----
  const root = document.documentElement;
  const isDark = () => root.getAttribute("data-bs-theme") === "dark";
  function paintThemeButtons() {
    document.querySelectorAll("[data-theme-toggle]").forEach((button) => {
      button.setAttribute("aria-pressed", String(isDark()));
      const icon = button.querySelector("[data-theme-icon]");
      const label = button.querySelector("[data-theme-label]");
      if (icon) icon.textContent = isDark() ? "☀" : "☾";
      if (label) label.textContent = isDark() ? "حالت روز" : "حالت شب";
    });
  }
  function setTheme(theme, remember) {
    root.setAttribute("data-bs-theme", theme);
    if (remember) {
      try { localStorage.setItem("theme", theme); } catch (error) { /* private mode */ }
    }
    paintThemeButtons();
  }
  document.querySelectorAll("[data-theme-toggle]").forEach((button) => {
    button.addEventListener("click", () => setTheme(isDark() ? "light" : "dark", true));
  });
  if (window.matchMedia) {
    window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", (event) => {
      let saved = null;
      try { saved = localStorage.getItem("theme"); } catch (error) { /* ignore */ }
      if (!saved) setTheme(event.matches ? "dark" : "light", false);   // follow the system until the user chooses
    });
  }
  paintThemeButtons();

  // ----- mobile menu -----
  document.querySelectorAll("[data-nav-toggle]").forEach((button) => {
    button.addEventListener("click", () => {
      const menu = document.getElementById(button.getAttribute("aria-controls"));
      const open = menu.classList.toggle("open");
      button.setAttribute("aria-expanded", String(open));
    });
  });

  // ----- file inputs with Persian wording (native ones show the browser's language) -----
  document.querySelectorAll('input[type="file"][data-persian]').forEach((input) => {
    const wrapper = document.createElement("div");
    wrapper.className = "file-picker";
    const button = document.createElement("button");
    button.type = "button";
    button.className = "btn btn-outline-secondary";
    button.textContent = "انتخاب فایل";
    const name = document.createElement("span");
    name.className = "file-name text-secondary small";
    name.textContent = "فایلی انتخاب نشده";
    input.parentNode.insertBefore(wrapper, input);
    wrapper.append(button, name, input);
    input.classList.add("visually-hidden");            // still focusable, so "required" works
    button.addEventListener("click", () => input.click());
    input.addEventListener("change", () => {
      name.textContent = input.files.length ? input.files[0].name : "فایلی انتخاب نشده";
    });
  });
})();
