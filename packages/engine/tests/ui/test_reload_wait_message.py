"""What a page reloaded just after a change says while it waits for the save of that change.

The save is held inside the app (``hold(shut)``), so the wait is as long as the test needs.
"Heard" is what the browser gives a screen reader: its accessibility tree, not the HTML.

Mutations that must fail:
- the message area back inside ``.app`` (base.html) -> test_a_page_that_waits_says_so_and_is_heard
- no message, or one before a second has gone (``FC_WAIT_SAYS`` in save.js) -> the same
- the clock not stopped once saved (``fcWaitSaid`` out of ``fcReadAgain``) -> test_a_stopped_reload_says_how_to_go_on
- a page read again starts the clock (``over``) -> test_a_page_that_only_has_to_be_read_again_never_says_saving
- one wait ends the other (``who`` ignored in ``fcBlock``) -> test_the_page_is_usable_only_when_both_waits_have_ended
- the waiting page sends its form with ``keepalive`` (``putBack`` in reports.js), so it is written though the page went
  -> test_an_edit_made_after_leaving_a_waiting_page_is_kept
- a load stopped half way waits for the rest, which never comes (``fcStopped`` out of ``fcReadAgain`` or ``fcCatchUp``)
  -> test_a_load_stopped_half_way_says_how_to_go_on
- an older failure hides how to go on (``fcFailStays`` left set in ``fcStuck``) -> test_an_older_failure_does_not_hide_how_to_go_on
- the refusal already shown is said again (``page_told``) -> test_a_refusal_already_shown_is_not_said_again
- Setup's rings turn before their request goes (``.app[inert]`` in setup.html)
  -> test_setup_shows_no_check_that_has_not_started
"""

from __future__ import annotations

import asyncio
import http.server
import json
import re
import threading
import time
import types
import urllib.request

import pytest
from starlette.requests import Request

import factcat_app.main as app_main
from factcat_app import reports, saves
from factcat_app.config import load

from .combo import pick
from .conftest import Shut, another_tab
from .test_legend import _answer, _rows
from .test_reload_keeps_edit import KEPT, PICK, _no_answer, _open, _ready
from .test_report_layout import MAPPING, _Fake
from .test_reports import _wait_state
from .test_settings_reload_keeps_edit import Settings

pytestmark = pytest.mark.ui
pytest.importorskip("playwright.sync_api")

REPORTS = ("events", "funnel", "retention")
SETTINGS = ("setup", "preferences")
SCREENS = REPORTS + SETTINGS
SAVING = "Saving your last change. You can use this page once it is saved."
STILL = "Your last change is still being saved. You can wait or reload this page. Neither loses the change."
SAVED = "Your change is saved. Reload this page to see it."
NO_ANSWER = "Factcat did not answer, so your last change may not be saved. Reload this page to check."
CHECK_IT = {
    "setup": "Could not save Setup. Check your last change, and make it again if it is missing.",
    "preferences": "Could not save your preferences. Check your last change, and make it again if it is missing.",
}

# Tells the test each message as it appears on a page that waits, and how long after the page was blocked.
# ``twelveSeconds()`` ends a wait of 12 s that is still running.
LISTEN = """(() => {
  const start = window.setTimeout, clear = window.clearTimeout, long = new Map();
  window.setTimeout = (run, ms, ...more) => {
    const id = start(run, ms, ...more);
    if (ms === 12000) long.set(id, run);
    return id;
  };
  window.clearTimeout = (id) => { long.delete(id); clear(id); };
  window.twelveSeconds = () => long.forEach((run, id) => { window.clearTimeout(id); run(); });
  let since = 0, last = "";
  // From the moment it is blocked, not the next frame: that one comes late on a busy PC.
  const inert = Object.getOwnPropertyDescriptor(HTMLElement.prototype, "inert");
  Object.defineProperty(HTMLElement.prototype, "inert", { ...inert, set(on) {
    if (on && !since) since = performance.now();
    inert.set.call(this, on);
  } });
  const look = () => {
    const el = document.getElementById("status");
    const text = el && !el.hidden && el.classList.contains("show") ? el.firstChild.data : "";
    if (since && text !== last) window.heard(text, performance.now() - since);
    last = text;
    requestAnimationFrame(look);
  };
  look();
})()"""


