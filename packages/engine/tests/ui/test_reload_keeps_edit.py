"""An edit reloaded at once is still there, on every report screen, however slow the save is.

The page saves shortly after an edit and again as it goes, but the reload has already fetched
its page by then. Saves here are held up inside the app, so the order is fixed, not raced.

Mutations that must fail:
- the leaving page hands nothing over (``sessionStorage.setItem`` out of ``fcHandOver`` in reports.js)
  -> test_an_edit_reloaded_at_once_shows_and_the_next_edit_keeps_it
- the reloaded page can be used before the edit is in (``inert`` never set)
  -> test_the_page_waits_for_the_edit_before_it_can_be_used
- a save from the page that left lands after its replacement's (``_latest`` not asked in
  ``keep_working_copy``) -> test_a_late_save_from_the_page_that_left_changes_nothing
- the reload never sends what it was handed (``putBack`` out of ``fcReportStrip``) -> the first four
- an edit handed over is put back on a page opened later, or after Revert
  -> test_an_edit_is_not_handed_to_a_page_opened_later, test_revert_straight_after_an_edit_stays_reverted
"""

from __future__ import annotations

import asyncio
import re
import time
import pytest
from fastapi.responses import HTMLResponse

import factcat_app.main as app_main
from factcat_app import reports
from factcat_app.config import load, save

from .combo import pick
from .test_report_layout import MAPPING, Screen, _Fake
from .test_reports import _settle, _wait_state

pytestmark = pytest.mark.ui
pytest.importorskip("playwright.sync_api")

SCREENS = ("events", "funnel", "retention")
EVENTS = {
    "event_value": "signup_completed",
    "range_mode": "last_n", "range_n": 14, "range_unit": "day", "include_current": False,
}
# The list the edit is picked in, and where the file keeps it.
PICK = {"events": ".event-card .event-card-name", "funnel": ".step:first-child .step-event", "retention": "#card-start .card-pick"}
KEPT = {
    "events": lambda c: (c.get("series") or [{}])[0].get("event") or c.get("event_value"),
    "funnel": lambda c: (c.get("funnel_steps") or [{}])[0].get("event"),
    "retention": lambda c: (c.get("retention_start") or {}).get("event"),
}


@pytest.fixture(autouse=True)
def fake_warehouse(monkeypatch):
    monkeypatch.setattr("factcat_app.main.connect", lambda kind, **kw: _Fake(kind))


@pytest.fixture()
def hold(monkeypatch):
    """``hold(seconds, ...)``: each next save waits that long inside the app before it is written.
    ``hold(shut)``: every save from here on waits for that."""
    waits: list = []
    real = app_main._reports_call

    async def slow(request, action):
        if request.url.path.endswith("/save") and waits:
            await (waits[0]() if callable(waits[0]) else asyncio.sleep(waits.pop(0)))
        return await real(request, action)

    monkeypatch.setattr(app_main, "_reports_call", slow)
    return lambda *seconds: waits.extend(seconds)


def _open(new_page, base_url, screen, **extra):
    s = Screen(new_page, base_url, screen, **{**(EVENTS if screen == "events" else {}), **extra})
    _settle(s.page)
    return s


def _no_answer(monkeypatch) -> list[bool]:
    """A page's own saves get no usable answer until the returned flag is cleared."""
    real, down = app_main._reports_call, [True]

    async def broken(request, action):
        if down[0] and request.url.path.endswith("/save") and "/reports/" not in request.url.path:
            return HTMLResponse("gone", status_code=502)
        return await real(request, action)

    monkeypatch.setattr(app_main, "_reports_call", broken)
    return down


def _include_today(page):
    page.locator("#include_current").click()


def _ready(page):
    """The page a person can use: loaded, and not still putting an edit back."""
    page.wait_for_load_state("load")
    page.wait_for_function("() => document.readyState === 'complete' && !document.querySelector('.app').inert")


def _reload(page):
    page.reload(wait_until="commit")


def _shows(page, sel, name):
    page.wait_for_function(
        "([sel, name]) => { const el = document.querySelector(sel); return el && el.value === name; }",
        arg=[sel, name], timeout=8000)


