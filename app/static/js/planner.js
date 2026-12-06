// Planner: tabs, live weekly timeline and live conflict detection.
// The conflict rules mirror app/services/scheduler.py (same day, weeks that
// overlap, intervals that really overlap; exams on the same date).
(() => {
  const dataEl = document.getElementById("planner-data");
  if (!dataEl) return;
  const data = JSON.parse(dataEl.textContent);
  const offerings = data.offerings;
  const form = document.getElementById("planner-form");
  const LANE_HEIGHT = 56;

  const dayKey = (day) => day.replace(/[\u200c\s]/g, "");
  const toMinutes = (time) => {
    const [hours, minutes] = time.split(":").map(Number);
    return hours * 60 + minutes;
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
  function selectedOfferings() {
    const chosen = [];
    form.querySelectorAll(".offering-radio:checked").forEach((radio) => {
      if (radio.value && offerings[radio.value]) chosen.push(offerings[radio.value]);
    });
    return chosen;
  }

  // ---------- conflicts ----------
  function overlap(startA, endA, startB, endB) {
    const start = Math.max(startA, startB);
    const end = Math.min(endA, endB);
    return start < end ? [start, end] : null;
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
        a.sessions.forEach((sa, ia) => {
          b.sessions.forEach((sb, ib) => {
            if (dayKey(sa.day) !== dayKey(sb.day)) return;
            if (sa.parity && sb.parity && sa.parity !== sb.parity) return;
            const hit = overlap(toMinutes(sa.start), toMinutes(sa.end), toMinutes(sb.start), toMinutes(sb.end));
            if (!hit) return;
            classes.push({ a, b, day: sa.day, start: hit[0], end: hit[1] });
            badSessions.add(`${a.id}|${ia}`);
            badSessions.add(`${b.id}|${ib}`);
          });
        });
        a.exams.forEach((ea, ia) => {
          b.exams.forEach((eb, ib) => {
            if (ea.date !== eb.date) return;
            const hit = overlap(toMinutes(ea.start), toMinutes(ea.end), toMinutes(eb.start), toMinutes(eb.end));
            if (!hit) return;
            exams.push({ a, b, date: ea.date_fa, start: hit[0], end: hit[1] });
            badExams.add(`${a.id}|${ia}`);
            badExams.add(`${b.id}|${ib}`);
          });
        });
      }
    }
    return { classes, exams, badSessions, badExams };
  }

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
        rows.get(key).items.push({
          offering,
          session,
          index,
          start: toMinutes(session.start),
          end: toMinutes(session.end),
        });
      });
    });

    const hasSessions = [...rows.values()].some((row) => row.items.length);
    $("schedule-empty").classList.toggle("d-none", chosen.length > 0);
    $("no-time-note").textContent = withoutTime.length
      ? `زمان کلاس ثبت نشده: ${withoutTime.map((o) => `${o.course_name} (گروه ${o.group})`).join("، ")}`
      : "";
    if (!chosen.length && !hasSessions) {
      holder.classList.add("d-none");
      return;
    }
    holder.classList.remove("d-none");

    const table = el("div", "tl");
    const head = el("div", "tl-row tl-head");
    head.append(el("div", "tl-label", "روز / ساعت"));
    const hourTrack = el("div", "tl-track");
    for (let i = 0; i < axis.hours; i += 1) hourTrack.append(el("div", "tl-hour", clock(axis.from + i * 60)));
    head.append(hourTrack);
    table.append(head);

    const span = axis.to - axis.from;
    rows.forEach((row) => {
      const laneEnds = [];
      row.items.sort((x, y) => x.start - y.start || x.end - y.end);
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
      track.style.height = `${Math.max(1, laneEnds.length) * LANE_HEIGHT}px`;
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
        block.style.top = `${item.lane * LANE_HEIGHT + 2}px`;
        block.style.height = `${LANE_HEIGHT - 4}px`;
        const parity = item.session.parity ? ` (هفته ${item.session.parity})` : "";
        const title = `${bad ? "⚠ تداخل · " : ""}${item.offering.course_name} · گروه ${item.offering.group} · ${item.offering.instructor} · ${item.session.start} تا ${item.session.end}${parity}`;
        block.title = title;
        block.setAttribute("aria-label", title);
        block.append(el("strong", "", `${bad ? "⚠ " : ""}${item.offering.course_name}`));
        block.append(document.createElement("br"));
        block.append(document.createTextNode(`گروه ${item.offering.group} · ${item.session.start} تا ${item.session.end}${parity}`));
        track.append(block);
      });
      line.append(track);
      table.append(line);
    });
    holder.append(table);
  }

  function renderLists(chosen, conflicts) {
    const list = $("conflict-list");
    list.replaceChildren();
    conflicts.classes.forEach((c) => {
      list.append(el("li", "", `تداخل کلاس ${c.a.course_name} (گروه ${c.a.group}) و ${c.b.course_name} (گروه ${c.b.group})، ${c.day}، ${clock(c.start)} تا ${clock(c.end)}`));
    });
    conflicts.exams.forEach((c) => {
      list.append(el("li", "", `تداخل امتحان ${c.a.course_name} (گروه ${c.a.group}) و ${c.b.course_name} (گروه ${c.b.group})، ${c.date}، ${clock(c.start)} تا ${clock(c.end)}`));
    });
    $("conflict-card").classList.toggle("d-none", !list.children.length);

    const examList = $("exam-list");
    examList.replaceChildren();
    const exams = [];
    chosen.forEach((offering) => offering.exams.forEach((exam, index) => exams.push({ offering, exam, index })));
    exams.sort((x, y) => x.exam.date.localeCompare(y.exam.date) || x.exam.start.localeCompare(y.exam.start));
    exams.forEach(({ offering, exam, index }) => {
      const bad = conflicts.badExams.has(`${offering.id}|${index}`);
      const item = el("li", bad ? "text-danger fw-semibold" : "", `${bad ? "⚠ " : ""}${exam.date_fa} · ${exam.start} تا ${exam.end} · ${offering.course_name} (گروه ${offering.group})${exam.type ? ` · ${exam.type}` : ""}`);
      examList.append(item);
    });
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
  const initialSignature = JSON.stringify([...data.selected].sort());
  function renderSummary(chosen, conflicts) {
    const units = chosen.reduce((sum, o) => sum + o.units, 0);
    $("unit-count").textContent = units;
    $("limit-warning").textContent = units > data.unit_limit ? `مجموع از سقف ${data.unit_limit} واحد بیشتر است.` : "";
    $("schedule-summary").textContent = `${chosen.length} درس · ${units} واحد`;
    const total = conflicts.classes.length + conflicts.exams.length;
    const badge = $("conflict-badge");
    badge.textContent = total ? `${total} تداخل` : "بدون تداخل";
    badge.className = `badge ${total ? "text-bg-danger" : "text-bg-success"}`;
    const tabBadge = $("tab-conflict-badge");
    tabBadge.textContent = total;
    tabBadge.classList.toggle("d-none", !total);
    const signature = JSON.stringify(chosen.map((o) => String(o.id)).sort());
    const saved = JSON.stringify(data.selected.map(String).sort());
    $("unsaved-badge").classList.toggle("d-none", signature === saved);
  }

  function refresh() {
    const chosen = selectedOfferings();
    const conflicts = findConflicts(chosen);
    renderSummary(chosen, conflicts);
    renderTimeline(chosen, conflicts);
    renderLists(chosen, conflicts);
  }

  // ---------- filters ----------
  const instructorFilter = $("instructor-filter");
  function applyInstructorFilter() {
    document.querySelectorAll(".offering-choice").forEach((choice) => {
      const radio = choice.querySelector(".offering-radio");
      choice.hidden = Boolean(instructorFilter.value) &&
        choice.dataset.instructor !== instructorFilter.value && !radio.checked;
    });
  }
  if (instructorFilter) {
    instructorFilter.addEventListener("change", applyInstructorFilter);
    applyInstructorFilter();
  }
  const onlyPriority = $("only-priority");
  if (onlyPriority) {
    onlyPriority.addEventListener("change", () => {
      document.querySelectorAll('.planner-course-col[data-priority="0"]').forEach((col) => {
        col.classList.toggle("d-none", onlyPriority.checked);
      });
      document.querySelectorAll(".other-courses-heading").forEach((heading) => {
        heading.classList.toggle("d-none", onlyPriority.checked);
      });
    });
  }

  // ---------- tabs ----------
  const tabs = [...document.querySelectorAll("#planner-tabs [data-tab]")];
  function showTab(name, updateHash = true) {
    tabs.forEach((tab) => {
      const active = tab.dataset.tab === name;
      tab.classList.toggle("active", active);
      tab.setAttribute("aria-selected", String(active));
      tab.tabIndex = active ? 0 : -1;
      $(`panel-${tab.dataset.tab}`).classList.toggle("d-none", !active);
    });
    if (updateHash) history.replaceState(null, "", name === "schedule" ? "#schedule" : location.pathname + location.search);
  }
  tabs.forEach((tab, index) => {
    tab.addEventListener("click", () => showTab(tab.dataset.tab));
    tab.addEventListener("keydown", (event) => {
      if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
      const next = tabs[(index + 1) % tabs.length];
      next.focus();
      showTab(next.dataset.tab);
    });
  });
  form.addEventListener("submit", () => {
    form.action = location.pathname + location.search + location.hash;
  });
  form.addEventListener("change", (event) => {
    if (event.target.classList.contains("offering-radio")) refresh();
  });

  showTab(location.hash === "#schedule" ? "schedule" : "select", false);
  refresh();
})();