def _until(page, done, never):
    for _ in range(600):
        if done():
            return
        page.wait_for_timeout(50)
    raise AssertionError(never)


@pytest.fixture()
def hold(monkeypatch):
    """``hold(shut)``: every save of a form from here on waits for that before it is handled."""
    waits: list = []
    real = Request.json

    async def slow(self):
        body = await real(self)
        if waits and (self.url.path.endswith("/save") or self.url.path == "/api/preferences") \
                and set(body) != {"catalog_lists"}:
            await waits[0]()
        return body

    monkeypatch.setattr(Request, "json", slow)
    return waits.append


@pytest.fixture()
def give_up(monkeypatch):
    """``give_up()``: the app stops waiting for a settings save that has not arrived, now and not by its clock."""
    late = [0]
    monkeypatch.setattr(saves, "time", types.SimpleNamespace(monotonic=lambda: time.monotonic() + late[0]))

    def now():
        monkeypatch.setattr(saves, "ARRIVE_S", 0)  # for a page that asks only after this
        late[0] = 3600

    return now


class Changed:
    """A screen with a change made on it, and what it says from its next reload on."""

    def __init__(self, new_page, base_url, monkeypatch, screen):
        self.screen, self.heard = screen, []
        if screen in REPORTS:
            monkeypatch.setattr("factcat_app.main.connect", lambda kind, **kw: _Fake(kind))
            self.s = _open(new_page, base_url, screen)
            self.field = PICK[screen]
        else:
            self.s = Settings(new_page, base_url, screen)
            self.field = self.s.field
        self.page, self.url = self.s.page, self.s.url
        self.page.expose_function("heard", lambda text, ms: self.heard.append((text, ms)))
        self.page.add_init_script(LISTEN)

    def edit(self):
        if self.screen in REPORTS:
            pick(self.page, self.field, "workspace_created")
        else:
            self.s.edit()

    def reload(self):
        self.page.reload(wait_until="commit")

    def says(self, text, kind=None):
        if text == STILL:
            self.page.evaluate("twelveSeconds()")
        self.page.wait_for_function(
            # Faded in as well: until then it is hidden, from a screen reader too.
            "text => { const el = document.getElementById('status'); return el && el.classList.contains('show')"
            " && el.firstChild.data === text && getComputedStyle(el).opacity === '1'; }", arg=text)
        if kind:
            shown = self.page.get_attribute("#status", "class").split()
            assert [k for k in ("saving", "fail") if k in shown] == ([] if kind == "saved" else [kind])

    def hears(self, text):
        """Every message so far, once ``text`` is among them: the page tells the test a moment after it shows one."""
        _until(self.page, lambda: text in [heard for heard, _ in self.heard], f"never heard: {text}")
        return [heard for heard, _ in self.heard if heard]

    def shows_change(self):
        self.page.wait_for_function(
            "([sel, value]) => { const el = document.querySelector(sel); return el && el.value === value; }",
            arg=[self.field, "workspace_created" if self.screen in REPORTS else self.s.new])
        _ready(self.page)

    def blocked(self):
        return self.page.evaluate("document.querySelector('.app').inert")

    def tree(self):
        """Every text a screen reader is given, and the roles around it."""
        nodes = self.page.context.new_cdp_session(self.page).send("Accessibility.getFullAXTree")["nodes"]
        shown = [n for n in nodes if not n.get("ignored")]
        return {(n["role"]["value"], (n.get("name") or {}).get("value", "")) for n in shown}


@pytest.fixture()
def changed(new_page, base_url, monkeypatch):
    return lambda screen: Changed(new_page, base_url, monkeypatch, screen)


