"""Names arriving while a type-to-filter list is open never change what Enter picks.

Mutations that must fail:
- every refill starts again at the first match -> test_enter_picks_the_highlighted_name_after_the_names_arrive
- the highlight kept by its place in the list -> test_a_name_that_moves_keeps_the_highlight
- a name that has gone falls back to the first match -> test_a_name_that_has_gone_is_not_replaced
- the name forgotten while a page fills the list in steps -> test_a_list_filled_in_steps_keeps_the_highlight
- only an arrowed name is kept -> test_a_match_that_was_only_typed_to_is_kept
- an opened list kept on its old value -> test_with_nothing_chosen_the_highlight_follows_the_value
- typing keeps the old highlight -> test_typing_on_starts_at_the_first_match_again
- the kept name outlives the list -> test_a_refill_while_closed_leaves_nothing_highlighted_from_before
"""

from __future__ import annotations

import json

import pytest

from .combo import field, pick
from .test_combobox import CARD, EVENTS, _count, _events, _options
from .test_combobox_screens import _screen, fake_warehouse  # noqa: F401

pytestmark = pytest.mark.ui
pytest.importorskip("playwright.sync_api")


class Names:
    """Holds the reply to Refresh event names back until ``arrive``, as a warehouse would."""

    def __init__(self, page):
        self.page = page
        self.held: list = []
        page.route("**/api/event_values", lambda route: self.held.append(route))

    def refresh(self):
        self.page.click("#refresh-events")
        self.wait()

    def wait(self):
        for _ in range(50):
            if self.held:
                return
            self.page.wait_for_timeout(50)
        raise AssertionError("Refresh event names asked for nothing")

    def arrive(self, names):
        self.held.pop().fulfill(status=200, content_type="application/json",
                                body=json.dumps({"ok": True, "values": names}))
        self.page.wait_for_function("(want) => JSON.stringify([...eventNameCache].sort()) === want",
                                    arg=json.dumps(sorted(names), separators=(",", ":")))
        self.page.wait_for_timeout(50)


def _active(page, select=CARD):
    """The highlighted name, checked to be the one a screen reader is told about; None when there is none."""
    got = page.evaluate("""(sel) => { const box = document.querySelector(sel + ' + .fc-combo');
      const lit = [...box.querySelectorAll('li.active')];
      const told = box.querySelector('input').getAttribute('aria-activedescendant');
      return {lit: lit.map((li) => [li.id, li.textContent]), told}; }""", select)
    assert len(got["lit"]) <= 1, got
    assert got["told"] == (got["lit"][0][0] if got["lit"] else None), got
    return got["lit"][0][1] if got["lit"] else None


def _arrow_to(page, name, select=CARD):
    for _ in range(40):
        if _active(page, select) == name:
            return
        page.keyboard.press("ArrowDown")
    raise AssertionError(f"never reached {name}")


def _start(new_page, base_url, typed="report", to="report_exported"):
    ev = _events(new_page, base_url)
    names = Names(ev.page)
    names.refresh()
    field(ev.page, CARD).click()
    ev.page.keyboard.type(typed)
    if to:
        _arrow_to(ev.page, to)
    return ev, names


@pytest.mark.parametrize("screen, select", [
    ("events", CARD), ("funnel", ".step:first-child .step-event"), ("retention", "#card-start .card-pick")])
def test_enter_picks_the_highlighted_name_after_the_names_arrive(new_page, base_url, screen, select):
    s = _events(new_page, base_url) if screen == "events" else _screen(new_page, base_url, screen)
    page = s.page
    names = Names(page)
    names.refresh()
    field(page, select).click()
    page.keyboard.type("report")
    _arrow_to(page, "report_exported", select)
    names.arrive([*EVENTS, "zone_added"])
    assert _count(page, select) == "5 of 31 events"
    assert _active(page, select) == "report_exported"
    page.keyboard.press("Enter")
    assert page.input_value(select) == "report_exported"
    assert field(page, select).input_value() == "report_exported"
    assert s.errors == []


def test_a_name_that_moves_keeps_the_highlight(new_page, base_url):
    ev, names = _start(new_page, base_url)
    page = ev.page
    before = page.locator(f"{CARD} + .fc-combo li.active").get_attribute("id")
    names.arrive([*EVENTS, "a_report", "b_report"])
    assert _options(page, CARD)[:3] == ["a_report", "b_report", "report_created"]
    assert _active(page) == "report_exported"
    assert page.locator(f"{CARD} + .fc-combo li.active").get_attribute("id") != before
    page.keyboard.press("ArrowDown")
    assert _active(page) == "report_shared"
    page.keyboard.press("ArrowUp")
    page.keyboard.press("Enter")
    assert page.input_value(CARD) == "report_exported"
    assert ev.errors == []


def test_a_name_that_has_gone_is_not_replaced(new_page, base_url):
    ev, names = _start(new_page, base_url)
    page = ev.page
    names.arrive([n for n in EVENTS if n != "report_exported"])
    assert _count(page, CARD) == "4 of 29 events"
    assert _active(page) is None
    page.keyboard.press("Enter")
    assert page.input_value(CARD) == "signup_completed"
    # The list stays open, and an arrow starts again.
    assert field(page, CARD).get_attribute("aria-expanded") == "true"
    page.keyboard.press("ArrowDown")
    assert _active(page) == "report_created"
    page.keyboard.press("Enter")
    assert page.input_value(CARD) == "report_created"
    assert ev.errors == []


