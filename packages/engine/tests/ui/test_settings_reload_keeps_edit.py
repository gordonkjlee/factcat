"""A change on Setup or Preferences reloaded at once is still there, however slow the save is.

Saves are held up inside the app, so the order is fixed, not raced.

Mutations that must fail (in save.js unless said):
- nothing is sent as the page goes, or the next page is not told of it -> the first test
- the page's own requests do not wait (``fcBehind`` out of ``post``)
  -> test_a_page_that_waits_asks_the_server_for_nothing_else
- the page can be used while it waits -> test_the_page_cannot_be_used_until_the_change_is_in
  or before it has all arrived (``requestAnimationFrame``) -> test_a_page_still_arriving_cannot_be_used_either
- a save answered while the next page was on its way is not compared
  -> test_a_save_answered_during_the_reload_shows
- the note is removed before a newer page is seen
  -> test_a_second_reload_that_overlaps_the_answer_keeps_the_change
- a save still running is not named (``waiting``)
  -> test_a_save_still_running_is_waited_for_when_the_change_after_it_is_refused
- a note is judged by the server the leaving page came from
  -> test_a_change_on_a_page_older_than_the_server_is_kept
- the message about a refusal is replaced by Setup's own save (``fcFailStays``), or ``leaving`` out of
  setup.html -> test_a_project_not_checked_yet_is_checked_before_it_is_saved
- a save given up on is written after all (``latest`` in saves.py)
  -> test_a_save_that_comes_too_late_is_said_and_changes_nothing
"""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path

import pytest
from starlette.requests import Request

from factcat_app import prefs, saves
from factcat_app.config import load

pytestmark = pytest.mark.ui
pytest.importorskip("playwright.sync_api")

MAPPING = {
    "kind": "bigquery", "project": "synthetic-project", "location": "EU", "dataset": "analytics",
    "table_name": "events", "table": "analytics.events", "entity": "user_id", "event_time": "ts",
    "event_column": "event", "query_row_limit": 1000,
    "columns": [{"name": "user_id", "type": "STRING"}, {"name": "ts", "type": "TIMESTAMP"},
                {"name": "event", "type": "STRING"}],
}
SCREENS = ("preferences", "setup")
SAVES = {"/api/preferences", "/api/save"}


class Settings:
    """One of the two screens, with one field to change and another for the next edit."""

    def __init__(self, new_page, base_url, screen, **mapping):
        Path(os.environ["FACTCAT_CONFIG"]).write_text(json.dumps({**MAPPING, **mapping}), encoding="utf-8")
        self.screen, self.url, self.errors = screen, f"{base_url}/{screen}", []
        self.field = "#week_start" if screen == "preferences" else "#query_row_limit"
        self.old, self.new = ("monday", "sunday") if screen == "preferences" else ("1000", "500")
        self.page = new_page()
        self.page.on("pageerror", lambda e: self.errors.append(str(e)))
        self.open()

    def open(self):
        self.page.goto(self.url)
        self.settle()

    def settle(self):
        """Loaded, usable, and its own first checks and saves done."""
        self.usable()
        self.page.wait_for_load_state("networkidle")
        self.page.wait_for_timeout(500 if self.screen == "setup" else 0)
        self.page.wait_for_load_state("networkidle")

    def usable(self):
        self.page.wait_for_load_state("load")
        self.page.wait_for_function("() => document.readyState === 'complete' && !document.querySelector('.app').inert")

    def edit(self, value=None):
        value = value or self.new
        el = self.page.locator(self.field)
        el.select_option(value) if self.screen == "preferences" else el.fill(value)

    def edit_another(self):
        if self.screen == "preferences":
            self.page.locator("#month_style").select_option("short")
        else:
            self.page.locator("#entity_label_choice").select_option("Account")

    def reload(self):
        self.page.reload(wait_until="commit")

    def shown(self):
        return self.page.locator(self.field).input_value()

    def shows(self, value):
        self.page.wait_for_function(
            "([sel, v]) => { const el = document.querySelector(sel); return el && el.value === v; }",
            arg=[self.field, value], timeout=8000)

    def kept(self):
        return prefs.load()["week_start"] if self.screen == "preferences" else str(load()["query_row_limit"])

    def kept_another(self):
        if self.screen == "preferences":
            return prefs.load()["month_style"] == "short"
        return load()["entity_label"] == "Account"


@pytest.fixture()
def hold(monkeypatch):
    """``hold(seconds, ...)``: each next save of the form waits that long before it is handled.
    ``hold(shut)``: every save from here on waits for that."""
    waits: list = []
    real = Request.json

    async def slow(self):
        body = await real(self)
        if self.url.path in SAVES and waits and set(body) != {"catalog_lists"}:
            await (waits[0]() if callable(waits[0]) else asyncio.sleep(waits.pop(0)))
        return body

    monkeypatch.setattr(Request, "json", slow)
    return lambda *seconds: waits.extend(seconds)


