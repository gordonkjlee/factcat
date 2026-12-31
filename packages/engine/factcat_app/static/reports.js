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

// One press, one answer. The second half of a double click or a double Enter was aimed at
// what was there before the question came or went, here or on the page before this one.
// `on` is the box, or what got the focus from it: only there can a second Enter do harm.
const fcPress = { spent: true, key: -Infinity, on: null };
const FC_DOUBLE_MS = 500;
function fcSwallow(e) {
  e.preventDefault();
  e.stopImmediatePropagation();
}
for (const type of ["mousedown", "click", "dblclick"]) {
  window.addEventListener(type, (e) => {
    if (e.detail > 1 && fcPress.spent) return fcSwallow(e);
    if (type !== "mousedown") return;
    fcPress.spent = false;
    fcPress.key = -Infinity;
  }, true);
}
// A browser counts clicks but not key presses, so those go by their own time stamps.
window.addEventListener("keydown", (e) => {
  const press = e.key === "Enter" || e.key === " ";
  const again = e.repeat || e.timeStamp - fcPress.key < FC_DOUBLE_MS;
  if (press && again && fcPress.on && fcPress.on.contains(e.target)) return fcSwallow(e);
  // After any other key, or the mouse, an Enter is a first press.
  fcPress.key = press ? e.timeStamp : -Infinity;
}, true);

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
    fcPress.spent = true;
    fcPress.on = choice ? null : back;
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
  fcPress.spent = true;
  fcPress.on = box;
  box.hidden = false;
  first.focus();
}

