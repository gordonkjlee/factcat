"""One press answers one question: the second half of a double click or a double Enter does nothing.

The question's box comes and goes under the pointer, and Cancel hands the focus back, so a
second press could land on whatever is there next, on this page or on the one that opens.

Mutations that must fail:
- the second click of a double click is let through (``e.detail > 1`` out of ``fcPress``'s listener)
- the second Enter is let through (``fcSwallow`` out of the keydown listener)
- a quick Enter or Space is swallowed anywhere (``fcPress.on`` out of that listener), or after
  another key or the mouse (``-Infinity`` out of either listener)
- a click without a count is taken for a second one (``e.detail > 1`` turned into ``!== 1``)
- a page does not start with its first press spent (``spent: true`` out of ``fcPress``)
"""

from __future__ import annotations

import pytest

from factcat_app import config, reports
from factcat_app.config import load

from .combo import pick
from .test_reload_keeps_edit import KEPT, PICK, SCREENS, _open, _ready, _reload, fake_warehouse  # noqa: F401
from .test_reports import _said, _settle, _stored, _wait_state
from .test_run_keeps_edit import EDIT, FIRST, _until

pytestmark = pytest.mark.ui
pytest.importorskip("playwright.sync_api")

LATER = "invoice_paid"
GAP_MS = 120
# Every press that reaches the page, kept across the page it opens. One on the bare root is on a
# page that has no control yet: the script that ignores it is in the head, before any of them.
SEEN = """for (const type of ["mousedown", "click"]) document.addEventListener(type, (e) => {
  if (e.target !== document.documentElement) sessionStorage.setItem("seen", (sessionStorage.getItem("seen") || "") + type + ":" + (e.target.id || e.target.textContent.trim().slice(0, 30)) + "|");
});"""
SAVE, SKIP = {"new": "Save, then start new", "open": "Save, then open"}, {"new": "Start new without saving", "open": "Open without saving"}


def _saved(screen):
    return {r["name"]: KEPT[screen](r["form"]) for r in _stored()}


def _working(screen):
    return {key: load()[key] for key in (*config.REPORT_KEYS[screen], config.OPEN_REPORT_KEYS[screen])}


def _change(screen, name):
    """What another tab does: open that report and edit it."""
    reports.open_report(next(r["id"] for r in _stored() if r["name"] == name), force=True)
    config.save({key: value for key, value in {
        "event_value": FIRST, "series": [{"event": FIRST}], "funnel_steps": [{"event": FIRST}, {"event": LATER}],
        "retention_start": {**(load().get("retention_start") or {}), "event": FIRST},
    }.items() if key in config.REPORT_KEYS[screen]})


def _asked(new_page, base_url, where):
    """The question about "Mine", which has an unsaved change."""
    screen = "funnel" if where == "reports" else where
    s = _open(new_page, base_url, screen)
    page = s.page
    page.add_init_script(SEEN)
    page.fill("#report-name", "Mine")
    page.click("#report-save")
    _wait_state(page, "Saved ")
    mine = _stored()[0]["id"]
    pick(page, PICK[screen], LATER)
    _wait_state(page, "Unsaved changes")
    _settle(page)
    reports.save_current(screen, load(), "Elsewhere", as_new=True)
    reports.save_current(screen, load(), "Third", as_new=True)
    reports.open_report(mine, force=True)
    _reload(page)
    _ready(page)
    pick(page, PICK[screen], EDIT)
    _wait_state(page, "Unsaved changes")
    _settle(page)
    if where == "reports":
        page.goto(f"{base_url}/reports")
        page.wait_for_load_state("networkidle")
        page.click('#reports-list tr[data-name="Third"] .report-open')
    else:
        page.click("#report-menu-btn")
        page.click('#report-menu [data-action="new"]')
    page.locator("#report-ask .callout").wait_for()
    return s, page, screen


def _press_twice(page, name, how):
    button = page.get_by_role("button", name=name, exact=True)
    page.evaluate("sessionStorage.setItem('seen', '')")
    if how == "Enter":
        button.focus()
        page.keyboard.press("Enter")
        page.wait_for_timeout(GAP_MS)
        page.keyboard.press("Enter")
        return
    box = button.bounding_box()
    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    for n in (1, 2):
        page.mouse.down(click_count=n)
        page.mouse.up(click_count=n)
        page.wait_for_timeout(GAP_MS)