@pytest.mark.parametrize("slow", (0, 0.8))
@pytest.mark.parametrize("after_ms", (0, 150, 500))
@pytest.mark.parametrize("screen", SCREENS)
def test_a_change_reloaded_at_once_shows_and_the_next_one_keeps_it(new_page, base_url, hold, screen, after_ms, slow):
    s = Settings(new_page, base_url, screen)
    hold(*[slow] * 4)
    s.edit()
    s.page.wait_for_timeout(after_ms)
    s.reload()
    s.shows(s.new)
    s.usable()
    s.edit_another()
    s.page.wait_for_timeout(1500 + 1000 * slow)
    assert (s.kept(), s.kept_another()) == (s.new, True)
    s.page.reload()
    assert s.shown() == s.new and s.errors == []


@pytest.mark.parametrize("screen", SCREENS)
def test_the_reload_alone_never_writes_the_old_value_back(new_page, base_url, hold, screen):
    """Setup saves its whole form by itself once its login check answers."""
    s = Settings(new_page, base_url, screen)
    hold(0.3)
    s.edit()
    s.reload()
    s.page.wait_for_timeout(3000)
    assert s.kept() == s.new


@pytest.mark.parametrize("screen", SCREENS)
def test_a_change_left_by_a_link_at_once_is_kept(new_page, base_url, screen):
    s = Settings(new_page, base_url, screen)
    s.edit()
    s.page.locator(".rail a[href='/reports']").click()
    s.page.wait_for_timeout(1000)
    assert s.kept() == s.new


@pytest.mark.parametrize("screen", SCREENS)
def test_the_page_cannot_be_used_until_the_change_is_in(new_page, base_url, hold, shut, screen):
    s = Settings(new_page, base_url, screen)
    hold(shut)
    s.edit()
    s.reload()
    s.page.wait_for_load_state("load")
    assert s.page.evaluate("document.querySelector('.app').inert") is True and s.shown() == s.old
    # A second reload meanwhile waits for the same save, whatever this page's own scripts wanted kept.
    s.page.evaluate("scheduleSave()")
    s.reload()
    s.page.wait_for_load_state("load")
    assert s.page.evaluate("document.querySelector('.app').inert") is True
    shut.open()
    s.shows(s.new)
    s.usable()
    assert s.page.evaluate("document.documentElement.style.cursor") == ""
    assert s.page.evaluate("sessionStorage.length") == 0 and s.kept() == s.new


def test_a_page_that_waits_asks_the_server_for_nothing_else(new_page, base_url, hold, shut):
    """Setup checks the login, the write access and the columns as it loads, and some answers are saved."""
    s = Settings(new_page, base_url, "setup")
    hold(shut)
    s.edit()
    posts = []
    s.page.on("request", lambda r: posts.append(
        (r.url.split("/api/")[1], r.headers.get(saves.HEADER.lower(), "").split(" ")[0])) if r.method == "POST" else None)
    s.reload()
    s.page.wait_for_timeout(1000)
    # The leaving page's own saves are not this page's: one or two, and the browser may not report the last.
    left = s.page.evaluate("JSON.parse(sessionStorage.getItem('fcLeftSave')).page")
    assert [name for name, page in posts if page != left] == ["settled"]
    shut.open()
    s.shows(s.new)


@pytest.fixture()
def restart(monkeypatch):
    """The app started again under an open page: another process, that has seen no save."""
    def run():
        monkeypatch.setattr(saves, "BOOT", "another-process")
        monkeypatch.setattr(saves, "_pages", {})
        monkeypatch.setattr(saves, "_written", 0)
    return run


@pytest.mark.parametrize("after_ms", (0, 500, 1200))
def test_a_change_on_a_page_older_than_the_server_is_kept(new_page, base_url, hold, restart, after_ms):
    s = Settings(new_page, base_url, "preferences")
    restart()
    hold(0.6)
    s.edit()
    s.page.wait_for_timeout(after_ms)
    s.reload()
    s.shows(s.new)
    s.usable()
    s.edit_another()
    s.page.wait_for_timeout(1500)
    assert (s.kept(), s.kept_another()) == (s.new, True)