@pytest.mark.parametrize("screen", SCREENS)
def test_a_page_that_waits_says_so_and_is_heard(changed, hold, shut, screen):
    c = changed(screen)
    hold(shut)
    c.edit()
    c.reload()
    for text in (SAVING, STILL):
        c.says(text, "saving")
        assert c.blocked() is True
        tree = c.tree()
        assert ("StaticText", text) in tree and "status" in {role for role, _ in tree}
        # The page itself is not given to a screen reader meanwhile, so the message must not be in it.
        assert not {role for role, _ in tree} & {"combobox", "checkbox", "main"}
        assert ("link", "Reports") in tree
    assert c.hears(STILL) == [SAVING, STILL]
    assert c.heard[0][1] > 990, c.heard
    shut.open()
    c.shows_change()
    assert c.s.errors == []


def test_the_second_message_comes_after_twelve_seconds(changed, hold, shut):
    """The other tests end this wait themselves."""
    c = changed("preferences")
    hold(shut)
    c.edit()
    c.reload()
    assert c.hears(STILL) == [SAVING, STILL] and c.heard[1][1] > 11990, c.heard


@pytest.mark.parametrize("screen", SCREENS)
def test_a_normal_reload_says_nothing(changed, screen):
    c = changed(screen)
    c.edit()
    c.reload()
    c.shows_change()
    c.page.wait_for_timeout(1300)
    # On a slow PC the save or the reload may take long enough for its message, and then that is right.
    early = {text for text, ms in c.heard if ms < {SAVING: 990, STILL: 11990, SAVED: 2990}.get(text, float("inf"))}
    assert not early & {SAVING, STILL, SAVED, NO_ANSWER} and c.s.errors == []
    assert c.page.text_content("#status") not in (SAVING, STILL) or not c.page.locator("#status").is_visible()


def _stop_own_reloads(c):
    """What Esc does to a load of this page that is still on its way. Returns the loads stopped."""
    stopped = []
    c.page.route(c.url, lambda route: (stopped.append(1), route.abort("aborted")))
    return stopped


@pytest.mark.parametrize("screen", SCREENS)
def test_a_stopped_reload_says_how_to_go_on(changed, hold, shut, screen):
    c = changed(screen)
    hold(shut)
    c.edit()
    c.reload()
    c.says(SAVING)
    stopped = _stop_own_reloads(c)
    shut.open()
    _until(c.page, lambda: stopped, "the page never read itself again")
    c.page.evaluate("twelveSeconds()")  # saved: the second message must not come any more
    c.says(SAVED, "saved")
    assert c.hears(SAVED) == [SAVING, SAVED]
    # Still the old form, so still blocked, but nothing is running any more.
    assert c.blocked() is True and c.page.evaluate("document.documentElement.style.cursor") == ""
    c.page.wait_for_timeout(300)
    assert c.heard[-1][0] == SAVED
    assert ("button", "Reload") in c.tree()
    c.page.unroute(c.url)
    c.page.get_by_role("button", name="Reload", exact=True).click()
    c.shows_change()
    assert c.s.errors == []


@pytest.mark.parametrize("screen", ("funnel", "setup", "preferences"))
def test_a_page_that_only_has_to_be_read_again_never_says_saving(changed, hold, shut, screen):
    """The save was answered while this page was on its way, so it is saved from the start."""
    c = changed(screen)
    # A page drawn before its first frame is blocked only once it is all there.
    c.page.add_init_script("""(() => { const next = window.requestAnimationFrame;
      window.requestAnimationFrame = (run) => document.readyState === "loading"
        ? document.addEventListener("DOMContentLoaded", () => next(run)) : next(run); })()""")
    loads, answered = [], []
    save = "/api/preferences" if screen == "preferences" else "/save"
    c.page.on("requestfinished", lambda request: request.url.endswith(save) and answered.append(1))

    def late(route):
        loads.append(1)
        if len(loads) > 1:
            return route.abort("aborted")
        answer = route.fetch()
        shut.open()
        _until(c.page, lambda: answered, "the save was never answered")
        c.page.wait_for_timeout(1000)  # the page reads the answer; one that has not yet asks, and says the same
        route.fulfill(response=answer)

    c.page.route(c.url, late)
    answered.clear()
    hold(shut)
    c.edit()
    c.reload()
    c.says(SAVED, "saved")
    assert c.hears(SAVED) == [SAVED] and c.blocked() is True and len(loads) == 2


