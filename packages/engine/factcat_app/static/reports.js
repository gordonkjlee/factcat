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
  function open() {
    list.hidden = false;
    btn.setAttribute("aria-expanded", "true");
    setActive(enabled()[0] || null);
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
  btn.addEventListener("click", () => { if (isOpen()) close(true); else open(); });
  btn.addEventListener("keydown", (e) => {
    if (!["ArrowDown", "ArrowUp"].includes(e.key)) return;
    e.preventDefault();
    open();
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
    if (!btn.contains(e.target) && !list.contains(e.target)) close(false);
  });
  return { open, close, isOpen };
}

// The one question the app asks before it replaces a form: in the page, never
// a browser dialog. `answer` gets {save_first: true}, {force: true} or null.
function fcAsk(box, ask, answer) {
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
    answer(choice);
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
function fcAskThenPost(url, body, box, onAsk) {
  return new Promise((resolve) => {
    post(url, body).then((data) => {
      if (!data.ok || !data.ask) return resolve(data);
      if (onAsk) onAsk(true);
      fcAsk(box, data.ask, (choice) => {
        if (onAsk) onAsk(false);
        if (!choice) return resolve(null);
        post(url, { ...body, ...choice }).then(resolve);
      });
    });
  });
}

function fcReportFail(data) {
  showToast((data && data.error) || "That did not work.", "fail");
}

// The strip above a report: name, state, Save and the menu. `opts.form()` is
// the page's current form and `opts.title()` the name an unnamed report takes.
// With `opts.saveUrl` the strip keeps the page's working copy itself: each
// changed form is posted there, so what it judges is what leaving would keep.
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
    error: reasonEl.textContent,
  };
  let gen = 0;
  // The form the server's working copy holds, as text; null until the page has loaded.
  let kept = null;
  // Set when the server has just replaced the form and the page is about to follow.
  let leaving = false;
  function loaded() {
    if (kept === null) kept = JSON.stringify(opts.form());
  }

  function sizeName() {
    nameEl.size = Math.max(8, Math.min(60, (nameEl.value || nameEl.placeholder).length + 1));
  }
  function paint(next) {
    const moved = next.id !== report.id || next.name !== report.name;
    report = next;
    strip.dataset.id = next.id;
    strip.dataset.name = next.name;
    strip.dataset.state = next.state;
    stateEl.textContent = next.label;
    stateEl.classList.toggle("changed", next.state === "changed");
    reasonEl.textContent = next.error || "";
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
    return { kind: kind, form: opts.form(), ...(extra || {}) };
  }
  async function check() {
    nameEl.placeholder = opts.title() || nameEl.placeholder;
    sizeName();
    const mine = ++gen;
    loaded();
    const form = opts.form();
    const text = JSON.stringify(form);
    let data;
    if (opts.saveUrl && text !== kept) {
      // keepalive: a reload or a link straight after the edit must not abort it.
      data = await post(opts.saveUrl, form, { keepalive: true });
      if (data.ok) kept = text;
      else if (mine === gen) fcReportFail(data);
    } else {
      data = await post("/api/reports/state", { kind: kind, form: form });
    }
    if (mine === gen && data.ok) paint(data.report);
  }
  function unkept() {
    if (leaving || !opts.saveUrl || kept === null) return null;
    const form = opts.form();
    return JSON.stringify(form) === kept ? null : form;
  }
  // The working copy follows the form at once after a change, and a little
  // after anything else, so leaving the page finds the edit already kept.
  let keepTimer = 0;
  function keep(ms) {
    if (!opts.saveUrl) return;
    clearTimeout(keepTimer);
    keepTimer = setTimeout(() => { if (unkept()) check(); }, ms || 0);
  }
  // Closing or reloading inside that wait: only a keepalive post outlives the page.
  function flush() {
    const form = unkept();
    if (form) post(opts.saveUrl, form, { keepalive: true });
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
      const data = await post(opts.saveUrl, form);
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
  async function undo(id) {
    const data = await post("/api/reports/undo", body({ id: id }));
    if (!data.ok) return fcReportFail(data);
    paint(data.report);
    showToast("Restored", "saved");
  }
  async function act(action) {
    if (action === "save-as") return save(true);
    if (action === "rename") return nameEl.select();
    if (action === "revert") {
      const data = await post("/api/reports/revert", { kind: kind });
      if (!data.ok) return fcReportFail(data);
      leaving = true;
      return location.reload();
    }
    if (action === "duplicate") {
      const data = await post("/api/reports/duplicate", { id: report.id });
      if (!data.ok) return fcReportFail(data);
      return showToast('Duplicated as "' + data.name + '"', "saved");
    }
    if (action === "delete") {
      ++gen;
      const data = await post("/api/reports/delete", body({ id: report.id }));
      if (!data.ok) return fcReportFail(data);
      paint(data.report);
      return showToast('Deleted "' + data.name + '".', "saved", { label: "Undo", run: () => undo(data.id) });
    }
    if (action === "new") {
      const data = await fcAskThenPost("/api/reports/new", body({ name: nameEl.value }), askBox);
      if (!data) return;
      if (!data.ok) return fcReportFail(data);
      leaving = true;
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
  window.addEventListener("pagehide", flush);
  document.addEventListener("click", leaveBy);
  document.addEventListener("change", () => keep(0));
  sizeName();
  return { check, keep, loaded, state: () => report };
}
