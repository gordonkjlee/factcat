"""Type-to-filter lists on Funnel, Retention, Setup and Preferences, driven by clicks and typing.

The component's own behaviour (Escape, Tab, groups, the live count) is proved on Events in
test_combobox.py; here each screen proves its long lists take typing, a pick reaches the hidden
select and its listeners, and the value comes back after a reload.

Mutations that must fail:
- a screen's list left native (its entry dropped from that page's ``fcComboboxes``) -> that screen's test
- the field's own typing reaches the page (``stopPropagation`` off the field's input and change)
  -> test_typing_a_zone_does_not_save_until_one_is_picked, test_typing_a_dataset_does_not_save
- a default with an empty value worded as a prompt ("the event's own time", "The timestamp")
  -> test_retention_cards_and_the_start_date_take_typing, test_another_tables_parts_and_zone_take_typing
- the zone row centred, so its label drops to the middle of an open list
  -> test_another_tables_parts_and_zone_take_typing
- a blank row drawn with no height -> test_a_blank_row_is_a_full_line
- a disabled Setup field drawn like a live one -> test_a_disabled_setup_list_is_a_disabled_field
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from .combo import field, pick
from .test_report_layout import MAPPING as SCREEN_MAPPING
from .test_report_layout import OTHER_SOURCE, Screen, _Fake
from .test_setup_job_access import BQ, _open as _open_setup, every_driver_counts_as_installed  # noqa: F401

pytestmark = pytest.mark.ui
pytest.importorskip("playwright.sync_api")

REPORTS = ["report_created", "report_deleted", "report_exported", "report_shared", "report_viewed"]
OTHERS = [f"{w}_{v}" for w in ("signup", "invoice", "workspace", "member", "dashboard")
          for v in ("started", "completed", "failed", "opened", "closed")]
EVENTS = sorted(REPORTS + OTHERS)
COLUMNS = SCREEN_MAPPING["columns"] + [
    {"name": n, "type": "STRING"} for n in ("billing_plan", "country", "region", "seat_band")
] + [{"name": "signed_up_at", "type": "TIMESTAMP"}, {"name": "trial_started_at", "type": "TIMESTAMP"}]


@pytest.fixture(autouse=True)
def fake_warehouse(monkeypatch):
    monkeypatch.setattr("factcat_app.main.connect", lambda kind, **kw: _Fake(kind))


def _options(page, select):
    return page.locator(f"{select} + .fc-combo [role=listbox] [role=option]").all_inner_texts()


def _count(page, select):
    return page.locator(f"{select} + .fc-combo .fc-combo-count").first.inner_text()


def _listen(page, select):
    """Count change events the page's own listeners would hear on the hidden select."""
    page.evaluate("""(sel) => { window.__heard = 0;
        document.querySelector(sel).addEventListener("change", () => { window.__heard += 1; }); }""", select)


def _screen(new_page, base_url, screen, **extra):
    s = Screen(new_page, base_url, screen, **{"event_names": EVENTS, "columns": COLUMNS, **extra})
    page = s.page
    # Nothing here should ask the warehouse to list names: the event cache is the list.
    page.route("**/api/event_values", lambda r: r.fulfill(
        status=200, content_type="application/json", body=json.dumps({"ok": True, "values": EVENTS})))
    return s


def _filter_then_pick(page, select, typed, words, first):
    """Type into the field, check the list narrowed to names that contain it, press Enter."""
    box = field(page, select)
    box.click()
    page.keyboard.type(typed)
    shown = [name for name in _options(page, select) if not name.startswith("(")]
    assert shown and all(typed.lower() in name.lower() for name in shown), shown
    total = page.locator(f"{select} option").evaluate_all(
        "els => els.filter((o) => o.value && !o.value.startsWith('__')).length")
    assert _count(page, select) == f"{len(shown)} of {total} {words}"
    assert page.locator(f"{select} + .fc-combo li.active").inner_text() == first
    page.keyboard.press("Enter")
    assert page.input_value(select) == first
    assert box.input_value() == first
    assert box.get_attribute("aria-expanded") == "false"


