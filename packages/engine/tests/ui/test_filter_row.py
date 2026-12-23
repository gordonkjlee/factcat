"""The filter row on Funnel and Retention, in a real browser. The warehouse is never asked.

Both screens include the Events filter row (components/filter-row). These tests
drive it there: the typed column list, the value input that follows the type,
date parts, list pills, saved chip-shaped filters reopening as rows, and every
kind of edit reaching the working copy the screen autosaves.

Mutations that must fail:
- Remove on a row calls no filterChanged() -> test_every_kind_of_filter_edit_reaches_the_working_copy
- Retention's filterColumns() reads Setup's columns on another table
  -> test_retention_on_another_table_offers_that_tables_columns
- a saved number goes into a number box with its thousands separator
  -> test_a_saved_number_reopens_in_its_box_on_events (and the saved-chip test)
- the add control is rendered with t() instead of tHtml() -> test_the_row_speaks_the_users_wording
- the add control goes back into the card's head row -> test_the_add_control_sits_under_the_event_it_filters
- a Snowflake type name dropped from FILTER_UI.type_family
  -> test_snowflake_columns_get_the_same_row_as_their_bigquery_twins
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from .test_volume_pane import MAPPING as EVENTS_MAPPING
from .test_volume_pane import _open as _open_events

pytestmark = pytest.mark.ui
pytest.importorskip("playwright.sync_api")

COLUMNS = [
    {"name": "account_id", "type": "STRING"}, {"name": "occurred_at", "type": "TIMESTAMP"},
    {"name": "event_name", "type": "STRING"}, {"name": "amount", "type": "FLOAT64"},
    {"name": "signup_date", "type": "DATE"}, {"name": "country", "type": "STRING"},
    {"name": "plan", "type": "STRING"},
]
# The shape the filter chips saved: column, type, op, value, value_to; a list was one string.
CHIPS = [
    {"column": "amount", "type": "FLOAT64", "op": "gte", "value": "1250.5", "value_to": ""},
    {"column": "signup_date", "type": "DATE", "op": "on_or_after", "value": "2026-01-01", "value_to": ""},
    {"column": "country", "type": "STRING", "op": "is_any_of", "value": "GB, US", "value_to": ""},
    {"column": "plan", "type": "STRING", "op": "is", "value": "pro", "value_to": ""},
    {"column": "dropped_col", "type": "STRING", "op": "is", "value": "x", "value_to": ""},
]
MAPPING = {
    "kind": "bigquery", "project": "proj-a", "location": "EU", "table": "proj-a.analytics.events",
    "entity": "account_id", "event_time": "occurred_at", "event_column": "event_name",
    "event_names": ["signup_completed", "invoice_paid"], "columns": COLUMNS, "managed_mode": "off",
}
SCREENS = {
    "funnel": {"host": ".step:first-child .step-filters", "add": ".step:first-child .step-filters > .add-card-filter",
               "event": ".step:first-child .step-event + .fc-combo", "save": "/api/funnel/save"},
    "retention": {"host": "#card-start .card-filters", "add": "#card-start .card-filters > .add-card-filter",
                  "event": "#card-start .card-pick + .fc-combo", "save": "/api/retention/save"},
}


def _mapping(screen: str, filters: list[dict]) -> dict:
    if screen == "funnel":
        return {**MAPPING, "funnel_steps": [
            {"mode": "event", "event": "signup_completed", "filters": filters, "sql": ""},
            {"mode": "event", "event": "invoice_paid", "filters": [], "sql": ""},
        ]}
    return {**MAPPING,
            "retention_start": {"mode": "event", "event": "signup_completed", "filters": filters, "sql": ""},
            "retention_return": {"mode": "event", "event": "invoice_paid", "filters": [], "sql": ""}}


class Screen:
    def __init__(self, page, screen):
        self.page = page
        self.screen = screen
        self.host = SCREENS[screen]["host"]
        self.saves: list[dict] = []
        self.errors: list[str] = []
        page.on("pageerror", lambda e: self.errors.append(str(e)))
        ok = json.dumps({"ok": True})
        page.route(f"**{SCREENS[screen]['save']}", self._save)
        page.route(f"**/api/{screen}/estimate", lambda r: r.fulfill(
            status=200, content_type="application/json",
            body=json.dumps({"ok": True, "bytes": None, "cap": None, "over_cap": False, "supported": False})))
        page.route(f"**/api/{screen}/sql", lambda r: r.fulfill(
            status=200, content_type="application/json", body=json.dumps({"ok": True, "sql": "SELECT 1"})))
        page.route(f"**/api/{screen}/run", lambda r: r.fulfill(status=200, content_type="application/json", body=ok))
        page.route("**/api/event_values", lambda r: r.fulfill(
            status=200, content_type="application/json",
            body=json.dumps({"ok": True, "values": MAPPING["event_names"]})))

    def _save(self, route):
        self.saves.append(json.loads(route.request.post_data or "{}"))
        route.continue_()

    def rows(self):
        return self.page.locator(f"{self.host} .filter-line")

    def row(self, i=0):
        return self.rows().nth(i)

    def add(self):
        self.page.click(SCREENS[self.screen]["add"], timeout=30000)
        return self.row(self.rows().count() - 1)

    def saved_until(self, before, check):
        """Whether a save after the first ``before`` ones carries filters passing ``check``.

        Room for a slow runner: an edit's save arrives late there, never not at all.
        """
        for _ in range(150):
            if len(self.saves) > before and check(self.saved_filters()):
                return True
            self.page.wait_for_timeout(100)
        return False

    def saved_filters(self):
        last = self.saves[-1]
        card = last["funnel_steps"][0] if self.screen == "funnel" else last["retention_start"]
        return card["filters"]


def _open(new_page, base_url, screen, filters=(), mapping=None, vocab="plain") -> Screen:
    Path(os.environ["FACTCAT_CONFIG"]).write_text(
        json.dumps(mapping or _mapping(screen, list(filters))), encoding="utf-8")
    Path(os.environ["FACTCAT_PREFS"]).write_text(json.dumps({"vocab": vocab}), encoding="utf-8")
    page = new_page(viewport={"width": 1440, "height": 1000})
    s = Screen(page, screen)
    page.goto(f"{base_url}/{screen}")
    # Ready when its catalogue loads have answered and the filter card is built, not after a fixed pause.
    page.wait_for_load_state("networkidle")
    page.wait_for_selector(SCREENS[screen]["add"], state="attached", timeout=15000)
    return s


def _pick_column(row, name):
    """Pick a column as a person does: click the row's column field, type its name, press Enter."""
    row.locator(".fc-combo-input").click()
    row.page.keyboard.type(name)
    row.page.keyboard.press("Enter")
    assert row.locator(".filter-column").input_value() == name


