"""Type-to-filter lists on Events, driven by clicks and typing. The warehouse is never asked.

Mutations that must fail:
- the typed text becomes the value on blur -> test_tab_after_typing_leaves_the_value_as_it_was
- match only at the start of a name -> test_typing_narrows_the_list_and_enter_picks
- Enter left to the form -> test_enter_picks_and_does_not_run_the_query
- a value set from script is not shown in the field -> test_a_value_set_by_the_page_shows_in_the_field
- the special rows filtered like names -> test_none_stays_at_the_top_while_filtering
- a pick that fires no change on the select -> test_the_page_hears_a_pick
"""

from __future__ import annotations

import json

import pytest

from .combo import field, pick
from .test_volume_pane import MAPPING, _open

pytestmark = pytest.mark.ui
pytest.importorskip("playwright.sync_api")

REPORTS = ["report_created", "report_deleted", "report_exported", "report_shared", "report_viewed"]
OTHERS = [f"{w}_{v}" for w in ("signup", "invoice", "workspace", "member", "dashboard")
          for v in ("started", "completed", "failed", "opened", "closed")]
EVENTS = sorted(REPORTS + OTHERS)
COLUMNS = [{"name": n, "type": "STRING"} for n in ("plan", "country", "region", "billing_plan", "seat_count")]
CARD = ".event-card .event-card-name"


def _events(new_page, base_url, **mapping):
    ev = _open(new_page, base_url, mapping={**MAPPING, "event_names": EVENTS, "columns": COLUMNS,
                                            "series": [{"event": "signup_completed", "measure": "uniques"}],
                                            **mapping})
    page = ev.page
    ev.estimates = []
    page.route("**/api/estimate", lambda r: (ev.estimates.append(1), r.fulfill(
        status=200, content_type="application/json",
        body=json.dumps({"ok": True, "bytes": None, "cap": None, "over_cap": False, "supported": False}))))
    page.route("**/api/columns", lambda r: r.fulfill(
        status=200, content_type="application/json", body=json.dumps({"ok": True, "columns": COLUMNS})))
    return ev


def _options(page, select):
    pop = page.locator(f"{select} + .fc-combo [role=listbox]").first
    return pop.locator('[role="option"]').all_inner_texts()


def _count(page, select):
    return page.locator(f"{select} + .fc-combo .fc-combo-count").first.inner_text()


def test_typing_narrows_the_list_and_enter_picks(new_page, base_url):
    ev = _events(new_page, base_url)
    page = ev.page
    assert len(EVENTS) == 30
    box = field(page, CARD)
    assert box.input_value() == "signup_completed"
    box.click()
    assert _count(page, CARD) == "30 events"
    page.keyboard.type("PORT")
    assert _options(page, CARD) == ["Pick an event", *REPORTS]
    assert _count(page, CARD) == "5 of 30 events"
    assert page.locator(f"{CARD} + .fc-combo li.active").inner_text() == "report_created"
    assert page.locator(f"{CARD} + .fc-combo li.active strong").inner_text() == "port"
    before = len(ev.estimates)
    page.keyboard.press("Enter")
    assert page.input_value(CARD) == "report_created"
    assert box.input_value() == "report_created"
    assert box.get_attribute("aria-expanded") == "false"
    page.wait_for_timeout(1200)
    assert len(ev.estimates) > before, "the estimate did not re-run after the pick"
    assert ev.errors == []


def test_escape_puts_the_old_value_back(new_page, base_url):
    ev = _events(new_page, base_url)
    page = ev.page
    box = field(page, CARD)
    box.click()
    page.keyboard.type("report_sh")
    page.keyboard.press("Escape")
    assert box.input_value() == "signup_completed"
    assert page.input_value(CARD) == "signup_completed"
    assert box.get_attribute("aria-expanded") == "false"
    assert ev.errors == []


def test_no_match_says_so_and_keeps_the_value(new_page, base_url):
    ev = _events(new_page, base_url)
    page = ev.page
    field(page, CARD).click()
    page.keyboard.type("xyz")
    assert _count(page, CARD) == "No event contains \u201cxyz\u201d."
    assert _options(page, CARD) == ["Pick an event"]
    page.keyboard.press("Enter")
    assert page.input_value(CARD) == "signup_completed"
    assert ev.errors == []


def test_tab_after_typing_leaves_the_value_as_it_was(new_page, base_url):
    ev = _events(new_page, base_url)
    page = ev.page
    box = field(page, CARD)
    box.click()
    page.keyboard.type("invoice_failed")
    page.keyboard.press("Tab")
    assert page.input_value(CARD) == "signup_completed"
    assert box.input_value() == "signup_completed"
    assert ev.errors == []