@pytest.mark.parametrize("screen", SETTINGS)
def test_a_settings_save_that_ended_without_a_reason_says_what_to_do(changed, hold, shut, give_up, screen):
    c = changed(screen)
    hold(shut)
    c.edit()
    c.reload()
    c.says(SAVING, "saving")
    give_up()
    c.says(CHECK_IT[screen], "fail")
    assert c.blocked() is False and c.hears(CHECK_IT[screen])[-1] == CHECK_IT[screen]
    c.page.wait_for_timeout(1500)
    assert c.heard[-1][0] == CHECK_IT[screen], c.heard  # nothing of the wait comes after it


@pytest.mark.parametrize("screen", SCREENS)
def test_no_answer_is_said_and_the_page_can_be_used(changed, hold, shut, monkeypatch, screen):
    c = changed(screen)
    if screen in REPORTS:
        _no_answer(monkeypatch)
    else:
        c.page.route("**/api/settled", lambda route: route.abort())
        hold(shut)  # an answer before the page goes would leave nothing to ask about
    c.edit()
    c.reload()
    c.says(NO_ANSWER, "fail")
    assert c.blocked() is False


def test_a_refused_save_is_not_called_saved_when_the_reload_is_stopped(changed, shut, monkeypatch):
    """An earlier change did land, so the page has to be read again; the last one was refused."""
    c = changed("setup")
    monkeypatch.setattr("factcat_app.main.job_access_from_form", lambda form: {
        "status": "denied" if form["project"] == "denied-project" else "ok", "project": form["project"]})
    monkeypatch.setattr("factcat_app.main._JOB_VERDICTS", {})
    c.page.route("**/api/job_access", lambda route: None)
    c.page.evaluate("jobAccess.state = 'ok'")
    arrived, real = [], Request.json

    async def in_turn(self):
        form = await real(self)
        if self.url.path == "/api/save" and "project" in form:
            arrived.append(form["query_row_limit"])
            await shut()
            for _ in range(1000):  # the refused one comes after the other is in the file
                if form["project"] != "denied-project" or str(load()["query_row_limit"]) == c.s.new:
                    break
                await asyncio.sleep(0.02)
        return form

    monkeypatch.setattr(Request, "json", in_turn)
    c.edit()
    # Not just any save: Setup makes one by itself. And a reload cuts off one still on its way.
    _until(c.page, lambda: c.s.new in arrived, "the edit never reached the app")
    c.page.locator("#project").fill("denied-project")
    c.reload()
    c.page.wait_for_load_state("load")
    stopped = _stop_own_reloads(c)
    shut.open()
    c.page.locator("#status.fail").wait_for()
    text = c.page.locator("#status").inner_text()
    assert text.removesuffix("Reload").strip() == "Could not save Setup. This login cannot run queries in denied-project."
    assert c.blocked() is True and c.page.get_by_role("button", name="Reload", exact=True).is_visible()
    _until(c.page, lambda: stopped, "the page never read itself again")
    assert load()["project"] == "synthetic-project" and str(load()["query_row_limit"]) == c.s.new


@pytest.mark.parametrize("screen", REPORTS)
def test_a_change_to_a_report_deleted_in_another_tab_is_said_to_be_gone(changed, hold, shut, screen):
    c = changed(screen)
    c.page.click("#report-save")
    _wait_state(c.page, "Saved ")
    hold(shut)
    c.edit()
    reports.delete(load()[f"open_report_{screen}"])
    c.reload()
    c.says(SAVING, "saving")
    shut.open()
    c.says("This report was deleted in another tab, so your last change was not kept.", "fail")
    assert c.blocked() is False and KEPT[screen](load()) == "signup_completed" and c.s.errors == []


def test_a_refusal_already_shown_is_not_said_again(changed):
    c = changed("funnel")
    c.page.click("#report-save")
    _wait_state(c.page, "Saved ")
    reports.save_current("funnel", {**MAPPING, "funnel_window_days": 14}, "Elsewhere", as_new=True)
    c.edit()
    c.says(reports.MOVED_ON, "fail")
    c.reload()
    _ready(c.page)
    c.page.wait_for_timeout(1500)
    assert c.page.input_value("#report-name") == "Elsewhere"
    assert not c.page.locator("#status").is_visible() and c.s.errors == []


