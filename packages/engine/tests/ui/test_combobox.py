"""Type-to-filter lists on Events, driven by clicks and typing. The warehouse is never asked.

Mutations that must fail:
- the typed text becomes the value on blur -> test_tab_after_typing_leaves_the_value_as_it_was
- match only at the start of a name -> test_typing_narrows_the_list_and_enter_picks
- Enter left to the form -> test_enter_picks_and_does_not_run_the_query
- a value set from script is not shown in the field -> test_a_value_set_by_the_page_shows_in_the_field
- the special rows filtered like names -> test_none_stays_at_the_top_while_filtering
- a pick that fires no change on the select -> test_the_page_hears_a_pick
- the prompt row kept while typing -> test_typing_narrows_the_list_and_enter_picks
- Alt+ArrowUp leaves the list open -> test_alt_arrow_up_closes_the_list
- the count line inside the hidden panel -> test_the_count_line_is_a_live_region_that_is_always_there
- group headings as loose rows -> test_a_group_is_a_group_named_by_its_heading
- a click on a focused field leaves the shown name to be typed after -> test_a_click_on_a_focused_field_starts_a_fresh_search
- the first key after a pick typed into the picked name -> test_a_second_search_straight_after_a_pick_starts_afresh
- the first edit after a pick made inside the shown name -> test_the_first_edit_after_a_pick_starts_afresh
- the selection taken again once a search is under way -> test_a_search_under_way_is_edited_where_the_caret_is
- a key the input method is using acts on the list -> test_a_key_during_a_composition_leaves_the_list_alone
- the key that ends a composition in Safari picks a row -> test_the_key_that_ends_a_composition_picks_nothing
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
    # The prompt row is no choice once something is typed.
    assert _options(page, CARD) == REPORTS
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
    assert _options(page, CARD) == []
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


def test_alt_arrow_up_closes_the_list(new_page, base_url):
    ev = _events(new_page, base_url)
    page = ev.page
    box = field(page, CARD)
    box.focus()
    page.keyboard.press("Alt+ArrowDown")
    assert box.get_attribute("aria-expanded") == "true"
    page.keyboard.press("Alt+ArrowUp")
    assert box.get_attribute("aria-expanded") == "false"
    assert page.input_value(CARD) == "signup_completed"
    assert ev.errors == []


def test_the_count_line_is_a_live_region_that_is_always_there(new_page, base_url):
    ev = _events(new_page, base_url)
    page = ev.page
    where = """(sel) => { const c = document.querySelector(sel + ' + .fc-combo .fc-combo-count');
      return {role: c.getAttribute('role'), inPanel: !!c.closest('.fc-combo-pop'), hiddenAbove: !!c.closest('[hidden]')}; }"""
    assert page.evaluate(where, CARD) == {"role": "status", "inPanel": False, "hiddenAbove": False}
    field(page, CARD).click()
    page.keyboard.type("report")
    assert _count(page, CARD) == "5 of 30 events"
    page.keyboard.press("Escape")
    assert page.evaluate(where, CARD) == {"role": "status", "inPanel": False, "hiddenAbove": False}
    assert ev.errors == []


def test_a_group_is_a_group_named_by_its_heading(new_page, base_url):
    ev = _events(new_page, base_url)
    page = ev.page
    # A list with groups, as the Measure-style lists have; the page enhances it as it does any filter column.
    page.evaluate("""() => {
      const host = document.createElement('div'); host.id = 'grouped';
      host.innerHTML = '<select class="filter-column" aria-label="Column"><option value="">Choose a column</option>'
        + '<optgroup label="Text"><option>plan</option><option>country</option></optgroup>'
        + '<optgroup label="Numbers"><option>amount</option><option>seats</option></optgroup></select>';
      document.querySelector('.event-card .event-card-filters').appendChild(host); }""")
    sel = "#grouped .filter-column"
    page.wait_for_selector(f"{sel} + .fc-combo .fc-combo-input")
    field(page, sel).click()
    groups = page.locator(f"{sel} + .fc-combo [role=group]")
    assert groups.count() == 2
    for i, name in enumerate(["Text", "Numbers"]):
        g = groups.nth(i)
        assert page.locator("#" + g.get_attribute("aria-labelledby")).inner_text() == name
        assert g.locator("[role=option]").count() == 2
    page.keyboard.type("am")
    assert groups.count() == 1
    assert page.locator("#" + groups.first.get_attribute("aria-labelledby")).inner_text() == "Numbers"
    page.keyboard.press("Enter")
    assert page.input_value(sel) == "amount"
    assert ev.errors == []


def test_of_under_a_property_measure_is_picked_by_typing(new_page, base_url):
    cols = [*COLUMNS, {"name": "amount", "type": "FLOAT64"}, {"name": "seat_total", "type": "INT64"}]
    ev = _events(new_page, base_url, columns=cols,
                 series=[{"event": "signup_completed", "measure": "sum", "of_column": "amount"}])
    page = ev.page
    page.route("**/api/columns", lambda r: r.fulfill(
        status=200, content_type="application/json", body=json.dumps({"ok": True, "columns": cols})))
    of = ".event-card .series-of-column"
    assert field(page, of).input_value().startswith("amount")
    pick(page, of, "seat_total")
    assert field(page, of).input_value().startswith("seat_total")
    assert ev.errors == []


def test_a_click_on_a_focused_field_starts_a_fresh_search(new_page, base_url):
    """Add filter hands the new column field focus; a click there then typing must search afresh."""
    ev = _events(new_page, base_url)
    page = ev.page
    page.click(".event-card .add-card-filter")
    pick(page, ".filter-line .filter-column", "region")
    assert ev.errors == []


def test_a_second_search_straight_after_a_pick_starts_afresh(new_page, base_url):
    """After Enter the field keeps focus; a click and typing there must search, not edit the name."""
    ev = _events(new_page, base_url)
    page = ev.page
    pick(page, CARD, "report_shared")
    pick(page, CARD, "member_opened")
    assert ev.errors == []


def _ime(page):
    cdp = page.context.new_cdp_session(page)
    for part in ("mem", "member_"):
        cdp.send("Input.imeSetComposition", {"text": part, "selectionStart": len(part), "selectionEnd": len(part)})
    cdp.send("Input.insertText", {"text": "member_op"})


FIRST_EDITS = {
    "key": (lambda page: page.keyboard.type("member_op"), "member_op"),
    "paste": (lambda page: page.keyboard.press("Control+v"), "member_op"),
    "ime": (_ime, "member_op"),
    "backspace": (lambda page: page.keyboard.press("Backspace"), ""),
    "delete": (lambda page: page.keyboard.press("Delete"), ""),
}


@pytest.mark.parametrize("caret", ["as the pick leaves it", "inside the name"])
@pytest.mark.parametrize("edit", FIRST_EDITS)
def test_the_first_edit_after_a_pick_starts_afresh(new_page, base_url, edit, caret):
    ev = _events(new_page, base_url)
    page = ev.page
    box = field(page, CARD)
    box.click()
    page.keyboard.type("member_op")
    page.keyboard.press("Control+a")
    page.keyboard.press("Control+c")
    page.keyboard.press("Escape")
    pick(page, CARD, "report_shared")
    if caret == "inside the name":
        page.keyboard.press("Home")
        page.keyboard.press("ArrowRight")
    act, search = FIRST_EDITS[edit]
    act(page)
    assert box.input_value() == search
    assert _count(page, CARD) == ("1 of 30 events" if search else "30 events")
    assert page.input_value(CARD) == "report_shared"
    page.keyboard.press("Escape")
    assert box.input_value() == "report_shared"
    assert ev.errors == []


def test_a_search_under_way_is_edited_where_the_caret_is(new_page, base_url):
    ev = _events(new_page, base_url)
    page = ev.page
    pick(page, CARD, "report_shared")
    page.keyboard.type("memberop")
    page.keyboard.press("ArrowLeft")
    page.keyboard.press("ArrowLeft")
    page.keyboard.type("_")
    assert field(page, CARD).input_value() == "member_op"
    page.keyboard.press("Backspace")
    assert field(page, CARD).input_value() == "memberop"
    _ime(page)
    assert field(page, CARD).input_value() == "membermember_opop"
    assert ev.errors == []


def _state(page, box):
    return (box.input_value(), box.get_attribute("aria-expanded"), box.get_attribute("aria-activedescendant"),
            page.input_value(CARD))


@pytest.mark.parametrize("key,code", [("Enter", 13), ("ArrowDown", 40), ("ArrowUp", 38), ("Escape", 27)])
def test_a_key_during_a_composition_leaves_the_list_alone(new_page, base_url, key, code):
    """Keys injected into Chromium during a composition; no real input method is involved."""
    ev = _events(new_page, base_url)
    page = ev.page
    box = field(page, CARD)
    box.click()
    page.evaluate("""() => { window.__composing = [];
      document.addEventListener("keydown", (e) => window.__composing.push([e.key, e.isComposing]), true); }""")
    cdp = page.context.new_cdp_session(page)
    cdp.send("Input.imeSetComposition", {"text": "report", "selectionStart": 6, "selectionEnd": 6})
    if key == "ArrowUp":  # from the second row, so that a move up would show
        page.evaluate("""(sel) => document.querySelector(sel + " + .fc-combo input")
          .dispatchEvent(new KeyboardEvent("keydown", {key: "ArrowDown", bubbles: true}))""", CARD)
    before = _state(page, box)
    assert before[1] == "true" and before[2]
    page.evaluate("() => { window.__composing.length = 0; }")
    # Sent as an input method's keys are: no character, so the browser adds nothing of its own.
    cdp.send("Input.dispatchKeyEvent", {"type": "rawKeyDown", "key": key, "code": key, "windowsVirtualKeyCode": code})
    assert page.evaluate("() => window.__composing") == [[key, True]]
    assert _state(page, box) == before
    assert ev.run_calls == []
    assert ev.errors == []


def test_the_list_works_again_once_the_composition_ends(new_page, base_url):
    ev = _events(new_page, base_url)
    page = ev.page
    field(page, CARD).click()
    cdp = page.context.new_cdp_session(page)
    cdp.send("Input.imeSetComposition", {"text": "member", "selectionStart": 6, "selectionEnd": 6})
    cdp.send("Input.insertText", {"text": "member_op"})
    page.keyboard.press("Enter")
    assert page.input_value(CARD) == "member_opened"
    assert ev.errors == []


def test_the_key_that_ends_a_composition_picks_nothing(new_page, base_url):
    """Safari sends it after the composition, with isComposing false and the key code 229."""
    ev = _events(new_page, base_url)
    page = ev.page
    box = field(page, CARD)
    box.click()
    page.keyboard.type("report")
    before = _state(page, box)
    page.evaluate("""(sel) => document.querySelector(sel + " + .fc-combo input")
      .dispatchEvent(new KeyboardEvent("keydown", {key: "Enter", keyCode: 229, bubbles: true, cancelable: true}))""", CARD)
    assert _state(page, box) == before
    page.keyboard.press("Enter")
    assert page.input_value(CARD) == "report_created"
    assert ev.errors == []
