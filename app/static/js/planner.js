// Planner: live weekly timeline, live conflict + exam tables, group menus,
// removing a course from the schedule and hiding groups that clash.
// The conflict rules mirror app/services/scheduler.py: same day, weeks that
// overlap and intervals that really overlap; exams on the same date.
(() => {
  const dataEl = document.getElementById("planner-data");
  if (!dataEl) return;
  const data = JSON.parse(dataEl.textContent);
  const offerings = data.offerings;
  const form = document.getElementById("planner-form");
  const MIN_LANE_HEIGHT = 76;     // px; rows grow when a block needs more room
  const HOUR_PX = 88;             // 5.5rem per hour column
  const LINE_PX = 17;

  const dayKey = (day) => day.replace(/[\u200c\s]/g, "");
  const toMinutes = (time) => {
    const [hours, minutes] = time.split(":").map(Number);
    return hours * 60 + minutes;
  };

  // ----- animate closing a <details> menu (slide max-height down) -----
  const closeDetailsAnimated = (menu) => {
    const summary = menu.querySelector("summary");
    const content = menu.querySelector(":scope > *:not(summary)");
    if (!summary || !content || menu._animating) return;
    menu._animating = true;

    const startHeight = content.scrollHeight;
    content.style.maxHeight = startHeight + "px";
    content.style.overflow = "hidden";
    content.offsetHeight; // force reflow
    content.style.maxHeight = "0";

    const onEnd = () => {
      content.removeEventListener("transitionend", onEnd);
      menu.open = false;
      content.style.maxHeight = "";
      content.style.overflow = "";
      menu._animating = false;
    };
    content.addEventListener("transitionend", onEnd, { once: true });
  };
  const pad = (value) => String(value).padStart(2, "0");
  const clock = (minutes) => `${pad(Math.floor(minutes / 60))}:${pad(minutes % 60)}`;
  const el = (tag, className, text) => {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  };
  const $ = (id) => document.getElementById(id);

  // ---------- state ----------
  const radios = () => [...form.querySelectorAll(".offering-radio")];
  function selectedOfferings() {
    const chosen = [];
    radios().forEach((radio) => {
      if (radio.checked && radio.value && offerings[radio.value]) chosen.push(offerings[radio.value]);
    });
    return chosen;
  }

  function removeCourse(courseCode) {
    const none = form.querySelector(`.offering-radio[type="radio"][name="offering_${courseCode}"][value=""]`);
    const control = none || form.querySelector(`.offering-radio[type="checkbox"][name="offering_${courseCode}"]`);
    if (!control) return;
    if (none) none.checked = true;
    else control.checked = false;
    control.dispatchEvent(new Event("change", { bubbles: true }));
  }

  // ---------- conflicts ----------
  function overlap(startA, endA, startB, endB) {
    const start = Math.max(startA, startB);
    const end = Math.min(endA, endB);
    return start < end ? [start, end] : null;
  }

  // every clash between two offerings (class sessions and exams)
  function clashes(a, b) {
    const result = { classes: [], exams: [] };
    a.sessions.forEach((sa, ia) => {
      b.sessions.forEach((sb, ib) => {
        if (dayKey(sa.day) !== dayKey(sb.day)) return;
        if (sa.parity && sb.parity && sa.parity !== sb.parity) return;
        const hit = overlap(toMinutes(sa.start), toMinutes(sa.end), toMinutes(sb.start), toMinutes(sb.end));
        if (hit) result.classes.push({ day: sa.day, start: hit[0], end: hit[1], ia, ib });
      });
    });
    a.exams.forEach((ea, ia) => {
      b.exams.forEach((eb, ib) => {
        if (ea.date !== eb.date) return;
        const hit = overlap(toMinutes(ea.start), toMinutes(ea.end), toMinutes(eb.start), toMinutes(eb.end));
        if (hit) result.exams.push({ date: ea.date_fa, start: hit[0], end: hit[1], ia, ib });
      });
    });
    return result;
  }

  function findConflicts(chosen) {
    const classes = [];
    const exams = [];
    const badSessions = new Set();
    const badExams = new Set();
    for (let i = 0; i < chosen.length; i += 1) {
      for (let j = i + 1; j < chosen.length; j += 1) {
        const a = chosen[i];
        const b = chosen[j];
        const found = clashes(a, b);
        found.classes.forEach((c) => {
          classes.push({ a, b, ...c });
          badSessions.add(`${a.id}|${c.ia}`);
          badSessions.add(`${b.id}|${c.ib}`);
        });
        found.exams.forEach((c) => {
          exams.push({ a, b, ...c });
          badExams.add(`${a.id}|${c.ia}`);
          badExams.add(`${b.id}|${c.ib}`);
        });
      }
    }
    return { classes, exams, badSessions, badExams };
  }

  const clashesWith = (offering, chosen) =>
    chosen.some((other) => {
      if (other.course_code === offering.course_code) return false;
      const found = clashes(offering, other);
      return found.classes.length > 0 || found.exams.length > 0;
    });

  // ---------- timeline ----------
  const axis = (() => {
    let min = Infinity;
    let max = -Infinity;
    Object.values(offerings).forEach((offering) => {
      offering.sessions.forEach((s) => {
        min = Math.min(min, toMinutes(s.start));
        max = Math.max(max, toMinutes(s.end));
      });
    });
    if (!Number.isFinite(min)) {
      min = 8 * 60;
      max = 20 * 60;
    }
    const from = Math.floor(min / 60) * 60;
    const to = Math.max(Math.ceil(max / 60) * 60, from + 60);
    return { from, to, hours: (to - from) / 60 };
  })();

  // Lines a block needs to show everything: the name wraps, then group, time, week.
  function neededHeight(name, minutes, hasParity) {
    const width = Math.max(30, (minutes / 60) * HOUR_PX - 14);
    const perLine = Math.max(4, Math.floor(width / 7.4));
    const lines = Math.ceil(name.length / perLine) + 2 + (hasParity ? 1 : 0);
    return lines * LINE_PX + 10;
  }

  function removeButton(offering) {
    const button = el("button", "tl-remove", "×");
    button.type = "button";
    button.title = `حذف ${offering.course_name} از برنامه`;
    button.setAttribute("aria-label", `حذف ${offering.course_name} از برنامه`);
    button.addEventListener("click", (event) => {
      event.stopPropagation();
      removeCourse(offering.course_code);
    });
    return button;
  }

  function renderTimeline(chosen, conflicts) {
    const holder = $("timeline");
    holder.replaceChildren();
    const rows = new Map(data.days.map((day) => [dayKey(day), { label: day, items: [] }]));
    const withoutTime = [];
    chosen.forEach((offering) => {
      if (!offering.sessions.length) withoutTime.push(offering);
      offering.sessions.forEach((session, index) => {
        const key = dayKey(session.day);
        if (!rows.has(key)) rows.set(key, { label: session.day, items: [] });
        rows.get(key).items.push({ offering, session, index, start: toMinutes(session.start), end: toMinutes(session.end) });
      });
    });

    $("no-time-note").textContent = withoutTime.length
      ? `زمان کلاس ثبت نشده: ${withoutTime.map((o) => `${o.course_name} (گروه ${o.group})`).join("، ")}`
      : "";
    const table = el("div", "tl");
    table.style.minWidth = `${5.5 + axis.hours * 5.5}rem`;
    const head = el("div", "tl-row tl-head");
    head.append(el("div", "tl-label", "روز / ساعت"));
    const hourTrack = el("div", "tl-track");
    for (let i = 0; i < axis.hours; i += 1) hourTrack.append(el("div", "tl-hour", clock(axis.from + i * 60)));
    head.append(hourTrack);
    table.append(head);

    const span = axis.to - axis.from;
    const laidOut = [];   // measured after layout so no text is ever clipped
    rows.forEach((row) => {
      const laneEnds = [];
      row.items.sort((x, y) => x.start - y.start || x.end - y.end);
      const laneHeight = Math.max(
        MIN_LANE_HEIGHT,
        ...row.items.map((item) => neededHeight(item.offering.course_name, item.end - item.start, Boolean(item.session.parity)))
      );
      row.items.forEach((item) => {
        let lane = laneEnds.findIndex((end) => end <= item.start);
        if (lane === -1) {
          lane = laneEnds.length;
          laneEnds.push(item.end);
        } else {
          laneEnds[lane] = item.end;
        }
        item.lane = lane;
      });
      const line = el("div", "tl-row");
      line.append(el("div", "tl-label", row.label));
      const track = el("div", "tl-track");
      const placed = { track, laneHeight, lanes: laneEnds.length, blocks: [] };
      laidOut.push(placed);
      track.style.height = `${Math.max(1, laneEnds.length) * laneHeight}px`;
      for (let i = 0; i < axis.hours; i += 1) {
        const cell = el("div", "tl-cell");
        cell.style.right = `${(i * 100) / axis.hours}%`;
        track.append(cell);
      }
      row.items.forEach((item) => {
        const bad = conflicts.badSessions.has(`${item.offering.id}|${item.index}`);
        const block = el("div", `tl-block type-${item.offering.css}${bad ? " tl-conflict" : ""}`);
        block.style.right = `${((item.start - axis.from) / span) * 100}%`;
        block.style.width = `${((item.end - item.start) / span) * 100}%`;
        block.style.top = `${item.lane * laneHeight + 2}px`;
        block.style.height = `${laneHeight - 4}px`;
        const parity = item.session.parity ? ` (هفته ${item.session.parity})` : "";
        const title = `${bad ? "تداخل · " : ""}${item.offering.course_name} · گروه ${item.offering.group} · ${item.offering.instructor} · ${item.session.start} تا ${item.session.end}${parity}`;
        block.title = title;
        block.append(el("strong", "", item.offering.course_name));
        block.append(el("div", "", `گروه ${item.offering.group}`));
        block.append(el("div", "", `${item.session.start} تا ${item.session.end}`));
        if (item.session.parity) block.append(el("div", "", `هفته ${item.session.parity}`));
        block.append(removeButton(item.offering));
        placed.blocks.push({ block, lane: item.lane });
        track.append(block);
      });
      line.append(track);
      table.append(line);
    });
    holder.append(table);
    // second pass: the estimate above is only a first guess; grow a row if the browser
    // needs more room for the text (fonts differ between devices)
    laidOut.forEach((placed) => {
      const needed = Math.max(placed.laneHeight, ...placed.blocks.map(({ block }) => block.scrollHeight + 8));
      if (needed <= placed.laneHeight) return;
      placed.track.style.height = `${Math.max(1, placed.lanes) * needed}px`;
      placed.blocks.forEach(({ block, lane }) => {
        block.style.top = `${lane * needed + 2}px`;
        block.style.height = `${needed - 4}px`;
      });
    });
    $("scroll-hint").classList.toggle("d-none", holder.scrollWidth <= holder.clientWidth + 2);
  }

  function actionButton(label, offering) {
    const button = el("button", "btn btn-outline-danger btn-sm py-0 px-2 me-1", label);
    button.type = "button";
    button.addEventListener("click", () => removeCourse(offering.course_code));
    return button;
  }

  function renderLists(chosen, conflicts) {
    const list = $("conflict-list");
    list.replaceChildren();
    const addRow = (kind, c, when) => {
      const item = el("li", "mb-1");
      item.append(document.createTextNode(`تداخل ${kind} ${c.a.course_name} (گروه ${c.a.group}) و ${c.b.course_name} (گروه ${c.b.group})، ${when} `));
      item.append(actionButton(`حذف ${c.a.course_name}`, c.a));
      item.append(actionButton(`حذف ${c.b.course_name}`, c.b));
      list.append(item);
    };
    conflicts.classes.forEach((c) => addRow("کلاس", c, `${c.day}، ${clock(c.start)} تا ${clock(c.end)}`));
    conflicts.exams.forEach((c) => addRow("امتحان", c, `${c.date}، ${clock(c.start)} تا ${clock(c.end)}`));
    $("conflict-card").classList.toggle("d-none", !list.children.length);

    // exam table: sorted by date and time, clashing rows highlighted
    const body = $("exam-body");
    body.replaceChildren();
    const exams = [];
    chosen.forEach((offering) => offering.exams.forEach((exam, index) => exams.push({ offering, exam, index })));
    exams.sort((x, y) => x.exam.date.localeCompare(y.exam.date) || x.exam.start.localeCompare(y.exam.start));
    exams.forEach(({ offering, exam, index }) => {
      const bad = conflicts.badExams.has(`${offering.id}|${index}`);
      const row = el("tr", bad ? "exam-conflict" : "");
      [exam.date_fa, exam.weekday || "", `${exam.start} تا ${exam.end}`, offering.course_name, offering.group, exam.type || "—"].forEach(
        (value) => row.append(el("td", "", value))
      );
      const status = el("td");
      status.append(el("span", `badge ${bad ? "text-bg-danger" : "text-bg-success"}`, bad ? "تداخل" : "بدون تداخل"));
      row.append(status);
      const action = el("td");
      action.append(actionButton("حذف", offering));
      row.append(action);
      body.append(row);
    });
    $("exam-table").classList.toggle("d-none", exams.length === 0);
    $("exam-empty").classList.toggle("d-none", exams.length > 0 || !chosen.length);

    const text = $("text-schedule");
    text.replaceChildren();
    chosen.forEach((offering) => {
      const when = offering.sessions.length
        ? offering.sessions.map((s) => `${s.day} ${s.start} تا ${s.end}${s.parity ? ` (${s.parity})` : ""}`).join("، ")
        : "زمان ثبت نشده";
      text.append(el("li", "", `${offering.course_name} (گروه ${offering.group}، ${offering.instructor}): ${when}`));
    });
  }

  // ---------- summary bar ----------
  function renderSummary(chosen, conflicts) {
    const units = chosen.reduce((sum, o) => sum + o.units, 0);
    $("unit-count").textContent = units;
    $("limit-warning").textContent = units > data.unit_limit ? `مجموع از سقف ${data.unit_limit} واحد بیشتر است.` : "";
    $("schedule-summary").textContent = `${chosen.length} درس · ${units} واحد`;
    const total = conflicts.classes.length + conflicts.exams.length;
    const badge = $("conflict-badge");
    badge.textContent = total ? `${total} تداخل` : "بدون تداخل";
    badge.className = `badge ${total ? "text-bg-danger" : "text-bg-success"}`;
  }

  // ---------- group menus ----------
  function describe(offering) {
    const when = offering.sessions.length
      ? offering.sessions.map((s) => `${s.day} ${s.start} تا ${s.end}${s.parity ? ` (${s.parity})` : ""}`)
      : ["زمان کلاس ثبت نشده"];
    return { title: `گروه ${offering.group}`, when };
  }

  function renderMenus() {
    document.querySelectorAll(".planner-course-col").forEach((col) => {
      const summary = col.querySelector(".menu-summary .menu-text");
      if (!summary) return;
      const checked = col.querySelector(".offering-radio:checked");
      summary.replaceChildren();
      if (checked && checked.value && offerings[checked.value]) {
        const offering = offerings[checked.value];
        const info = describe(offering);
        summary.append(el("strong", "", info.title), document.createTextNode(` · ${offering.instructor}`));
        const line = el("span", "d-block small text-secondary");
        info.when.forEach((text, index) => {
          if (index) line.append(document.createTextNode("، "));
          line.append(el("span", "text-nowrap", text));   // a time range never breaks across lines
        });
        summary.append(line);
      } else {
        summary.append(document.createTextNode("انتخاب گروه و استاد…"));
      }
    });
  }

  // ---------- filters ----------
  const instructorFilter = $("instructor-filter");
  const hideConflicts = $("hide-conflicts");
  const showUnavailable = $("show-unavailable");
  const unavailableSection = $("unavailable-section");

  // When a filter (hiding clashing groups, or one instructor) leaves a
  // single group, show the course like a one-group course -- a switch, not
  // a drop-down list. The real radio stays in the hidden menu, so form
  // submission, autosave and the preferred-instructor select keep working;
  // the switch just mirrors that radio.
  function renderFilteredSingle(col, choices, visibleChoices, hiddenInCourse, hideForCourse) {
    const menu = col.querySelector(".group-menu");
    if (!menu) return;                       // a genuine one-group course
    let single = col.querySelector(".filtered-single");
    const show = choices.length > 1 && visibleChoices.length === 1;
    menu.hidden = show;
    if (!show) {
      if (single) single.hidden = true;
      return;
    }
    const choice = visibleChoices[0];
    const offering = offerings[choice.dataset.offering];
    const radio = choice.querySelector(".offering-radio");
    if (!offering || !radio) { menu.hidden = false; return; }

    if (!single) {
      single = el("div", "filtered-single");
      const box = el("div", "single-group");
      const text = el("div", "single-text");
      const label = el("label", "course-switch");
      label.title = "افزودن به برنامه";
      const toggle = el("input", "filtered-single-switch");
      toggle.type = "checkbox";
      toggle.setAttribute("role", "switch");
      label.append(toggle, el("span", "switch-ui"));
      label.querySelector(".switch-ui").setAttribute("aria-hidden", "true");
      box.append(text, label);

      const foot = el("div", "d-flex flex-wrap align-items-center gap-2 mt-2");
      const note = el("span", "small text-secondary filtered-single-note");
      note.setAttribute("aria-live", "polite");
      const filterLabel = el("label", "form-check small mb-0 filtered-single-filter");
      const filterBox = el("input", "form-check-input filtered-single-hide");
      filterBox.type = "checkbox";
      filterLabel.append(filterBox, el("span", "form-check-label", "پنهان کردن گروه‌های متداخل این درس"));
      foot.append(note, filterLabel);
      single.append(box, foot);
      menu.after(single);

      toggle.addEventListener("change", () => {
        const target = single._radio;
        if (!target) return;
        if (toggle.checked) {
          target.checked = true;
        } else {
          const none = col.querySelector('.offering-radio[type="radio"][value=""]');
          if (none) none.checked = true;
        }
        target.dispatchEvent(new Event("change", { bubbles: true }));
      });
      filterBox.addEventListener("change", () => {
        const perCourse = col.querySelector(".course-hide-conflicts");
        if (perCourse) perCourse.checked = filterBox.checked;
        applyFilters(selectedOfferings());
      });
    }

    single.hidden = false;
    single._radio = radio;
    const info = describe(offering);
    const text = single.querySelector(".single-text");
    text.replaceChildren(
      el("strong", "", `فقط یک گروه: ${info.title}`),
      document.createTextNode(` · ${offering.instructor} `),
    );
    const badge = choice.querySelector(".badge");
    if (badge) text.append(badge.cloneNode(true));
    const line = el("span", "d-block small text-secondary");
    info.when.forEach((when, index) => {
      if (index) line.append(document.createTextNode("، "));
      line.append(el("span", "text-nowrap", when));
    });
    text.append(line);
    offering.exams.forEach((exam) => {
      text.append(el("span", "d-block small text-secondary",
        `امتحان: ${exam.date_fa} · ${exam.start} تا ${exam.end}`));
    });

    const toggle = single.querySelector(".filtered-single-switch");
    toggle.checked = radio.checked;
    toggle.disabled = radio.disabled;
    toggle.setAttribute("aria-label", `افزودن «${offering.course_name}» به برنامه`);
    single.querySelector(".filtered-single-note").textContent = hiddenInCourse
      ? `${hiddenInCourse} گروه متداخل پنهان شد.`
      : `${choices.length - 1} گروه دیگر با فیلتر پنهان شد.`;
    // the per-course filter checkbox lives inside the hidden menu, so keep
    // a visible copy here; the global filter control is already on screen
    const filterLabel = single.querySelector(".filtered-single-filter");
    filterLabel.hidden = !hideForCourse;
    single.querySelector(".filtered-single-hide").checked = hideForCourse;
  }

  function applyFilters(chosen) {
    let hiddenGroups = 0;
    document.querySelectorAll(".planner-course-col").forEach((col) => {
      const perCourse = col.querySelector(".course-hide-conflicts");
      const hideForCourse = Boolean(perCourse && perCourse.checked);
      const hideGlobally = Boolean(hideConflicts && hideConflicts.checked);
      const choices = [...col.querySelectorAll(".offering-choice[data-offering]")];
      const visibleChoices = [];
      let visible = 0;
      let hiddenInCourse = 0;
      choices.forEach((choice) => {
        const input = choice.querySelector(".offering-radio");
        let hide = false;
        if (!input.checked) {
          if (instructorFilter && instructorFilter.value && choice.dataset.instructor !== instructorFilter.value) hide = true;
          if (!hide && (hideGlobally || hideForCourse) && clashesWith(offerings[choice.dataset.offering], chosen)) {
            hide = true;
            hiddenInCourse += 1;
          }
        }
        choice.hidden = hide;
        if (!hide) { visible += 1; visibleChoices.push(choice); }
      });
      hiddenGroups += hiddenInCourse;
      const note = col.querySelector(".course-hidden-count");
      if (note) {
        note.textContent = hideForCourse
          ? (hiddenInCourse ? `${hiddenInCourse} گروه پنهان شد.` : "گروه متداخلی وجود ندارد.")
          : "";
      }
      renderFilteredSingle(col, choices, visibleChoices, hiddenInCourse, hideForCourse);
      const hasChoice = col.querySelector(".offering-radio:checked")?.value;
      // only the global filters remove a whole course card; a per-course filter keeps its card
      const emptyCourse = !hasChoice && visible === 0 && (hideGlobally || (instructorFilter && instructorFilter.value));
      col.classList.toggle("d-none", Boolean(emptyCourse));
    });
    if (unavailableSection) {
      unavailableSection.classList.toggle("d-none", !(showUnavailable && showUnavailable.checked));
    }
    const note = $("hidden-count");
    if (note) {
      note.textContent = hideConflicts && hideConflicts.checked
        ? (hiddenGroups ? `${hiddenGroups} گروه با تداخل پنهان شد.` : "گروه متداخلی وجود ندارد.")
        : "";
    }
  }

  function clearFilters() {
    if (instructorFilter) instructorFilter.value = "";
    if (hideConflicts) hideConflicts.checked = false;
    if (showUnavailable) showUnavailable.checked = false;
    document.querySelectorAll(".course-hide-conflicts").forEach((box) => { box.checked = false; });
    applyFilters(selectedOfferings());
  }

  // Courses that substitute each other (e.g. Quran / Nahj al-Balagha): once one has a
  // group selected, the others cannot be selected and say why.
  function syncAlternatives() {
    const cols = [...document.querySelectorAll(".planner-course-col[data-alt]")].filter((col) => col.dataset.alt);
    const winner = {};
    cols.forEach((col) => {
      const picked = col.querySelector(".offering-radio:checked");
      if (picked && picked.value && !(col.dataset.alt in winner)) winner[col.dataset.alt] = col;
    });
    cols.forEach((col) => {
      const lead = winner[col.dataset.alt];
      const locked = Boolean(lead && lead !== col);
      col.classList.toggle("alt-locked", locked);
      col.querySelectorAll(".offering-radio").forEach((input) => { input.disabled = locked; });
      const summary = col.querySelector("summary");
      if (summary) summary.style.pointerEvents = locked ? "none" : "";
      const note = col.querySelector(".alt-note");
      if (note) {
        note.classList.toggle("d-none", !locked);
        note.textContent = locked
          ? `جایگزین «${lead.querySelector("h3").firstChild.textContent.trim()}» است که انتخاب کرده‌اید؛ برای انتخاب این درس، آن را بردارید.`
          : "";
      }
    });
  }

  function refresh() {
    syncAlternatives();
    const chosen = selectedOfferings();
    const conflicts = findConflicts(chosen);
    renderSummary(chosen, conflicts);
    renderTimeline(chosen, conflicts);
    renderLists(chosen, conflicts);
    renderMenus();
    applyFilters(chosen);
  }

  [instructorFilter, hideConflicts, showUnavailable].forEach((control) => {
    if (control) control.addEventListener("change", () => applyFilters(selectedOfferings()));
  });
  const clearButton = $("clear-filters");
  if (clearButton) clearButton.addEventListener("click", clearFilters);
  document.querySelectorAll(".course-hide-conflicts").forEach((box) => {
    box.addEventListener("change", () => applyFilters(selectedOfferings()));
  });

  // ---------- autosave (the "ذخیره و چاپ" button also saves) ----------
  const status = $("save-status");
  let saveTimer = null;
  function setStatus(text, level) {
    status.textContent = text;
    status.className = `badge ${level}`;
  }
  async function save() {
    setStatus("در حال ذخیره…", "text-bg-secondary");
    try {
      const response = await fetch(form.getAttribute("action") || location.pathname, {
        method: "POST",
        body: new FormData(form),
        headers: { "X-Requested-With": "fetch" },
        credentials: "same-origin",
      });
      const result = await response.json();
      if (!response.ok || !result.ok) throw new Error(result.error || "save failed");
      setStatus("ذخیره‌شده", "badge-soft");
    } catch (error) {
      setStatus("ذخیره نشد", "text-bg-danger");
    }
  }

  form.addEventListener("change", (event) => {
    if (!event.target.classList.contains("offering-radio") && !event.target.classList.contains("preferred-instructor")) return;
    const menu = event.target.closest("details");
    if (menu && !menu.hidden && event.target.classList.contains("offering-radio")) closeDetailsAnimated(menu);
    if (event.target.classList.contains("offering-radio")) refresh();
    setStatus("تغییرات…", "text-bg-secondary");
    clearTimeout(saveTimer);
    saveTimer = setTimeout(save, data.autosave_ms || 1000);
  });

  refresh();
})();