def test_enter_picks_and_does_not_run_the_query(new_page, base_url):
    ev = _events(new_page, base_url)
    page = ev.page
    box = field(page, CARD)
    box.click()
    page.keyboard.press("Enter")
    page.keyboard.type("member_open")
    page.keyboard.press("Enter")
    page.keyboard.press("Enter")
    page.wait_for_timeout(500)
    assert page.input_value(CARD) == "member_opened"
    assert ev.run_calls == []
    assert ev.errors == []


def test_the_keyboard_alone_and_what_a_screen_reader_is_told(new_page, base_url):
    ev = _events(new_page, base_url)
    page = ev.page
    box = field(page, CARD)
    box.focus()
    assert box.get_attribute("role") == "combobox"
    assert box.get_attribute("aria-label") == "Event"
    assert box.get_attribute("aria-expanded") == "false"
    page.keyboard.press("ArrowDown")
    assert box.get_attribute("aria-expanded") == "true"
    listbox = page.locator("#" + box.get_attribute("aria-controls"))
    assert listbox.get_attribute("role") == "listbox"
    current = page.locator("#" + box.get_attribute("aria-activedescendant"))
    assert current.inner_text() == "signup_completed" and current.get_attribute("aria-selected") == "true"
    page.keyboard.press("ArrowDown")
    nxt = page.locator("#" + box.get_attribute("aria-activedescendant"))
    assert nxt.inner_text() == "signup_failed" and nxt.get_attribute("role") == "option"
    page.keyboard.press("Enter")
    assert page.input_value(CARD) == "signup_failed"
    assert box.get_attribute("aria-expanded") == "false"
    assert box.evaluate("(el) => el === document.activeElement")
    assert ev.errors == []


def test_a_click_on_a_name_picks_it(new_page, base_url):
    ev = _events(new_page, base_url)
    page = ev.page
    field(page, CARD).click()
    page.locator(f"{CARD} + .fc-combo [role=option]", has_text="dashboard_opened").click()
    assert page.input_value(CARD) == "dashboard_opened"
    assert ev.errors == []


def test_none_stays_at_the_top_while_filtering(new_page, base_url):
    ev = _events(new_page, base_url)
    page = ev.page
    select = "#breakdown_column"
    # The label's words lead into the field, as they led into the select.
    page.click("label[for=breakdown_column]")
    box = field(page, select)
    assert box.evaluate("(el) => el === document.activeElement")
    assert box.get_attribute("aria-labelledby")
    page.keyboard.type("plan")
    shown = _options(page, select)
    specials = page.evaluate("""[...document.getElementById('breakdown_column').options]
      .filter((o) => o.value === '' || o.value.startsWith('__')).map((o) => o.textContent)""")
    assert len(specials) == 2, specials
    assert shown == [*specials, "billing_plan (STRING)", "plan (STRING)"]
    assert _count(page, select) == "2 of 5 columns"
    page.keyboard.press("ArrowDown")
    page.keyboard.press("Enter")
    assert page.input_value(select) == "plan"
    assert ev.errors == []


def test_a_value_set_by_the_page_shows_in_the_field(new_page, base_url):
    ev = _events(new_page, base_url)
    page = ev.page
    page.evaluate("document.querySelector('.event-card .event-card-name').value = 'workspace_failed'")
    assert field(page, CARD).input_value() == "workspace_failed"
    assert ev.errors == []


def test_a_filter_column_is_picked_by_typing(new_page, base_url):
    ev = _events(new_page, base_url)
    page = ev.page
    page.click(".event-card .add-card-filter")
    # The add control hands focus to the new row's column field.
    page.wait_for_timeout(100)
    assert page.evaluate("document.activeElement.classList.contains('fc-combo-input')")
    page.keyboard.type("coun")
    page.keyboard.press("Enter")
    assert page.input_value(".filter-line .filter-column") == "country"
    assert ev.errors == []


def test_the_page_hears_a_pick(new_page, base_url):
    """A new card shows its combine plus only once an event is picked, from the select's own change."""
    ev = _events(new_page, base_url)
    page = ev.page
    page.click("#add-event")
    card = ".event-card:last-child"
    plus = f"{card} > .fc-plus-row"
    assert page.input_value(f"{card} .event-card-name") == ""
    assert page.is_hidden(plus)
    pick(page, f"{card} .event-card-name", "invoice_failed")
    page.wait_for_timeout(200)
    assert page.input_value(f"{card} .event-card-name") == "invoice_failed"
    assert page.is_visible(plus)
    assert ev.errors == []