def test_the_page_is_usable_only_when_both_waits_have_ended(changed, hold, shut, monkeypatch):
    """A report page that waits for a settings save and for its own form."""
    monkeypatch.setattr(saves, "ARRIVE_S", 0.3)
    c = changed("funnel")
    hold(shut)
    c.edit()
    c.page.evaluate("""() => sessionStorage.setItem("fcLeftSave", JSON.stringify(
      {page: "gone", order: 1, boot: fcBoot, failed: "Could not save Setup."}))""")
    c.reload()
    c.says(CHECK_IT["setup"], "fail")
    assert c.blocked() is True and c.page.evaluate("document.documentElement.style.cursor") == "progress"
    shut.open()
    c.shows_change()
    assert KEPT["funnel"](load()) == "workspace_created" and c.s.errors == []


def test_an_older_failure_does_not_hide_how_to_go_on(changed, hold, shut, monkeypatch):
    """The settings save fails, then the form is saved, and Esc stops the page's own reload."""
    monkeypatch.setattr(saves, "ARRIVE_S", 0.3)
    c = changed("funnel")
    hold(shut)
    c.edit()
    c.page.evaluate("""() => sessionStorage.setItem("fcLeftSave", JSON.stringify(
      {page: "gone", order: 1, boot: fcBoot, failed: "Could not save Setup."}))""")
    c.reload()
    c.says(CHECK_IT["setup"], "fail")
    stopped = _stop_own_reloads(c)
    shut.open()
    c.says(SAVED, "saved")
    assert stopped and c.blocked() is True
    assert c.page.get_by_role("button", name="Reload", exact=True).is_visible()


@pytest.mark.parametrize("left, text", (
    ({"saves": "b:5"}, SAVED),
    ({"page": "gone", "order": 1, "boot": "b", "failed": "Could not save Setup."}, NO_ANSWER),
), ids=("answered", "not_answered"))
def test_a_load_stopped_half_way_says_how_to_go_on(new_page, base_url, left, text):
    """Esc before all of the page has come: the rest never does, so the page must not wait for it in silence."""
    page = new_page()
    script = urllib.request.urlopen(f"{base_url}/static/save.js").read()
    loads = []

    class Half(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            if self.path == "/":
                loads.append(1)
                if len(loads) > 1:
                    asked.wait(20)  # the page's own reload may slip past the stop: it stays on its way
            self.send_response(200)
            self.send_header("Content-Type", "text/javascript" if self.path == "/save.js" else "text/html")
            self.end_headers()
            if self.path != "/":
                return self.wfile.write(script if self.path == "/save.js" else b"<p>first")
            self.wfile.write(b'<html data-saves="b:1"><div id="status" hidden></div><div class="app">'
                             b'<script src="/save.js"></script>' + b"x" * 2000)
            self.wfile.flush()
            over.wait(20)  # nor any later one: a whole page this old reads itself again without end

        def do_POST(self):
            over.wait(20)  # the save has not ended

    over, asked = threading.Event(), threading.Event()
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Half)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_port}"
        page.goto(url + "/blank")
        page.evaluate("left => sessionStorage.setItem('fcLeftSave', JSON.stringify(left))", left)
        page.goto(url + "/", wait_until="commit")
        page.wait_for_function("() => (document.querySelector('.app') || {}).inert === true")
        assert len(loads) == 1 and page.evaluate("document.readyState") == "loading"
        page.context.new_cdp_session(page).send("Page.stopLoading")
        page.wait_for_function("text => document.getElementById('status').textContent.startsWith(text)", arg=text)
        page.wait_for_timeout(200)
        assert page.evaluate("document.querySelector('.app').inert") is True
        assert page.evaluate("document.documentElement.style.cursor") == ""
        page.evaluate("window.old = true")
        before = len(loads)
        page.get_by_role("button", name="Reload", exact=True).click(no_wait_after=True)
        _until(page, lambda: len(loads) > before, "the page was never asked for again")
        asked.set()
        # Asked again on the next page: that one must still know what it waits for.
        page.wait_for_function("() => !window.old && sessionStorage.getItem('fcLeftSave') !== null")
    finally:
        over.set()
        asked.set()
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize("screen", SETTINGS)
def test_the_reports_list_waits_for_a_settings_save_too(changed, hold, shut, screen):
    c = changed(screen)
    hold(shut)
    c.edit()
    c.page.click(".rail a[href='/reports']")
    c.page.wait_for_url("**/reports")
    for text in (SAVING, STILL):
        c.says(text, "saving")
        assert c.blocked() is True and ("StaticText", text) in c.tree()
    shut.open()
    c.page.wait_for_function("() => document.readyState === 'complete' && !document.querySelector('.app').inert")
    c.page.wait_for_timeout(500)
    assert not c.page.locator("#status").is_visible() and c.s.errors == []
    assert c.s.kept() == c.s.new