@pytest.mark.parametrize("screen", SCREENS)
def test_the_column_list_names_each_columns_type(new_page, base_url, screen):
    s = _open(new_page, base_url, screen)
    row = s.add()
    labels = row.locator(".filter-column option").all_inner_texts()
    assert "amount (FLOAT64)" in labels and "signup_date (DATE)" in labels and "plan (STRING)" in labels
    assert labels[-1] == "SQL expression…"
    # Focus lands in the type-to-filter field that stands for the new row's column list.
    assert s.page.evaluate("""(host) => document.activeElement
      === [...document.querySelectorAll(host + " .filter-line")].pop().querySelector(".fc-combo-input")""", s.host)
    assert s.errors == []


@pytest.mark.parametrize("screen", SCREENS)
def test_a_numeric_column_gives_a_number_input(new_page, base_url, screen):
    s = _open(new_page, base_url, screen)
    row = s.add()
    _pick_column(row, "amount")
    assert row.locator(".filter-value").get_attribute("type") == "number"
    ops = row.locator(".filter-op option").all_inner_texts()
    assert "at least (≥)" in ops and "contains" not in ops
    assert row.locator(".filter-case").is_hidden()


@pytest.mark.parametrize("screen", SCREENS)
def test_a_date_column_offers_date_parts_and_a_period_picker(new_page, base_url, screen):
    s = _open(new_page, base_url, screen)
    row = s.add()
    _pick_column(row, "signup_date")
    part = row.locator(".filter-part")
    assert part.is_visible()
    assert row.locator(".filter-value").get_attribute("type") == "date"
    part.select_option("month")
    assert row.locator(".filter-month").is_visible() and row.locator(".filter-value").is_hidden()
    row.locator(".filter-month").fill("2026-05")
    row.locator(".filter-month").dispatch_event("change")
    assert s.saved_until(0, lambda f: (f[0]["column"], f[0]["date_part"], f[0]["value"], f[0]["type"])
                         == ("signup_date", "month", "2026-05-01", "DATE")), s.saves[-1:]


