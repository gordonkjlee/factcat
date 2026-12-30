"""What a page reloaded just after a change says while it waits for the save of that change.

The save is held inside the app (``hold(shut)``), so the wait is as long as the test needs.
"Heard" is what the browser gives a screen reader: its accessibility tree, not the HTML.

Mutations that must fail:
- the message area back inside ``.app`` (base.html) -> test_a_page_that_waits_says_so_and_is_heard
- no message, or one before a second has gone (``FC_WAIT_SAYS`` in save.js) -> the same
- the clock not stopped once saved (``fcWaitSaid`` out of ``fcReadAgain``) -> test_a_stopped_reload_says_how_to_go_on
- a page read again starts the clock (``over``) -> test_a_page_that_only_has_to_be_read_again_never_says_saving
- one wait ends the other (``who`` ignored in ``fcBlock``) -> test_the_page_is_usable_only_when_both_waits_have_ended
- the form is sent without ``keepalive``, or a large one not again (``lasting`` in reports.js)
  -> test_leaving_by_the_menu_does_not_cancel_the_save, test_a_form_too_large_for_keepalive_is_still_put_back
- the waiting page not noted for the pages after it (``pageBefore`` set after the send in ``putBack``)
  -> test_an_edit_made_after_leaving_a_waiting_page_is_kept
- noted more than once (``new Set`` out of ``following``) -> test_reloading_a_waiting_page_many_times_forgets_no_page_before_it
- noted for a report another tab opened (``fcSameTurn`` not asked there)
  -> test_a_first_save_pressed_before_another_tab_opened_a_report_still_makes_its_own
- a load stopped half way waits for a page that never comes (``fcReadAgain``) -> test_a_load_stopped_half_way_says_how_to_go_on
- an older failure hides how to go on (``fcFailStays`` left set in ``fcReadAgain``) -> test_an_older_failure_does_not_hide_how_to_go_on
- the refusal already shown is said again (``page_told``) -> test_a_refusal_already_shown_is_not_said_again
- Setup's rings turn before their request goes (``.app[inert]`` in setup.html)
  -> test_setup_shows_no_check_that_has_not_started
"""

from __future__ import annotations

import asyncio
import http.server
import re
import threading
import urllib.request

import pytest
from fastapi.responses import HTMLResponse
from starlette.requests import Request

import factcat_app.main as app_main
from factcat_app import reports, saves
from factcat_app.config import load

from .combo import pick
from .test_reload_keeps_edit import KEPT, PICK, _no_answer, _open, _ready, _shows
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
# With ``soon``, a wait of 12 s is over in 3.
LISTEN = """(() => {
  const real = window.setTimeout;
  window.setTimeout = (run, ms, ...more) => real(run, SOON && ms === 12000 ? 3000 : ms, ...more);
  let since = 0, last = "";
  const look = () => {
    const app = document.querySelector(".app"), el = document.getElementById("status");
    if (app && app.inert && !since) since = performance.now();
    const text = el && !el.hidden && el.classList.contains("show") ? el.firstChild.data : "";
    if (since && text !== last) window.heard(text, performance.now() - since);
    last = text;
    requestAnimationFrame(look);
  };
  look();
})()"""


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


class Changed:
    """A screen with a change made on it, and what it says from its next reload on."""

    def __init__(self, new_page, base_url, monkeypatch, screen, soon=True):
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
        self.page.add_init_script(LISTEN.replace("SOON", "true" if soon else "false"))

    def edit(self):
        if self.screen in REPORTS:
            pick(self.page, self.field, "workspace_created")
        else:
            self.s.edit()

    def reload(self):
        self.page.reload(wait_until="commit")

    def says(self, text, kind=None):
        self.page.wait_for_function(
            "text => { const el = document.getElementById('status'); return el && el.classList.contains('show')"
            " && el.firstChild.data === text; }", arg=text)
        if kind:
            shown = self.page.get_attribute("#status", "class").split()
            assert [k for k in ("saving", "fail") if k in shown] == ([] if kind == "saved" else [kind])

    def shows_change(self):
        _shows(self.page, self.field, "workspace_created" if self.screen in REPORTS else self.s.new)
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
    return lambda screen, soon=True: Changed(new_page, base_url, monkeypatch, screen, soon)


