"""Retention's Period list, and a period that is not on it, in a real browser.

The warehouse is a fake in this process: Save, Open, Revert, SQL and the
estimate go through the app's own endpoints.

Mutations that must fail:
- 35 days back in the list and in ``PERIOD_PRESETS`` -> the two that open a 35-day form
- Custom starts at 35 again -> test_custom_starts_at_30_from_every_preset
- Custom always starts at 30 (``!periodDaysEl.value`` dropped)
  -> test_custom_keeps_a_number_typed_earlier
- a stored period off the list opens as the nearest preset (boot's else branch)
  -> test_a_saved_35_day_report_opens_as_custom_35_and_unchanged
"""

from __future__ import annotations

import pytest

from factcat_app import reports
from factcat_app.config import load
from factcat_app.query import retention_sql_from_form

from .test_report_layout import Screen, _Fake
from .test_reports import _row, _settle, _stored, _strip, _wait_state

pytestmark = pytest.mark.ui
pytest.importorskip("playwright.sync_api")

NAME = "Dunning"


@pytest.fixture(autouse=True)
def fake_warehouse(monkeypatch):
    monkeypatch.setattr("factcat_app.main.connect", lambda kind, **kw: _Fake(kind))


def _open(new_page, base_url, days, **extra):
    s = Screen(new_page, base_url, "retention", retention_period_days=days, **extra)
    _settle(s.page)
    return s


def _period(page) -> tuple[str, str, bool]:
    """What Period shows: the choice, the number typed, and whether its box is on screen."""
    return (page.input_value("#period_choice"), page.input_value("#period_days"),
            page.locator("#period_days").is_visible())


def _reopen(page):
    page.reload()
    page.wait_for_load_state("load")
    _settle(page)


def _menu(page, action):
    page.click("#report-menu-btn")
    page.click(f'#report-menu [data-action="{action}"]')


CUSTOM_35 = ("custom", "35", True)


def test_a_saved_35_day_report_opens_as_custom_35_and_unchanged(new_page, base_url):
    """Saved while 35 was on the list, opened from Reports: it shows 35, reads Saved and asks
    for the same SQL; Reset title, Revert, Delete and Undo, and reload keep the number."""
    s = _open(new_page, base_url, 35)
    page = s.page
    # Written by the app's own Save, so the stored form is the one an earlier version kept.
    saved_id = reports.save_current("retention", load(), NAME)["id"]
    reports.save_current("retention", {**load(), "retention_period_days": 7}, "Weekly", as_new=True)
    before = _stored()
    assert [r["form"]["retention_period_days"] for r in before] == [35, 7]

    sql = []
    page.on("response", lambda r: sql.append((r.request.post_data_json, r.json()["sql"]))
            if r.url.endswith("/api/retention/sql") else None)
    page.goto(base_url + "/reports")
    with page.expect_navigation():
        page.click(f'{_row(page, NAME)} .report-open')
    page.wait_for_load_state("load")
    _settle(page)
    assert _period(page) == CUSTOM_35
    strip = _strip(page)
    assert strip["id"] == saved_id and strip["state"].startswith("Saved ") and strip["off"] == ["revert"]
    posted, shown = sql[-1]
    assert posted["retention_period_days"] == 35
    assert shown.split() == retention_sql_from_form({**load(), "retention_period_days": 35}).split()
    assert shown.split() != retention_sql_from_form({**load(), "retention_period_days": 30}).split()

    page.click("#reset-title")
    _settle(page)
    assert _period(page) == CUSTOM_35 and _strip(page)["state"].startswith("Saved ")

    page.select_option("#period_choice", "14")
    _wait_state(page, "Unsaved changes")
    page.click("#report-menu-btn")
    with page.expect_navigation():
        page.click('#report-menu [data-action="revert"]')
    page.wait_for_load_state("load")
    _settle(page)
    assert _period(page) == CUSTOM_35 and _strip(page)["state"].startswith("Saved ")

    _menu(page, "delete")
    _wait_state(page, "Not saved")
    page.click("#status button")
    _wait_state(page, "Saved ")
    _reopen(page)
    assert _period(page) == CUSTOM_35 and _strip(page)["state"].startswith("Saved ")
    assert _stored() == before and load()["retention_period_days"] == 35
    assert s.errors == []


def test_a_35_day_working_copy_opens_as_custom_35_and_reloads(new_page, base_url):
    """The form as last left, never saved as a report; an edit elsewhere keeps the 35."""
    s = _open(new_page, base_url, 35)
    page = s.page
    assert _period(page) == CUSTOM_35 and page.input_value("#cohort_bucket") == "week"
    page.fill("#n_periods", "5")
    page.press("#n_periods", "Tab")
    _settle(page)
    _reopen(page)
    assert _period(page) == CUSTOM_35
    stored = load()
    assert (stored["retention_period_days"], stored["retention_n_periods"]) == (35, 5)
    assert s.errors == []


@pytest.mark.parametrize("preset", ["1", "7", "14", "30"])
def test_custom_starts_at_30_from_every_preset(new_page, base_url, preset):
    s = _open(new_page, base_url, int(preset), retention_cohort_bucket="auto")
    page = s.page
    assert _period(page) == (preset, "", False)
    page.select_option("#period_choice", "custom")
    assert _period(page) == ("custom", "30", True)
    # One row per follows the period until it is picked, as it does for the 30-day preset.
    assert page.input_value("#cohort_bucket") == "month"
    _settle(page)
    assert load()["retention_period_days"] == 30
    assert s.errors == []


def test_custom_keeps_a_number_typed_earlier(new_page, base_url):
    s = _open(new_page, base_url, 7)
    page = s.page
    page.select_option("#period_choice", "custom")
    page.fill("#period_days", "35")
    page.press("#period_days", "Tab")
    page.select_option("#period_choice", "14")
    assert _period(page) == ("14", "35", False)
    page.select_option("#period_choice", "custom")
    assert _period(page) == CUSTOM_35
    _settle(page)
    assert load()["retention_period_days"] == 35
    assert s.errors == []