@pytest.mark.parametrize("screen", SCREENS)
def test_a_list_operator_makes_pills(new_page, base_url, screen):
    s = _open(new_page, base_url, screen)
    row = s.add()
    _pick_column(row, "country")
    row.locator(".filter-op").select_option("is_any_of")
    box = row.locator(".filter-pills-input")
    for value in ("GB", "US"):
        box.fill(value)
        box.press("Enter")
    assert [p.strip() for p in row.locator(".filter-pill > span").all_inner_texts()] == ["GB", "US"]
    assert s.saved_until(0, lambda f: f[0]["values"] == ["GB", "US"] and f[0]["op"] == "is_any_of")


@pytest.mark.parametrize("screen", SCREENS)
def test_a_saved_chip_filter_reopens_as_a_row_with_its_values(new_page, base_url, screen):
    s = _open(new_page, base_url, screen, filters=CHIPS)
    assert s.rows().count() == len(CHIPS)
    amount, date, country, plan, dropped = (s.row(i) for i in range(5))
    assert amount.locator(".filter-column").input_value() == "amount"
    assert amount.locator(".filter-op").input_value() == "gte"
    assert amount.locator(".filter-value").get_attribute("type") == "number"
    assert amount.locator(".filter-value").input_value() == "1250.5"
    assert date.locator(".filter-op").input_value() == "on_or_after"
    assert date.locator(".filter-value").input_value() == "2026-01-01"
    assert date.locator(".filter-part").is_visible() and date.locator(".filter-part").input_value() == ""
    assert [p.strip() for p in country.locator(".filter-pill > span").all_inner_texts()] == ["GB", "US"]
    assert plan.locator(".filter-value").input_value() == "pro"
    # A column the list no longer has is kept, not swapped for another.
    assert dropped.locator(".filter-column").input_value() == "dropped_col"
    read = s.page.evaluate(f"""() => [...document.querySelectorAll("{s.host} .filter-line")].map(readFilterLine)""")
    assert [(r["column"], r["op"], r["value"]) for r in read] == [
        ("amount", "gte", "1250.5"), ("signup_date", "on_or_after", "2026-01-01"),
        ("country", "is_any_of", "GB\nUS"), ("plan", "is", "pro"), ("dropped_col", "is", "x")]
    assert read[2]["values"] == ["GB", "US"]
    assert s.saves == [], "opening a screen saved over its working copy"
    assert s.errors == []


EDITS = [
    ("value typed", lambda row: (row(3).locator(".filter-value").fill("team"), row(3).locator(".filter-value").press("Tab")),
     lambda f: f[3]["value"] == "team"),
    ("operator", lambda row: row(3).locator(".filter-op").select_option("is_not"), lambda f: f[3]["op"] == "is_not"),
    ("case sensitive", lambda row: row(3).locator(".filter-case-sensitive").uncheck(),
     lambda f: f[3]["case_sensitive"] is False),
    ("pill added", lambda row: (row(2).locator(".filter-pills-input").fill("DE"), row(2).locator(".filter-pills-input").press("Enter")),
     lambda f: f[2]["values"] == ["GB", "US", "DE"]),
    ("pill removed", lambda row: row(2).locator(".filter-pill button").first.click(),
     lambda f: f[2]["values"] == ["US", "DE"]),
    ("date part", lambda row: row(1).locator(".filter-part").select_option("month"),
     lambda f: f[1]["date_part"] == "month"),
    ("column", lambda row: _pick_column(row(0), "plan"), lambda f: f[0]["column"] == "plan"),
    ("row removed", lambda row: row(4).locator(".filter-remove").click(), lambda f: len(f) == 4),
]