@pytest.mark.parametrize("after_ms", (0, 150, 500))
@pytest.mark.parametrize("screen", SCREENS)
def test_an_edit_reloaded_at_once_shows_and_the_next_edit_keeps_it(new_page, base_url, hold, screen, after_ms):
    s = _open(new_page, base_url, screen)
    page, sel = s.page, PICK[screen]
    assert page.locator(sel).first.input_value() == "signup_completed"
    hold(0.6, 0.6, 0.6)
    pick(page, sel, "workspace_created")
    page.wait_for_timeout(after_ms)
    _reload(page)
    _shows(page, sel, "workspace_created")
    _ready(page)
    _include_today(page)
    page.wait_for_timeout(1500)
    assert KEPT[screen](load()) == "workspace_created"
    page.reload()
    assert page.locator(sel).first.input_value() == "workspace_created" and s.errors == []


@pytest.mark.parametrize("screen", SCREENS)
def test_the_page_waits_for_the_edit_before_it_can_be_used(new_page, base_url, hold, shut, screen):
    s = _open(new_page, base_url, screen)
    page = s.page
    hold(shut)
    pick(page, PICK[screen], "workspace_created")
    _reload(page)
    page.wait_for_load_state("load")
    assert page.evaluate("document.querySelector('.app').inert") is True
    assert page.locator(PICK[screen]).first.input_value() == "signup_completed"
    # A click on the page before it holds the edit does nothing, so it cannot save the old event.
    before = page.is_checked("#include_current")
    box = page.locator("#include_current").bounding_box()
    page.mouse.click(box["x"] + 4, box["y"] + 4)
    assert page.is_checked("#include_current") is before
    # Reloading again while it waits loses nothing either.
    _reload(page)
    shut.open()
    _shows(page, PICK[screen], "workspace_created")
    _ready(page)
    assert KEPT[screen](load()) == "workspace_created" and s.errors == []


def test_a_save_already_on_its_way_at_the_reload_is_not_lost(new_page, base_url, hold):
    s = _open(new_page, base_url, "funnel")
    page = s.page
    hold(2.0)
    with page.expect_request("**/api/funnel/save"):
        pick(page, PICK["funnel"], "workspace_created")
    _reload(page)
    _shows(page, PICK["funnel"], "workspace_created")


@pytest.mark.parametrize("screen", SCREENS)
def test_a_save_answered_while_the_reload_is_on_its_way_shows_too(new_page, base_url, monkeypatch, screen):
    """The page is read, then the save lands and is answered, then the page arrives.

    Mutation: ``flush`` hands over nothing for a form that was kept (``keptAt``) -> red."""
    s = _open(new_page, base_url, screen)
    page, sel = s.page, PICK[screen]
    real, slow = app_main._page, [True]

    def late(*args, **kwargs):
        answer = real(*args, **kwargs)
        if slow:
            slow.clear()
            time.sleep(1.5)
        return answer

    monkeypatch.setattr(app_main, "_page", late)
    s.saves.clear()
    pick(page, sel, "workspace_created")
    _reload(page)
    _shows(page, sel, "workspace_created")
    _ready(page)
    assert KEPT[screen](load()) == "workspace_created" and s.errors == []


@pytest.mark.parametrize("act", ("revert", "new"))
def test_a_save_on_its_way_does_not_undo_revert_or_new(new_page, base_url, hold, act):
    """Mutation: Revert or New does not call ``finish_page`` -> red."""
    s = _open(new_page, base_url, "funnel")
    page, sel = s.page, PICK["funnel"]
    if act == "revert":
        page.click("#report-save")
        _wait_state(page, "Saved ")
        page.fill("#window_days", "14")
        _wait_state(page, "Unsaved changes")
    hold(3.0)
    with page.expect_request("**/api/funnel/save"):
        pick(page, sel, "workspace_created")
    page.click("#report-menu-btn")
    with page.expect_navigation():
        page.click(f'#report-menu [data-action="{act}"]')
        if act == "new":
            page.get_by_role("button", name=re.compile("without", re.I)).click()
    page.wait_for_timeout(4000)
    assert KEPT["funnel"](load()) != "workspace_created"


