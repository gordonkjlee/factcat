"""A custom range's dates, typed in a real browser.

Reading the form must not write it. A date field fires ``change`` for each
part typed, so a date is snapped to the grain when the field is left, never
while it is being typed.

Mutations that must fail: re-apply the range when the form is read
(``payload``), or snap on ``change``: the three typing tests. Skip the snap on
leaving: ``test_a_date_snaps_to_the_week_on_leaving_and_the_run_posts_it``. Skip
the snap at Run: ``test_enter_in_the_field_runs_the_snapped_dates``.
"""

from __future__ import annotations

import pytest

from .test_volume_pane import MAPPING, _open

pytestmark = pytest.mark.ui
pytest.importorskip("playwright.sync_api")

CUSTOM = {**MAPPING, "range_mode": "custom", "custom_kind": "absolute",
          "start_date": "2026-11-02", "end_date": "2026-11-29"}


def _page(new_page, base_url, grain, **kw):
    # The order of a date field's parts follows the browser's locale.
    return _open(lambda **o: new_page(locale="en-US", **o), base_url, {**CUSTOM, "grain": grain}, **kw)


def _type(page, field, digits):
    # en-US order: month, day, year. Focus lands on the first part.
    page.focus(field)
    page.keyboard.type(digits)


@pytest.mark.parametrize("grain", ["day", "week", "month"])
def test_a_typed_date_is_left_alone_while_the_field_has_focus(new_page, base_url, grain):
    ev = _page(new_page, base_url, grain)
    _type(ev.page, "#start_date", "11112026")
    ev.page.wait_for_timeout(50)
    assert ev.page.input_value("#start_date") == "2026-11-11"
    # The hint spoke of the dates as last snapped.
    assert ev.page.is_hidden("#custom-snap-hint")
    assert ev.errors == []


def test_a_date_snaps_to_the_week_on_leaving_and_the_run_posts_it(new_page, base_url):
    ev = _page(new_page, base_url, "week")
    page = ev.page
    _type(page, "#start_date", "11112026")
    page.focus("#end_date")
    assert page.input_value("#start_date") == "2026-11-09"
    assert page.input_value("#end_date") == "2026-11-29"
    assert page.inner_text("#custom-snap-hint") == "Snapped to weeks 2026-11-09 – 2026-11-29."
    ev.run_query()
    assert ev.run_calls[-1]["start_date"] == "2026-11-09"
    assert ev.run_calls[-1]["range_mode"] == "custom"
    assert ev.errors == []


def test_enter_in_the_field_runs_the_snapped_dates(new_page, base_url):
    ev = _page(new_page, base_url, "week")
    page = ev.page
    _type(page, "#start_date", "11112026")
    page.keyboard.press("Enter")
    page.wait_for_function("document.getElementById('run').textContent === 'Run'")
    page.wait_for_timeout(300)
    assert ev.run_calls[-1]["start_date"] == "2026-11-09"
    assert page.input_value("#start_date") == "2026-11-09"
    assert ev.errors == []


def test_a_year_under_100_is_not_read_as_19xx(new_page, base_url):
    ev = _page(new_page, base_url, "day")
    page = ev.page
    _type(page, "#start_date", "11110002")
    page.focus("#end_date")
    assert page.input_value("#start_date") == "0002-11-11"
    assert ev.errors == []