@pytest.mark.parametrize("screen", SCREENS)
def test_every_kind_of_filter_edit_reaches_the_working_copy(new_page, base_url, screen):
    """The screen autosaves its working copy; each edit must arrive there."""
    s = _open(new_page, base_url, screen, filters=CHIPS)
    s.page.set_default_timeout(15000)
    missed = []
    for name, act, check in EDITS:
        before = len(s.saves)
        try:
            act(s.row)
        except Exception as exc:  # noqa: BLE001 - an edit the walk could not make is reported with the rest
            missed.append(f"{name}: {str(exc).splitlines()[0]}")
            continue
        if not s.saved_until(before, check):
            missed.append(name)
    assert missed == [], missed
    assert s.errors == []


@pytest.mark.parametrize("screen", SCREENS)
@pytest.mark.parametrize(("vocab", "add", "column_label", "sql_option"), [
    ("plain", "Add filter", "Filter column", "SQL expression…"),
    ("sql", "WHERE", "column", "SQL…"),
])
def test_the_row_speaks_the_users_wording(new_page, base_url, screen, vocab, add, column_label, sql_option):
    s = _open(new_page, base_url, screen, vocab=vocab)
    assert s.page.inner_text(SCREENS[screen]["add"]).strip() == add
    code = s.page.locator(SCREENS[screen]["add"] + " code.fc-sql")
    assert code.count() == (1 if vocab == "sql" else 0)
    if vocab == "sql":
        # The shared code.fc-sql rule reaches this page: monospace on a wash, as on Events.
        style = code.evaluate("(el) => [getComputedStyle(el).fontFamily, getComputedStyle(el).backgroundColor]")
        assert "monospace" in style[0] and style[1] not in ("rgba(0, 0, 0, 0)", "transparent"), style
    row = s.add()
    assert row.locator(".filter-column").get_attribute("aria-label") == column_label
    assert row.locator(".filter-column option").all_inner_texts()[-1] == sql_option


def test_retention_on_another_table_offers_that_tables_columns(new_page, base_url):
    source = {"mode": "table", "dataset": "analytics", "table_name": "seats", "table": "analytics.seats",
              "entity": "seat_id", "event_time": "seen_at", "event_time_tz": "instant",
              "columns": [{"name": "seat_id", "type": "STRING"}, {"name": "seen_at", "type": "TIMESTAMP"},
                          {"name": "tier", "type": "STRING"}],
              "lists": {"dataset": ["analytics"], "table_name": ["seats"]}}
    s = _open(new_page, base_url, "retention", mapping={**_mapping("retention", []), "retention_source": source})
    got = s.page.evaluate("() => [filterColumns().map((c) => c.name), filterEventTime()]")
    assert got == [["seat_id", "seen_at", "tier"], "seen_at"]
    assert "amount" not in json.dumps(got)
    s.page.click("#source-mode-setup")
    assert s.page.evaluate("() => filterColumns().map((c) => c.name)") == [c["name"] for c in COLUMNS]
    assert s.page.evaluate("() => filterEventTime()") == "occurred_at"
    assert s.errors == []


@pytest.mark.parametrize(("thousands", "decimal", "shown"), [
    ("comma", "period", "1250.5"),
    ("period", "comma", "1.250,5"),
])
def test_a_saved_number_reopens_in_its_box_on_events(new_page, base_url, thousands, decimal, shown):
    """A number input refuses a thousands separator, so a saved 1250.5 must not come back as 1,250.5."""
    Path(os.environ["FACTCAT_PREFS"]).write_text(
        json.dumps({"thousand_sep": thousands, "decimal_sep": decimal}), encoding="utf-8")
    series = [{"event": "signup_completed", "measure": "uniques",
               "filters": [{"column": "amount", "type": "FLOAT64", "op": "gte", "value": "1250.5"}]}]
    ev = _open_events(new_page, base_url, {**EVENTS_MAPPING, "columns": COLUMNS, "series": series})
    box = ev.page.locator(".event-card .filter-line .filter-value")
    assert box.input_value() == shown
    got = ev.page.evaluate("() => readFilterLine(document.querySelector('.event-card .filter-line')).value")
    assert got == "1250.5"
    assert ev.errors == []