@pytest.mark.parametrize("how", ["click", "Enter"])
@pytest.mark.parametrize("answer", ["save", "skip", "cancel", "save-moved", "skip-moved"])
@pytest.mark.parametrize("where", [*SCREENS, "reports"])
def test_a_double_press_on_the_question_is_one_answer(new_page, base_url, where, answer, how):
    s, page, screen = _asked(new_page, base_url, where)
    moved, act = answer.endswith("-moved"), "open" if where == "reports" else "new"
    if moved:
        _change(screen, "Elsewhere")
    before, stored = _working(screen), _saved(screen)
    name = "Cancel" if answer == "cancel" else (SAVE if answer.startswith("save") else SKIP)[act]
    _press_twice(page, name, how)
    if answer in ("save", "skip"):
        page.wait_for_url(lambda url: "reports" not in url)
        _ready(page)
    elif moved and where != "reports":
        _said(page, reports.MOVED_ON)
    page.wait_for_timeout(400)
    page.wait_for_load_state("networkidle")
    seen = page.evaluate("sessionStorage.getItem('seen')").strip("|").split("|")
    assert seen == ([f"mousedown:{name}"] if how == "click" else []) + [f"click:{name}"]
    kept = answer == "save" or answer == "save-moved" and where != "reports"
    assert _saved(screen) == {**stored, "Mine": EDIT if kept else FIRST}
    if answer not in ("save", "skip"):
        assert _working(screen) == before and page.is_hidden("#report-ask .callout")
    else:
        opened = load()[config.OPEN_REPORT_KEYS[screen]]
        assert opened == ("" if act == "new" else next(r["id"] for r in _stored() if r["name"] == "Third"))
    if where == "reports" and moved:
        assert page.url.endswith("/reports") and page.locator("#reports-list tbody tr").count() == 3
    assert page.is_hidden("#report-menu") if where != "reports" else True
    assert s.errors == []


def test_a_first_press_always_counts(new_page, base_url):
    """Only a repeat of the same press is ignored, and only on the box or where the focus went."""
    s, page, _ = _asked(new_page, base_url, "funnel")
    box, menu = page.locator("#report-ask .callout"), page.locator("#report-menu")

    def ask():
        page.click("#report-menu-btn")
        page.click('#report-menu [data-action="new"]')
        box.wait_for()

    # Opened by a click, so the first Enter is the first press. Then typing in a field, at once.
    page.get_by_role("button", name="Cancel").focus()
    page.keyboard.press("Enter")
    page.focus("#report-name")
    page.keyboard.press("End")
    page.keyboard.type("  a  b")
    assert box.is_hidden() and page.input_value("#report-name") == "Mine  a  b"
    page.keyboard.press("Escape")
    # Cancelled by Enter, asked again with the mouse, and Enter again, all at once.
    ask()
    page.get_by_role("button", name="Cancel").focus()
    page.keyboard.press("Enter")
    assert box.is_hidden()
    ask()
    page.get_by_role("button", name="Cancel").focus()
    page.keyboard.press("Enter")
    assert box.is_hidden()
    # Enter on the control beside the one that got the focus back.
    ask()
    page.get_by_role("button", name="Cancel").focus()
    page.keyboard.press("Enter")
    page.keyboard.press("Shift+Tab")
    page.keyboard.press("Tab")
    page.keyboard.press("Enter")
    menu.wait_for()
    # The keyboard all the way: another key in between, so this Enter is a press of its own.
    page.keyboard.press("End")
    assert page.evaluate("document.getElementById('report-menu').getAttribute('aria-activedescendant')")
    page.locator('#report-menu [data-action="new"]').click()
    box.wait_for()
    page.keyboard.press("Tab")
    page.keyboard.press("Tab")
    page.keyboard.press("Enter")
    page.wait_for_timeout(50)
    assert box.is_hidden()
    assert s.errors == []


def test_a_click_from_assistive_software_counts(new_page, base_url):
    """It carries no click count, and may come right after another press."""
    s, page, _ = _asked(new_page, base_url, "funnel")
    menu, box = page.locator("#report-menu"), page.locator("#report-ask .callout")
    count = page.evaluate("""() => new Promise((done) => {
      const cancel = [...document.querySelectorAll("#report-ask button")].pop();
      document.addEventListener("click", (e) => done(e.detail), { once: true });
      cancel.click();
    })""")
    assert count == 0 and box.is_hidden()
    page.evaluate("document.getElementById('report-menu-btn').click()")
    assert menu.is_visible()
    page.evaluate("document.querySelector('#report-menu [data-action=\"new\"]').click()")
    box.wait_for()
    with page.expect_navigation():
        page.evaluate("[...document.querySelectorAll('#report-ask button')][1].click()")
    assert load()[config.OPEN_REPORT_KEYS["funnel"]] == "" and s.errors == []