# --- Funnel ---------------------------------------------------------------------


def test_a_funnel_step_and_its_filter_column_take_typing(new_page, base_url):
    s = _screen(new_page, base_url, "funnel")
    page = s.page
    step = ".step:first-child .step-event"
    assert field(page, step).input_value() == "signup_completed"
    _listen(page, step)
    _filter_then_pick(page, step, "PORT", "events", "report_created")
    assert page.evaluate("window.__heard") == 1
    page.click(".step:first-child .add-card-filter")
    pick(page, ".step:first-child .filter-line .filter-column", "billing_plan")
    assert s.saved("funnel_steps", lambda steps: steps[0]["event"] == "report_created"
                   and steps[0]["filters"] and steps[0]["filters"][0]["column"] == "billing_plan", tries=150)
    s.open()
    assert field(page, step).input_value() == "report_created"
    assert page.input_value(step) == "report_created"
    assert page.input_value(".step:first-child .filter-line .filter-column") == "billing_plan"
    assert field(page, ".step:first-child .filter-line .filter-column").input_value().startswith("billing_plan")
    assert s.errors == []


def test_a_new_funnel_step_takes_typing(new_page, base_url):
    s = _screen(new_page, base_url, "funnel")
    page = s.page
    page.click("#add-step")
    pick(page, ".step:last-child .step-event", "member_opened")
    assert s.errors == []


# --- Retention ------------------------------------------------------------------


def test_retention_cards_and_the_start_date_take_typing(new_page, base_url):
    s = _screen(new_page, base_url, "retention")
    page = s.page
    start = "#card-start .card-pick"
    _listen(page, start)
    _filter_then_pick(page, start, "invoice", "events", "invoice_closed")
    assert page.evaluate("window.__heard") == 1
    # "(any event)" is a mode, not a name: it stays at the top while filtering.
    ret = "#card-return .card-pick"
    field(page, ret).click()
    page.keyboard.type("shared")
    assert _options(page, ret) == ["(any event)", "report_shared"]
    page.keyboard.press("Enter")
    assert page.input_value(ret) == "report_shared"
    page.click("#entry-time-open")
    # The default is a real choice with an empty value: worded as a mode, it stays first while typing.
    field(page, "#entry-time").click()
    page.keyboard.type("trial")
    assert _options(page, "#entry-time") == ["(the event's own time)", "trial_started_at"]
    page.keyboard.press("Enter")
    assert page.input_value("#entry-time") == "trial_started_at"
    assert s.saved("retention_start", lambda st: st["event"] == "invoice_closed" and st["entry_time"] == "trial_started_at")
    s.open()
    assert field(page, start).input_value() == "invoice_closed"
    assert field(page, ret).input_value() == "report_shared"
    assert page.input_value("#entry-time") == "trial_started_at"
    assert field(page, "#entry-time").input_value() == "trial_started_at"
    assert s.errors == []


WALLCLOCK_SOURCE = {
    **OTHER_SOURCE, "event_time_tz": "UTC",
    "columns": [{"name": "subscription_id", "type": "STRING"}, {"name": "paid_at", "type": "DATETIME"},
                {"name": "renewed_at", "type": "DATETIME"}, {"name": "status", "type": "STRING"}],
    "lists": {"dataset": ["analytics", "billing", "billing_archive", "crm", "finance"], "table_name": ["payments"]},
}
ZONE_ROW = """() => { const r = (sel) => document.querySelector(sel).getBoundingClientRect();
  return {label: r("#src-tz-wrap label").top, field: r("#src-tz + .fc-combo .fc-combo-input").top,
          combo: r("#src-tz + .fc-combo").height}; }"""


