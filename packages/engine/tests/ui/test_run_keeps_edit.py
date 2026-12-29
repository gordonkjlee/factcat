"""An edit made after Run is pressed stays, however late the Run request or its save lands.

Requests are held until the test opens them, so the order is fixed, not raced.

Mutations that must fail:
- a run writes the form of a page that keeps its own (``PAGE_KEY`` not asked in ``_page_keeps``)
  -> test_a_late_run_does_not_undo_an_edit, test_a_late_events_run_does_not_put_setup_back
- Run does not keep the form it runs (``check`` out of the strip's ``run``)
  -> test_run_keeps_its_form_without_waiting_for_a_timer
- Run judges a form nobody edited (``unkept`` out of the strip's ``run``)
  -> test_a_run_in_a_tab_left_behind_answers_and_writes_nothing
- the estimate not cancelled before the Compare menu is waited for, or again after it, or one
  waiting for the menu not dropped -> test_no_estimate_starts_beside_a_run_that_waits_for_the_compare_menu
- a large form is not sent again without keepalive (the retry out of ``keep``)
  -> test_run_keeps_a_form_too_large_to_send_with_keepalive
- Run's save does not wait for a Save on its way (``saving`` out of ``run``)
  -> test_run_after_a_save_still_on_its_way_says_nothing_untrue
- a refused Run does not put the estimate back -> test_a_run_refused_for_its_form_still_updates_the_estimate
"""

from __future__ import annotations

import pytest
from starlette.requests import Request

from factcat_app import config, reports
from factcat_app.config import load, save

from .combo import pick
from .test_reload_keeps_edit import KEPT, PICK, SCREENS, _open, _ready, _reload, _shows
from .test_report_layout import _Fake
from .test_reports import _wait_state

pytestmark = pytest.mark.ui
pytest.importorskip("playwright.sync_api")

FIRST, EDIT = "signup_completed", "workspace_created"


@pytest.fixture(autouse=True)
def at_query(monkeypatch):
    """The file as each query found it: what the run itself had written by then."""
    found = []

    def connect(kind, **kw):
        fake = _Fake(kind)
        run = fake.run

        def seen(sql, dry_run=False, **kw):
            if not dry_run:
                found.append(load())
            return run(sql, dry_run=dry_run, **kw)

        fake.run = seen
        return fake

    monkeypatch.setattr("factcat_app.main.connect", connect)
    return found


@pytest.fixture()
def hold(monkeypatch, shut):
    """``hold(path)``: requests whose path ends so wait for ``shut``, before the app acts on them.
    Answers with the ones that have arrived."""
    real, held = Request.json, {}

    async def json(self):
        body = await real(self)
        for path, arrived in held.items():
            if self.url.path.endswith(path):
                arrived.append(1)
                await shut()
        return body

    monkeypatch.setattr(Request, "json", json)
    return lambda path: held.setdefault(path, [])


def _until(page, done, what):
    for _ in range(500):
        if done():
            return
        page.wait_for_timeout(20)
    raise AssertionError(what)


def _answer(page, do):
    with page.expect_response(lambda r: r.url.endswith("/run")) as got:
        do()
    page.wait_for_function("() => document.getElementById('run').textContent === 'Run'")
    return got.value.json()


def _no_timers(page):
    """The page's own waits before it saves or prices never end, so only what Run does is seen."""
    page.evaluate("""() => { window.__later = window.setTimeout;
      window.setTimeout = (fn, ms, ...rest) => ms === 400 || ms === 450 ? 0 : window.__later(fn, ms, ...rest); }""")


@pytest.mark.parametrize("reloaded", [False, True], ids=["same-page", "reloaded"])
@pytest.mark.parametrize("screen", SCREENS)
def test_a_late_run_does_not_undo_an_edit(new_page, base_url, hold, shut, at_query, screen, reloaded):
    s = _open(new_page, base_url, screen, pane_volume_open=False)  # that pane has a query of its own
    page, sel, run = s.page, PICK[screen], hold("/run")
    page.click("#run")
    _until(page, lambda: run, "the run never arrived")
    if reloaded:
        _reload(page)
        _ready(page)
    pick(page, sel, EDIT)
    _until(page, lambda: KEPT[screen](load()) == EDIT, "the edit was never kept")
    if reloaded:
        shut.open()
        _until(page, lambda: at_query, "the run never reached the warehouse")
    else:
        assert _answer(page, shut.open)["ok"]
    # Read as the query starts: on Events the page's save after an answer can put the edit back.
    assert KEPT[screen](at_query[0]) == EDIT and KEPT[screen](load()) == EDIT
    _reload(page)
    _shows(page, sel, EDIT)
    assert s.errors == []