def test_a_refused_pages_late_save_does_not_undo_the_next_edit(new_page, base_url, monkeypatch):
    """Mutation: ``page_before`` not posted -> red."""
    s = _open(new_page, base_url, "funnel")
    page, sel = s.page, PICK["funnel"]
    real, left = app_main._reports_call, []

    async def odd(request, action):
        if request.url.path.endswith("/funnel/save"):
            body = await request.json()
            left[:] = left or [body[reports.PAGE_KEY]]
            if body.get(reports.PAGE_LEFT_KEY):  # its form from the reloaded page: refused
                return HTMLResponse("gone", status_code=502)
            if body[reports.PAGE_KEY] == left[0]:  # the leaving page's own saves: late
                await asyncio.sleep(4)
        return await real(request, action)

    monkeypatch.setattr(app_main, "_reports_call", odd)
    pick(page, sel, "workspace_created")
    _reload(page)
    page.wait_for_function("() => document.querySelector('#status.fail')")
    pick(page, sel, "invoice_paid")
    page.wait_for_timeout(1000)
    assert KEPT["funnel"](load()) == "invoice_paid"
    page.wait_for_timeout(4000)
    assert KEPT["funnel"](load()) == "invoice_paid"


def test_a_late_save_from_the_page_that_left_changes_nothing(new_page, base_url, hold):
    s = _open(new_page, base_url, "funnel")
    page, sel = s.page, PICK["funnel"]
    # The leaving page's save is held for longer than everything the reloaded page does.
    hold(3.5)
    pick(page, sel, "workspace_created")
    _reload(page)
    _shows(page, sel, "workspace_created")
    _ready(page)
    pick(page, sel, "invoice_paid")
    page.wait_for_timeout(1000)
    assert KEPT["funnel"](load()) == "invoice_paid"
    page.wait_for_timeout(3000)
    assert KEPT["funnel"](load()) == "invoice_paid"


def test_the_same_address_opened_again_keeps_the_edit_too(new_page, base_url, hold):
    """Enter in the address bar: not a reload to the browser. Mutation: the ``timeOrigin`` rule dropped -> red."""
    s = _open(new_page, base_url, "funnel")
    page, sel = s.page, PICK["funnel"]
    hold(0.6)
    pick(page, sel, "workspace_created")
    page.goto(s.url, wait_until="commit")
    _shows(page, sel, "workspace_created")
    _ready(page)
    assert KEPT["funnel"](load()) == "workspace_created" and s.errors == []


def test_an_edit_is_not_handed_to_a_page_opened_later(new_page, base_url, hold):
    s = _open(new_page, base_url, "funnel")
    page, sel = s.page, PICK["funnel"]
    # Held, so the edit is still not known to be kept when the page goes, however slow Setup is.
    hold(4.0, 4.0)
    pick(page, sel, "workspace_created")
    page.goto(f"{base_url}/setup")
    assert page.evaluate("sessionStorage.getItem('fcLeftForm')")
    page.wait_for_timeout(4500)
    # Changed elsewhere since: coming back shows that, and a reload does not undo it.
    steps = load()["funnel_steps"]
    save({"funnel_steps": [{**steps[0], "event": "invoice_paid"}, steps[1]]})
    page.goto(s.url)
    for _ in range(2):
        page.wait_for_timeout(1000)
        assert page.locator(sel).first.input_value() == "invoice_paid"
        assert KEPT["funnel"](load()) == "invoice_paid"
        page.reload()


def test_revert_straight_after_an_edit_stays_reverted(new_page, base_url, monkeypatch):
    real = app_main._reports_call

    async def slow_answer(request, action):
        answer = await real(request, action)
        if request.url.path.endswith("/revert"):
            await asyncio.sleep(0.8)
        return answer

    monkeypatch.setattr(app_main, "_reports_call", slow_answer)
    s = _open(new_page, base_url, "funnel")
    page, sel = s.page, PICK["funnel"]
    page.click("#report-save")
    _wait_state(page, "Saved ")
    pick(page, sel, "invoice_paid")
    _wait_state(page, "Unsaved changes")
    pick(page, sel, "workspace_created")
    page.evaluate("document.querySelector('#report-menu [data-action=\"revert\"]').click()")
    page.wait_for_timeout(2500)
    assert page.locator(sel).first.input_value() == "signup_completed"
    assert KEPT["funnel"](load()) == "signup_completed"


