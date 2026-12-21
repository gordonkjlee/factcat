// Saved-report chrome shared by the report screens and the Reports page: the
// action menu, the ask-before-replace question, and the strip above a report.
// Needs save.js (post, showToast). Sentences come from the server.

// A button over a list of actions. Arrows move, Enter or Space picks, and
// Escape, Tab or a click outside closes.
function fcMenu(btn, list, onPick) {
  const options = () => [...list.querySelectorAll('[role="option"]')];
  const enabled = () => options().filter((o) => o.getAttribute("aria-disabled") !== "true");
  options().forEach((o, i) => { if (!o.id) o.id = list.id + "-" + (o.dataset.action || i); });
  function setActive(opt) {
    for (const o of options()) o.classList.toggle("active", o === opt);
    if (opt) list.setAttribute("aria-activedescendant", opt.id);
    else list.removeAttribute("aria-activedescendant");
  }
  const isOpen = () => !list.hidden;
  // Only a keyboard gets the mark on the first item: a pointer has its own.
  function open(byKeyboard) {
    list.hidden = false;
    btn.setAttribute("aria-expanded", "true");
    setActive(byKeyboard ? enabled()[0] || null : null);
    list.focus();
  }
  function close(refocus) {
    if (!isOpen()) return;
    list.hidden = true;
    btn.setAttribute("aria-expanded", "false");
    setActive(null);
    if (refocus) btn.focus();
  }
  function pick(opt) {
    if (!opt || opt.getAttribute("aria-disabled") === "true") return;
    close(true);
    onPick(opt.dataset.action, opt);
  }
  // A click that Enter or Space made carries no pointer detail.
  btn.addEventListener("click", (e) => { if (isOpen()) close(true); else open(e.detail === 0); });
  btn.addEventListener("keydown", (e) => {
    if (!["ArrowDown", "ArrowUp"].includes(e.key)) return;
    e.preventDefault();
    open(true);
  });
  list.addEventListener("click", (e) => pick(e.target.closest('[role="option"]')));
  list.addEventListener("keydown", (e) => {
    const live = enabled();
    const at = live.findIndex((o) => o.classList.contains("active"));
    const moves = { ArrowDown: Math.min(at + 1, live.length - 1), ArrowUp: Math.max(at - 1, 0), Home: 0, End: live.length - 1 };
    if (e.key in moves) {
      e.preventDefault();
      setActive(live[moves[e.key]]);
    } else if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      pick(live[at]);
    } else if (e.key === "Escape") {
      e.preventDefault();
      close(true);
    } else if (e.key === "Tab") {
      // Focus goes back to the button first, so Tab leaves from where the control sits.
      close(true);
    }
  });
  document.addEventListener("pointerdown", (e) => {
    if (!isOpen() || btn.contains(e.target) || list.contains(e.target)) return;
    close(false);
    // The click may be landing on another control; only an orphaned focus comes back.
    setTimeout(() => { if (document.activeElement === document.body) btn.focus(); }, 0);
  });
  return { open, close, isOpen };
}

// The one question the app asks before it replaces a form: in the page, never
// a browser dialog. `answer` gets {save_first: true}, {force: true} or null.
// Cancel and Escape hand focus back to `back`, the control that asked.
function fcAsk(box, ask, answer, back) {
  box.textContent = "";
  const lead = document.createElement("b");
  lead.textContent = ask.lead;
  const line = document.createElement("p");
  line.append(lead, " " + ask.then);
  const row = document.createElement("div");
  row.className = "report-ask-actions";
  const done = (choice) => () => {
    box.hidden = true;
    box.textContent = "";
    box.onkeydown = null;
    if (!choice && back) back.focus();
    answer(choice);
  };
  box.onkeydown = (e) => {
    if (e.key !== "Escape") return;
    e.preventDefault();
    done(null)();
  };
  const button = (label, cls, choice) => {
    const b = document.createElement("button");
    b.type = "button";
    b.className = cls;
    b.textContent = label;
    b.addEventListener("click", done(choice));
    row.appendChild(b);
    return b;
  };
  const first = button(ask.save, "", { save_first: true });
  button(ask.skip, "secondary", { force: true });
  button("Cancel", "linkish", null);
  box.append(line, row);
  box.hidden = false;
  first.focus();
}

// Posts an action that may come back with the question, and re-posts it with
// the answer. Resolves with the final answer, or null when cancelled.
function fcAskThenPost(url, body, box, back, onAsk) {
  return new Promise((resolve) => {
    post(url, body).then((data) => {
      if (!data.ok || !data.ask) return resolve(data);
      if (onAsk) onAsk(true);
      fcAsk(box, data.ask, (choice) => {
        if (onAsk) onAsk(false);
        if (!choice) return resolve(null);
        post(url, { ...body, ...choice }).then(resolve);
      }, back);
    });
  });
}

