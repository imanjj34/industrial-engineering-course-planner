// Small behaviours that used to be inline handlers (blocked by the CSP).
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
})();