def test_a_name_that_comes_back_is_highlighted_again(new_page, base_url):
    ev, names = _start(new_page, base_url)
    page = ev.page
    names.arrive([n for n in EVENTS if n != "report_exported"])
    assert _active(page) is None
    # Asked from the page: a click on Refresh would leave the field and close the list.
    page.evaluate("document.getElementById('refresh-events').click()")
    names.wait()
    names.arrive(EVENTS)
    assert _active(page) == "report_exported"
    page.keyboard.press("Enter")
    assert page.input_value(CARD) == "report_exported"
    assert ev.errors == []


def test_a_list_filled_in_steps_keeps_the_highlight(new_page, base_url):
    """A page may empty the select, set its value and only then add the rest: each step redraws the list."""
    ev, _ = _start(new_page, base_url)
    page = ev.page
    page.evaluate("""(sel) => { const s = document.querySelector(sel);
      const all = [...s.options].map((o) => [o.value, o.textContent]);
      s.innerHTML = '';
      all.slice(0, 5).forEach(([v, t]) => s.append(new Option(t, v)));
      s.value = all[1][0];
      all.slice(5).forEach(([v, t]) => s.append(new Option(t, v)));
      s.value = 'signup_completed'; }""", CARD)
    page.wait_for_timeout(50)
    assert _active(page) == "report_exported"
    assert ev.errors == []


def test_a_match_that_was_only_typed_to_is_kept(new_page, base_url):
    ev, names = _start(new_page, base_url, to=None)
    page = ev.page
    assert _active(page) == "report_created"
    names.arrive([*EVENTS, "a_report"])
    assert _options(page, CARD)[0] == "a_report"
    assert _active(page) == "report_created"
    page.keyboard.press("Enter")
    assert page.input_value(CARD) == "report_created"
    assert ev.errors == []


def test_a_search_made_before_its_names_arrive_starts_at_the_first_match(new_page, base_url):
    ev, names = _start(new_page, base_url, typed="zone", to=None)
    page = ev.page
    assert _active(page) is None
    names.arrive([*EVENTS, "zone_added", "zone_removed"])
    assert _active(page) == "zone_added"
    page.keyboard.press("Enter")
    assert page.input_value(CARD) == "zone_added"
    assert ev.errors == []


def test_with_nothing_chosen_the_highlight_follows_the_value(new_page, base_url):
    ev, names = _start(new_page, base_url, typed="", to=None)
    page = ev.page
    assert _active(page) == "signup_completed"
    names.arrive([*EVENTS, "a_first"])
    assert _active(page) == "signup_completed"
    page.evaluate("(sel) => { document.querySelector(sel).value = 'member_opened'; }", CARD)
    assert _active(page) == "member_opened"
    page.keyboard.press("Enter")
    assert page.input_value(CARD) == "member_opened"
    assert ev.errors == []


def test_an_arrowed_name_is_kept_with_nothing_typed(new_page, base_url):
    ev, names = _start(new_page, base_url, typed="", to="signup_failed")
    page = ev.page
    names.arrive([*EVENTS, "a_first"])
    assert _active(page) == "signup_failed"
    page.keyboard.press("Enter")
    assert page.input_value(CARD) == "signup_failed"
    assert ev.errors == []


def test_typing_on_starts_at_the_first_match_again(new_page, base_url):
    ev, names = _start(new_page, base_url)
    page = ev.page
    names.arrive([*EVENTS, "zone_added"])
    page.keyboard.type("_")
    assert _active(page) == "report_created"
    assert ev.errors == []


def test_the_pointer_neither_moves_the_highlight_nor_picks_across_a_refill(new_page, base_url):
    ev, names = _start(new_page, base_url)
    page = ev.page
    row = page.locator(f"{CARD} + .fc-combo [role=option]", has_text="report_viewed")
    row.hover()
    assert _active(page) == "report_exported"
    page.mouse.down()
    names.arrive([*EVENTS, "a_report", "b_report"])
    page.mouse.up()
    assert page.input_value(CARD) == "signup_completed"
    assert _active(page) == "report_exported"
    # A whole click afterwards picks what is under it.
    row.click()
    assert page.input_value(CARD) == "report_viewed"
    assert ev.errors == []


def test_a_refill_while_closed_leaves_nothing_highlighted_from_before(new_page, base_url):
    ev, names = _start(new_page, base_url)
    page = ev.page
    page.keyboard.press("Escape")
    names.arrive([*EVENTS, "a_report"])
    assert field(page, CARD).get_attribute("aria-expanded") == "false"
    assert field(page, CARD).get_attribute("aria-activedescendant") is None
    page.keyboard.press("Enter")
    assert page.input_value(CARD) == "signup_completed"
    page.keyboard.press("ArrowDown")
    assert _active(page) == "signup_completed"
    pick(page, CARD, "a_report")
    assert ev.errors == []


def test_the_list_scrolls_to_keep_the_highlight_in_view(new_page, base_url):
    ev, names = _start(new_page, base_url, typed="e", to="report_exported")
    page = ev.page
    names.arrive([*EVENTS, *[f"aa_event_{i:02}" for i in range(40)]])
    assert _active(page) == "report_exported"
    seen = page.evaluate("""(sel) => { const box = document.querySelector(sel + ' + .fc-combo');
      const l = box.querySelector('ul').getBoundingClientRect(), r = box.querySelector('li.active').getBoundingClientRect();
      return {above: r.top - l.top, below: l.bottom - r.bottom, scrolled: box.querySelector('ul').scrollTop}; }""", CARD)
    assert seen["above"] >= -0.5 and seen["below"] >= -0.5 and seen["scrolled"] > 0, seen
    assert ev.errors == []