// One Undo for every report deleted while its offer is still showing.
const fcDeleted = { list: [], offer: null };
function fcRestoredText(all) {
  return all.length === 1 ? 'Restored "' + all[0].name + '"' : "Restored " + all.length + " reports";
}
function fcOfferUndo(entry, body, restored) {
  const toast = document.getElementById("status");
  if (!fcDeleted.offer || !toast.contains(fcDeleted.offer)) fcDeleted.list = [];
  fcDeleted.list.push(entry);
  const n = fcDeleted.list.length;
  showToast(n === 1 ? 'Deleted "' + entry.name + '".' : "Deleted " + n + " reports.", "saved", {
    label: "Undo",
    run: async () => {
      // Last out, first back: each returns to the place it was taken from.
      const all = fcDeleted.list.splice(0).reverse();
      let last = null;
      for (const one of all) {
        last = await post("/api/reports/undo", { ...body(), id: one.id });
        if (!last.ok) return fcReportFail(last);
      }
      restored(last, fcRestoredText(all));
    },
  });
  fcDeleted.offer = toast.querySelector("button");
}

function fcDuplicatedText(name) {
  return 'Duplicated as "' + name + '"';
}

function fcReportFail(data) {
  showToast((data && data.error) || "That did not work.", "fail");
}

// The strip above a report: name, state, Save and the menu. `opts.form()` is
// the page's current form and `opts.title()` the name an unnamed report takes.
// With `opts.saveUrl` the strip keeps the page's working copy itself: each
// changed form is posted there, so what it judges is what leaving would keep.
// `opts.keepable()`, when given, is the form to keep, judge and save: a half-typed field at its last whole value.
function fcReportStrip(opts) {
  const strip = document.getElementById("report-strip");
  const nameEl = document.getElementById("report-name");
  const stateEl = document.getElementById("report-state");
  const reasonEl = document.getElementById("report-reason");
  const saveBtn = document.getElementById("report-save");
  const menuList = document.getElementById("report-menu");
  const askBox = document.querySelector("#report-ask .callout");
  const kind = strip.dataset.kind;
  let report = {
    id: strip.dataset.id, name: strip.dataset.name, state: strip.dataset.state,
    error: reasonEl.title,
  };
  let gen = 0;
  // The form the server's working copy holds, as text; null until the page has loaded.
  let kept = null;
  // The form the state on show was judged from, as text.
  let judged = null;
  function loaded() {
    if (kept === null) kept = JSON.stringify(keepable());
  }

  // The field is as wide as its text up to a point, then cuts it; the title has it all.
  function sizeName() {
    const text = nameEl.value || nameEl.placeholder;
    nameEl.size = Math.max(8, Math.min(60, text.length + 1));
    nameEl.title = text;
  }
  function paint(next) {
    const moved = next.id !== report.id || next.name !== report.name;
    report = next;
    strip.dataset.id = next.id;
    strip.dataset.name = next.name;
    strip.dataset.state = next.state;
    stateEl.textContent = next.label;
    stateEl.classList.toggle("changed", next.state === "changed");
    reasonEl.textContent = next.reason || "";
    reasonEl.title = next.error || "";
    reasonEl.hidden = !next.error;
    saveBtn.disabled = next.state === "saved" || !!next.error;
    saveBtn.title = next.error || "";
    document.getElementById("report-revert-when").textContent = next.saved_label || "";
    const can = {
      "save-as": !!next.id, revert: next.state === "changed", rename: !!next.id,
      duplicate: !!next.id, delete: !!next.id, new: true,
    };
    for (const opt of menuList.querySelectorAll('[role="option"]')) {
      opt.setAttribute("aria-disabled", can[opt.dataset.action] && !next.error ? "false" : "true");
    }
    if (moved && document.activeElement !== nameEl) nameEl.value = next.name;
    sizeName();
  }
  function body(extra) {
    return { kind: kind, form: keepable(), ...(extra || {}) };
  }
  // The working copy belongs to the report this tab shows; the server refuses
  // it once another tab has put a different one there.
  function keep(form, init) {
    return post(opts.saveUrl, { ...form, shown_report: report.id || "" }, init);
  }
  async function check() {
    nameEl.placeholder = opts.title() || nameEl.placeholder;
    sizeName();
    const mine = ++gen;
    loaded();
    const form = opts.form();
    judged = JSON.stringify(form);
    const whole = keepable();
    const text = JSON.stringify(whole);
    let data;
    if (opts.saveUrl && text !== kept) {
      // keepalive: a reload or a link straight after the edit must not abort it.
      data = await keep(whole, { keepalive: true });
      if (data.ok) kept = text;
      else if (mine === gen) fcReportFail(data);
    } else {
      data = await post("/api/reports/state", { kind: kind, form: whole });
    }
    if (mine === gen && data.ok) paint(data.report);
  }
  function keepable() {
    return opts.keepable ? opts.keepable() : opts.form();
  }
  function unkept() {
    if (!opts.saveUrl || kept === null) return null;
    const form = keepable();
    return JSON.stringify(form) === kept ? null : form;
  }
  // Under every control on the page, whatever its own handler does or skips:
  // anything that leaves the form other than it was judged is judged again.
  let nudgeTimer = 0;
  function nudge() {
    clearTimeout(nudgeTimer);
    nudgeTimer = setTimeout(() => {
      if (judged !== null && JSON.stringify(opts.form()) !== judged) check();
    }, 450);
  }
  // Closing or reloading before the next check: only a keepalive post outlives the page.
  function flush() {
    const form = unkept();
    if (form) keep(form, { keepalive: true });
  }
  // A link to another screen waits for the form to be kept, so the screen it
  // opens (the Reports list above all) is rendered from what was left here.
  async function leaveBy(e) {
    const link = e.target.closest ? e.target.closest("a[href]") : null;
    if (!link || link.target || e.defaultPrevented || e.button || e.metaKey || e.ctrlKey || e.shiftKey) return;
    const form = unkept();
    if (!form) return;
    e.preventDefault();
    const text = JSON.stringify(form);
    try {
      const data = await keep(form);
      if (data.ok) kept = text;
    } finally {
      location.assign(link.href);
    }
  }
  async function save(asNew) {
    ++gen;
    const sent = body({ name: nameEl.value, as_new: !!asNew });
    const data = await post("/api/reports/save", sent);
    if (!data.ok) return fcReportFail(data);
    kept = JSON.stringify(sent.form);
    nameEl.value = data.report.name;
    paint(data.report);
    showToast("Saved", "saved");
    // Two reports now share a name; the field is ready for another.
    if (asNew) nameEl.select();
  }
  async function rename() {
    if (!report.id || nameEl.value.trim() === report.name) return;
    const data = await post("/api/reports/rename", { id: report.id, name: nameEl.value });
    if (!data.ok) {
      nameEl.value = report.name;
      return fcReportFail(data);
    }
    report.name = data.name;
    strip.dataset.name = data.name;
    nameEl.value = data.name;
    sizeName();
  }
  async function act(action) {
    if (action === "save-as") return save(true);
    if (action === "rename") return nameEl.select();
    if (action === "revert") {
      const data = await post("/api/reports/revert", { kind: kind });
      if (!data.ok) return fcReportFail(data);
      return location.reload();
    }
    if (action === "duplicate") {
      const data = await post("/api/reports/duplicate", { id: report.id });
      if (!data.ok) return fcReportFail(data);
      return showToast(fcDuplicatedText(data.name), "saved");
    }
    if (action === "delete") {
      ++gen;
      const data = await post("/api/reports/delete", body({ id: report.id }));
      if (!data.ok) return fcReportFail(data);
      paint(data.report);
      return fcOfferUndo({ id: data.id, name: data.name }, body, (back, text) => {
        paint(back.report);
        showToast(text, "saved");
      });
    }
    if (action === "new") {
      const data = await fcAskThenPost(
        "/api/reports/new", body({ name: nameEl.value }), askBox, document.getElementById("report-menu-btn")
      );
      if (!data) return;
      if (!data.ok) return fcReportFail(data);
      location.assign(data.url);
    }
  }

  fcMenu(document.getElementById("report-menu-btn"), menuList, act);
  saveBtn.addEventListener("click", () => save(false));
  nameEl.addEventListener("change", rename);
  nameEl.addEventListener("input", sizeName);
  nameEl.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      // Inside the report's form, Enter would otherwise run the query.
      e.preventDefault();
      nameEl.blur();
    } else if (e.key === "Escape") {
      nameEl.value = report.name;
      nameEl.blur();
    }
  });
  // The name is not part of the form: typing it must not price or mark the query.
  for (const type of ["input", "change"]) strip.addEventListener(type, (e) => e.stopPropagation());
  for (const type of ["input", "change", "click"]) document.addEventListener(type, nudge);
  window.addEventListener("pagehide", flush);
  document.addEventListener("click", leaveBy);
  sizeName();
  return { check, loaded, state: () => report };
}