def test_a_page_whose_server_stopped_after_the_save_is_read_again(new_page, base_url, hold, restart):
    """The old server wrote the save and stopped; the page it drew asks the new one, which knows of none."""
    s = Settings(new_page, base_url, "preferences")
    hold(0.8)
    asked = []

    def by_the_new_server(route):
        if not asked:
            asked.append(1)
            s.page.wait_for_timeout(1500)
            restart()
        route.fallback()

    s.page.route("**/api/settled", by_the_new_server)
    s.edit()
    s.reload()
    s.shows(s.new)
    s.usable()
    s.edit_another()
    s.page.wait_for_timeout(1500)
    assert (s.kept(), s.kept_another()) == (s.new, True)


def test_a_note_about_a_save_an_earlier_server_answered_is_dropped(new_page, base_url, restart):
    s = Settings(new_page, base_url, "preferences")
    s.edit()
    s.page.wait_for_function("() => document.querySelector('#status').textContent === 'Saved'")
    restart()
    s.reload()
    s.usable()
    s.page.wait_for_timeout(300)
    assert s.shown() == s.new and s.page.evaluate("sessionStorage.length") == 0


def _deliver_late(s, ms, meanwhile=lambda: None):
    """The next page is drawn at once and reaches the browser ``ms`` later."""
    drawn = []

    def late(route):
        if drawn:
            return route.fallback()
        drawn.append(route.fetch())
        meanwhile()
        s.page.wait_for_timeout(ms)
        route.fulfill(response=drawn[0])

    s.page.route(s.url, late)


@pytest.mark.parametrize("screen", SCREENS)
def test_a_second_reload_that_overlaps_the_answer_keeps_the_change(new_page, base_url, hold, shut, screen):
    """The waiting page is answered while its replacement is on its way, so the browser drops its
    own reload. No ``evaluate`` before the second reload: it counts as a person's click and hides this."""
    s = Settings(new_page, base_url, screen)
    hold(shut)
    s.edit()
    s.reload()
    s.page.wait_for_load_state("load")
    s.page.wait_for_timeout(300)
    _deliver_late(s, 1800, shut.open)
    s.reload()
    s.shows(s.new)
    s.usable()
    s.edit_another()
    s.page.wait_for_timeout(2000)
    assert (s.kept(), s.kept_another()) == (s.new, True)


@pytest.mark.parametrize("screen", SCREENS)
def test_a_save_still_running_is_waited_for_when_the_change_after_it_is_refused(
        new_page, base_url, hold, login, screen):
    s = Settings(new_page, base_url, screen)
    hold(2)
    s.edit()
    s.page.wait_for_timeout(500)
    if screen == "preferences":
        s.page.locator("#thousand_sep").select_option("period")
    else:
        s.page.locator("#project").fill("denied-project")
        s.page.locator("#job-access-hint-bq").wait_for()
    s.reload()
    s.shows(s.new)
    s.usable()
    s.edit_another()
    s.page.wait_for_timeout(1500)
    assert (s.kept(), s.kept_another()) == (s.new, True)
    assert load()["project"] == "synthetic-project" and prefs.load()["thousand_sep"] == "comma"


def test_a_page_still_arriving_cannot_be_used_either(new_page, base_url, hold, shut):
    s = Settings(new_page, base_url, "preferences")
    hold(shut)
    s.edit()

    def unfinished(route):
        answer = route.fetch()
        route.fulfill(response=answer, body=answer.text().replace("</body>", "<script src='/slow.js'></script></body>"))

    s.page.route(s.url, unfinished)
    scripts = []
    s.page.route("**/slow.js", lambda route: scripts.append(route))
    s.reload()
    s.page.wait_for_function("""() => { const app = document.querySelector(".app");
      return document.readyState === "loading" && app && app.inert; }""")
    for _ in range(100):
        if scripts:
            break
        s.page.wait_for_timeout(50)
    scripts[0].fulfill(body="")
    shut.open()
    s.page.unroute_all(behavior="wait")
    s.shows(s.new)


@pytest.mark.parametrize("screen", SCREENS)
def test_a_save_answered_during_the_reload_shows(new_page, base_url, screen):
    """The next page is drawn before the save and shown after it: nothing is unsaved by then."""
    s = Settings(new_page, base_url, screen)
    _deliver_late(s, 900)
    s.edit()
    s.page.wait_for_timeout(200)
    s.reload()
    s.shows(s.new)
    s.usable()
    assert s.kept() == s.new


def test_a_link_to_a_report_shows_the_change_too(new_page, base_url, hold):
    s = Settings(new_page, base_url, "preferences")
    hold(0.6)
    s.page.locator("#theme-btn").click()
    s.page.locator(".rail a[href='/events']").click()
    s.page.wait_for_url("**/events")
    s.page.wait_for_function("() => document.documentElement.dataset.theme === 'dark'", timeout=8000)
    s.usable()