def test_a_refused_edit_is_said_and_leaves_what_is_kept(new_page, base_url, monkeypatch, hold, shut):
    s = _open(new_page, base_url, "funnel")
    page, sel = s.page, PICK["funnel"]

    def refuse(data, undo=None):
        raise reports.ReportsWriteError("The file is read-only.")

    monkeypatch.setattr(reports, "_save_mapping", refuse)
    # A refusal the leaving page has already shown is not said again.
    hold(shut)
    pick(page, sel, "workspace_created")
    _reload(page)
    shut.open()
    page.wait_for_function("() => document.querySelector('#status.fail')")
    page.locator("#status").wait_for()  # it fades in: no text until then
    assert page.inner_text("#status") == "The file is read-only."
    _ready(page)
    assert page.locator(sel).first.input_value() == "signup_completed" == KEPT["funnel"](load())
    # The file takes writes again: the page saves as before.
    monkeypatch.undo()
    monkeypatch.setattr("factcat_app.main.connect", lambda kind, **kw: _Fake(kind))
    pick(page, sel, "invoice_paid")
    page.wait_for_timeout(1000)
    assert KEPT["funnel"](load()) == "invoice_paid" and s.errors == []


def test_an_edit_does_not_go_onto_a_report_another_tab_opened(new_page, base_url, hold, shut):
    s = _open(new_page, base_url, "funnel")
    page, sel = s.page, PICK["funnel"]
    page.click("#report-save")
    _wait_state(page, "Saved ")
    hold(shut)
    pick(page, sel, "workspace_created")
    other = reports.save_current("funnel", {**MAPPING, "funnel_window_days": 14}, "Elsewhere", as_new=True)
    _reload(page)
    shut.open()
    page.wait_for_function("() => document.querySelector('#status.fail')")
    page.locator("#status").wait_for()  # it fades in: no text until then
    assert page.inner_text("#status") == \
        "Another tab opened a different report here, so your last change was not kept."
    assert load()["open_report_funnel"] == other["id"] and KEPT["funnel"](load()) == "signup_completed"


def test_typing_a_number_is_kept_through_a_reload_and_not_saved_on_every_key(new_page, base_url, hold):
    s = _open(new_page, base_url, "funnel")
    page = s.page
    # On a slow machine the keys can be far enough apart for a save between them, so what is
    # checked is how long after the last key a save goes, not that there is none.
    page.evaluate("""() => { window.__waited = [];
      let typed = 0;
      document.addEventListener("input", () => { typed = performance.now(); }, true);
      const send = window.fetch;
      window.fetch = (...args) => {
        if (String(args[0]).endsWith("/funnel/save")) window.__waited.push(Math.round(performance.now() - typed));
        return send(...args);
      }; }""")
    page.click("#window_days", click_count=3)
    page.keyboard.type("125", delay=60)
    assert [ms for ms in page.evaluate("window.__waited") if ms < 390] == []
    hold(0.6)
    _reload(page)
    _shows(page, "#window_days", "125")


def test_a_change_put_back_while_the_first_is_being_saved_is_what_is_kept(new_page, base_url, hold):
    """Mutation: ``sending`` ignored in ``check`` or ``unkept`` -> red."""
    s = _open(new_page, base_url, "funnel")
    page, sel = s.page, PICK["funnel"]
    for reload in (False, True):
        hold(1.5)
        with page.expect_request("**/api/funnel/save"):
            pick(page, sel, "workspace_created")
        pick(page, sel, "signup_completed")
        if reload:
            _reload(page)
            page.wait_for_load_state("load")
        page.wait_for_timeout(2500)
        assert KEPT["funnel"](load()) == "signup_completed", reload
        page.reload()
        page.wait_for_load_state("load")
        assert page.locator(sel).first.input_value() == "signup_completed" == KEPT["funnel"](load()), reload
        _settle(page)


def test_a_late_save_does_not_undo_an_edit_made_after_cancelling_new(new_page, base_url, hold):
    """Mutation: ``renew`` does not say which page it follows -> red."""
    s = _open(new_page, base_url, "funnel")
    page, sel = s.page, PICK["funnel"]
    hold(4.0)
    with page.expect_request("**/api/funnel/save"):
        pick(page, sel, "workspace_created")
    page.click("#report-menu-btn")
    page.click('#report-menu [data-action="new"]')
    page.get_by_role("button", name="Cancel").click()
    pick(page, sel, "invoice_paid")
    page.wait_for_timeout(5000)
    assert KEPT["funnel"](load()) == "invoice_paid" and s.errors == []