@pytest.mark.parametrize("screen", SCREENS)
def test_a_page_that_waits_says_so_and_is_heard(changed, hold, shut, screen):
    c = changed(screen)
    hold(shut)
    c.edit()
    c.reload()
    for text in (SAVING, STILL):
        c.says(text, "saving")
        c.page.wait_for_timeout(250)  # it fades in
        assert c.blocked() is True
        tree = c.tree()
        assert ("StaticText", text) in tree and "status" in {role for role, _ in tree}
        # The page itself is not given to a screen reader meanwhile, so the message must not be in it.
        assert not {role for role, _ in tree} & {"combobox", "checkbox", "main"}
        assert ("link", "Reports") in tree
    assert [text for text, _ in c.heard] == [SAVING, STILL]
    assert 950 < c.heard[0][1] < 2900 < c.heard[1][1], c.heard
    shut.open()
    c.shows_change()
    c.page.wait_for_timeout(300)
    assert SAVED not in [text for text, _ in c.heard] and c.s.errors == []


def test_the_second_message_comes_after_twelve_seconds(changed, hold, shut):
    """The other tests shorten this wait."""
    c = changed("preferences", soon=False)
    hold(shut)
    c.edit()
    c.reload()
    c.says(SAVING)
    c.page.wait_for_function("t => document.getElementById('status').firstChild.data === t", arg=STILL, timeout=20000)
    assert 11950 < c.heard[1][1] < 14000, c.heard


@pytest.mark.parametrize("screen", SCREENS)
def test_a_normal_reload_says_nothing(changed, screen):
    c = changed(screen)
    c.edit()
    c.reload()
    c.shows_change()
    c.page.wait_for_timeout(1300)
    ours = {SAVING, STILL, SAVED, NO_ANSWER}
    assert not ours & {text for text, _ in c.heard} and c.s.errors == []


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
    stopped, before = _stop_own_reloads(c), len(c.heard)
    shut.open()
    c.says(SAVED, "saved")
    assert stopped and [text for text, _ in c.heard[before:] if text] == [SAVED]
    # Still the old form, so still blocked, but nothing is running any more.
    assert c.blocked() is True and c.page.evaluate("document.documentElement.style.cursor") == ""
    c.page.wait_for_timeout(3500)  # past the second message's time
    assert c.heard[-1][0] == SAVED
    assert ("button", "Reload") in c.tree()
    c.page.unroute(c.url)
    c.page.get_by_role("button", name="Reload", exact=True).click()
    c.shows_change()
    assert c.s.errors == []


@pytest.mark.parametrize("screen", ("funnel", "setup", "preferences"))
def test_a_page_that_only_has_to_be_read_again_never_says_saving(changed, screen):
    """The save was answered while this page was on its way, so it is saved from the start."""
    c = changed(screen)
    # A page drawn before its first frame is blocked only once it is all there.
    c.page.add_init_script("""(() => { const next = window.requestAnimationFrame;
      window.requestAnimationFrame = (run) => document.readyState === "loading"
        ? document.addEventListener("DOMContentLoaded", () => next(run)) : next(run); })()""")
    loads = []

    def late(route):
        loads.append(1)
        if len(loads) > 1:
            return route.abort("aborted")
        answer = route.fetch()
        c.page.wait_for_timeout(1200)
        route.fulfill(response=answer)

    c.page.route(c.url, late)
    c.edit()
    c.page.wait_for_timeout(50)
    c.reload()
    c.says(SAVED, "saved")
    assert [text for text, _ in c.heard] == [SAVED] and c.blocked() is True and len(loads) == 2


@pytest.mark.parametrize("screen", SETTINGS)
def test_a_settings_save_that_ended_without_a_reason_says_what_to_do(changed, hold, shut, monkeypatch, screen):
    monkeypatch.setattr(saves, "ARRIVE_S", 1.6)
    c = changed(screen)
    hold(shut)
    c.edit()
    c.reload()
    c.says(SAVING, "saving")
    c.says(CHECK_IT[screen], "fail")
    assert c.blocked() is False
    c.page.wait_for_timeout(1500)
    assert c.heard[-1][0] == CHECK_IT[screen], c.heard  # nothing of the wait comes after it


@pytest.mark.parametrize("screen", SCREENS)
def test_no_answer_is_said_and_the_page_can_be_used(changed, monkeypatch, screen):
    c = changed(screen)
    if screen in REPORTS:
        _no_answer(monkeypatch)
    else:
        c.page.route("**/api/settled", lambda route: route.abort())
    c.edit()
    c.reload()
    c.says(NO_ANSWER, "fail")
    assert c.blocked() is False


