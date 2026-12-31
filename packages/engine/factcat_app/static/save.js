// Shared save chrome: post(), the #status save-toast (optionally with one
// action, such as Undo), what a page says while it waits for the save before
// it, and the fcAutosave debounce/generation/dwell machinery. Pages provide the
// payload and #error; #status and the .save-toast CSS live in base.html.
async function post(url, body, init) {
  // A page older than the file sends nothing: it would write or check what it wrongly shows.
  if (fcBehind) await fcBehind;
  const res = await fetch(url, {
    method: "POST",
    body: JSON.stringify(body),
    ...(init || {}),
    headers: {"Content-Type": "application/json", ...((init && init.headers) || {})},
  });
  return res.json();
}

// A reload has fetched its page before the leaving page's last save can land. So a settings
// page leaves, in this tab's storage, which save that was, and the next page waits for it.
// Never a value from the form: Setup's holds the path of a key file.
const FC_LEFT_SAVE = "fcLeftSave";
const [fcBoot, fcSavesSeen] = (document.documentElement.dataset.saves || ":0").split(":");
let fcBehind = null;
function fcLeaveSave(left) {
  try {
    if (left) sessionStorage.setItem(FC_LEFT_SAVE, JSON.stringify(left));
    else sessionStorage.removeItem(FC_LEFT_SAVE);
  } catch (err) {
    /* storage off: the save still lands, the next page may not show it */
  }
}
// Whether files that new came after this page was drawn.
function fcNewer(saves) {
  const [boot, count] = String(saves).split(":");
  return boot !== fcBoot || Number(count) > Number(fcSavesSeen);
}
// What did not happen, then the server's or the warehouse's reason when there is one.
function withReason(lead, reason) {
  return reason ? lead + " " + reason : lead;
}
const FC_NO_ANSWER = "Factcat did not answer, so your last change may not be saved. Reload this page to check.";
// Said this long after the page is blocked: later than a normal reload takes, and the
// second later than the server gives up on a settings save that never arrives.
const FC_WAIT_SAYS = [
  [1000, "Saving your last change. You can use this page once it is saved."],
  [12000, "Your last change is still being saved. You can wait or reload this page. Neither loses the change."],
];
const FC_RELOAD_MS = 3000;
// The one owner of a page that cannot be used yet. `who` waits: a report page can wait for
// a settings save and for its own form at once, and is usable when both have ended.
const fcWaits = { who: new Set(), timers: [], said: false, over: false, stuck: false };
function fcBlock(who, on) {
  const app = document.querySelector(".app");
  if (!app) return;
  const was = fcWaits.who.size;
  if (on) fcWaits.who.add(who);
  else fcWaits.who.delete(who);
  const blocked = fcWaits.who.size > 0;
  app.inert = blocked;
  document.documentElement.style.cursor = blocked && !fcWaits.stuck ? "progress" : "";
  if (blocked && !was && !fcWaits.over) {
    fcWaits.timers = FC_WAIT_SAYS.map(([ms, text]) => setTimeout(() => {
      fcWaits.said = true;
      showToast(text, "saving");
    }, ms));
  } else if (!blocked) {
    fcWaitSaid();
  }
}
function fcWaitSaid() {
  fcWaits.timers.forEach(clearTimeout);
  if (fcWaits.said) hideToast();
  fcWaits.said = false;
}
const fcDrawn = new Promise((resolve) => document.addEventListener("DOMContentLoaded", resolve));
// Esc while the page is still arriving: it is as complete as it will be, and never "drawn".
const fcStopped = new Promise((resolve) => document.addEventListener("readystatechange", () => {
  if (document.readyState === "complete") resolve();
}));
// The file is newer than this page, which stays blocked until it is read again. Esc stops
// that, and then the page says how to go on. `failed` is why the last change is not in it.
async function fcReadAgain(failed) {
  fcWaits.over = true;
  fcWaitSaid();
  // A reload stopped before the page is all here leaves half of it.
  if (document.readyState === "loading") await Promise.race([fcDrawn, fcStopped]);
  location.reload();
  setTimeout(() => fcStuck(failed), FC_RELOAD_MS);
}
// Nothing more comes by itself, and the page stays blocked: say how to go on.
function fcStuck(failed) {
  fcWaits.over = fcWaits.stuck = true;
  fcWaitSaid();
  document.documentElement.style.cursor = "";
  fcFailStays = false; // an older failure must not hide the way on
  showToast(failed || "Your change is saved. Reload this page to see it.", failed ? "fail" : "saved",
    { label: "Reload", run: () => location.reload() });
}
function fcCatchUp() {
  let left = null;
  try {
    left = JSON.parse(sessionStorage.getItem(FC_LEFT_SAVE));
  } catch (err) {
    /* storage off */
  }
  // A save already answered: a server started since then drew this page after it.
  if (left && left.saves && (!fcNewer(left.saves) || left.saves.split(":")[0] !== fcBoot)) left = null;
  if (!left) return fcLeaveSave(null);
  fcBehind = new Promise((resume) => {
    const settle = async () => {
      // The note stays until a page is seen to be new enough: the person may be reloading too,
      // and then the browser drops our reload and shows one more old page.
      if (left.saves) return fcReadAgain();
      let data = null;
      const why = () => {
        const text = withReason(left.failed, data.error || "Check your last change, and make it again if it is missing.");
        return typeof unmarked === "function" ? unmarked(text) : text;
      };
      try {
        data = await (await fetch("/api/settled", {
          method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(left),
        })).json();
      } catch (err) {
        /* the server is gone, or this page is being reloaded too: the next one asks again */
      }
      if (data && fcNewer(data.saves)) {
        if (data.ok) fcLeaveSave({ saves: data.saves });
        return fcReadAgain(data.ok ? "" : why());
      }
      if (data) fcLeaveSave(null);
      const whole = await Promise.race([fcDrawn.then(() => true), fcStopped.then(() => false)]);
      // Half a form must not be usable, or it would save itself so.
      if (!whole) return fcStuck(data ? (data.ok ? "" : why()) : FC_NO_ANSWER);
      fcBehind = null;
      fcBlock("settings", false);
      if (!data || !data.ok) {
        showToast(data ? why() : FC_NO_ANSWER, "fail");
        fcFailStays = true;
      }
      resume();
    };
    settle();
  });
  // Before each paint while the page is still arriving, so no control on it is ever usable.
  const block = () => {
    if (!fcBehind) return;
    fcBlock("settings", true);
    if (document.readyState === "loading") requestAnimationFrame(block);
  };
  block();
  fcDrawn.then(block);
}
fcCatchUp();