def test_a_revert_that_failed_leaves_a_page_that_still_saves(new_page, base_url, monkeypatch):
    """Done by the server, but the answer was lost. Mutation: no ``renew`` in ``carryOn`` -> red."""
    s = _open(new_page, base_url, "funnel")
    page, sel = s.page, PICK["funnel"]
    page.click("#report-save")
    _wait_state(page, "Saved ")
    pick(page, sel, "workspace_created")
    _wait_state(page, "Unsaved changes")
    real = app_main._reports_call

    async def lost(request, action):
        answer = await real(request, action)
        return HTMLResponse("gone", status_code=502) if request.url.path.endswith("/revert") else answer

    monkeypatch.setattr(app_main, "_reports_call", lost)
    page.click("#report-menu-btn")
    page.click('#report-menu [data-action="revert"]')
    page.wait_for_function("() => document.querySelector('#status.fail')")
    pick(page, sel, "invoice_paid")
    page.wait_for_timeout(1200)
    assert KEPT["funnel"](load()) == "invoice_paid"


def test_an_answer_that_comes_late_is_not_taken_for_what_is_kept(new_page, base_url, hold):
    """One, back to the other, then the first again. Mutation: ``keptOrder`` ignored -> red."""
    s = _open(new_page, base_url, "funnel")
    page, sel = s.page, PICK["funnel"]
    hold(2.0)
    for name in ("workspace_created", "signup_completed"):
        with page.expect_request("**/api/funnel/save"):
            pick(page, sel, name)
    page.wait_for_timeout(2500)
    pick(page, sel, "workspace_created")
    page.wait_for_timeout(1200)
    assert KEPT["funnel"](load()) == "workspace_created"


def test_a_page_brought_back_whole_keeps_saving(new_page, base_url):
    """The event stands in for the browser's page cache, which the test browser does not use.

    Mutation: ``pageshow`` leaves ``outdated`` or the page's id as they were -> red."""
    s = _open(new_page, base_url, "funnel")
    page, sel = s.page, PICK["funnel"]
    back = "window.dispatchEvent(new PageTransitionEvent('pageshow', {persisted: true}))"
    with page.expect_request("**/api/funnel/save") as sent:
        pick(page, sel, "workspace_created")
    page.wait_for_timeout(800)
    # A later page put this one's form back, which ended its saves.
    reports.finish_page({reports.PAGE_KEY: sent.value.post_data_json[reports.PAGE_KEY]})
    page.evaluate(back)
    pick(page, sel, "invoice_paid")
    page.wait_for_timeout(1200)
    assert KEPT["funnel"](load()) == "invoice_paid"
    # New was pressed on it before it was left.
    page.route("**/funnel", lambda route: route.fulfill(status=204))
    page.click("#report-menu-btn")
    page.click('#report-menu [data-action="new"]')
    page.get_by_role("button", name=re.compile("without", re.I)).click()
    page.wait_for_timeout(800)
    page.unroute("**/funnel")
    with page.expect_navigation():
        page.evaluate(back)
    _settle(page)
    pick(page, sel, "workspace_created")
    page.wait_for_timeout(1200)
    assert KEPT["funnel"](load()) == "workspace_created"


def test_an_unanswered_edit_does_not_follow_a_deleted_report(new_page, base_url, monkeypatch):
    """Mutation: Delete does not drop the form handed over -> red."""
    s = _open(new_page, base_url, "funnel")
    page = s.page
    page.click("#report-save")
    _wait_state(page, "Saved ")
    down = _no_answer(monkeypatch)
    pick(page, PICK["funnel"], "workspace_created")
    _reload(page)
    page.wait_for_function("() => document.querySelector('#status.fail')")
    down[0] = False
    page.click("#report-menu-btn")
    page.click('#report-menu [data-action="delete"]')
    page.wait_for_function("() => document.querySelector('#status').textContent.startsWith('Deleted')")
    page.reload()
    _settle(page)
    assert page.locator("#status.fail").count() == 0


def test_a_first_save_overtaken_by_the_reload_is_not_called_another_tab(new_page, base_url, monkeypatch):
    """Mutation: ``keep_working_copy`` refuses a form it already holds from a page that left -> red."""
    s = _open(new_page, base_url, "funnel")
    page, sel = s.page, PICK["funnel"]
    real = app_main._reports_call

    async def slow_answer(request, action):
        answer = await real(request, action)
        if request.url.path.endswith("/reports/save"):
            await asyncio.sleep(1.5)
        return answer

    monkeypatch.setattr(app_main, "_reports_call", slow_answer)
    pick(page, sel, "workspace_created")
    page.evaluate("document.getElementById('report-save').click()")
    page.wait_for_timeout(200)
    _reload(page)
    _shows(page, sel, "workspace_created")
    _ready(page)
    _settle(page)
    assert page.locator("#status.fail").count() == 0
    assert page.inner_text("#report-state").startswith("Saved ")