def test_a_refused_save_is_not_called_saved_when_the_reload_is_stopped(changed, hold, shut, monkeypatch):
    """An earlier change did land, so the page has to be read again; the last one was refused."""
    c = changed("setup")
    monkeypatch.setattr("factcat_app.main.job_access_from_form", lambda form: {
        "status": "denied" if form["project"] == "denied-project" else "ok", "project": form["project"]})
    monkeypatch.setattr("factcat_app.main._JOB_VERDICTS", {})
    c.page.route("**/api/job_access", lambda route: None)
    c.page.evaluate("jobAccess.state = 'ok'")
    arrived = []

    async def in_turn():
        arrived.append(1)
        later = 0.5 * (len(arrived) - 1)
        await shut()
        await asyncio.sleep(later)

    hold(in_turn)
    with c.page.expect_request("**/api/save"):
        c.edit()
    c.page.locator("#project").fill("denied-project")
    c.reload()
    c.page.wait_for_load_state("load")
    stopped = _stop_own_reloads(c)
    shut.open()
    c.page.locator("#status.fail").wait_for()
    text = c.page.locator("#status").inner_text()
    assert text.startswith("Could not save Setup. This login cannot run queries in denied-project.")
    assert stopped and c.blocked() is True and c.page.get_by_role("button", name="Reload", exact=True).is_visible()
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


def test_a_load_stopped_half_way_says_how_to_go_on(new_page, base_url):
    """Esc before all of the page has come: the rest never does, so the page must not wait for it in silence."""
    page = new_page()
    script = urllib.request.urlopen(f"{base_url}/static/save.js").read()
    loads = []

    class Half(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/javascript" if self.path == "/save.js" else "text/html")
            self.end_headers()
            if self.path != "/":
                return self.wfile.write(script if self.path == "/save.js" else b"<p>first")
            loads.append(1)
            self.wfile.write(b'<html data-saves="b:1"><div id="status" hidden></div><div class="app">'
                             b'<script src="/save.js"></script>' + b"x" * 2000)
            self.wfile.flush()
            if len(loads) == 1:
                over.wait(20)

    over = threading.Event()
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Half)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_port}"
        page.goto(url + "/blank")
        page.evaluate("""sessionStorage.setItem("fcLeftSave", JSON.stringify({saves: "b:5"}))""")
        page.goto(url + "/", wait_until="commit")
        page.wait_for_function("() => (document.querySelector('.app') || {}).inert === true")
        assert len(loads) == 1 and page.evaluate("document.readyState") == "loading"
        page.context.new_cdp_session(page).send("Page.stopLoading")
        page.wait_for_function("text => document.getElementById('status').textContent.startsWith(text)", arg=SAVED, timeout=8000)
        assert page.evaluate("document.querySelector('.app').inert") is True and len(loads) == 1
        page.get_by_role("button", name="Reload", exact=True).click()
        for _ in range(60):
            if len(loads) > 1:
                break
            page.wait_for_timeout(50)
        assert len(loads) == 2
    finally:
        over.set()
        server.shutdown()
        server.server_close()


# Every post of a form handed over, and whether it outlives its page.
WATCH_SENDS = """(() => { const send = window.fetch; window.__sent = [];
  window.fetch = (url, init) => {
    if (init && String(init.body).includes('"page_left":true')) window.__sent.push([!!init.keepalive, init.body.length]);
    return send(url, init); }; })()"""


@pytest.mark.parametrize("screen", REPORTS)
def test_leaving_by_the_menu_does_not_cancel_the_save(changed, monkeypatch, hold, shut, screen):
    c = changed(screen)
    c.page.add_init_script(WATCH_SENDS)
    real = app_main._reports_call

    async def only_the_waiting_page(request, action):
        if request.url.path.endswith(f"/{screen}/save") and not (await request.json()).get(reports.PAGE_LEFT_KEY):
            return HTMLResponse("gone", status_code=502)
        return await real(request, action)

    monkeypatch.setattr(app_main, "_reports_call", only_the_waiting_page)
    c.edit()
    hold(shut)
    c.reload()
    c.says(SAVING)
    assert [alive for alive, _ in c.page.evaluate("window.__sent")] == [True]
    c.page.click(".rail a[href='/preferences']")
    c.page.wait_for_url("**/preferences")
    assert KEPT[screen](load()) != "workspace_created"
    shut.open()
    for _ in range(50):
        if KEPT[screen](load()) == "workspace_created":
            break
        c.page.wait_for_timeout(100)
    assert KEPT[screen](load()) == "workspace_created"


# Marks a form handed over in a header, so the test can tell it before the server reads it.
MARK_SENDS = """(() => { const send = window.fetch;
  window.fetch = (url, init) => send(url, init && String(init.body).includes('"page_left":true')
    ? {...init, headers: {...init.headers, "x-handed-over": "1"}} : init); })()"""