# Marks a form handed over in a header, so the test can tell it before the server reads it.
MARK_SENDS = """(() => { const send = window.fetch;
  window.fetch = (url, init) => send(url, init && String(init.body).includes('"page_left":true')
    ? {...init, headers: {...init.headers, "x-handed-over": "1"}} : init); })()"""


class Orders:
    """A changed screen reloaded and left while it waits. The test says which saves the server holds:
    ``hold(path, handed)`` answers with True for ``shut``, or with a gate of the test's own."""

    def __init__(self, changed, monkeypatch, shut, screen):
        self.c, self.screen, self.shut = changed(screen), screen, shut
        self.hold = lambda path, handed: False
        self.unread, self.handed = False, 0
        self.out: list = []  # the gate of each save held now
        self.leaving = False
        self.c.page.add_init_script(MARK_SENDS)
        with self.looked_over():
            self.c.page.reload()
        _ready(self.c.page)
        real = app_main._reports_call

        async def slow(request, action):
            handed = "x-handed-over" in request.headers
            gate = self.hold(request.url.path, handed)
            if not gate:
                answer = await real(request, action)
                while self.leaving:
                    await asyncio.sleep(0.02)
                return answer
            gate = shut if gate is True else gate
            if not self.unread:
                await request.json()
            self.out.append(gate)
            self.handed += handed
            try:
                await gate()
                return await real(request, action)
            finally:
                self.out.remove(gate)

        monkeypatch.setattr(app_main, "_reports_call", slow)

    def until(self, done):
        _until(self.c.page, done, "it never happened")

    def edit_and_reload(self):
        """The edit's own save is not answered before the page goes, or nothing is handed over."""
        self.leaving = True
        try:
            self.c.edit()
            self.c.reload()
        finally:
            self.leaving = False

    def leave(self, to="preferences"):
        """By the menu. What is held stays held; what the pages from here on send is not."""
        self.click_away(to)
        self.hold = lambda path, handed: False

    def click_away(self, to):
        page = self.c.page
        page.wait_for_load_state("load")
        with page.expect_navigation():
            page.click(f".rail a[href='/{to}']")

    def go_home(self):
        self.click_away("" if self.screen == "events" else self.screen)

    def come_back(self):
        """By the menu, while a save of this form is out."""
        self.go_home()
        assert self.c.blocked() is True

    def lands(self):
        """What ``shut`` holds is let go, and the page that waited for it can be used."""
        page = self.c.page
        if page.url.endswith("/reports"):
            self.let_go()
        else:
            with self.looked_over():
                self.let_go()
        _ready(page)

    def looked_over(self):
        """The page has asked about its form as it opened it: before that it does not see an edit as one."""
        return self.c.page.expect_response("**/api/reports/state")

    def included(self):
        kept = load()
        return (kept if self.screen == "events" else kept.get(f"{self.screen}_range") or {}).get("include_current")

    def edit_again(self):
        """A second edit, once its save is answered."""
        to = not self.c.page.is_checked("#include_current")
        with self.c.page.expect_response(f"**/api/{self.screen}/save"):
            self.c.page.click("#include_current")
        assert self.included() is to
        return to

    def let_go(self, gate=None):
        gate = gate or self.shut
        gate.open()
        self.until(lambda: gate not in self.out)  # one that arrives only now ends too
        self.c.page.wait_for_timeout(300)

    def on_screen(self):
        return self.c.page.locator(self.c.field).first.input_value(), self.c.page.is_checked("#include_current")

    def in_file(self):
        return KEPT[self.screen](load()), self.included()

    def both_kept(self):
        """A second edit joins the change made before the reload: on screen and in the file."""
        to = self.edit_again()
        self.c.page.wait_for_timeout(300)
        assert self.on_screen() == self.in_file() == ("workspace_created", to) and self.c.s.errors == []


