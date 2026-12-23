"""Setup's managed-tables list in a real browser, when the server refuses.

A registry that cannot be written is answered with a sentence, not a broken
response, so the page has to read it as a failure itself. Every endpoint is
answered in the page; no warehouse is asked and the mapping file is not
written.

Mutations that must fail: stop treating a refused ``/api/managed`` answer as
a failed read in ``loadManaged`` (``test_a_refused_list_is_said_and_pauses_the_actions``
and ``test_a_refused_list_is_not_an_empty_one``); stop treating a refused
``/api/managed/action`` answer as a failed action in ``managedAction``
(``test_a_refused_drop_is_said_and_keeps_the_rows``).
"""

from __future__ import annotations

import json

import pytest

from .test_setup_job_access import BQ, _open
from .test_setup_job_access import every_driver_counts_as_installed  # noqa: F401 - autouse here too

pytestmark = pytest.mark.ui
pytest.importorskip("playwright.sync_api")

REFUSED = "Could not write C:\\work\\.factcat.json: Access is denied. Nothing was changed."
DROPPED = (
    "Could not write C:\\work\\.factcat.json: Access is denied. "
    "The indexed table was dropped; the next run rebuilds it."
)
ENTRY = {"expr": "plan", "label": "plan", "bookmark": "2026-01-01T00:00:00+00:00"}
DEST = {**BQ, "write_project": "proj-a", "write_dataset": "fc"}
WITH_ROWS = {
    **DEST,
    "managed_tables": {"v": 1, "columns": {"plan": ENTRY, "tier": {**ENTRY, "expr": "tier", "label": "tier"}}},
}


def _setup(new_page, base_url, mapping, answers: dict):
    """Setup with each managed endpoint answered by ``answers[path]``: (status, body)."""
    calls: list[str] = []

    def answer(path):
        def handler(route):
            calls.append(path)
            status, body = answers[path]
            route.fulfill(status=status, content_type="application/json", body=json.dumps(body))
        return handler

    def prepare(page):
        for path in ("/api/managed", "/api/managed/action"):
            page.route("**" + path, answer(path))
        # Nothing else on the page may reach an adapter.
        for path in ("write_access", "layout", "event_values", "infer_epoch"):
            page.route(f"**/api/{path}", lambda route: route.fulfill(
                status=200, content_type="application/json", body=json.dumps({"ok": True})))

    s = _open(
        new_page, base_url, mapping, lambda body: {"ok": True, "status": "ok"},
        # The destination's dataset is still on offer, so the section stays on show.
        lists={"datasets": ["fc"]}, prepare=prepare,
    )
    s.page.wait_for_timeout(600)
    assert s.page.locator("#managed-wrap").is_visible()
    s.calls = calls
    return s


def _rows(page) -> list[str]:
    return page.locator("#managed-list .mt-row").evaluate_all("(rows) => rows.map((r) => r.dataset.key)")


def test_a_refused_list_is_said_and_pauses_the_actions(new_page, base_url):
    s = _setup(new_page, base_url, WITH_ROWS, {"/api/managed": (400, {"ok": False, "error": REFUSED})})
    page = s.page
    assert _rows(page) == ["plan", "tier"] and s.calls == []
    page.click("#managed-refresh-list")
    page.wait_for_function("() => document.getElementById('managed-status').classList.contains('callout')")
    status = page.locator("#managed-status")
    assert status.is_visible()
    assert status.inner_text().strip() == (
        "Could not read Factcat's tables: " + REFUSED.rstrip(". ")
        + ". This list may be out of date, and Drop is paused until it reads."
    )
    # The last known rows stay on show, and none of them can be acted on.
    assert _rows(page) == ["plan", "tier"]
    drops = page.locator("#managed-list button[data-act=drop]")
    assert drops.count() == 2
    assert all(drops.nth(i).is_visible() and drops.nth(i).is_disabled() for i in range(2))
    assert s.calls == ["/api/managed"] and s.errors == []


def test_a_refused_list_is_not_an_empty_one(new_page, base_url):
    s = _setup(new_page, base_url, DEST, {"/api/managed": (400, {"ok": False, "error": REFUSED})})
    page = s.page
    page.wait_for_function("() => document.getElementById('managed-status').classList.contains('callout')")
    assert page.locator("#managed-status").is_visible() and REFUSED in page.inner_text("#managed-status")
    assert "Nothing here yet" not in page.inner_text("#managed-list")
    assert page.locator("#managed-list .mt-empty").count() == 0 and s.errors == []


def test_a_refused_drop_is_said_and_keeps_the_rows(new_page, base_url):
    s = _setup(new_page, base_url, WITH_ROWS, {"/api/managed/action": (400, {"ok": False, "error": DROPPED})})
    page = s.page
    page.click("#managed-list .mt-row[data-key=plan] button[data-act=drop]")
    page.wait_for_function("() => document.getElementById('managed-status').classList.contains('callout')")
    status = page.locator("#managed-status")
    assert status.is_visible() and status.inner_text().strip() == DROPPED
    assert _rows(page) == ["plan", "tier"]
    drops = page.locator("#managed-list button[data-act=drop]")
    assert drops.count() == 2
    assert all(drops.nth(i).is_visible() and drops.nth(i).is_enabled() for i in range(2))
    # The list was not asked again: that would have cleared what was just said.
    assert s.calls == ["/api/managed/action"] and s.errors == []


def test_a_missing_login_shows_its_command_as_code(new_page, base_url):
    """The server marks the command with backticks; the helper-tables section
    shows it as code, never as literal backticks. Mutation: write the hint with
    textContent again -> red."""
    from factcat_app.main import NO_LOGIN

    def prepare(page):
        page.route("**/api/write_access", lambda route: route.fulfill(
            status=400, content_type="application/json", body=json.dumps({"ok": False, "error": NO_LOGIN})))
        for path in ("managed", "layout", "event_values", "infer_epoch"):
            page.route(f"**/api/{path}", lambda route: route.fulfill(
                status=200, content_type="application/json", body=json.dumps({"ok": True})))

    s = _open(new_page, base_url, DEST, lambda body: {"ok": True, "status": "ok"},
              lists={"datasets": ["fc"]}, prepare=prepare)
    hint = s.page.locator("#write-access-hint-bq")
    hint.locator("code.fc-sql").wait_for()
    assert hint.locator("code.fc-sql").inner_text() == "gcloud auth application-default login"
    text = hint.inner_text()
    assert "`" not in text and text.startswith("Factcat cannot find your Google login.")