let fcToastHideTimer = 0;
// The page before this one failed to save. Setup saves by itself as it loads, and its
// "Saved" must not take that message down before the person has done anything.
let fcFailStays = false;
for (const type of ["input", "change", "click"]) {
  document.addEventListener(type, () => { fcFailStays = false; }, true);
}
function showToast(text, kind, action) {
  if (fcFailStays && kind !== "fail") return;
  clearTimeout(fcToastHideTimer);
  const el = document.getElementById("status");
  el.hidden = false;
  el.textContent = text;
  el.classList.toggle("has-action", !!action);
  if (action) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "linkish";
    btn.textContent = action.label;
    btn.addEventListener("click", action.run);
    el.append(" ", btn);
  }
  el.classList.toggle("saving", kind === "saving");
  el.classList.toggle("fail", kind === "fail");
  if (!el.classList.contains("show")) {
    void el.offsetWidth; // register the hidden state so the entrance transition runs
    el.classList.add("show");
  }
  // An offered action stays until it is taken or the next toast replaces it.
  if (kind === "saved" && !action) {
    fcToastHideTimer = setTimeout(() => { el.classList.remove("show"); }, 2000);
  }
}
function hideToast() {
  if (fcFailStays) return;
  clearTimeout(fcToastHideTimer);
  document.getElementById("status").classList.remove("show");
}

const SAVE_PENDING_MS = 1000;
function fcAutosave(opts) {
  const debounceMs = opts.debounceMs || 350;
  let saveTimer = 0;
  let saveGen = 0;
  let savingSince = 0;
  // This load of the page and its saves, numbered: the server drops one that lands behind a newer.
  const page = Date.now().toString(36) + Math.random().toString(36).slice(2);
  let order = 0;
  // Changes made, how many of them a save has kept, and how new the files were after the last one.
  let changes = 0;
  let kept = 0;
  let savesAt = "";
  // The saves sent and not answered yet, by number.
  const waiting = new Set();
  const tagged = (left) => ({ "X-Factcat-Save": page + " " + (++order) + (left ? " left" : "") });
  const fail = (reason) => opts.onFail(withReason(opts.failed, reason));
  async function run(init) {
    if (opts.gate && !opts.gate()) {
      savingSince = 0;
      hideToast();
      return;
    }
    const gen = ++saveGen;
    const upTo = changes;
    try {
      init = { ...(init || {}), headers: tagged() };
      const mine = order;
      waiting.add(mine);
      const data = await opts.save(init).finally(() => waiting.delete(mine));
      if (data.ok) {
        kept = Math.max(kept, upTo);
        savesAt = data.saves || "";
      }
      if (gen !== saveGen) return;
      if (!data.ok) {
        savingSince = 0;
        fail(data.error);
        return;
      }
      const wait = SAVE_PENDING_MS - (Date.now() - savingSince);
      if (wait > 0) await new Promise((resolve) => setTimeout(resolve, wait));
      if (gen !== saveGen) return;
      savingSince = 0;
      opts.onSaved(data);
    } catch (err) {
      if (gen !== saveGen) return;
      savingSince = 0;
      fail(err && err.message);
    }
  }
  function begin() {
    clearTimeout(saveTimer);
    if (opts.gate && !opts.gate()) {
      savingSince = 0;
      hideToast();
      return false;
    }
    if (!savingSince) savingSince = Date.now();
    showToast("Saving…", "saving");
    return true;
  }
  // `leaving` is the gate for a page that is going, which cannot wait for a check still running.
  window.addEventListener("pagehide", () => {
    if (fcBehind) return;
    if (changes > kept && (opts.leaving || opts.gate || (() => true))()) {
      opts.save({ keepalive: true, headers: tagged(true) }).catch(() => {});
      waiting.add(order);
    }
    if (waiting.size) {
      fcLeaveSave({ page: page, order: Math.max(...waiting), boot: fcBoot, failed: opts.failed });
    } else if (savesAt) {
      fcLeaveSave({ saves: savesAt });
    }
  });
  // Brought back whole by Back: the server has ended this page's saves.
  window.addEventListener("pageshow", (e) => { if (e.persisted) location.reload(); });
  return {
    schedule() {
      if (opts.suppressed && opts.suppressed()) return;
      ++changes;
      if (begin()) saveTimer = setTimeout(run, debounceMs);
    },
    // Called when the page is about to go away. `keepalive` is the only
    // thing that makes the POST survive the navigation that follows: a plain
    // fetch is aborted with the document, which is the save we are trying not
    // to lose.
    flush() {
      ++changes;
      if (begin()) run({keepalive: true});
    },
  };
}