@pytest.fixture()
def orders(changed, monkeypatch, shut):
    return lambda screen: Orders(changed, monkeypatch, shut, screen)


@pytest.fixture()
def button():
    """A gate for the Save button's request, apart from the form's own saves."""
    gate = Shut()
    yield gate
    gate.open()


def _named(o):
    """The screen's report saved as "Mine", with a copy beside it on the Reports list."""
    page = o.c.page
    page.fill("#report-name", "Mine")
    page.click("#report-save")
    _wait_state(page, "Saved ")
    reports.duplicate(load()[f"open_report_{o.screen}"])


def _delete_and_undo(o):
    page = o.c.page
    row = page.locator('#reports-list tr[data-name="Mine"]')
    row.locator(".report-menu-btn").click()
    row.locator('[data-action="delete"]').click()
    with page.expect_navigation():
        page.get_by_role("button", name="Undo").click()
    with o.looked_over():
        o.go_home()
    _ready(page)


def _open_the_copy_and_come_back(o):
    """The question on the way there is asked only when the list knows of the change."""
    page = o.c.page
    page.click('#reports-list tr[data-name="Mine (copy)"] .report-open')
    with page.expect_navigation():
        page.get_by_role("button", name="Save, then open").click()
    _ready(page)
    o.click_away("reports")
    with o.looked_over(), page.expect_navigation():
        page.click('#reports-list tr[data-name="Mine"] .report-open')
    _ready(page)


@pytest.mark.parametrize("way", ("back", "undo", "reopen", "tab"))
@pytest.mark.parametrize("screen", REPORTS)
def test_an_edit_made_after_leaving_a_waiting_page_is_kept(orders, screen, way):
    """Leaving ends what the waiting page sent, if the server has not read it: it is never written."""
    o = orders(screen)
    page, url = o.c.page, o.c.page.url
    _named(o)
    o.unread = True
    o.hold = lambda path, handed: handed
    o.edit_and_reload()
    o.until(lambda: o.handed == 1)
    o.until(lambda: KEPT[screen](load()) == "workspace_created")
    o.leave("reports")
    assert o.c.blocked() is True
    written = saves.ended()
    if way == "tab":
        o.c.page = another_tab(page.context)
        o.c.page.goto(url)
        assert o.c.blocked() is True
    elif way == "back":
        o.come_back()
    o.lands()
    assert saves.ended() == written
    if way == "undo":
        _delete_and_undo(o)
    elif way == "reopen":
        _open_the_copy_and_come_back(o)
    o.both_kept()


def test_run_after_coming_back_does_not_drop_the_change_on_its_way(orders):
    """Run on Events saves the colours it gave the lines, which is no edit of the person's."""
    o = orders("events")
    o.hold = lambda path, handed: path == "/api/events/save"
    o.edit_and_reload()
    o.until(lambda: o.handed)
    o.leave()
    o.come_back()
    o.lands()
    o.c.page.route("**/api/run", lambda route: route.fulfill(
        status=200, content_type="application/json", body=json.dumps(_answer(_rows({"free": 10}, series="workspace_created")))))
    with o.c.page.expect_response("**/api/events/save"):
        o.c.page.click("#run")
    assert o.on_screen()[0] == KEPT["events"](load()) == "workspace_created"