def test_after_a_slow_refusal_every_control_saves_again(new_page, base_url, monkeypatch):
    """Mutation: no ``check()`` at the end of a failed ``putBack`` -> red."""
    s = _open(new_page, base_url, "funnel")
    page = s.page
    down = [True]
    real = app_main._reports_call

    async def refuse(request, action):
        if down[0] and request.url.path.endswith("/funnel/save"):
            await asyncio.sleep(1.2)
            return HTMLResponse("gone", status_code=502)
        return await real(request, action)

    monkeypatch.setattr(app_main, "_reports_call", refuse)
    pick(page, PICK["funnel"], "workspace_created")
    _reload(page)
    page.wait_for_function("() => document.querySelector('#status.fail')")
    down[0] = False
    page.wait_for_timeout(300)
    # A change no handler of its own hears: only the strip's own listener can keep it.
    page.evaluate("document.getElementById('window_days').value = '21'; document.body.click()")
    page.wait_for_timeout(1200)
    assert str(load()["funnel_window_days"]) == "21"


def test_a_form_the_page_fills_in_itself_does_not_replace_an_unanswered_edit(new_page, base_url, monkeypatch):
    """Mutation: ``putBack`` checks without first taking the form as it stands -> red."""
    s = _open(new_page, base_url, "funnel")
    page = s.page
    real, down = app_main._reports_call, [True]

    async def broken(request, action):
        if down[0] and request.url.path.endswith("/funnel/save"):
            await asyncio.sleep(1.5)
            down[0] = False
            return HTMLResponse("gone", status_code=502)
        return await real(request, action)

    # The leaving page's own save never arrives, so only the form handed over is left.
    page.route("**/api/funnel/save", lambda route: route.abort())
    pick(page, PICK["funnel"], "workspace_created")
    monkeypatch.setattr(app_main, "_reports_call", broken)
    page.reload(wait_until="commit")
    page.unroute("**/api/funnel/save")
    page.wait_for_load_state("load")
    page.evaluate("document.getElementById('window_days').value = '21'")
    page.wait_for_function("() => document.querySelector('#status.fail')")
    _settle(page)
    _reload(page)
    _shows(page, PICK["funnel"], "workspace_created")


@pytest.mark.parametrize("act", ("revert", "save"))
def test_an_unanswered_edit_does_not_come_back_over_a_revert_or_a_save(new_page, base_url, monkeypatch, act):
    """Mutation: no ``fcDropLeft`` once Revert or Save has worked -> red."""
    s = _open(new_page, base_url, "funnel")
    page, sel = s.page, PICK["funnel"]
    page.click("#report-save")
    _wait_state(page, "Saved ")
    page.fill("#window_days", "14")
    _wait_state(page, "Unsaved changes")
    down = _no_answer(monkeypatch)
    pick(page, sel, "workspace_created")
    _reload(page)
    page.wait_for_function("() => document.querySelector('#status.fail')")
    down[0] = False
    if act == "revert":
        page.click("#report-menu-btn")
        with page.expect_navigation():
            page.click('#report-menu [data-action="revert"]')
    else:
        page.click("#report-save")
        _wait_state(page, "Saved ")
        page.reload()
    page.wait_for_load_state("load")
    _settle(page)
    assert page.locator(sel).first.input_value() == "signup_completed" == KEPT["funnel"](load())
    assert page.input_value("#window_days") == ("7" if act == "revert" else "14")


@pytest.mark.parametrize("screen", SCREENS)
def test_no_answer_to_the_edit_is_said_and_the_next_reload_sends_it(new_page, base_url, monkeypatch, screen):
    s = _open(new_page, base_url, screen)
    page, sel = s.page, PICK[screen]
    down = _no_answer(monkeypatch)
    pick(page, sel, "workspace_created")
    _reload(page)
    page.wait_for_function("() => document.querySelector('#status.fail')")
    page.locator("#status").wait_for()  # it fades in: no text until then
    assert page.inner_text("#status") == \
        "Factcat did not answer, so your last change may not be saved. Reload this page to check."
    _ready(page)
    down[0] = False
    _settle(page)
    _reload(page)
    _shows(page, sel, "workspace_created")
    assert KEPT[screen](load()) == "workspace_created"