def test_another_tables_parts_and_zone_take_typing(new_page, base_url):
    s = _screen(new_page, base_url, "retention", retention_source=WALLCLOCK_SOURCE)
    page = s.page
    assert page.is_visible("#src-tz + .fc-combo")
    # Started at's default is a mode row too: it stays while typing.
    field(page, "#src-entry").click()
    page.keyboard.type("renew")
    assert _options(page, "#src-entry") == ["(the timestamp)", "renewed_at"]
    page.keyboard.press("Escape")
    # Wide enough that the label and the field share a line (narrower, the field wraps under it).
    page.evaluate("() => document.getElementById('f').style.setProperty('--fc-config-col', '560px')")
    page.wait_for_timeout(200)
    closed = page.evaluate(ZONE_ROW)
    assert closed["field"] <= closed["label"] < closed["field"] + 20, closed
    _listen(page, "#src-tz")
    field(page, "#src-tz").click()
    opened = page.evaluate(ZONE_ROW)
    # The label keeps its place on the field's line whether the list is open or not.
    assert abs((opened["label"] - opened["field"]) - (closed["label"] - closed["field"])) <= 0.5, (closed, opened)
    page.keyboard.type("tokyo")
    assert _count(page, "#src-tz").endswith(" time zones") and _options(page, "#src-tz") == ["Asia/Tokyo"]
    page.keyboard.press("Enter")
    assert page.input_value("#src-tz") == "Asia/Tokyo" and page.evaluate("window.__heard") == 1
    assert s.saved("retention_source", lambda src: src.get("event_time_tz") == "Asia/Tokyo")
    _filter_then_pick(page, "#src-dataset", "arch", "datasets", "billing_archive")
    # A second search straight after a pick, in the field that still has focus.
    pick(page, "#src-dataset", "crm")
    assert s.saved("retention_source", lambda src: src.get("dataset") == "crm")
    assert s.errors == []


def test_another_tables_fields_fit_the_narrowest_panel(new_page, base_url):
    s = _screen(new_page, base_url, "retention", retention_source=WALLCLOCK_SOURCE)
    page = s.page
    page.evaluate("() => document.getElementById('f').style.setProperty('--fc-config-col', '256px')")
    # Under load the source lists may still be painting: wait for every field, not a fixed pause.
    page.wait_for_function("() => [...document.querySelectorAll('#source-box .fc-combo')].filter((b) => !b.hidden"
                           " && b.getBoundingClientRect().width).length === 6")
    got = page.evaluate("""() => { const panel = document.querySelector(".filters");
      const edge = panel.getBoundingClientRect().left + panel.clientWidth - parseFloat(getComputedStyle(panel).paddingRight);
      return {edge, fields: [...document.querySelectorAll("#source-box .fc-combo")].filter((b) => !b.hidden)
        .map((b) => [b.previousElementSibling.id, b.getBoundingClientRect().width, b.getBoundingClientRect().right])}; }""")
    assert len(got["fields"]) == 6, got
    assert all(right <= got["edge"] + 0.5 for _, _, right in got["fields"]), got
    assert all(width >= 60 for _, width, _ in got["fields"]), got
    assert s.errors == []


# --- Setup ----------------------------------------------------------------------

DATASETS = sorted(["analytics", "billing", "billing_archive", "crm", "finance", "marketing", "product",
                   "product_staging", "sales", "support", "web", "web_staging"])


def _setup(new_page, base_url, **lists):
    return _open_setup(new_page, base_url, {**BQ, "dataset": "analytics"}, lambda body: {"ok": True, "status": "ok"},
                       {"datasets": DATASETS, **lists})


def test_a_setup_dataset_takes_typing_and_is_saved(new_page, base_url):
    s = _setup(new_page, base_url)
    page = s.page
    page.wait_for_function("() => document.querySelectorAll('#dataset option').length > 2")
    assert field(page, "#dataset").is_enabled()
    _listen(page, "#dataset")
    _filter_then_pick(page, "#dataset", "bill", "datasets", "billing")
    assert page.evaluate("window.__heard") == 1
    for _ in range(40):
        if any(body.get("dataset") == "billing" for body in s.saves):
            break
        page.wait_for_timeout(100)
    assert any(body.get("dataset") == "billing" for body in s.saves), s.saves
    assert s.errors == []


