"""The range controls, changed by hand in a real browser.

A click or a pick fires ``input`` before ``change``, and the form prices
itself on ``input``. Each control must have stored its new value by then, or
the form reads the old one and writes it back.

Mutation that must fail: store a range control on ``change`` only
(``onEdit``): every test here.
"""

from __future__ import annotations

import pytest

from .test_volume_pane import MAPPING, _open

pytestmark = pytest.mark.ui
pytest.importorskip("playwright.sync_api")

CYCLIC = {**MAPPING, "grain": "day_of_week", "range_n": 5, "range_unit": "week",
          "include_current": False}


@pytest.mark.parametrize("start", [True, False])
def test_a_click_changes_include_today_and_the_run_posts_it(new_page, base_url, start):
    ev = _open(new_page, base_url, {**MAPPING, "include_current": start, "exclude_current": not start})
    assert ev.page.is_checked("#include_current") is start
    ev.page.click("#include_current")
    assert ev.page.is_checked("#include_current") is (not start)
    ev.run_query()
    assert ev.run_calls[-1]["include_current"] is (not start)
    # After a run the form is also compared with what was drawn.
    ev.page.click("#include_current")
    assert ev.page.is_checked("#include_current") is start
    assert ev.errors == []


def test_the_label_and_the_keyboard_change_include_today_too(new_page, base_url):
    ev = _open(new_page, base_url)
    ev.page.click("#include_current_label")
    assert not ev.page.is_checked("#include_current")
    ev.page.focus("#include_current")
    ev.page.keyboard.press("Space")
    assert ev.page.is_checked("#include_current")
    assert ev.errors == []


def test_the_unit_of_a_last_n_range_can_be_picked(new_page, base_url):
    ev = _open(new_page, base_url, CYCLIC)
    page = ev.page
    assert page.input_value("#range_choice") == "last:n"
    page.select_option("#range_n_unit_select", "month")
    assert page.input_value("#range_n_unit_select") == "month"
    assert not page.is_checked("#include_current")
    page.select_option("#range_n_unit_select", "day")
    assert page.input_value("#range_n_unit_select") == "day"
    assert page.inner_text("#include_current_label") == "Include today"
    assert page.is_checked("#include_current")
    ev.run_query()
    assert ev.run_calls[-1]["range_unit"] == "day"
    assert ev.run_calls[-1]["include_current"] is True
    assert ev.errors == []


def test_the_unit_of_a_relative_custom_range_can_be_picked(new_page, base_url):
    ev = _open(new_page, base_url, CYCLIC)
    page = ev.page
    page.select_option("#range_choice", "custom")
    page.select_option("#custom_kind", "relative")
    page.select_option("#rel_unit_select", "month")
    assert page.input_value("#rel_unit_select") == "month"
    ev.run_query()
    assert ev.run_calls[-1]["range_unit"] == "month"
    assert ev.errors == []


def test_a_preset_in_another_unit_takes_that_units_default(new_page, base_url):
    ev = _open(new_page, base_url, CYCLIC)
    page = ev.page
    page.select_option("#range_choice", "last:7:day")
    assert page.is_checked("#include_current")
    page.select_option("#range_choice", "last:12:week")
    assert not page.is_checked("#include_current")
    assert ev.errors == []


def test_each_grain_keeps_its_own_range(new_page, base_url):
    ev = _open(new_page, base_url, {**MAPPING, "range_n": 30})
    page = ev.page
    assert page.input_value("#range_choice") == "last:30:day"
    page.select_option("#grain", "week")
    assert page.input_value("#range_choice") == "last:8:week"
    assert not page.is_checked("#include_current")
    page.select_option("#range_choice", "last:12:week")
    page.select_option("#grain", "day")
    assert page.input_value("#range_choice") == "last:30:day"
    assert page.is_checked("#include_current")
    page.select_option("#grain", "week")
    assert page.input_value("#range_choice") == "last:12:week"
    assert ev.errors == []