@pytest.mark.parametrize("screen", SCREENS)
def test_the_add_control_sits_under_the_event_it_filters(new_page, base_url, screen):
    """As on Events: inside the filters, under the event, left edges lined up; new rows go above it."""
    s = _open(new_page, base_url, screen, filters=CHIPS[:1])
    box = s.page.evaluate("""([host, add, event]) => {
      const r = (sel) => document.querySelector(sel).getBoundingClientRect();
      return {host: r(host), add: r(add), event: r(event)};
    }""", [SCREENS[screen]["host"], SCREENS[screen]["add"], SCREENS[screen]["event"]])
    assert abs(box["host"]["left"] - box["event"]["left"]) <= 1, box
    assert box["add"]["top"] >= box["event"]["bottom"], box
    s.add()
    # The add control follows every row (a card's mode switch may sit after it, never a row).
    assert s.page.evaluate(f"""() => {{ const kids = [...document.querySelector("{s.host}").children];
      const add = kids.findIndex((e) => e.classList.contains("add-card-filter"));
      return add > kids.findLastIndex((e) => e.classList.contains("filter-line"))
        && kids.slice(add + 1).every((e) => !e.classList.contains("filter-line")); }}""")
    assert s.rows().count() == 2


# Each Snowflake type beside the BigQuery type of the same family.
TWINS = {"plan": ("STRING", "VARCHAR"), "seats": ("INT64", "NUMBER"),
         "renewed_at": ("TIMESTAMP", "TIMESTAMP_TZ")}


def _row_offer(s: Screen, column: str) -> tuple[list[str], list[str] | None]:
    row = s.add()
    _pick_column(row, column)
    ops = row.locator(".filter-op option").all_inner_texts()
    part = row.locator(".filter-part")
    parts = part.locator("option").all_inner_texts() if part.is_visible() else None
    return ops, parts


def test_snowflake_columns_get_the_same_row_as_their_bigquery_twins(new_page, base_url):
    """A Snowflake VARCHAR, NUMBER or TIMESTAMP_TZ column offers the operators
    and date parts of BigQuery's STRING, INT64 and TIMESTAMP, not is-null only."""
    offers = {}
    for side, mapping in (("bigquery", MAPPING), ("snowflake", {
        "kind": "snowflake", "account": "acme-demo", "user": "ANALYST", "warehouse": "DEMO_WH",
        "database": "ANALYTICS", "schema": "MARTS", "table": "ANALYTICS.MARTS.EVENTS",
        "private_key_path": "rsa_key.p8", "entity": "ACCOUNT_ID", "event_time": "OCCURRED_AT",
        "event_column": "EVENT_NAME", "event_time_tz": "instant",
        "event_names": MAPPING["event_names"], "managed_mode": "off",
    })):
        idx = 0 if side == "bigquery" else 1
        cols = [{"name": "account_id" if idx == 0 else "ACCOUNT_ID", "type": ("STRING", "VARCHAR")[idx]},
                {"name": "occurred_at" if idx == 0 else "OCCURRED_AT", "type": ("TIMESTAMP", "TIMESTAMP_TZ")[idx]},
                {"name": "event_name" if idx == 0 else "EVENT_NAME", "type": ("STRING", "VARCHAR")[idx]}]
        cols += [{"name": name, "type": types[idx]} for name, types in TWINS.items()]
        base = {**mapping, "columns": cols}
        s = _open(new_page, base_url, "funnel", mapping={**_mapping("funnel", []), **base})
        offers[side] = {name: _row_offer(s, name) for name in TWINS}
        assert s.errors == [], (side, s.errors)
    for name in TWINS:
        assert offers["snowflake"][name] == offers["bigquery"][name], name
    ops, parts = offers["snowflake"]["renewed_at"]
    assert parts and len(ops) > 2