@pytest.mark.parametrize("screen", REPORTS)
def test_coming_back_without_an_edit_does_not_drop_the_change_on_its_way(orders, screen):
    o = orders(screen)
    o.hold = lambda path, handed: path.endswith(f"/{screen}/save")
    o.edit_and_reload()
    o.until(lambda: o.handed)
    assert o.c.blocked() is True
    o.leave()
    o.come_back()
    assert o.on_screen()[0] == KEPT[screen](load()) == "signup_completed"
    o.lands()
    o.c.page.wait_for_timeout(600)  # for anything it might send without an edit
    assert o.on_screen() == o.in_file() and o.in_file()[0] == "workspace_created"


@pytest.mark.parametrize("screen", REPORTS)
def test_a_save_pressed_before_the_reload_is_kept_beside_the_later_edit(orders, button, screen):
    """The Save lands last, after the later edit."""
    o = orders(screen)
    o.hold = lambda path, handed: button if path == "/api/reports/save" else handed
    o.c.edit()
    o.c.page.click("#report-save")
    o.until(lambda: button in o.out)
    o.c.reload()
    o.until(lambda: o.handed)
    assert o.c.blocked() is True
    o.leave()
    o.come_back()
    o.lands()
    o.both_kept()
    assert button in o.out
    then = o.on_screen()
    o.let_go(button)
    assert o.in_file() == then == o.on_screen()
    assert len(reports._read()) == 1
    assert KEPT[screen](reports._read()[0]["form"]) == "workspace_created" and o.c.s.errors == []


@pytest.mark.parametrize("screen", REPORTS)
def test_a_first_save_pressed_before_another_tab_opened_a_report_still_makes_its_own(orders, button, screen):
    o = orders(screen)
    o.hold = lambda path, handed: button if path == "/api/reports/save" else handed
    o.c.edit()
    o.c.page.click("#report-save")
    o.until(lambda: button in o.out)
    reports.new_report(screen, force=True)
    o.c.reload()
    o.until(lambda: o.handed)
    assert o.c.blocked() is True
    o.leave()
    o.come_back()
    o.lands()
    o.edit_again()
    then = o.on_screen()
    o.c.page.click("#report-save")
    o.until(lambda: len(reports._read()) == 1)
    o.let_go(button)
    assert len(reports._read()) == 2 and o.on_screen() == then and o.in_file()[1] == then[1]
    assert "workspace_created" in [KEPT[screen](one["form"]) for one in reports._read()]


def test_setup_shows_no_check_that_has_not_started(changed, hold, shut, give_up):
    c = changed("setup")
    c.page.route(re.compile("/api/(layout|write_access|job_access|managed|tables|datasets|columns)$"), lambda route: None)
    hold(shut)
    c.edit()
    c.reload()
    c.says(SAVING)
    on = "() => [...document.querySelectorAll('.app .loading, .app .layout-checking')].filter(el => el.offsetParent).length"
    assert c.page.evaluate(on) == 0
    give_up()
    c.says(CHECK_IT["setup"])
    c.page.wait_for_function(f"() => ({on})() > 3")  # asked now, and not answered


@pytest.mark.parametrize("size", [(720, 450), (390, 800)])
@pytest.mark.parametrize("screen", ("events", "setup"))
def test_the_long_message_stays_inside_a_small_window(changed, hold, shut, screen, size):
    c = changed(screen)
    c.page.set_viewport_size({"width": size[0], "height": size[1]})
    c.page.emulate_media(reduced_motion="reduce")
    hold(shut)
    c.edit()
    c.reload()
    c.says(SAVING)
    c.says(STILL)
    box = c.page.evaluate("""() => { const el = document.getElementById("status"), r = el.getBoundingClientRect();
      const mark = getComputedStyle(el, "::before");
      return {left: r.left, right: r.right, top: r.top, bottom: r.bottom, cut: el.scrollWidth > el.clientWidth,
              mark: [parseFloat(mark.width), parseFloat(mark.height)], turn: mark.animationDuration,
              rail: document.querySelector(".rail").getBoundingClientRect().right}; }""")
    assert box["rail"] <= box["left"] and box["right"] <= size[0] and box["top"] >= 0 and box["bottom"] <= size[1] and not box["cut"]
    assert box["mark"][0] == box["mark"][1] > 0 and box["turn"] == "1.2s", box
