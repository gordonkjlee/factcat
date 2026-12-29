"""Setup shows and keeps the stored name and timezone: opening it chooses nothing (both kinds).

Saves are the app's own; only the login check and the pickers' lists are answered here.

Mutations that must fail:
- put "User" back in config.DEFAULTS -> test_opening_setup_writes_no_name[no key], test_folding_a_panel_writes_no_name
- put "User" back as seedEntityName's fallback, or let it write the preset's plural
  -> test_opening_setup_writes_no_name
- keep the old plural when Other is picked -> test_other_does_not_keep_the_last_plural
- or the old singular -> test_other_picked_again_starts_empty
- drop syncUnnamedRow from the entity change, or syncPickedColumns from resetFollowing
  -> test_the_first_row_names_the_id_column
- sync on every change in resetFollowing, not only when the columns go
  -> test_an_epoch_unit_is_sampled_once_per_pick
- show the timezone for an unknown type -> test_the_timezone_is_asked_only_for_a_column_with_none
- let an unknown type reach seedEventTimeStored, or blank the epoch unit
  -> test_a_stored_time_setting_survives_missing_types
- drop syncPickedColumns from loadStep -> test_types_that_arrive_late_are_used
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from factcat.warehouses import ADAPTERS
from factcat_app.config import MAPPING_LOCK

from .combo import pick
from .test_setup_job_access import every_driver_counts_as_installed  # noqa: F401

pytestmark = pytest.mark.ui
pytest.importorskip("playwright.sync_api")

KINDS = tuple(ADAPTERS)
CONNECTION = {
    "bigquery": {"kind": "bigquery", "project": "synthetic-project", "location": "EU", "dataset": "analytics",
                 "table_name": "events", "table": "analytics.events"},
    "snowflake": {"kind": "snowflake", "account": "xy12345", "user": "ANALYST_USER", "snowflake_auth": "key_pair",
                  "private_key_path": "rsa_key.p8", "role": "ANALYST", "warehouse": "WH", "database": "ANALYTICS",
                  "schema": "PUBLIC", "table_name": "events", "table": "ANALYTICS.PUBLIC.events"},
}
INSTANT = {"bigquery": "TIMESTAMP", "snowflake": "TIMESTAMP_TZ"}
WALL = {"bigquery": "DATETIME", "snowflake": "TIMESTAMP_NTZ"}
UNIX = {"bigquery": "INT64", "snowflake": "NUMBER"}
STORED = ("entity_label", "entity_label_plural")
FIRST_ROW = "(account_id, the column's name)"


def _columns(kind):
    text = "STRING" if kind == "bigquery" else "TEXT"
    return [{"name": "account_id", "type": text}, {"name": "seat_id", "type": text},
            {"name": "occurred_at", "type": INSTANT[kind]}, {"name": "local_at", "type": WALL[kind]},
            {"name": "unix_at", "type": UNIX[kind]}, {"name": "event_name", "type": text}]


def _stored() -> dict:
    # The app saves from this process: under its lock, no read meets a file being swapped.
    with MAPPING_LOCK:
        return json.loads(Path(os.environ["FACTCAT_CONFIG"]).read_text(encoding="utf-8"))


class Setup:
    """``columns``: "ok" answers the column list, "fail" refuses it, "hold" waits for ``release``."""

    def __init__(self, new_page, base_url, kind, columns="ok", **mapping):
        self.kind, self.url, self.columns = kind, base_url, columns
        self.held: list = []
        self.errors: list[str] = []
        self.form_saves = 0
        self.page = new_page(viewport={"width": 1440, "height": 1000})
        self.page.on("pageerror", lambda e: self.errors.append(str(e)))
        self.page.on("response", self._answered)
        lists = {"job_access": {"status": "ok"}, "write_access": {"status": "ok"}, "layout": {},
                 "roles": {"roles": ["ANALYST"]}, "warehouses": {"warehouses": ["WH"]},
                 "schemas": {"schemas": ["PUBLIC"]}, "infer_epoch": {},
                 "datasets": {"datasets": ["analytics", "ANALYTICS"]},
                 "tables": {"tables": [{"id": "events", "kind": "table"}, {"id": "orders", "kind": "table"}]}}
        for name, answer in lists.items():
            self.page.route(f"**/api/{name}", lambda r, *, a=answer: self._json(r, {"ok": True, **a}))
        self.page.route("**/api/columns", self._columns)
        base = {**CONNECTION[kind], "entity": "account_id", "event_time": "occurred_at", "event_column": "event_name",
                "event_time_tz": "instant", "managed_mode": "off"}
        if columns == "ok":  # Otherwise the file does not hold the types either.
            base["columns"] = _columns(kind)
        Path(os.environ["FACTCAT_CONFIG"]).write_text(json.dumps({**base, **mapping}), encoding="utf-8")
        self.open()

    def open(self, saved=True):
        self.page.goto(self.url + "/setup")
        self.page.wait_for_load_state("load")
        if saved:
            self.wait_saves(1)

    def _answered(self, response):
        if response.url.endswith("/api/save") and "query_row_limit" in (response.request.post_data or ""):
            self.form_saves += 1

    def _json(self, route, body):
        route.fulfill(status=200, content_type="application/json", body=json.dumps(body))

    def _columns(self, route):
        answer = {"ok": True, "columns": _columns(self.kind)}
        if self.columns == "fail":
            answer = {"ok": False, "error": "no access"}
        if self.columns == "hold":
            self.held.append(lambda: self._json(route, answer))
        else:
            self._json(route, answer)

    def release(self):
        assert self.held, "the page never asked for the columns"
        for answer in self.held:
            answer()
        self.held.clear()

    def wait_saves(self, count):
        """Until the whole form has been saved ``count`` times since the last call."""
        waited = 0
        while self.form_saves < count and waited < 10_000:
            self.page.wait_for_timeout(50)
            waited += 50
        assert self.form_saves >= count, "the form was not saved"
        self.form_saves = 0

    def edit_unrelated(self):
        self.page.fill("#query_row_limit", "5000")
        self.wait_saves(1)
        assert str(_stored()["query_row_limit"]) == "5000"

    def shown_name(self):
        return self.page.evaluate(
            "() => document.getElementById('entity_label_choice').selectedOptions[0].textContent")

    def asks_timezone(self):
        return self.page.locator("#event-time-tz-wrap").is_visible()


HELD = {
    "blank": ({"entity_label": "", "entity_label_plural": ""}, FIRST_ROW, ("", ""), "account_id"),
    "no key": ({}, FIRST_ROW, ("", ""), "account_id"),
    "null": ({"entity_label": None, "entity_label_plural": None}, FIRST_ROW, ("", ""), "account_id"),
    "user": ({"entity_label": "User", "entity_label_plural": "Users"}, "User", ("User", "Users"), "Users"),
    "own plural": ({"entity_label": "User", "entity_label_plural": "People"}, "User", ("User", "People"), "People"),
    "kid": ({"entity_label": "Kid", "entity_label_plural": "Kids"}, "Other", ("Kid", "Kids"), "Kids"),
}


@pytest.mark.parametrize("held", HELD)
@pytest.mark.parametrize("kind", KINDS)
def test_opening_setup_writes_no_name(new_page, base_url, kind, held):
    mapping, shown, kept, words = HELD[held]
    s = Setup(new_page, base_url, kind, **mapping)
    assert s.shown_name() == shown
    assert tuple(_stored()[k] for k in STORED) == kept
    s.edit_unrelated()
    assert tuple(_stored()[k] for k in STORED) == kept
    for screen, sel in (("events", "select[name=measure] option[value=uniques]"),
                        ("funnel", "#result-table th:nth-child(2)"), ("retention", "#table-entities")):
        s.page.goto(f"{base_url}/{screen}")
        got = s.page.locator(sel).first.text_content().strip()
        assert got == ("Unique " + words if screen == "events" else words), screen
    assert s.errors == []


@pytest.mark.parametrize("kind", KINDS)
def test_folding_a_panel_writes_no_name(new_page, base_url, kind):
    s = Setup(new_page, base_url, kind)
    raw = _stored()
    for key in STORED:
        raw.pop(key)
    Path(os.environ["FACTCAT_CONFIG"]).write_text(json.dumps(raw), encoding="utf-8")
    s.page.goto(base_url + "/events")
    s.page.wait_for_load_state("networkidle")
    with s.page.expect_response(lambda r: r.request.method == "POST" and "/save" in r.url):
        s.page.locator(".pane-toggle").first.click()
    assert tuple(_stored()[k] for k in STORED) == ("", "")
    assert s.errors == []


@pytest.mark.parametrize("kind", KINDS)
def test_the_first_row_names_the_id_column(new_page, base_url, kind):
    s = Setup(new_page, base_url, kind)
    pick(s.page, "#entity", "seat_id")
    assert s.shown_name() == "(seat_id, the column's name)"
    s.columns = "hold"  # Before the new table's columns arrive.
    pick(s.page, "#table_name", "orders")
    assert s.shown_name() == "(the column's name)"
    assert s.errors == []


def test_a_new_mapping_starts_on_the_first_row(new_page, base_url):
    Path(os.environ["FACTCAT_CONFIG"]).write_text("{}", encoding="utf-8")
    page = new_page()
    page.goto(base_url + "/setup")
    page.wait_for_load_state("load")
    rows = page.locator("#entity_label_choice option").all_text_contents()
    assert rows == ["(the column's name)", "User", "Customer", "Account", "Subscription", "Other"]
    assert page.locator("#entity_label_choice").input_value() == ""


def test_the_first_row_can_be_chosen_again(new_page, base_url):
    s = Setup(new_page, base_url, "bigquery", entity_label="Account", entity_label_plural="Accounts")
    s.page.select_option("#entity_label_choice", label=FIRST_ROW)
    s.wait_saves(1)
    assert tuple(_stored()[k] for k in STORED) == ("", "")


def test_other_left_empty_goes_back_to_the_first_row(new_page, base_url):
    s = Setup(new_page, base_url, "bigquery", entity_label="User", entity_label_plural="Users")
    s.page.select_option("#entity_label_choice", label="Other")
    s.wait_saves(1)
    assert tuple(_stored()[k] for k in STORED) == ("", "")
    s.open()
    assert s.shown_name() == FIRST_ROW
    assert tuple(_stored()[k] for k in STORED) == ("", "")


def test_other_does_not_keep_the_last_plural(new_page, base_url):
    s = Setup(new_page, base_url, "bigquery", entity_label="User", entity_label_plural="Users")
    s.page.select_option("#entity_label_choice", label="Other")
    assert s.page.locator("#entity_label_plural").input_value() == ""
    s.wait_saves(1)
    s.page.fill("#entity_label_other", "Kid")
    s.wait_saves(1)
    s.page.goto(base_url + "/retention")
    assert s.page.text_content("#table-entities") == "Kids"


def test_other_picked_again_starts_empty(new_page, base_url):
    s = Setup(new_page, base_url, "bigquery", entity_label="Child", entity_label_plural="Children")
    for name in ("User", "Other"):
        s.page.select_option("#entity_label_choice", label=name)
    boxes = [s.page.locator(sel).input_value() for sel in ("#entity_label_other", "#entity_label_plural")]
    assert boxes == ["", ""]


@pytest.mark.parametrize("kind", KINDS)
def test_the_timezone_is_asked_only_for_a_column_with_none(new_page, base_url, kind):
    s = Setup(new_page, base_url, kind, event_time="", event_time_tz="utc")
    assert not s.asks_timezone()
    pick(s.page, "#event_time", "local_at")
    assert s.asks_timezone()
    pick(s.page, "#event_time", "occurred_at")
    assert not s.asks_timezone()
    pick(s.page, "#event_time", "local_at")
    assert s.asks_timezone()
    s.columns = "hold"
    pick(s.page, "#table_name", "orders")
    assert not s.asks_timezone(), "the question stayed after its column was cleared"
    assert s.errors == []


@pytest.mark.parametrize("kind", KINDS)
def test_an_epoch_unit_is_sampled_once_per_pick(new_page, base_url, kind):
    s = Setup(new_page, base_url, kind)
    asked = []
    s.page.on("request", lambda r: asked.append(r.url) if r.url.endswith("/api/infer_epoch") else None)
    pick(s.page, "#event_time", "unix_at")
    s.wait_saves(1)
    assert len(asked) == 1


@pytest.mark.parametrize("columns", ("hold", "fail"))
@pytest.mark.parametrize("stored", [
    {"event_time_tz": "instant"},
    {"event_time": "local_at", "event_time_tz": "Europe/Berlin"},
    {"event_time": "unix_at", "event_time_tz": "utc", "event_time_epoch": "milliseconds"},
], ids=["instant", "named zone", "epoch"])
@pytest.mark.parametrize("kind", KINDS)
def test_a_stored_time_setting_survives_missing_types(new_page, base_url, kind, stored, columns):
    s = Setup(new_page, base_url, kind, columns=columns, **stored)
    s.edit_unrelated()
    assert not s.asks_timezone()
    now = _stored()
    assert {k: now[k] for k in stored} == stored
    assert s.errors == []


@pytest.mark.parametrize(("column", "tz", "asked"), [
    ("occurred_at", "instant", False), ("local_at", "Europe/Berlin", True)])
@pytest.mark.parametrize("kind", KINDS)
def test_types_that_arrive_late_are_used(new_page, base_url, kind, column, tz, asked):
    s = Setup(new_page, base_url, kind, columns="hold", event_time=column, event_time_tz=tz)
    assert not s.asks_timezone()
    s.release()
    s.page.wait_for_function("() => document.querySelector('#event_time').selectedOptions[0].dataset.type")
    assert s.asks_timezone() is asked
    s.edit_unrelated()
    assert _stored()["event_time_tz"] == tz
    if asked:
        assert s.page.locator("#event_time_storage_tz").input_value() == tz
    assert s.errors == []