def test_a_late_events_run_does_not_put_setup_back(new_page, base_url, hold, shut):
    s = _open(new_page, base_url, "events")
    run = hold("/run")
    s.page.click("#run")
    _until(s.page, lambda: run, "the run never arrived")
    save({"table": "proj-a.analytics.events_v2"})
    assert _answer(s.page, shut.open)["ok"]
    assert load()["table"] == "proj-a.analytics.events_v2"


@pytest.mark.parametrize("screen", SCREENS)
def test_run_keeps_its_form_without_waiting_for_a_timer(new_page, base_url, screen):
    """And the edit back to what was there before it is an edit too."""
    s = _open(new_page, base_url, screen)
    page, sel = s.page, PICK[screen]
    _no_timers(page)
    pick(page, sel, EDIT)
    assert _answer(page, lambda: page.click("#run"))["ok"]
    _until(page, lambda: KEPT[screen](load()) == EDIT, "Run did not keep its form")
    page.wait_for_load_state("networkidle")
    page.evaluate("window.setTimeout = window.__later")
    pick(page, sel, FIRST)
    _until(page, lambda: KEPT[screen](load()) == FIRST, "the edit back was not kept")
    assert s.errors == []


@pytest.mark.parametrize("screen", SCREENS)
def test_a_run_answers_while_its_save_is_still_on_the_way(new_page, base_url, hold, shut, screen):
    s = _open(new_page, base_url, screen)
    page, sel = s.page, PICK[screen]
    hold(f"/{screen}/save")
    pick(page, sel, EDIT)
    data = _answer(page, lambda: page.click("#run"))
    assert data["ok"] and EDIT in data["sql"]
    assert KEPT[screen](load()) == FIRST
    # Left now, the form goes to the page that replaces it.
    _reload(page)
    shut.open()
    _shows(page, sel, EDIT)
    _ready(page)
    assert KEPT[screen](load()) == EDIT and s.errors == []


def test_run_keeps_a_form_too_large_to_send_with_keepalive(new_page, base_url):
    steps = [{"mode": "event", "event": FIRST, "filters": [], "sql": "", "label": ""},
             {"mode": "sql", "event": "", "filters": [], "sql": "plan <> '" + "x" * 70_000 + "'", "label": ""}]
    s = _open(new_page, base_url, "funnel", funnel_steps=steps)
    page = s.page
    _no_timers(page)
    pick(page, PICK["funnel"], EDIT)
    assert _answer(page, lambda: page.click("#run"))["ok"]
    _until(page, lambda: KEPT["funnel"](load()) == EDIT, "Run did not keep its form")
    assert s.errors == []


def test_run_after_a_save_still_on_its_way_says_nothing_untrue(new_page, base_url, hold, shut):
    s = _open(new_page, base_url, "funnel")
    page, kept = s.page, hold("/api/reports/save")
    page.fill("#report-name", "Mine")
    page.click("#report-save")
    _until(page, lambda: kept, "Save never arrived")
    _no_timers(page)
    pick(page, PICK["funnel"], EDIT)
    assert _answer(page, lambda: page.click("#run"))["ok"]
    page.wait_for_timeout(300)
    assert [x for x in s.saves if KEPT["funnel"](x) == EDIT] == []
    shut.open()
    _until(page, lambda: KEPT["funnel"](load()) == EDIT, "Run did not keep its form")
    _wait_state(page, "Unsaved changes")
    assert reports.MOVED_ON not in page.text_content("#status") and s.errors == []