def test_a_value_that_is_not_valid_yet_is_not_sent(new_page, base_url):
    s = Settings(new_page, base_url, "preferences")
    s.page.locator("#thousand_sep").select_option("period")
    s.reload()
    s.settle()
    assert s.page.locator("#thousand_sep").input_value() == "comma" == prefs.load()["thousand_sep"]
    assert not s.page.locator("#status").is_visible()


@pytest.fixture()
def login(monkeypatch):
    """What the login may run queries in: any project but ``denied-project``. Returns who was asked about."""
    asked = []

    def check(form):
        asked.append(form["project"])
        denied = form["project"] == "denied-project"
        return {"status": "denied" if denied else "ok", "project": form["project"]}

    monkeypatch.setattr("factcat_app.main.job_access_from_form", check)
    monkeypatch.setattr("factcat_app.main._JOB_VERDICTS", {})
    return asked


@pytest.mark.parametrize("project,kept", [("other-project", "other-project"), ("denied-project", "synthetic-project")])
def test_a_project_not_checked_yet_is_checked_before_it_is_saved(new_page, base_url, login, project, kept):
    s = Settings(new_page, base_url, "setup")
    # The check is asked and never answered, so the page leaves without a verdict however late it goes.
    s.page.route("**/api/job_access", lambda route: None, times=1)
    with s.page.expect_request("**/api/job_access"):
        s.page.locator("#project").fill(project)
    s.reload()
    s.page.wait_for_function(
        "v => { const el = document.querySelector('#project'); return el && el.value === v; }", arg=kept)
    s.usable()
    assert project in login and load()["project"] == kept
    if project == "denied-project":
        s.page.wait_for_function("() => document.querySelector('#status').classList.contains('fail')")
        s.page.locator("#status").wait_for()  # it fades in: no text until then
        text = s.page.locator("#status").inner_text()
        assert text.startswith("Could not save Setup. This login cannot run queries in denied-project.")
        # Setup's own save as it loads does not take it down, and it is said once.
        s.settle()
        s.page.wait_for_timeout(1500)
        assert s.page.locator("#status").inner_text() == text
        s.reload()
        s.settle()
        assert "fail" not in s.page.locator("#status").get_attribute("class")


def test_no_connection_detail_is_put_in_browser_storage(new_page, base_url, hold):
    s = Settings(new_page, base_url, "setup")
    s.page.locator("#bq-advanced summary").click()
    hold(1)
    s.page.locator("#credentials").fill("C:/keys/secret-key.json")
    s.reload()
    s.page.wait_for_load_state("load")
    stored = s.page.evaluate("JSON.stringify([Object.entries(sessionStorage), Object.entries(localStorage)])")
    assert "fcLeftSave" in stored
    for value in ("secret-key", "synthetic-project", "analytics"):
        assert value not in stored
    s.page.wait_for_function(
        "() => { const el = document.querySelector('#credentials'); return el && el.value.includes('secret-key'); }")
    assert load()["credentials"] == "C:/keys/secret-key.json"


@pytest.mark.parametrize("screen", SCREENS)
def test_a_save_that_comes_too_late_is_said_and_changes_nothing(
        new_page, base_url, hold, shut, monkeypatch, screen):
    monkeypatch.setattr(saves, "ARRIVE_S", 0.3)
    s = Settings(new_page, base_url, screen)
    hold(shut)
    s.edit()
    s.reload()
    s.page.wait_for_function("() => { const el = document.querySelector('#status'); return el && el.classList.contains('fail'); }")
    s.usable()
    assert s.shown() == s.old
    s.page.locator("#status").wait_for()
    assert s.page.locator("#status").inner_text().startswith("Could not save ")
    shut.open()
    s.page.wait_for_timeout(500)
    assert s.kept() == s.old  # before the next edit, which would write it back
    s.edit_another()
    # The file, not the first "Saved": Setup also saves by itself as it loads.
    for _ in range(100):
        if s.kept_another():
            break
        s.page.wait_for_timeout(100)
    s.page.wait_for_function("() => document.querySelector('#status').textContent === 'Saved'")
    assert (s.kept(), s.kept_another()) == (s.old, True)


@pytest.mark.parametrize("screen", SCREENS)
def test_two_tabs_keep_the_newest_change(new_page, base_url, hold, screen):
    """A slow save from a tab that is reloaded does not hold up, or lose, what comes after it."""
    s = Settings(new_page, base_url, screen)
    other = new_page()
    other.goto(s.url)
    other.wait_for_load_state("networkidle")
    hold(0.5)
    s.edit()
    s.reload()
    assert other.evaluate("document.querySelector('.app').inert") is False
    s.shows(s.new)
    other.reload()
    assert other.locator(s.field).input_value() == s.new