class Orders:
    """A changed screen reloaded and left by the menu while it waits, with what the server
    does with the form it sent, and with a Save, decided by the test."""

    def __init__(self, changed, monkeypatch, shut, screen):
        self.c, self.screen, self.shut = changed(screen), screen, shut
        self.hold = lambda path, handed: False
        self.unread, self.held, self.ended = False, 0, 0
        self.c.page.add_init_script(MARK_SENDS)
        self.c.page.reload()
        _ready(self.c.page)
        real = app_main._reports_call

        async def slow(request, action):
            if not self.hold(request.url.path, "x-handed-over" in request.headers):
                return await real(request, action)
            if not self.unread:
                await request.json()
            self.held += 1
            try:
                await shut()
                return await real(request, action)
            finally:
                self.ended += 1

        monkeypatch.setattr(app_main, "_reports_call", slow)

    def until(self, done):
        for _ in range(80):
            if done():
                return
            self.c.page.wait_for_timeout(50)
        raise AssertionError("it did not happen in 4 s")

    def leave_and_come_back(self):
        """What is on its way stays on its way; what the pages from here on send does not wait."""
        page = self.c.page
        page.wait_for_load_state("load")
        assert self.c.blocked() is True
        page.click(".rail a[href='/preferences']")
        page.wait_for_url("**/preferences")
        page.wait_for_load_state("load")
        self.hold = lambda path, handed: False
        page.click(f".rail a[href='/{'' if self.screen == 'events' else self.screen}']")
        page.wait_for_selector("#include_current")
        _ready(page)
        page.wait_for_timeout(600)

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

    def let_go(self):
        held = self.held
        self.shut.open()
        self.until(lambda: self.ended == held)
        self.c.page.wait_for_timeout(300)

    def on_screen(self):
        return self.c.page.locator(self.c.field).first.input_value(), self.c.page.is_checked("#include_current")

    def in_file(self):
        return KEPT[self.screen](load()), self.included()


@pytest.fixture()
def orders(changed, monkeypatch, shut):
    return lambda screen: Orders(changed, monkeypatch, shut, screen)


@pytest.mark.parametrize("unread", (False, True), ids=("read", "unread"))
@pytest.mark.parametrize("slow", ("handed_over", "both"))
@pytest.mark.parametrize("screen", REPORTS)
def test_an_edit_made_after_leaving_a_waiting_page_is_kept(orders, screen, slow, unread):
    """The first change is on its way twice: from the page that was reloaded, and from the one that waits."""
    o = orders(screen)
    o.unread = unread
    o.hold = lambda path, handed: path.endswith(f"/{screen}/save") and (handed or slow == "both")
    o.c.edit()
    o.c.reload()
    o.until(lambda: o.held >= (2 if slow == "both" else 1))
    o.leave_and_come_back()
    to = o.edit_again()
    screen_then = o.on_screen()
    # With both slow the page opened in between never had the first change: what it shows is what is kept.
    assert screen_then == ("workspace_created" if slow == "handed_over" else "signup_completed", to)
    o.let_go()
    assert o.on_screen() == o.in_file() == screen_then
    o.c.page.reload()
    _ready(o.c.page)
    assert o.on_screen() == screen_then and o.c.s.errors == []


@pytest.mark.parametrize("screen", REPORTS)
def test_coming_back_without_an_edit_does_not_drop_the_change_on_its_way(orders, screen):
    o = orders(screen)
    o.hold = lambda path, handed: path.endswith(f"/{screen}/save")
    o.c.edit()
    o.c.reload()
    o.until(lambda: o.held >= 2)
    o.leave_and_come_back()
    o.let_go()
    assert KEPT[screen](load()) == "workspace_created"


@pytest.mark.parametrize("screen", REPORTS)
def test_a_save_pressed_before_the_reload_is_kept_beside_the_later_edit(orders, screen):
    o = orders(screen)
    o.hold = lambda path, handed: path == "/api/reports/save" or handed
    o.c.edit()
    o.c.page.click("#report-save")
    o.until(lambda: o.held == 1)
    o.c.reload()
    o.until(lambda: o.held == 2)
    o.leave_and_come_back()
    o.edit_again()
    then = o.on_screen()
    o.let_go()
    assert o.in_file() == then
    assert len(reports._read()) == 1
    assert KEPT[screen](reports._read()[0]["form"]) == "workspace_created" and o.c.s.errors == []