@pytest.mark.parametrize("edited", [False, True], ids=["unedited", "edited"])
@pytest.mark.parametrize("screen", SCREENS)
def test_a_run_in_a_tab_left_behind_answers_and_writes_nothing(new_page, base_url, screen, edited):
    s = _open(new_page, base_url, screen)
    page = s.page
    page.fill("#report-name", "Mine")
    page.click("#report-save")
    _wait_state(page, "Saved ")
    theirs = {**load(), "event_value": "invoice_paid", "series": [{"event": "invoice_paid"}],
              "funnel_window_days": 14, "retention_n_periods": 9}
    other = reports.save_current(screen, theirs, "Elsewhere", as_new=True)
    before = {key: load()[key] for key in config.REPORT_KEYS[screen]}
    if edited:
        pick(page, PICK[screen], EDIT)
    data = _answer(page, lambda: page.click("#run"))
    assert data["ok"] and (EDIT if edited else FIRST) in data["sql"]
    page.wait_for_timeout(900)
    assert {key: load()[key] for key in config.REPORT_KEYS[screen]} == before
    assert load()[config.OPEN_REPORT_KEYS[screen]] == other["id"]
    # The strip is still about the report this tab shows.
    assert page.input_value("#report-name") == "Mine"
    if edited:
        page.locator("#status").wait_for()
        assert page.inner_text("#status") == reports.MOVED_ON
    assert s.errors == []


@pytest.mark.parametrize("screen", SCREENS)
def test_a_run_answers_when_the_file_cannot_be_written(new_page, base_url, monkeypatch, screen):
    s = _open(new_page, base_url, screen)
    page = s.page

    def refuse(path, text):
        raise config.refused(path, PermissionError(13, "Access is denied"))

    monkeypatch.setattr(config, "swap_file", refuse)
    pick(page, PICK[screen], EDIT)
    data = _answer(page, lambda: page.click("#run"))
    assert data["ok"] and EDIT in data["sql"]
    page.wait_for_function("() => document.querySelector('#status.fail')")
    page.locator("#status").wait_for()
    assert "Access is denied" in page.inner_text("#status")
    assert KEPT[screen](load()) == FIRST and s.errors == []


# --- the estimate beside Run, on Events -------------------------------------------


@pytest.mark.parametrize("when", ["before-its-wait-ends", "waiting-for-the-menu", "menu-changes-the-form"])
def test_no_estimate_starts_beside_a_run_that_waits_for_the_compare_menu(new_page, base_url, when):
    s = _open(new_page, base_url, "events", compare="offset", compare_n=52, compare_unit="week")
    page, menu, sent, runs = s.page, [], [], []
    page.on("request", lambda r: sent.append(r.url.rsplit("/", 1)[1])
            if r.url.endswith(("/estimate", "/run")) else None)
    page.route("**/api/compare_options", lambda r: menu.append(r))
    page.route("**/api/run", lambda r: runs.append(r))
    if when == "menu-changes-the-form":
        page.select_option("#grain", "month")  # a year earlier is now 12 months, not 52 weeks
    else:
        page.select_option("#range_choice", "last:90:day")
    _until(page, lambda: menu, "the menu was not asked")
    if when == "waiting-for-the-menu":
        page.wait_for_timeout(700)
    page.click("#run")
    page.wait_for_timeout(700)
    assert sent == []
    for one in menu:
        one.continue_()
    _until(page, lambda: runs, "the run was never sent")
    page.wait_for_timeout(700)
    assert sent == ["run"]
    runs[0].continue_()
    page.wait_for_function("() => document.getElementById('run').textContent === 'Run'")
    _until(page, lambda: sent == ["run", "estimate"], "the changed form was never priced")
    assert s.errors == []


def test_a_run_refused_for_its_form_still_updates_the_estimate(new_page, base_url):
    s = _open(new_page, base_url, "events")
    page = s.page
    page.wait_for_function("() => /GB/.test(document.getElementById('run-estimate').textContent)")
    page.click("#add-event")
    page.click("#run")
    page.wait_for_function("() => !document.getElementById('error').hidden")
    page.wait_for_function("() => document.getElementById('run-estimate-wrap').hidden")
    assert page.text_content("#sql") == "SQL updates as you change the form."
    assert s.errors == []