// Posts an action that may come back with the question, and re-posts it with
// the answer. Resolves with the final answer, or null when cancelled.
// `body` makes each post: the form can be edited while the question shows. The answer
// says what it was asked about: if another tab put something else there since, it answers
// `moved`, and only a Save of what was named was done.
function fcAskThenPost(url, body, box, back, onAsk) {
  return new Promise((resolve) => {
    const failed = () => resolve({ ok: false });
    post(url, body()).then((data) => {
      if (!data.ok || !data.ask) return resolve(data);
      if (onAsk) onAsk(true);
      fcAsk(box, data.ask, (choice) => {
        if (onAsk) onAsk(false);
        if (!choice) return resolve(null);
        post(url, { ...body(), ...choice, asked: data.ask.about }).then(resolve, failed);
      }, back);
    }, failed);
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

// A reload has fetched its page before the leaving page's last save can land. So the
// leaving page also hands that form, in this tab's storage, to the page replacing it;
// or, when that save was answered while the new page was on its way, just when. A page read
// again after that form was refused is handed only why.
const FC_LEFT = "fcLeftForm";
function fcHandOver(left) {
  try {
    sessionStorage.setItem(FC_LEFT, JSON.stringify(left));
  } catch (err) {
    /* storage off or full: the save sent on the way out is all there is */
  }
}
function fcDropLeft() {
  try {
    sessionStorage.removeItem(FC_LEFT);
  } catch (err) {
    /* storage off */
  }
}
// Only a page asked for before `at` takes it: it was rendered without that form. A page
// asked for later may be newer.
function fcTakeLeft(kind) {
  let left = null;
  try {
    left = JSON.parse(sessionStorage.getItem(FC_LEFT));
  } catch (err) {
    /* storage off */
  }
  const nav = performance.getEntriesByType("navigation")[0];
  const before = left && (performance.timeOrigin <= left.at || ((left.form || "refused" in left) && nav && nav.type === "reload"));
  if (left && left.kind === kind && before) return left;
  fcDropLeft();
  return null;
}

// A page that goes while its Save is unanswered leaves its id, and no more, to the next one,
// and so does each page after it: nothing tells them the Save has landed. Their saves then
// count as newer. It ends when something else is opened on that screen.
const FC_SAVING = "fcSavingPage:";
function fcFollowMe(kind, turn, pages) {
  try {
    sessionStorage.setItem(FC_SAVING + kind, JSON.stringify({ turn: turn, pages: pages }));
  } catch (err) {
    /* storage off */
  }
}
function fcTakeFollowed(kind, turn) {
  let left = null;
  try {
    left = JSON.parse(sessionStorage.getItem(FC_SAVING + kind) || "null");
    sessionStorage.removeItem(FC_SAVING + kind);
  } catch (err) {
    /* storage off */
  }
  return left && fcSameTurn(left.turn, turn, left.pages) ? left.pages : "";
}
// The same pages, for the Reports list, which shows no report of its own.
function fcSavingPages(kind) {
  try {
    return (JSON.parse(sessionStorage.getItem(FC_SAVING + kind)) || {}).pages || "";
  } catch (err) {
    return ""; /* storage off */
  }
}
// Still the report those pages showed: a first Save since then was one of theirs.
function fcSameTurn(then, now, pages) {
  const [was, wasBy] = then.split(" ");
  const [is, by] = now.split(" ");
  return was === is && (wasBy === by || pages.split(" ").includes(by));
}

// Set on a page drawn while a save of a form it shows was on its way, from this tab or
// another. It shows the form before that save, and its next save would write that one back.
const fcLate = document.documentElement.dataset.late;
async function fcLanded() {
  try {
    return await post("/api/reports/landed", { late: fcLate });
  } catch (err) {
    return { failed: FC_NO_ANSWER }; /* or this page is going */
  }
}
// Another tab can save without a pause, and each reading is outdated again: after the first
// one, at most one a second.
function fcReadLate() {
  const nav = performance.getEntriesByType("navigation")[0];
  setTimeout(fcReadAgain, nav && nav.type === "reload" ? 1000 - performance.now() : 0);
}
// Waits for the Reports list, which has no strip. When it is outdated the page is read again.
async function fcAwaitLate() {
  fcBlock("form", true);
  const landed = await fcLanded();
  if (landed.outdated) fcReadLate();
  else fcBlock("form", false);
  if (landed.failed) fcReportFail({ error: landed.failed });
  return landed;
}

// The strip above a report: name, state, Save and the menu. `opts.form()` is
// the page's current form and `opts.title()` the name an unnamed report takes.
// With `opts.saveUrl` the strip keeps the page's working copy itself: each
// changed form is posted there, so what it judges is what leaving would keep.
// Such a page sends Run through the strip's `run(url, form)`.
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
  // What the screen had open when this page was drawn: the server refuses its form once that changed.
  let turn = strip.dataset.turn;
  let report = {
    id: strip.dataset.id, name: strip.dataset.name, state: strip.dataset.state,
    error: reasonEl.title, saved_at: strip.dataset.savedAt,
  };
  let gen = 0;
  // The form the server's working copy holds, as text; null until the page has loaded.
  let kept = null;
  // The form the state on show was judged from, as text.
  let judged = null;
  // This load of the page, so the server can tell its late saves from its replacement's.
  const newPageId = () => Date.now().toString(36) + Math.random().toString(36).slice(2);
  let page = newPageId();
  // The pages before this one whose saves may still be on the way, nearest first, spaced.
  let pageBefore = fcTakeFollowed(kind, turn);
  const following = (one) => [one, ...pageBefore.split(" ")].filter(Boolean).slice(0, 8).join(" ");
  const now = () => performance.timeOrigin + performance.now();
  // When a save was last answered.
  let keptAt = 0;
  // Set while the file is ahead of this page and a reload is coming: nothing here is kept.
  let outdated = false;
  // Saves not answered yet: until then the file may come to hold either form.
  let sending = 0;
  // Those of them the Save button sent.
  let saving = 0;
  // A Save as new is on its way: which report an edit belongs to is not known until its answer.
  let copying = false;
  // Numbers this page's saves, so one that lands late is not taken for the newest.
  let order = 0;
  // The number of the save `kept` came from: an answer to an older one says nothing.
  let keptOrder = 0;
  // Why the last save was refused, as already said on screen.
  let refusal = "";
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
    if (next.turn) turn = next.turn;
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
    return { kind: kind, form: keepable(), ...about(), ...(extra || {}) };
  }
  // Which report this tab shows: the server answers about that one, whatever another tab opened.
  function about() {
    return { shown_report: report.id || "", shown_saved_at: report.saved_at || "", page_turn: turn, page_id: page, page_before: pageBefore };
  }
  // The working copy belongs to the report this tab shows; the server refuses
  // it once another tab has put a different one there.
  async function keep(form, init) {
    ++sending;
    const sent = { ...form, ...about(), page_order: ++order };
    try {
      return await post(opts.saveUrl, sent, init).catch((err) => {
        // A browser refuses to send a large body with keepalive.
        if (!(err instanceof TypeError) || !init || !init.keepalive) throw err;
        return post(opts.saveUrl, sent);
      });
    } finally {
      --sending;
    }
  }
  // The server may have ended this page's saves: carry on as another page that follows it.
  function renew() {
    pageBefore = following(page);
    page = newPageId();
  }
  // Revert and New replace the form: this page's saves stop, unless it
  // failed or was cancelled. `quiet` when what failed has its own message.
  function carryOn(quiet) {
    outdated = false;
    renew();
    check(quiet);
  }
  // Until the saves on their way are in, this page shows the form before them: an edit made
  // now would write that back, so nothing can be used until then.
  async function catchUp(left) {
    outdated = true;
    fcBlock("form", true);
    const refused = left && await putBack(left);
    if (left && !refused) return fcReadAgain();
    const same = left && left.report === (report.id || "") && fcSameTurn(left.turn, turn, following(left.page));
    // Refused here though this page shows the same report: reading it again would take what it
    // shows off the screen, after another tab has replaced it.
    const landed = fcLate && !(same && refused.here) ? await fcLanded() : {};
    if (landed.outdated) return fcReadLate();
    if (left && refused.answer) fcDropLeft();
    // Of another report, once something else was opened: its Save must not count as an older one of this.
    if (left && fcSameTurn(left.turn, turn, following(left.page))) pageBefore = following(left.page);
    outdated = false;
    fcBlock("form", false);
    const error = (left && refused.error) || landed.failed;
    if (error) fcReportFail({ error: error });
    // Nothing here was edited, so checking it must not save it over the form still handed over.
    kept = JSON.stringify(keepable());
    check();
  }
  // Sends the form the page before this one handed over.
  async function putBack(left) {
    if ("refused" in left) return { answer: true, error: left.refused };
    if (!left.form) return void fcDropLeft();
    let data = null;
    try {
      // Without keepalive on purpose: landing after this page has gone, it could undo a newer edit.
      data = await post(opts.saveUrl, {
        ...left.form, shown_report: left.report, page_turn: left.turn, page_id: left.page, page_before: pageBefore,
        page_left: true, page_told: left.refusal,
      });
    } catch (err) {
      /* no answer, or this page is being reloaded too: the next reload sends it again */
    }
    if (data && data.ok) return void fcDropLeft();
    if (!data) return { error: FC_NO_ANSWER };
    const error = data.error === left.refusal ? "" : data.error;
    // Only why, for the page read after this one: sent again, the form could undo a newer edit.
    fcDropLeft();
    fcHandOver({ ...left, form: null, refused: error });
    if (error) fcReportFail({ error: error });
    return { answer: true, here: true, error: error };
  }
  async function check(quiet) {
    if (outdated || copying) return;
    nameEl.placeholder = opts.title() || nameEl.placeholder;
    sizeName();
    const mine = ++gen;
    loaded();
    const form = opts.form();
    judged = JSON.stringify(form);
    const whole = keepable();
    const text = JSON.stringify(whole);
    let data;
    if (opts.saveUrl && (text !== kept || sending)) {
      // keepalive: a reload or a link straight after the edit must not abort it.
      const mineOrder = order + 1;
      data = await keep(whole, { keepalive: true });
      if (data.ok && mineOrder > keptOrder) {
        keptOrder = mineOrder;
        kept = text;
        keptAt = now();
        fcDropLeft();
      } else if (!data.ok && mine === gen && !quiet) fcReportFail(data);
      refusal = data.ok ? "" : data.error || "";
      // Refused: the strip still says what Save would do with this form.
      if (!data.ok && mine === gen) data = await post("/api/reports/state", { kind: kind, form: whole, ...about() });
    } else {
      data = await post("/api/reports/state", { kind: kind, form: whole, ...about() });
    }
    if (mine !== gen || !data.ok) return;
    // Only this tab's own Save moves the time it knows, or it would save over another tab's.
    const known = data.report.id === report.id ? report.saved_at : data.report.saved_at;
    paint({ ...data.report, saved_at: known });
  }
  function keepable() {
    return opts.keepable ? opts.keepable() : opts.form();
  }
  function unkept() {
    if (!opts.saveUrl || kept === null || outdated) return null;
    const form = keepable();
    return JSON.stringify(form) === kept && !sending ? null : form;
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
    const follow = saving ? following(page) : pageBefore;
    if (follow) fcFollowMe(kind, turn, follow);
    if (outdated) return;
    const form = unkept();
    if (!form) return keptAt && fcHandOver({ kind: kind, at: keptAt });
    fcHandOver({
      kind: kind, form: form, report: report.id || "", turn: turn, page: page, refusal: refusal, at: now(),
    });
    keep(form, { keepalive: true });
  }
  // A link to another screen waits for the form to be kept, so the screen it
  // opens (the Reports list above all) is rendered from what was left here.
  async function leaveBy(e) {
    const link = e.target.closest ? e.target.closest("a[href]") : null;
    if (!link || link.target || e.defaultPrevented || e.button || e.metaKey || e.ctrlKey || e.shiftKey) return;
    if (!unkept()) return;
    e.preventDefault();
    if (copying) await settled();
    const form = keepable();
    const text = JSON.stringify(form);
    try {
      const data = await keep(form);
      if (data.ok) kept = text;
    } finally {
      location.assign(link.href);
    }
  }
  // Run asks for the answer only. The form it runs is kept as any edit is, in its turn: a
  // request that wrote the form itself could land after a newer edit and undo it.
  function run(url, form) {
    if (unkept()) check();
    return fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ...form, page_id: page }),
    });
  }
  // One Save at a time, and nothing else is done with the report until it is answered.
  // A Save that takes longer than this is said to have failed, not waited for in silence.
  const SAVE_WAIT_MS = 10000;
  let answered = Promise.resolve();
  let waiting = false;
  const settled = () => Promise.race([answered, new Promise((done) => setTimeout(done, SAVE_WAIT_MS))]);
  async function afterSave(action) {
    if (waiting) return;
    waiting = true;
    try {
      await settled();
    } finally {
      waiting = false;
    }
    if (saving) return fcReportFail();
    return action();
  }
  async function save(asNew) {
    const mine = ++gen;
    const sent = body({ name: nameEl.value, as_new: !!asNew, page_order: ++order });
    const text = JSON.stringify(sent.form);
    let data;
    ++sending;
    ++saving;
    copying = !!asNew;
    try {
      data = await post("/api/reports/save", sent).catch(() => ({ ok: false }));
    } finally {
      --sending;
      --saving;
      copying = false;
    }
    if (!data.ok) {
      if (asNew) check(true);
      return fcReportFail(data);
    }
    // It carries the form as it was at the click: an edit kept since is newer.
    if (sent.page_order > keptOrder) {
      keptOrder = sent.page_order;
      kept = text;
      keptAt = now();
      fcDropLeft();
    }
    nameEl.value = data.report.name;
    paint(data.report);
    showToast("Saved", "saved");
    // Two reports now share a name; the field is ready for another.
    if (asNew) nameEl.select();
    if (mine !== gen || JSON.stringify(keepable()) !== text) check();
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
    if (action === "save-as") return void (answered = save(true).catch(() => null));
    if (action === "rename") return nameEl.select();
    if (action === "revert") {
      outdated = true;
      const data = await post("/api/reports/revert", { kind: kind, ...about() }).catch(() => ({ ok: false }));
      if (!data.ok) carryOn(true);
      if (!data.ok) return fcReportFail(data);
      fcDropLeft();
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
      fcDropLeft();
      paint(data.report);
      return fcOfferUndo({ id: data.id, name: data.name }, body, (back, text) => {
        paint(back.report);
        showToast(text, "saved");
      });
    }
    if (action === "new") {
      outdated = true;
      const data = await fcAskThenPost(
        "/api/reports/new", () => body({ name: nameEl.value, page_order: ++order }), askBox,
        document.getElementById("report-menu-btn"), (asking) => { outdated = !asking; }
      );
      const stays = !data || !data.ok || data.moved;
      if (data && data.report) paint(data.report);
      if (stays) carryOn(!!data);
      if (!data) return;
      if (stays) return fcReportFail(data);
      fcDropLeft();
      location.assign(data.url);
    }
  }

  fcMenu(document.getElementById("report-menu-btn"), menuList, (action) => afterSave(() => act(action)));
  saveBtn.addEventListener("click", () => afterSave(() => { answered = save(false).catch(() => null); }));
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
  // Brought back whole by Back. A page whose form was replaced is behind the file; any other
  // keeps its form, under a new id because a later page may have ended this one's saves.
  window.addEventListener("pageshow", (e) => {
    if (!e.persisted) return;
    fcDropLeft();
    if (outdated) location.reload();
    else renew();
  });
  document.addEventListener("click", leaveBy);
  sizeName();
  const left = fcTakeLeft(kind);
  if (left || fcLate) catchUp(left);
  return { check, loaded, run, state: () => report };
}
