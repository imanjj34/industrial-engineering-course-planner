// Live selection on the "available courses" page: unit counter, corequisite
// cascade and elective-limit hints. The server re-checks everything on save.
(() => {
  const form = document.getElementById("courses-form");
  if (!form) return;
  const boxes = [...form.querySelectorAll(".course-checkbox")];
  const byCode = new Map(boxes.map((box) => [box.dataset.code, box]));
  const limit = Number(form.dataset.unitLimit);
  const electiveRemaining = Number(form.dataset.electiveRemaining);
  const electiveRequired = Number(form.dataset.electiveRequired);
  // skill electives ("اختیاری-مهارتی") are outside the 140 units, so they are not counted here
  const ELECTIVE = new Set(["اختیاری"]);
  const countEl = document.getElementById("unit-count");
  const barEl = document.getElementById("unit-bar");
  const warningEl = document.getElementById("live-warning");
  const messagesEl = document.getElementById("live-messages");

  const coreqs = (box) => (box.dataset.coreqs || "").split(" ").filter(Boolean);
  const label = (code) => {
    const box = byCode.get(code);
    return box ? `${box.dataset.name} (${code})` : code;
  };

  function say(text, level = "warning") {
    const item = document.createElement("div");
    item.className = `alert alert-${level} py-2 mb-2`;
    item.textContent = text;
    messagesEl.prepend(item);
    while (messagesEl.children.length > 4) messagesEl.lastElementChild.remove();
  }

  function update() {
    let units = 0;
    let electiveUnits = 0;
    boxes.forEach((box) => {
      if (!box.checked) return;
      const value = Number(box.dataset.units);
      units += value;
      if (ELECTIVE.has(box.dataset.type)) electiveUnits += value;
    });
    countEl.textContent = units;
    const percent = limit ? Math.min(100, Math.round((100 * units) / limit)) : 0;
    barEl.style.width = `${percent}%`;
    barEl.classList.toggle("bg-danger", units > limit);
    const notes = [];
    if (units > limit) notes.push(`مجموع از سقف ${limit} واحد بیشتر است.`);
    if (electiveUnits > electiveRemaining) {
      notes.push(
        `فقط ${electiveRequired} واحد اختیاری لازم است؛ با این انتخاب ${electiveUnits - electiveRemaining} واحد اختیاری اضافه می‌شود.`
      );
    }
    warningEl.textContent = notes.join(" ");
  }

  function onChange(changed) {
    if (changed.checked) {
      // selecting a course also selects its corequisites
      const queue = [changed];
      while (queue.length) {
        const current = queue.shift();
        coreqs(current).forEach((code) => {
          const other = byCode.get(code);
          if (other && !other.checked) {
            other.checked = true;
            say(`${label(code)} هم‌نیاز ${label(current.dataset.code)} است و همراه آن انتخاب شد.`, "info");
            queue.push(other);
          }
        });
      }
    } else {
      // removing a course removes every course that needs it as a corequisite
      let changedAny = true;
      while (changedAny) {
        changedAny = false;
        boxes.forEach((box) => {
          if (!box.checked) return;
          const missing = coreqs(box).find((code) => {
            const other = byCode.get(code);
            return other && !other.checked;
          });
          if (missing) {
            box.checked = false;
            changedAny = true;
            say(`چون ${label(missing)} را حذف کردی، ${label(box.dataset.code)} هم حذف شد.`);
          }
        });
      }
    }
    update();
  }

  boxes.forEach((box) => box.addEventListener("change", () => onChange(box)));
  update();
})();