@pytest.mark.parametrize("screen", REPORTS)
def test_a_first_save_pressed_before_another_tab_opened_a_report_still_makes_its_own(orders, screen):
    o = orders(screen)
    o.hold = lambda path, handed: path == "/api/reports/save" or handed
    o.c.edit()
    o.c.page.click("#report-save")
    o.until(lambda: o.held == 1)
    reports.new_report(screen, force=True)
    o.c.reload()
    o.until(lambda: o.held == 2)
    o.leave_and_come_back()
    o.edit_again()
    o.c.page.click("#report-save")
    o.until(lambda: len(reports._read()) == 1)
    o.let_go()
    assert len(reports._read()) == 2
    assert "workspace_created" in [KEPT[screen](one["form"]) for one in reports._read()]


def test_reloading_a_waiting_page_many_times_forgets_no_page_before_it(orders):
    """The list of pages it follows is short: the same page twice would push out one whose Save is on its way."""
    o = orders("funnel")
    o.hold = lambda path, handed: path == "/api/reports/save" or handed
    o.c.edit()
    o.c.page.click("#report-save")
    o.until(lambda: o.held == 1)
    o.c.reload()
    o.until(lambda: o.held == 2)
    for _ in range(3):
        o.c.reload()
        o.c.page.wait_for_load_state("load")
        assert o.c.blocked() is True
    o.leave_and_come_back()
    pages = o.c.page.evaluate("""() => { window.dispatchEvent(new Event("pagehide"));
      return JSON.parse(sessionStorage.getItem("fcSavingPage:funnel")).pages.split(" "); }""")
    assert len(pages) == 1


def test_a_form_too_large_for_keepalive_is_still_put_back(changed):
    c = changed("funnel")
    c.page.add_init_script(WATCH_SENDS)
    c.edit()
    # As the page leaves, its form is larger than a browser sends with keepalive.
    c.page.evaluate("""() => { const put = sessionStorage.setItem.bind(sessionStorage);
      Storage.prototype.setItem = function (key, value) {
        if (key === "fcLeftForm") { const left = JSON.parse(value); if (left.form) left.form.padding = "x".repeat(70000); value = JSON.stringify(left); }
        return put(key, value); }; }""")
    c.page.route("**/api/funnel/save", lambda route: route.abort())
    c.page.fill("#window_days", "21")
    # The page's own reload would clear the list of sends.
    c.page.route(c.url, lambda route: route.fallback(), times=1)
    c.reload()
    c.page.unroute("**/api/funnel/save")
    c.page.wait_for_function("() => { const el = document.querySelector('#window_days'); return el && el.value === '21'; }")
    assert str(load()["funnel_window_days"]) == "21"


def test_setup_shows_no_check_that_has_not_started(changed, hold, shut, monkeypatch):
    monkeypatch.setattr(saves, "ARRIVE_S", 1.6)
    c = changed("setup")
    c.page.route(re.compile("/api/(layout|write_access|job_access|managed|tables|datasets|columns)$"), lambda route: None)
    hold(shut)
    c.edit()
    c.reload()
    c.says(SAVING)
    on = "() => [...document.querySelectorAll('.app .loading, .app .layout-checking')].filter(el => el.offsetParent).length"
    assert c.page.evaluate(on) == 0
    c.says(CHECK_IT["setup"])
    assert c.page.evaluate(on) > 3  # asked now, and not answered


@pytest.mark.parametrize("size", [(720, 450), (390, 800)])
@pytest.mark.parametrize("screen", ("events", "setup"))
def test_the_long_message_stays_inside_a_small_window(changed, hold, shut, screen, size):
    c = changed(screen)
    c.page.set_viewport_size({"width": size[0], "height": size[1]})
    c.page.emulate_media(reduced_motion="reduce")
    hold(shut)
    c.edit()
    c.reload()
    c.says(STILL)
    box = c.page.evaluate("""() => { const el = document.getElementById("status"), r = el.getBoundingClientRect();
      const mark = getComputedStyle(el, "::before");
      return {left: r.left, right: r.right, top: r.top, bottom: r.bottom, cut: el.scrollWidth > el.clientWidth,
              mark: [parseFloat(mark.width), parseFloat(mark.height)], turn: mark.animationDuration,
              rail: document.querySelector(".rail").getBoundingClientRect().right}; }""")
    assert box["rail"] <= box["left"] and box["right"] <= size[0] and box["top"] >= 0 and box["bottom"] <= size[1] and not box["cut"]
    assert box["mark"][0] == box["mark"][1] > 0 and box["turn"] == "1.2s", box