def test_typing_a_dataset_does_not_save(new_page, base_url):
    s = _setup(new_page, base_url)
    page = s.page
    page.wait_for_function("() => document.querySelectorAll('#dataset option').length > 2")
    page.wait_for_timeout(1200)
    before = len(s.saves)
    field(page, "#dataset").click()
    page.keyboard.type("stag")
    assert _options(page, "#dataset") == ["product_staging", "web_staging"]
    page.wait_for_timeout(1500)
    assert len(s.saves) == before, "a search in a list is not an edit"
    page.keyboard.press("Escape")
    assert page.input_value("#dataset") == "analytics"
    assert s.errors == []


def test_a_blank_row_is_a_full_line(new_page, base_url):
    s = _setup(new_page, base_url)
    page = s.page
    page.wait_for_function("() => document.querySelectorAll('#dataset option').length > 2")
    field(page, "#dataset").click()
    rows = page.locator("#dataset + .fc-combo [role=option]")
    blank, named = rows.nth(0).bounding_box(), rows.nth(1).bounding_box()
    assert rows.nth(0).inner_text().strip() == ""
    assert blank["height"] >= named["height"] - 1, (blank, named)
    assert s.errors == []


def test_a_disabled_setup_list_is_a_disabled_field(new_page, base_url):
    # No project, so nothing can be listed: the field is as disabled as the select it stands for.
    s = _open_setup(new_page, base_url, {"kind": "bigquery"}, lambda body: {"ok": True, "status": "ok"})
    page = s.page
    assert page.is_disabled("#table_name")
    assert field(page, "#table_name").is_disabled()
    # And it looks it: the same fill as Setup's disabled selects, not the white of a live field.
    fills = page.evaluate("""() => [document.querySelector("#table_name + .fc-combo .fc-combo-input"),
      document.getElementById("table_name"), document.getElementById("project")]
      .map((el) => getComputedStyle(el).backgroundColor)""")
    assert fills[0] == fills[1] != fills[2], fills
    assert s.errors == []


# --- Preferences ----------------------------------------------------------------


class _Prefs:
    def __init__(self, new_page, base_url):
        Path(os.environ["FACTCAT_PREFS"]).write_text(json.dumps({"reporting_timezone": "UTC"}), encoding="utf-8")
        self.posts: list[dict] = []
        self.errors: list[str] = []
        self.page = new_page(viewport={"width": 1280, "height": 900})
        self.page.on("pageerror", lambda e: self.errors.append(str(e)))
        self.page.on("request", lambda r: self.posts.append(json.loads(r.post_data or "{}"))
                     if r.url.endswith("/api/preferences") and r.method == "POST" else None)
        self.page.goto(base_url + "/preferences")
        self.page.wait_for_load_state("networkidle")

    def wait_post(self, check, tries=40):
        for _ in range(tries):
            if any(check(p) for p in self.posts):
                return True
            self.page.wait_for_timeout(100)
        return False


def test_the_reporting_zone_takes_typing_and_comes_back(new_page, base_url):
    p = _Prefs(new_page, base_url)
    page = p.page
    zone = "#reporting_timezone"
    assert field(page, zone).input_value() == "UTC"
    _listen(page, zone)
    _filter_then_pick(page, zone, "tokyo", "time zones", "Asia/Tokyo")
    assert page.evaluate("window.__heard") == 1
    assert p.wait_post(lambda body: body.get("reporting_timezone") == "Asia/Tokyo"), p.posts
    page.reload()
    page.wait_for_load_state("networkidle")
    assert page.input_value(zone) == "Asia/Tokyo"
    assert field(page, zone).input_value() == "Asia/Tokyo"
    assert p.errors == []


def test_typing_a_zone_does_not_save_until_one_is_picked(new_page, base_url):
    p = _Prefs(new_page, base_url)
    page = p.page
    field(page, "#reporting_timezone").click()
    page.keyboard.type("york")
    assert _count(page, "#reporting_timezone").startswith("1 of ")
    page.wait_for_timeout(1500)
    assert p.posts == [], "a search in a list is not an edit"
    page.keyboard.press("ArrowDown")
    page.keyboard.press("Escape")
    page.wait_for_timeout(1000)
    assert p.posts == []
    assert page.input_value("#reporting_timezone") == "UTC"
    assert p.errors == []
