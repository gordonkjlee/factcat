"""Saved reports: the file, the three key lists, and the endpoints.

Nothing here generates SQL or reaches a warehouse; ``connect`` raises if asked.

Mutations that must fail:

- Save writes the working copy but leaves the report's form alone
  (``save_current``): ``test_save_again_writes_over_the_same_report``;
- an autosave also saves the open report:
  ``test_an_autosave_never_changes_a_saved_report``;
- Open copies the stored form as it is, instead of that kind's keys
  (``_replace``): ``test_opening_drops_keys_that_are_not_that_kinds_form``;
- the question is skipped (``_replace``):
  ``test_opening_over_unsaved_changes_asks_and_writes_nothing``;
- an unreadable file reads as empty (``_read``):
  ``test_an_unreadable_file_is_reported_and_never_written_over``;
- Undo gives the report a new id (``undo_delete``):
  ``test_delete_acts_at_once_and_undo_restores_the_same_id``;
- the lock is not taken (``save_current``):
  ``test_concurrent_saves_lose_nothing``;
- the file is written in place, not swapped in (``_write``):
  ``test_a_failed_write_leaves_the_old_file_and_the_working_copy``;
- a form key leaves ``EVENTS_KEYS``:
  ``test_form_key_lists_are_disjoint_and_every_mapping_key_is_placed`` and
  ``test_every_key_the_events_page_posts_is_placed``;
- the Events autosave also saves the open report, or lets a key through that
  is not an Events form key (``keep_working_copy``):
  ``test_the_events_autosave_keeps_the_working_copy_and_nothing_else``;
- the autosave stops comparing the report the page shows with the one open
  (``keep_working_copy``): ``test_an_autosave_from_a_tab_left_behind_is_refused``;
- that comparison reads the stored open id rather than the report the page
  was shown: ``test_an_open_id_the_page_cannot_show_does_not_lock_the_autosave``;
- an automatic chart title counts as a difference (``_events_essence``):
  ``test_a_stored_form_and_the_pages_spelling_of_it_are_one_form``;
- a title cleared on purpose reads as an automatic one (``_events_essence``):
  ``test_a_cleared_title_is_a_change_and_so_is_unlocking_it``;
- Undo relinks without checking the screen still shows the form it showed at
  the delete, or only when that form equals the saved one (``undo_delete``):
  ``test_undo_relinks_only_onto_the_form_it_was_deleted_from`` and
  ``test_undo_puts_back_a_report_that_had_unsaved_changes``;
- the Dates column sorts by its words (``_dates_key``):
  ``test_the_dates_column_sorts_by_what_the_range_is``;
- a file of version 0 is read (``_read``):
  ``test_an_unreadable_file_is_reported_and_never_written_over``;
- a failed mapping write leaves the new report behind (``_save_mapping``):
  ``test_a_mapping_that_cannot_be_written_undoes_the_save``;
- a rename counts as a save (``rename``): ``test_rename_is_immediate_and_not_a_change``;
- the write failure is not logged (``_reports_fail``):
  ``test_a_failed_write_is_logged_and_a_refusal_is_one_line``;
- a Funnel or Retention card's filters are compared as stored (``_card_filters``):
  ``test_a_saved_chip_filter_and_the_rows_spelling_of_it_are_one_form``;
- Funnel or Retention compared without its essence function, an automatic
  title compared, an empty step kept, No limit ignored, or the source's
  worked-out lists compared (``_funnel_essence``, ``_retention_essence``,
  ``_title``, ``_source``):
  ``test_what_the_funnel_and_retention_pages_derive_is_not_a_change`` and
  ``test_what_retentions_pickers_work_out_about_another_table_is_not_a_change``;
- a screen's save also writes the open report, keeps every key posted, or
  skips the tab-left-behind check (``_screen_save``):
  ``test_a_screen_save_keeps_the_working_copy_and_its_layout_and_never_a_report``;
- Open copies a Funnel or Retention stored form as it is (``_replace``):
  ``test_opening_leaves_setup_and_events_byte_identical``.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from factcat_app import prefs as prefs_mod
from factcat_app import reports
from factcat_app.config import (
    DEFAULTS,
    EVENTS_KEYS,
    FUNNEL_KEYS,
    OPEN_REPORT_KEYS,
    TURN_KEYS,
    REPORT_KEYS,
    RETENTION_KEYS,
    config_path,
    load,
    save,
)
from factcat_app.main import app, logger
from factcat_app.query import _now_in_zone, range_words

TEMPLATES = Path(__file__).parents[1] / "factcat_app" / "templates"

MAPPING = {
    "kind": "bigquery",
    "project": "proj-a",
    "location": "EU",
    "table": "proj-a.analytics.events",
    "entity": "account_id",
    "event_time": "occurred_at",
    "event_column": "event_name",
    "event_names": ["signup_completed"],
    "columns": [{"name": "plan", "type": "STRING"}],
    "catalog_lists": {"datasets": ["analytics"]},
    "managed_tables": {"columns": {"plan": {"bookmark": "b"}}},
    "pane_sql_open": True,
    "layout_config_px": 412,
}
# One changed key per kind, and a second value to change it to.
SAMPLE = {
    "events": ({"grain": "week", "chart_title": "Weekly signups", "chart_title_locked": True}, {"grain": "month"}),
    "funnel": ({"funnel_window_days": 14}, {"funnel_window_days": 3}),
    "retention": ({"retention_n_periods": 9}, {"retention_n_periods": 4}),
}
KINDS = sorted(REPORT_KEYS)

# Every key of the mapping file that is not a report's form, by what it is.
PROJECT_KEYS = {
    "kind", "project", "data_project", "location", "credentials", "account", "user", "warehouse",
    "database", "schema", "role", "private_key_path", "snowflake_auth", "dataset", "table_name",
    "table", "entity", "entity_label", "entity_label_plural", "event_time", "event_column",
    "week_start", "reporting_timezone", "event_time_tz", "event_time_epoch", "catalog_lookback_days",
    "write_project", "write_dataset", "write_database", "write_schema", "managed_mode",
    "managed_drop_days", "managed_refresh_days", "managed_lookback_days", "bytes_cap_gb",
    "query_row_limit",
}
CACHE_KEYS = {
    "event_names", "columns", "event_name_cache", "catalog_lists", "layout_cache", "managed_tables",
    "managed_last_sweep", "write_access_status",
}
PANE_AND_LAYOUT_KEYS = {
    "pane_chart_open", "pane_table_open", "pane_sql_open", "pane_volume_open", "layout_config_px",
    "layout_config_collapsed", "layout_chart_px", "layout_config_side",
    # Funnel's and Retention's own, under each screen's prefix.
    *(f"{screen}_{key}" for screen in ("funnel", "retention") for key in (
        "pane_chart_open", "pane_table_open", "pane_sql_open", "layout_config_px",
        "layout_config_collapsed", "layout_chart_px")),
    "retention_pane_cohorts_open",
}
# Read from old files only; the Events page does not post them.
LEGACY_KEYS = {"lookback_days", "range_preset", "breakdown_at"}
# Posted with every Events request and never part of a saved report.
POSTED_NOT_SAVED = {
    "thousand_sep", "decimal_sep", "override_cap", "volume_open", "query_row_limit_run",
}


@pytest.fixture()
def client(monkeypatch) -> TestClient:
    def no_warehouse(*args, **kwargs):
        raise AssertionError("a saved report must never reach the warehouse")

    monkeypatch.setattr("factcat_app.main.connect", no_warehouse)
    save(MAPPING)
    return TestClient(app)


def _file() -> dict:
    return json.loads(reports.reports_path().read_text(encoding="utf-8"))


def _stored(report_id: str) -> dict:
    return next(r for r in _file()["reports"] if r["id"] == report_id)


def _raw_mapping() -> dict[str, str]:
    raw = json.loads(config_path().read_text(encoding="utf-8"))
    return {key: json.dumps(value, sort_keys=True) for key, value in raw.items()}


def _post(client: TestClient, path: str, **body) -> dict:
    return client.post("/api/reports/" + path, json=body).json()


def _save(client: TestClient, kind: str, form: dict | None = None, **extra) -> dict:
    form = SAMPLE[kind][0] if form is None else form
    data = _post(client, "save", kind=kind, form=form, **extra)
    assert data["ok"], data
    return data["report"]


# --- the three key lists -----------------------------------------------------


def test_form_key_lists_are_disjoint_and_every_mapping_key_is_placed():
    """A new key in DEFAULTS must be put in a report's form or named as not one."""
    groups = [
        set(EVENTS_KEYS), set(FUNNEL_KEYS), set(RETENTION_KEYS), PROJECT_KEYS, CACHE_KEYS,
        PANE_AND_LAYOUT_KEYS, LEGACY_KEYS, set(OPEN_REPORT_KEYS.values()), set(TURN_KEYS.values()),
    ]
    for i, one in enumerate(groups):
        for other in groups[i + 1:]:
            assert not one & other, sorted(one & other)
    assert set().union(*groups) == set(DEFAULTS)
    assert len(EVENTS_KEYS) == len(set(EVENTS_KEYS))


def _events_page_posts() -> set[str]:
    page = (TEMPLATES / "index.html").read_text(encoding="utf-8")
    form = page[page.index('<form id="f"'):page.index("</form>")]
    for partial in re.findall(r'{% include "(components/[a-z-]+/[a-z-]+\.html)" %}', form):
        form += (TEMPLATES / partial).read_text(encoding="utf-8")
    body = page[page.index("function payload() {"):]
    body = body[:body.index("\n}\n")]
    return set(re.findall(r'\bname="([a-z_]+)"', form)) | set(re.findall(r"\bd\.([a-z_]+) = ", body))


def test_every_key_the_events_page_posts_is_placed():
    posted = _events_page_posts()
    assert {"series", "grain", "kind", "table", "chart_title"} <= posted
    assert posted - set(EVENTS_KEYS) - PROJECT_KEYS == POSTED_NOT_SAVED
    assert set(EVENTS_KEYS) <= posted


# --- the file ----------------------------------------------------------------


def test_a_saved_report_round_trips_through_the_file(client):
    first = _save(client, "events", name="Weekly signups by plan")
    second = _save(client, "events", name="Weekly signups by plan", as_new=True)
    data = _file()
    assert data["version"] == 1
    assert [r["id"] for r in data["reports"]] == [first["id"], second["id"]]
    assert first["id"] != second["id"]
    stored = data["reports"][0]
    assert stored["kind"] == "events" and stored["name"] == "Weekly signups by plan"
    assert set(stored["form"]) == set(EVENTS_KEYS)
    assert stored["form"]["grain"] == "week"
    assert "weekly" not in first["id"].lower()
    assert datetime.fromisoformat(stored["saved_at"]).tzinfo is not None
    assert stored["created_at"] == stored["saved_at"]


def test_a_saved_form_holds_only_that_kinds_keys(client):
    saved = _save(client, "events", {"grain": "week", "table": "other.table", "pane_sql_open": False, "bogus": 1})
    assert set(_stored(saved["id"])["form"]) == set(EVENTS_KEYS)
    assert load()["table"] == MAPPING["table"]


def test_a_failed_write_leaves_the_old_file_and_the_working_copy(client, monkeypatch):
    saved = _save(client, "events")
    before = reports.reports_path().read_bytes()
    mapping = config_path().read_bytes()

    def refuse(src, dst):
        raise PermissionError(13, "Access is denied")

    monkeypatch.setattr(os, "replace", refuse)
    res = client.post("/api/reports/save", json={"kind": "events", "form": {"grain": "month"}})
    assert res.status_code == 400
    assert "Access is denied" in res.json()["error"] and "Nothing was changed" in res.json()["error"]
    # The file by its full path: it is the person's own, and they have to find it.
    assert str(reports.reports_path()) in res.json()["error"]
    assert reports.reports_path().read_bytes() == before
    assert config_path().read_bytes() == mapping
    assert [p.name for p in reports.reports_path().parent.iterdir() if ".tmp" in p.name] == []
    assert _stored(saved["id"])["form"]["grain"] == "week"


def test_concurrent_saves_lose_nothing(client, monkeypatch):
    slow = reports._write

    def write(rows):
        time.sleep(0.01)
        slow(rows)

    monkeypatch.setattr(reports, "_write", write)
    errors: list[BaseException] = []

    def one(i: int) -> None:
        try:
            reports.save_current("events", {"grain": "week"}, f"report {i}", as_new=True)
        except BaseException as exc:  # noqa: BLE001 - reported below
            errors.append(exc)

    threads = [threading.Thread(target=one, args=(i,)) for i in range(12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert sorted(r["name"] for r in _file()["reports"]) == sorted(f"report {i}" for i in range(12))
    assert load()["table"] == MAPPING["table"]


UNREADABLE = {
    "not JSON": "{not json",
    "a list": "[]",
    "no version": json.dumps({"reports": []}),
    "a newer version": json.dumps({"version": 2, "reports": []}),
    "version 0": json.dumps({"version": 0, "reports": []}),
    "a negative version": json.dumps({"version": -1, "reports": []}),
    "reports is not a list": json.dumps({"version": 1, "reports": {}}),
    "a row with no id": json.dumps({"version": 1, "reports": [{"kind": "events", "form": {}}]}),
}


@pytest.mark.parametrize("case", sorted(UNREADABLE))
def test_an_unreadable_file_is_reported_and_never_written_over(client, case):
    path = reports.reports_path()
    path.write_text(UNREADABLE[case], encoding="utf-8")
    before = path.read_bytes()
    for call, body in (
        ("save", {"kind": "events", "form": {"grain": "week"}}),
        ("new", {"kind": "events", "force": True}),
        ("open", {"id": "x"}),
        ("delete", {"id": "x"}),
        ("duplicate", {"id": "x"}),
        ("rename", {"id": "x", "name": "y"}),
        ("revert", {"kind": "events"}),
    ):
        res = client.post("/api/reports/" + call, json=body)
        assert res.status_code == 400, call
        assert path.name in res.json()["error"]
    assert path.read_bytes() == before
    state = _post(client, "state", kind="events")["report"]
    # The cause first, where there is least room; then the person's own file, in full.
    assert state["label"] == "Not saved" and state["error"] == state["reason"] + " File: " + str(path)
    assert state["reason"] and "reports" in state["reason"] and str(path) not in state["reason"]
    page = client.get("/events").text
    assert re.search(r'id="report-save"[^>]*\bdisabled', page)
    listed = client.get("/reports").text
    assert 'id="reports-unreadable"' in listed and path.name in listed
    assert "will not write over" in listed
    assert path.read_bytes() == before


def test_a_newer_file_says_so(client):
    reports.reports_path().write_text(json.dumps({"version": 2, "reports": []}), encoding="utf-8")
    assert "newer Factcat" in _post(client, "state", kind="funnel")["report"]["error"]
    page = " ".join(client.get("/reports").text.split())
    assert "was written by a newer Factcat. Update Factcat to list and save reports." in page
    assert "repaired or moved away" not in page
    reports.reports_path().write_text("{", encoding="utf-8")
    assert "repaired or moved away" in client.get("/reports").text


def test_a_missing_file_is_an_empty_list(client):
    assert not reports.reports_path().exists()
    assert reports.listing() == {"error": "", "advice": "", "path": "", "rows": []}
    assert _post(client, "state", kind="events")["report"]["state"] == "unsaved"
    assert not reports.reports_path().exists()


# --- save, rename, duplicate, delete -----------------------------------------


@pytest.mark.parametrize("kind", KINDS)
def test_the_first_save_makes_a_report_and_the_working_copy_matches(client, kind):
    form, _ = SAMPLE[kind]
    state = _save(client, kind, name="  My   report ")
    assert state["state"] == "saved" and state["name"] == "My report"
    assert state["label"].startswith("Saved ") and state["label"] == "Saved " + state["saved_label"]
    cfg = load()
    assert cfg[OPEN_REPORT_KEYS[kind]] == state["id"]
    for key, value in form.items():
        assert cfg[key] == value
    assert set(_stored(state["id"])["form"]) == set(REPORT_KEYS[kind])
    assert [r["kind"] for r in _file()["reports"]] == [kind]


@pytest.mark.parametrize("kind", KINDS)
def test_save_again_writes_over_the_same_report(client, kind):
    first, second = SAMPLE[kind]
    saved = _save(client, kind)
    again = _save(client, kind, {**first, **second}, name="ignored once it has a name")
    assert again["id"] == saved["id"] and again["state"] == "saved"
    assert len(_file()["reports"]) == 1
    stored = _stored(saved["id"])
    for key, value in second.items():
        assert stored["form"][key] == value and load()[key] == value
    assert stored["name"] == saved["name"]


@pytest.mark.parametrize("kind", KINDS)
def test_the_state_follows_the_working_copy_and_revert_puts_the_saved_form_back(client, kind):
    first, second = SAMPLE[kind]
    saved = _save(client, kind)
    save(second)
    changed = _post(client, "state", kind=kind)["report"]
    assert changed["state"] == "changed" and changed["label"] == "Unsaved changes"
    assert changed["id"] == saved["id"]
    reverted = _post(client, "revert", kind=kind)
    assert reverted["ok"] and reverted["report"]["state"] == "saved"
    for key, value in first.items():
        assert load()[key] == value


def test_the_state_of_a_posted_form_ignores_how_the_page_spells_numbers(client):
    saved = _save(client, "events", {"grain": "week", "range_n": 12, "top_n": 8, "series": [{"event": "a", "window_days": 7}]})
    same = {"grain": "week", "range_n": "12", "top_n": "8", "series": [{"event": "a", "window_days": "7"}]}
    assert _post(client, "state", kind="events", form=same)["report"]["state"] == "saved"
    other = {**same, "range_n": "13"}
    assert _post(client, "state", kind="events", form=other)["report"]["state"] == "changed"
    assert _stored(saved["id"])["form"]["range_n"] == 12


# What the Events page posts for LEGACY once it has loaded it: the same chart,
# spelt the page's way (full cards, mirrors, an automatic title).
LEGACY = {
    "event_value": "signup_completed", "measure": "total", "breakdown_column": "plan", "grain": "week",
    "range_mode": "last", "range_n": 12, "range_unit": "week", "compare": "offset", "compare_n": 52,
    "compare_unit": "week",
    "filters": [{"column": "plan", "value": "pro"}],
}
AS_THE_PAGE_POSTS_IT = {
    "event_value": "signup_completed", "event_values": ["signup_completed"], "filters": [],
    "measure": "total", "on": "events", "of_column": "", "of_expr": "", "of_json_key": "", "window_days": 7,
    "series": [{
        "event": "signup_completed",
        "filters": [{"column": "plan", "json_key": "", "op": "is", "date_part": "", "value": "pro", "values": [],
                     "value_to": "", "value_time": "", "value_to_time": "", "expr": "", "type": "STRING",
                     "case_sensitive": True}],
        "measure": "total", "on": "events", "of_column": "", "of_json_key": "", "of_expr": "",
    }],
    "breakdown_column": "plan", "breakdown_expr": "", "breakdown_json_key": "",
    "breakdowns": [{"breakdown_column": "plan", "breakdown_json_key": "", "breakdown_expr": "",
                    "value_at": "event", "if_missing": "null", "fill_from_event": "", "fill_from_expr": ""}],
    "grain": "week", "range_mode": "last", "range_n": "12", "range_unit": "week",
    "include_current": False, "exclude_current": True, "compare": "offset", "compare_n": "52",
    "compare_unit": "week", "custom_kind": "absolute", "start_date": "", "end_date": "",
    "rel_start_n": "12", "rel_end_n": "0", "chart_type": "auto", "chart_labels": False,
    "chart_value_format": "auto", "chart_grid": "major",
    "chart_title": "Volume · signup_completed · by plan · Last 12 weeks", "chart_title_locked": False,
    "breakdown_by_series": False, "top_n": "8", "include_other": True, "exact": False,
}


def _legacy_report() -> str:
    reports.reports_path().write_text(json.dumps({"version": 1, "reports": [
        {"id": "legacy", "kind": "events", "name": "Hand made", "form": LEGACY,
         "saved_at": datetime.now(timezone.utc).isoformat()},
    ]}), encoding="utf-8")
    return "legacy"


CHIP_FILTERS = [
    {"column": "plan", "type": "STRING", "op": "is", "value": "pro", "value_to": ""},
    {"column": "country", "type": "STRING", "op": "is_any_of", "value": "GB, US", "value_to": ""},
]
# The same two filters as the filter row reads them back.
ROW_FILTERS = [
    {"column": "plan", "json_key": "", "op": "is", "date_part": "", "value": "pro", "values": [],
     "value_to": "", "value_time": "", "value_to_time": "", "expr": "", "type": "STRING",
     "case_sensitive": True},
    {"column": "country", "json_key": "", "op": "is_any_of", "date_part": "", "value": "GB\nUS",
     "values": ["GB", "US"], "value_to": "", "value_time": "", "value_to_time": "", "expr": "",
     "type": "STRING", "case_sensitive": True},
]


@pytest.mark.parametrize(("kind", "key", "card"), [
    ("funnel", "funnel_steps", lambda f: [{"mode": "event", "event": "a", "filters": f, "sql": ""}]),
    ("retention", "retention_start", lambda f: {"mode": "event", "event": "a", "filters": f, "sql": ""}),
])
def test_a_saved_chip_filter_and_the_rows_spelling_of_it_are_one_form(kind, key, card):
    """A report saved from filter chips reads "Saved" once the filter row has read it back."""
    assert reports.same_form(kind, {key: card(CHIP_FILTERS)}, {key: card(ROW_FILTERS)})
    changed = [dict(ROW_FILTERS[0]), {**ROW_FILTERS[1], "values": ["GB"], "value": "GB"}]
    assert not reports.same_form(kind, {key: card(CHIP_FILTERS)}, {key: card(changed)})
    insensitive = [{**ROW_FILTERS[0], "case_sensitive": False}, ROW_FILTERS[1]]
    assert not reports.same_form(kind, {key: card(CHIP_FILTERS)}, {key: card(insensitive)})


def test_a_stored_form_and_the_pages_spelling_of_it_are_one_form(client):
    """Opened, then Run (which writes the page's spelling): still "Saved"."""
    assert reports.same_form("events", LEGACY, AS_THE_PAGE_POSTS_IT)
    report_id = _legacy_report()
    assert _post(client, "open", id=report_id) == {"ok": True, "url": "/events"}
    assert _post(client, "state", kind="events")["report"]["state"] == "saved"
    assert _post(client, "state", kind="events", form=AS_THE_PAGE_POSTS_IT)["report"]["state"] == "saved"
    # Run and the autosave both write what the page posts.
    kept = client.post("/api/events/save", json=AS_THE_PAGE_POSTS_IT).json()
    assert kept["ok"] and kept["report"]["state"] == "saved"
    assert load()["chart_title"] == AS_THE_PAGE_POSTS_IT["chart_title"]
    assert [r["open"] for r in reports.listing()["rows"]] == ["open"]
    other = _save(client, "events", {"grain": "day"}, name="Other", as_new=True)
    assert _post(client, "open", id=report_id) == {"ok": True, "url": "/events"}
    client.post("/api/events/save", json=AS_THE_PAGE_POSTS_IT)
    assert _post(client, "open", id=other["id"]) == {"ok": True, "url": "/events"}
    assert _stored(report_id)["form"] == LEGACY


@pytest.mark.parametrize(
    "change",
    [
        {"grain": "month"},
        {"range_n": "13"},
        {"include_current": True, "exclude_current": False},
        {"compare": "previous"},
        {"compare_n": "53"},
        {"chart_type": "bar"},
        {"chart_title": "Mine", "chart_title_locked": True},
        {"top_n": "9"},
        {"exact": True},
        {"breakdowns": [], "breakdown_column": ""},
        {"series": [{**AS_THE_PAGE_POSTS_IT["series"][0], "measure": "uniques"}]},
        {"series": [{**AS_THE_PAGE_POSTS_IT["series"][0], "event": "invoice_paid"}]},
        {"series": [{**AS_THE_PAGE_POSTS_IT["series"][0], "filters": []}]},
        {"series": AS_THE_PAGE_POSTS_IT["series"] + [{"event": "invoice_paid", "filters": [], "measure": "total"}]},
    ],
    ids=lambda change: "+".join(change),
)
def test_a_real_change_is_still_a_change(client, change):
    _legacy_report()
    _post(client, "open", id="legacy")
    form = {**AS_THE_PAGE_POSTS_IT, **change}
    assert _post(client, "state", kind="events", form=form)["report"]["state"] == "changed"


def test_what_the_page_derives_is_not_a_change(client):
    saved = _save(client, "events", AS_THE_PAGE_POSTS_IT, name="One")
    for same in (
        {"chart_title": "Another automatic title"},
        {"event_value": "", "event_values": [], "measure": "uniques", "breakdown_column": ""},
        {"exclude_current": False},
        {"range_n": 12, "top_n": 8},
        {"start_date": "2020-01-01", "rel_start_n": 3},
        {"compare_n": 364, "compare_unit": "day"},
        {"series": AS_THE_PAGE_POSTS_IT["series"] + [{"event": "", "filters": [], "measure": "uniques", "on": "events"}]},
    ):
        form = {**AS_THE_PAGE_POSTS_IT, **same}
        assert _post(client, "state", kind="events", form=form)["report"]["state"] == "saved", same
    assert _stored(saved["id"])["form"]["chart_title"] == AS_THE_PAGE_POSTS_IT["chart_title"]


def test_a_cleared_title_is_a_change_and_so_is_unlocking_it(client):
    titled = {**AS_THE_PAGE_POSTS_IT, "chart_title": "Mine", "chart_title_locked": True}
    _save(client, "events", titled, name="One")

    def state(**change):
        return _post(client, "state", kind="events", form={**titled, **change})["report"]["state"]

    assert state() == "saved"
    assert state(chart_title="") == "changed"
    assert state(chart_title_locked=False) == "changed"
    assert state(chart_title="Mine ") == "changed"
    # An automatic title, then the title emptied by hand: the page shows none, and that is a change.
    _save(client, "events", AS_THE_PAGE_POSTS_IT, name="Two", as_new=True)
    emptied = {**AS_THE_PAGE_POSTS_IT, "chart_title": "", "chart_title_locked": True}
    assert _post(client, "state", kind="events", form=emptied)["report"]["state"] == "changed"
    _save(client, "events", emptied)
    assert _post(client, "state", kind="events", form=AS_THE_PAGE_POSTS_IT)["report"]["state"] == "changed"


def test_whitespace_the_query_trims_is_not_a_change(client):
    """Every value the query reads it trims first; the chart title it does not read."""
    card = AS_THE_PAGE_POSTS_IT["series"][0]
    _save(client, "events", AS_THE_PAGE_POSTS_IT, name="One")
    padded = {
        **AS_THE_PAGE_POSTS_IT,
        "series": [{**card, "event": " signup_completed ", "filters": [{**card["filters"][0], "value": "pro  "}]}],
        "breakdowns": [{**AS_THE_PAGE_POSTS_IT["breakdowns"][0], "breakdown_column": "plan "}],
    }
    assert _post(client, "state", kind="events", form=padded)["report"]["state"] == "saved"
    from factcat_app.query import _require_one, _single_expr
    assert _require_one({"value": "pro  "}) == "pro" and _single_expr(" a + 1 ", "of") == "a + 1"


def test_a_blank_events_page_is_not_work(client):
    """A blank page posts an automatic title and one empty card; that is the default form."""
    blank = {"chart_title": "Unique Users · Last 30 days", "include_current": True, "exclude_current": False,
             "series": [{"event": "", "filters": [], "measure": "uniques", "on": "events"}], "range_n": "30"}
    assert client.post("/api/events/save", json=blank).json()["ok"]
    assert _post(client, "new", kind="events", form=blank) == {"ok": True, "url": "/events"}
    one = _save(client, "funnel", name="Funnel one")
    assert reports.same_form("events", load(), DEFAULTS) and one["state"] == "saved"
    moved = {**blank, "grain": "week"}
    assert _post(client, "new", kind="events", form=moved, name="Typed")["ask"]["saved"] is False
    made = _post(client, "new", kind="events", form=moved, name="Typed", save_first=True)
    assert made == {"ok": True, "url": "/events"}
    assert [(r["name"], r["form"]["grain"]) for r in _file()["reports"] if r["kind"] == "events"] == [("Typed", "week")]
    assert load()["open_report_events"] == "" and load()["grain"] == DEFAULTS["grain"]


# --- the Events autosave -------------------------------------------------------


def test_the_events_autosave_keeps_the_working_copy_and_nothing_else(client):
    saved = _save(client, "events", name="One")
    stored, before = reports.reports_path().read_bytes(), _raw_mapping()
    posted = {
        **SAMPLE["events"][0], "grain": "month", "series": [{"event": "x"}],
        # What the page posts beside its form, and what a page should never be able to set.
        "kind": "snowflake", "project": "evil", "table": "evil.table", "entity": "evil_id",
        "week_start": "sunday", "bytes_cap_gb": "999", "catalog_lists": {}, "managed_tables": {},
        "pane_sql_open": False, "layout_config_px": 1, "funnel_window_days": 99,
        "retention_n_periods": 99, "open_report_events": "", "open_report_funnel": "x",
        "override_cap": True, "bogus": 1,
    }
    kept = client.post("/api/events/save", json=posted).json()
    assert kept["ok"] and kept["report"]["state"] == "changed" and kept["report"]["id"] == saved["id"]
    assert reports.reports_path().read_bytes() == stored
    after = _raw_mapping()
    # Preferences takes its two keys out of the file on its own; they are not this test's.
    moved = {key for key in before if key in after and before[key] != after[key]}
    assert moved == {"grain", "series"} and "bogus" not in after and "override_cap" not in after
    assert set(before) ^ set(after) <= {"week_start", "reporting_timezone"}
    assert load()["grain"] == "month" and load()["open_report_events"] == saved["id"]
    assert client.post("/api/events/save", json=["grain"]).status_code == 400


def test_an_edit_that_was_never_run_is_asked_about(client):
    """Open a report, change the range, go and open another: the edit is not lost unasked."""
    one = _save(client, "events", name="One")
    two = _save(client, "events", {"grain": "month"}, name="Two", as_new=True)
    _post(client, "open", id=one["id"])
    assert client.post("/api/events/save", json={**SAMPLE["events"][0], "range_n": "90"}).json()["ok"]
    rows = {r["name"]: r["open"] for r in reports.listing()["rows"]}
    assert rows == {"One": "changed", "Two": ""}
    assert "open · unsaved changes" in client.get("/reports").text
    asked = _post(client, "open", id=two["id"])
    assert asked["ask"]["lead"] == '"One" has unsaved changes.' and "url" not in asked
    assert load()["range_n"] == "90" and load()["open_report_events"] == one["id"]
    # And the page comes back with the edit and says so.
    page = client.get("/events").text
    assert 'role="status">Unsaved changes<' in page and 'name="range_n" type="number" min="1" max="3650" value="90"' in page


def test_an_autosave_that_cannot_be_written_says_so(client, monkeypatch):
    def refuse(data):
        raise PermissionError(13, "Access is denied")

    monkeypatch.setattr(reports, "save", refuse)
    res = client.post("/api/events/save", json={"grain": "month"})
    assert res.status_code == 400 and "Access is denied" in res.json()["error"]


def test_an_autosave_from_a_tab_left_behind_is_refused(client):
    """The page names the report it shows; once another tab has put a
    different one on the screen, its edits are not written over that one."""
    one = _save(client, "events", name="One")
    two = _save(client, "events", {"grain": "month"}, name="Two", as_new=True)
    before = _raw_mapping()
    res = client.post("/api/events/save", json={"grain": "hour", reports.SHOWN_KEY: one["id"]})
    assert res.status_code == 400 and res.json() == {"ok": False, "error": reports.MOVED_ON}
    assert _raw_mapping() == before and load()["open_report_events"] == two["id"]
    # A tab showing an unsaved form, after a report was opened: the same.
    assert client.post("/api/events/save", json={"grain": "hour", reports.SHOWN_KEY: ""}).status_code == 400
    assert _raw_mapping() == before
    # The tab that shows what is open saves as ever, and the marker is not kept.
    kept = client.post("/api/events/save", json={"grain": "hour", reports.SHOWN_KEY: two["id"]}).json()
    assert kept["ok"] and kept["report"]["id"] == two["id"] and load()["grain"] == "hour"
    assert reports.SHOWN_KEY not in json.loads(config_path().read_text(encoding="utf-8"))
    # Deleted elsewhere: the tab still showing it is told, the unsaved form's tab is not.
    _post(client, "delete", id=two["id"])
    assert client.post("/api/events/save", json={"grain": "day", reports.SHOWN_KEY: two["id"]}).status_code == 400
    assert client.post("/api/events/save", json={"grain": "day", reports.SHOWN_KEY: ""}).json()["ok"]


def test_an_open_id_the_page_cannot_show_does_not_lock_the_autosave(client):
    """The page shows no report when the open id names none, or the file
    cannot be read; what it sends is judged against what it was shown."""
    save({"open_report_events": "gone"})
    assert client.post("/api/events/save", json={"grain": "month", reports.SHOWN_KEY: ""}).json()["ok"]
    reports.reports_path().write_text("{not json", encoding="utf-8")
    assert client.post("/api/events/save", json={"grain": "week", reports.SHOWN_KEY: ""}).json()["ok"]
    assert load()["grain"] == "week"


# --- when a file cannot be written ---------------------------------------------


def test_a_mapping_that_cannot_be_written_undoes_the_save(client, monkeypatch):
    """The report is written first; if the working copy then fails, it is taken back."""
    real = reports.save

    def refuse(data):
        raise PermissionError(13, "Access is denied")

    monkeypatch.setattr(reports, "save", refuse)
    res = client.post("/api/reports/save", json={"kind": "events", "form": {"grain": "week"}, "name": "One"})
    assert res.status_code == 400
    assert str(config_path()) in res.json()["error"] and "Nothing was changed" in res.json()["error"]
    assert _file()["reports"] == []
    monkeypatch.setattr(reports, "save", real)
    saved = _save(client, "events", {"grain": "week"}, name="One")
    assert [r["name"] for r in _file()["reports"]] == ["One"]

    # Over an existing report: its old form stands.
    monkeypatch.setattr(reports, "save", refuse)
    assert client.post("/api/reports/save", json={"kind": "events", "form": {"grain": "month"}}).status_code == 400
    assert _stored(saved["id"])["form"]["grain"] == "week" and len(_file()["reports"]) == 1
    # A delete that cannot clear the screen's link does not happen, and has nothing to undo.
    assert client.post("/api/reports/delete", json={"id": saved["id"]}).status_code == 400
    assert [r["id"] for r in _file()["reports"]] == [saved["id"]]
    assert client.post("/api/reports/undo", json={"id": saved["id"]}).status_code == 400
    for call, body in (("revert", {"kind": "events"}), ("new", {"kind": "events", "force": True})):
        assert client.post("/api/reports/" + call, json=body).status_code == 400, call
    monkeypatch.setattr(reports, "save", real)
    assert _post(client, "state", kind="events")["report"]["state"] == "saved"


def test_undo_puts_back_a_report_that_had_unsaved_changes(client):
    one = _save(client, "events", name="One")
    save({"grain": "month"})
    assert _post(client, "state", kind="events")["report"]["state"] == "changed"
    gone = _post(client, "delete", id=one["id"])
    assert gone["report"]["state"] == "unsaved" and load()["grain"] == "month"
    back = _post(client, "undo", id=one["id"])
    assert back["report"]["state"] == "changed" and back["report"]["name"] == "One"
    assert load()["open_report_events"] == one["id"] and load()["grain"] == "month"
    assert [r["open"] for r in reports.listing()["rows"]] == ["changed"]


def test_the_dates_column_sorts_by_what_the_range_is(client):
    """Ranges that move with today first, shortest first; then typed dates by first day."""
    year = datetime.now(timezone.utc).year

    def fixed(start: str, end: str) -> dict:
        return {"range_mode": "custom", "custom_kind": "absolute", "start_date": start, "end_date": end}

    forms = {
        "last 12 weeks": ("events", {"grain": "week", "range_mode": "last", "range_n": 12, "range_unit": "week"}),
        "fixed, later": ("events", fixed(f"{year}-03-01", f"{year}-03-07")),
        "last 7 days": ("events", {"range_mode": "last", "range_n": 7, "range_unit": "day"}),
        "fixed, earlier": ("events", fixed(f"{year - 1}-11-23", f"{year - 1}-11-29")),
        "last 90 days": ("funnel", {"funnel_range": {"range_mode": "last", "range_n": 90, "range_unit": "day"}}),
        "yesterday": ("retention", {"retention_range": {"range_mode": "previous", "range_unit": "day"}}),
    }
    for name, (kind, form) in forms.items():
        _save(client, kind, form, name=name, as_new=True)
    rows = sorted(reports.listing()["rows"], key=lambda row: row["dates_key"])
    assert [row["name"] for row in rows] == [
        "yesterday", "last 7 days", "last 12 weeks", "last 90 days", "fixed, earlier", "fixed, later"]
    page = client.get("/reports").text
    for row in rows:
        assert 'data-dates="' + row["dates_key"] + '"' in page


def test_undo_relinks_only_onto_the_form_it_was_deleted_from(client):
    one = _save(client, "events", name="One")
    _post(client, "delete", id=one["id"])
    # Another tab starts a blank report: Undo must not put One's name on it.
    assert _post(client, "new", kind="events", force=True)["ok"]
    back = _post(client, "undo", id=one["id"])
    assert back["ok"] and back["report"]["state"] == "unsaved"
    assert load()["open_report_events"] == "" and _stored(one["id"])["name"] == "One"

    _post(client, "open", id=one["id"])
    _post(client, "delete", id=one["id"])
    save({"grain": "month"})
    assert _post(client, "undo", id=one["id"])["report"]["state"] == "unsaved"
    assert load()["open_report_events"] == ""


def test_a_row_with_no_name_can_still_be_deleted_and_restored(client):
    reports.reports_path().write_text(json.dumps({"version": 1, "reports": [
        {"id": "bare", "kind": "funnel", "form": {}},
    ]}), encoding="utf-8")
    assert _post(client, "delete", id="bare")["name"] == ""
    assert _post(client, "undo", id="bare")["name"] == ""
    assert _post(client, "duplicate", id="bare")["name"] == "(copy)"
    assert client.get("/reports").status_code == 200


def test_the_temp_file_is_this_processes_own(client, monkeypatch):
    seen = []
    real = os.replace
    monkeypatch.setattr(os, "replace", lambda src, dst: (seen.append(Path(src).name), real(src, dst)))
    _save(client, "events")
    assert [name for name in seen if name.startswith("reports.")] == [f"reports.{os.getpid()}.tmp.json"]
    monkeypatch.delenv("FACTCAT_REPORTS")
    monkeypatch.setattr(reports, "_read", lambda: [])
    reports._write([])
    import fnmatch
    assert fnmatch.fnmatch(seen[-1], ".factcat.*.json")
    assert reports.reports_path().exists()


def test_revert_with_nothing_saved_is_refused(client):
    res = client.post("/api/reports/revert", json={"kind": "funnel"})
    assert res.status_code == 400 and "not been saved" in res.json()["error"]


@pytest.mark.parametrize("kind", KINDS)
def test_save_as_new_makes_a_second_report_and_opens_it(client, kind):
    first, second = SAMPLE[kind]
    saved = _save(client, kind, name="One")
    copy = _save(client, kind, {**first, **second}, name="One", as_new=True)
    # Left with its source's name it says it is the copy; given its own, it keeps it.
    assert copy["id"] != saved["id"] and copy["name"] == "One (copy)"
    assert _save(client, kind, name="Mine", as_new=True)["name"] == "Mine"
    _post(client, "open", id=copy["id"], force=True)
    assert load()[OPEN_REPORT_KEYS[kind]] == copy["id"]
    for key, value in first.items():
        assert _stored(saved["id"])["form"][key] == value
    for key, value in second.items():
        assert _stored(copy["id"])["form"][key] == value


@pytest.mark.parametrize("kind", KINDS)
def test_duplicate_is_an_independent_copy_that_is_not_opened(client, kind):
    saved = _save(client, kind, name="One")
    made = _post(client, "duplicate", id=saved["id"])
    assert made["ok"] and made["name"] == "One (copy)" and made["id"] != saved["id"]
    assert _stored(made["id"])["form"] == _stored(saved["id"])["form"]
    assert load()[OPEN_REPORT_KEYS[kind]] == saved["id"]
    _save(client, kind, {**SAMPLE[kind][0], **SAMPLE[kind][1]})
    assert _stored(made["id"])["form"] != _stored(saved["id"])["form"]


def test_a_copy_of_a_long_name_still_fits(client):
    saved = _save(client, "events", name="n" * 200)
    assert len(saved["name"]) == 120
    made = _post(client, "duplicate", id=saved["id"])
    assert len(made["name"]) == 120 and made["name"].endswith(" (copy)")


@pytest.mark.parametrize("kind", KINDS)
def test_rename_is_immediate_and_not_a_change(client, kind):
    saved = _save(client, kind, name="One")
    before = _stored(saved["id"])
    renamed = _post(client, "rename", id=saved["id"], name=" Two ")
    assert renamed == {"ok": True, "id": saved["id"], "name": "Two"}
    after = _stored(saved["id"])
    assert after["name"] == "Two" and after["saved_at"] == before["saved_at"] and after["form"] == before["form"]
    state = _post(client, "state", kind=kind)["report"]
    assert state["state"] == "saved" and state["name"] == "Two"


def test_names_fall_back_to_the_default_and_are_capped(client):
    events = _save(client, "events", name="   ")
    assert events["name"] == "Weekly signups"
    funnel = _save(client, "funnel", {"funnel_range": {"range_mode": "last", "range_n": 90, "range_unit": "day"}})
    assert funnel["name"] == "Funnel · Last 90 days"
    retention = _save(client, "retention")
    assert retention["name"] == "Retention · Last 30 days"
    untitled = _save(client, "events", {"grain": "day"}, as_new=True)
    assert untitled["name"] == "Events"
    assert _post(client, "rename", id=events["id"], name="x" * 300)["name"] == "x" * 120
    assert _post(client, "rename", id=events["id"], name="")["name"] == "Weekly signups"


@pytest.mark.parametrize("kind", KINDS)
def test_delete_acts_at_once_and_undo_restores_the_same_id(client, kind):
    form, _ = SAMPLE[kind]
    first = _save(client, kind, name="First")
    _save(client, kind, name="Second", as_new=True)
    _post(client, "open", id=first["id"], force=True)
    stored = _stored(first["id"])
    gone = _post(client, "delete", id=first["id"])
    assert gone["ok"] and gone["id"] == first["id"] and gone["name"] == "First"
    assert [r["name"] for r in _file()["reports"]] == ["Second"]
    # The screen that had it open keeps its form, as a report that is not saved.
    assert gone["report"]["state"] == "unsaved" and gone["report"]["label"] == "Not saved"
    cfg = load()
    assert cfg[OPEN_REPORT_KEYS[kind]] == ""
    for key, value in form.items():
        assert cfg[key] == value
    back = _post(client, "undo", id=first["id"])
    assert back["ok"] and back["id"] == first["id"]
    assert [r["id"] for r in _file()["reports"]][0] == first["id"]
    assert _stored(first["id"]) == stored
    assert back["report"]["state"] == "saved" and load()[OPEN_REPORT_KEYS[kind]] == first["id"]
    again = client.post("/api/reports/undo", json={"id": first["id"]})
    assert again.status_code == 400 and "no longer be undone" in again.json()["error"]


def test_undo_does_not_take_a_screen_back_from_what_it_opened_since(client):
    first = _save(client, "events", name="First")
    _post(client, "delete", id=first["id"])
    second = _save(client, "events", name="Second")
    _post(client, "undo", id=first["id"])
    assert load()["open_report_events"] == second["id"]
    assert {r["id"] for r in _file()["reports"]} == {first["id"], second["id"]}


def test_an_open_id_that_points_at_nothing_reads_as_not_saved(client):
    save({"open_report_events": "gone", "open_report_funnel": "gone"})
    assert _post(client, "state", kind="events")["report"]["state"] == "unsaved"
    funnel = _save(client, "funnel")
    # Nor does a report of another kind count as this screen's.
    save({"open_report_events": funnel["id"]})
    assert _post(client, "state", kind="events")["report"]["state"] == "unsaved"


def test_an_unknown_report_or_kind_is_refused(client):
    for call, body in (
        ("open", {"id": "nope"}), ("rename", {"id": "nope", "name": "x"}), ("delete", {"id": ""}),
        ("duplicate", {}), ("state", {"kind": "dashboards"}), ("save", {"kind": None}), ("new", {}),
    ):
        res = client.post("/api/reports/" + call, json=body)
        assert res.status_code == 400 and res.json()["ok"] is False, call
    assert client.post("/api/reports/save", json=["events"]).status_code == 400
    assert not reports.reports_path().exists()


# --- open and new -------------------------------------------------------------


@pytest.mark.parametrize("kind", KINDS)
def test_opening_puts_the_saved_form_on_its_screen(client, kind):
    first, second = SAMPLE[kind]
    one = _save(client, kind, name="One")
    two = _save(client, kind, {**first, **second}, name="Two", as_new=True)
    opened = _post(client, "open", id=one["id"])
    assert opened == {"ok": True, "url": "/" + kind}
    cfg = load()
    assert cfg[OPEN_REPORT_KEYS[kind]] == one["id"]
    for key, value in first.items():
        assert cfg[key] == value
    assert _post(client, "state", kind=kind)["report"]["state"] == "saved"
    assert _stored(two["id"])["form"] != _stored(one["id"])["form"]


def test_opening_events_leaves_every_other_key_of_the_mapping_as_it_was(client):
    one = _save(client, "events", name="One")
    _save(client, "events", {"grain": "month", "series": [{"event": "x"}]}, name="Two", as_new=True)
    before = _raw_mapping()
    assert set(before) == set(DEFAULTS)
    assert _post(client, "open", id=one["id"])["ok"]
    after = _raw_mapping()
    moved = {key for key in before if before[key] != after[key]}
    assert moved and moved <= set(EVENTS_KEYS) | {"open_report_events", "open_report_turn_events"}
    for key in PROJECT_KEYS | CACHE_KEYS | PANE_AND_LAYOUT_KEYS | LEGACY_KEYS | set(FUNNEL_KEYS) | set(RETENTION_KEYS):
        assert after[key] == before[key], key
    assert json.loads(after["table"]) == MAPPING["table"]
    assert json.loads(after["managed_tables"]) == MAPPING["managed_tables"]


def test_opening_drops_keys_that_are_not_that_kinds_form(client):
    """A stored form is not trusted: a hand-edited file cannot rewrite Setup."""
    one = _save(client, "events", name="One")
    data = _file()
    data["reports"][0]["form"].update(
        {"table": "evil.table", "project": "evil", "pane_sql_open": False, "funnel_window_days": 99, "bogus": 1}
    )
    del data["reports"][0]["form"]["top_n"]
    reports.reports_path().write_text(json.dumps(data), encoding="utf-8")
    save({"open_report_events": "", "top_n": 3})
    before = _raw_mapping()
    assert _post(client, "open", id=one["id"], force=True)["ok"]
    after = _raw_mapping()
    assert "bogus" not in after
    for key in PROJECT_KEYS | CACHE_KEYS | PANE_AND_LAYOUT_KEYS | set(FUNNEL_KEYS):
        assert after[key] == before[key], key
    # A key the stored form lacks opens at its default, not at what was on screen.
    assert load()["top_n"] == DEFAULTS["top_n"]


@pytest.mark.parametrize("kind", KINDS)
def test_opening_over_unsaved_changes_asks_and_writes_nothing(client, kind):
    first, second = SAMPLE[kind]
    one = _save(client, kind, name="One")
    two = _save(client, kind, name="Two", as_new=True)
    save(second)
    mapping, stored = _raw_mapping(), reports.reports_path().read_bytes()
    asked = _post(client, "open", id=one["id"])
    assert asked["ok"] and "url" not in asked
    assert asked["ask"]["lead"] == '"Two" has unsaved changes.'
    assert asked["ask"]["then"] == 'Opening "One" replaces them.'
    assert (asked["ask"]["save"], asked["ask"]["skip"]) == ("Save, then open", "Open without saving")
    assert _raw_mapping() == mapping and reports.reports_path().read_bytes() == stored
    assert _post(client, "open", id=one["id"], force=True) == {"ok": True, "url": "/" + kind}
    assert load()[OPEN_REPORT_KEYS[kind]] == one["id"]
    # Without saving: the changes are gone and the report they were on is as it was.
    for key, value in second.items():
        assert _stored(two["id"])["form"][key] != value


@pytest.mark.parametrize("kind", KINDS)
def test_save_then_open_keeps_the_changes_on_the_report_they_were_made_to(client, kind):
    _, second = SAMPLE[kind]
    one = _save(client, kind, name="One")
    two = _save(client, kind, name="Two", as_new=True)
    save(second)
    assert _post(client, "open", id=one["id"], save_first=True) == {"ok": True, "url": "/" + kind}
    for key, value in second.items():
        assert _stored(two["id"])["form"][key] == value
        assert load()[key] != value
    assert load()[OPEN_REPORT_KEYS[kind]] == one["id"]


def test_opening_the_report_already_open_keeps_its_changes(client):
    one = _save(client, "events", name="One")
    save({"grain": "month"})
    before = _raw_mapping()
    assert _post(client, "open", id=one["id"]) == {"ok": True, "url": "/events"}
    assert _raw_mapping() == before


@pytest.mark.parametrize("kind", KINDS)
def test_a_form_that_was_never_saved_is_asked_about_too(client, kind):
    one = _save(client, kind, name="One")
    assert _post(client, "new", kind=kind) == {"ok": True, "url": "/" + kind}
    # Blank and unsaved: nothing to lose.
    assert _post(client, "open", id=one["id"]) == {"ok": True, "url": "/" + kind}
    _post(client, "new", kind=kind)
    save(SAMPLE[kind][1])
    asked = _post(client, "open", id=one["id"])["ask"]
    assert asked["saved"] is False and "is not saved." in asked["lead"]
    assert asked["then"] == 'Opening "One" replaces it.'
    made = _post(client, "open", id=one["id"], save_first=True)
    assert made["ok"] and len(_file()["reports"]) == 2


@pytest.mark.parametrize("kind", KINDS)
def test_new_report_blanks_that_screen_only(client, kind):
    form, second = SAMPLE[kind]
    saved = _save(client, kind, name="One")
    other = next(k for k in KINDS if k != kind)
    kept = _save(client, other, name="Other")
    save(second)
    asked = _post(client, "new", kind=kind)["ask"]
    assert asked["then"] == "A new report replaces them."
    assert (asked["save"], asked["skip"]) == ("Save, then start new", "Start new without saving")
    assert _post(client, "new", kind=kind, force=True) == {"ok": True, "url": "/" + kind}
    cfg = load()
    assert cfg[OPEN_REPORT_KEYS[kind]] == ""
    for key in REPORT_KEYS[kind]:
        assert cfg[key] == DEFAULTS[key], key
    assert cfg[OPEN_REPORT_KEYS[other]] == kept["id"]
    assert _stored(saved["id"])["form"][next(iter(form))] == next(iter(form.values()))
    assert cfg["table"] == MAPPING["table"]


def test_a_changed_page_form_is_what_save_then_open_saves(client):
    one = _save(client, "events", name="One")
    two = _save(client, "events", name="Two", as_new=True)
    on_page = {**SAMPLE["events"][0], "grain": "month"}
    asked = _post(client, "open", id=one["id"], form=on_page)
    assert asked["ask"]["lead"] == '"Two" has unsaved changes.'
    assert _post(client, "open", id=one["id"], form=on_page, save_first=True)["ok"]
    assert _stored(two["id"])["form"]["grain"] == "month"


# --- autosave and the other writers -------------------------------------------


@pytest.mark.parametrize(
    ("kind", "path"), [("funnel", "/api/funnel/save"), ("retention", "/api/retention/save")]
)
def test_an_autosave_never_changes_a_saved_report(client, kind, path):
    first, second = SAMPLE[kind]
    saved = _save(client, kind, name="One")
    before = reports.reports_path().read_bytes()
    answer = client.post(path, json=second).json()
    assert answer["ok"] and answer["report"]["state"] == "changed"
    assert reports.reports_path().read_bytes() == before
    for key, value in second.items():
        assert load()[key] == value
    for key, value in first.items():
        assert _stored(saved["id"])["form"][key] == value
    assert load()[OPEN_REPORT_KEYS[kind]] == saved["id"]
    assert _post(client, "state", kind=kind)["report"]["state"] == "changed"


def test_setup_and_the_pane_layout_keep_what_each_screen_has_open(client):
    saved = _save(client, "events", name="One")
    before = reports.reports_path().read_bytes()
    assert client.post("/api/save", json={"pane_sql_open": False, "catalog_lists": {}}).json()["ok"]
    assert load()["open_report_events"] == saved["id"]
    assert reports.reports_path().read_bytes() == before
    assert _post(client, "state", kind="events")["report"]["state"] == "saved"


# --- words and the pages ------------------------------------------------------


def test_a_saved_range_reads_in_words():
    assert range_words({"grain": "week", "range_mode": "last", "range_n": 12, "range_unit": "week"}) == {
        "text": "Last 12 weeks", "fixed": False}
    assert range_words({"grain": "day", "range_mode": "this", "range_unit": "month"})["text"] == "This month"
    assert range_words({"grain": "day", "range_mode": "previous", "range_unit": "day"})["text"] == "Yesterday"
    assert range_words({"grain": "day", "range_mode": "previous", "range_unit": "week"})["text"] == "Last week"
    relative = {"grain": "week", "range_mode": "custom", "custom_kind": "relative", "rel_start_n": 12, "rel_end_n": 3}
    assert range_words(relative) == {"text": "12 to 3 weeks ago", "fixed": False}
    funnel = {"funnel_range": {"range_mode": "last", "range_n": 90, "range_unit": "day"}}
    assert range_words(funnel, "funnel_range")["text"] == "Last 90 days"
    assert range_words({}, "retention_range")["text"] == "Last 30 days"
    assert range_words({"range_mode": "last", "range_n": "many"}) == {"text": "", "fixed": False}


def test_typed_dates_are_fixed_dates():
    year = datetime.now(timezone.utc).year
    form = {"range_mode": "custom", "custom_kind": "absolute",
            "start_date": f"{year - 1}-11-23", "end_date": f"{year - 1}-11-29"}
    today = datetime(year, 6, 1).date()
    assert range_words(form, today=today) == {"text": f"23 Nov to 29 Nov {year - 1}", "fixed": True}
    assert range_words({**form, "end_date": ""}) == {"text": "", "fixed": False}


def test_the_time_of_a_save_follows_the_reporting_zone_and_the_hour_style():
    assert prefs_mod.format_clock(14, 2, {"hour_style": "3"}) == "14:02"
    assert prefs_mod.format_clock(9, 40, {"hour_style": "03:00"}) == "09:40"
    assert prefs_mod.format_clock(9, 40, {"hour_style": "3h"}) == "9:40"
    assert prefs_mod.format_clock(0, 5, {"hour_style": "3 PM"}) == "12:05 AM"
    assert prefs_mod.format_clock(14, 2, {"hour_style": "3pm"}) == "2:02pm"
    tokyo = {"reporting_timezone": "Asia/Tokyo", "hour_style": "3pm"}
    year = _now_in_zone(tokyo).year
    stamp = datetime(year, 6, 7, 14, 2, tzinfo=timezone.utc).isoformat()
    assert reports.saved_label(stamp, tokyo) == "7 Jun, 11:02pm"
    assert reports.saved_label(stamp, {"reporting_timezone": "UTC", "hour_style": "3"}) == "7 Jun, 14:02"
    earlier = datetime(year - 1, 6, 7, 14, 2, tzinfo=timezone.utc).isoformat()
    assert reports.saved_label(earlier, {"reporting_timezone": "UTC"}) == f"7 Jun {year - 1}, 14:02"
    assert reports.saved_label("not a time", {"reporting_timezone": "UTC"}) == ""


def test_the_list_is_newest_first_and_marks_what_each_screen_shows(client):
    year = datetime.now(timezone.utc).year
    fixed = {"range_mode": "custom", "custom_kind": "absolute", "start_date": f"{year}-01-05", "end_date": f"{year}-01-11"}
    old = _save(client, "events", {**fixed, "grain": "day"}, name="Fixed week")
    funnel = _save(client, "funnel", name="Trial to paid")
    weekly = _save(client, "events", {"grain": "week", "range_mode": "last", "range_n": 12, "range_unit": "week"},
                   name="Weekly", as_new=True)
    data = _file()
    for i, report in enumerate(data["reports"]):
        report["saved_at"] = datetime(year, 1, 20 + i, 9, 40, tzinfo=timezone.utc).isoformat()
    reports.reports_path().write_text(json.dumps(data), encoding="utf-8")
    save({"funnel_window_days": 2})
    rows = reports.listing()["rows"]
    assert [r["id"] for r in rows] == [weekly["id"], funnel["id"], old["id"]]
    assert [(r["kind_label"], r["dates"], r["fixed"], r["open"]) for r in rows] == [
        ("Events", "Last 12 weeks", False, "open"),
        ("Funnel", "Last 30 days", False, "changed"),
        ("Events", "5 Jan to 11 Jan", True, ""),
    ]
    page = client.get("/reports").text
    assert page.index("Weekly") < page.index("Trial to paid") < page.index("Fixed week")
    assert "open · unsaved changes" in page and '<span class="report-chip">open</span>' in page
    assert "· fixed dates" in page and "22 Jan, 9:40" in page


def test_the_empty_reports_page_is_two_lines_under_the_nothing_here_cat(client):
    page = client.get("/reports").text
    assert "No saved reports yet." in page and "press Save" in page
    cats = re.findall(r"<img[^>]+(waiting|sniff|cat-|settled|unimpressed|running)", page)
    assert cats == ["sniff"]
    assert re.search(r'<img class="cat-disc[^"]*" src="/static/empty-sniff.jpg"', page)
    assert 'id="reports-list"' not in page and 'id="reports-unreadable"' not in page


def test_reports_is_the_first_entry_in_the_rail(client):
    for path in ("/reports", "/events", "/funnel", "/retention", "/setup", "/preferences"):
        page = client.get(path).text
        assert 0 < page.index('href="/reports"') < page.index('href="/events" class="rail-item'), path
    assert 'href="/reports" class="rail-item active"' in client.get("/reports").text


def test_the_events_strip_is_rendered_with_its_state(client):
    def strip() -> str:
        page = client.get("/events").text
        return page[page.index('id="report-strip"'):page.index('id="report-ask"')]

    fresh = strip()
    assert ">Not saved<" in fresh and not re.search(r'id="report-save"[^>]*disabled', fresh)
    assert re.search(r'data-action="delete"[^>]*aria-disabled="true"', fresh)
    assert re.search(r'data-action="new"[^>]*aria-disabled="false"', fresh)
    saved = _save(client, "events", name="Weekly signups by plan")
    shown = strip()
    assert 'value="Weekly signups by plan"' in shown and 'placeholder="Weekly signups"' in shown
    assert ">" + saved["label"] + "<" in shown and re.search(r'id="report-save"[^>]*disabled', shown)
    assert re.search(r'data-action="revert"[^>]*aria-disabled="true"', shown)
    assert re.search(r'data-action="delete"[^>]*aria-disabled="false"', shown)
    save({"grain": "month"})
    changed = strip()
    assert 'class="report-state changed" role="status">Unsaved changes<' in changed
    assert not re.search(r'id="report-save"[^>]*disabled', changed)
    assert re.search(r'data-action="revert"[^>]*aria-disabled="false"', changed)


def test_every_report_screen_has_the_strip_and_keeps_its_working_copy_through_it(client):
    for kind in KINDS:
        html = client.get("/" + kind).text
        assert f'id="report-strip" class="report-strip" data-kind="{kind}"' in html
        assert f'saveUrl: "/api/{kind}/save"' in html
        # The strip is the one writer of the working copy; no second autosave beside it.
        assert "fcAutosave(" not in html



# --- Funnel and Retention -------------------------------------------------------

from factcat_app.config import FUNNEL_LAYOUT_KEYS, RETENTION_LAYOUT_KEYS, TITLE_KEYS  # noqa: E402

SCREEN_SAVE = {"funnel": "/api/funnel/save", "retention": "/api/retention/save"}
LAYOUT_KEYS = {"funnel": FUNNEL_LAYOUT_KEYS, "retention": RETENTION_LAYOUT_KEYS}
# Another table for Retention, as the screen posts it after its pickers have answered.
OTHER_SOURCE = {
    "mode": "table", "dataset": "billing", "table_name": "payments", "table": "billing.payments",
    "location": "EU", "entity": "subscription_id", "event_time": "paid_at", "entry_time": "",
    "event_time_tz": "instant", "event_time_epoch": "", "entity_label_plural": "Subscriptions",
    "columns": [{"name": "subscription_id", "type": "STRING"}, {"name": "paid_at", "type": "TIMESTAMP"}],
    "lists": {"dataset": ["analytics", "billing"], "table_name": ["payments"]},
}
# A blank Funnel and Retention as each page posts it once loaded.
FUNNEL_PAGE = {
    "funnel_steps": [{"mode": "event", "event": "", "filters": [], "sql": "", "label": ""}],
    "funnel_range": {"range_mode": "last", "range_n": 30, "range_unit": "day", "include_current": True},
    "funnel_no_limit": False, "funnel_window_days": "7",
    "funnel_chart_title": "Funnel", "funnel_chart_title_locked": False,
}
RETENTION_PAGE = {
    "retention_source": {**DEFAULTS["retention_source"], "lists": {}, "columns": []},
    "retention_start": {"mode": "any", "event": "", "filters": [], "sql": "", "entry_time": ""},
    "retention_return": {"mode": "event", "event": "", "filters": [], "sql": ""},
    "retention_period_days": 1, "retention_n_periods": "7", "retention_on_or_after": False,
    "retention_cohort_bucket": "auto",
    "retention_range": {"range_mode": "last", "range_n": 30, "range_unit": "day", "include_current": True},
    "retention_chart_title": "Retention", "retention_chart_title_locked": False,
}
PAGE = {"funnel": FUNNEL_PAGE, "retention": RETENTION_PAGE}


@pytest.mark.parametrize("kind", KINDS)
def test_each_kinds_title_is_part_of_its_form(kind):
    assert {TITLE_KEYS[kind], TITLE_KEYS[kind] + "_locked"} <= set(REPORT_KEYS[kind])


@pytest.mark.parametrize("kind", ["funnel", "retention"])
def test_every_key_the_funnel_and_retention_pages_post_is_their_form(kind):
    page = (TEMPLATES / f"{kind}.html").read_text(encoding="utf-8")
    body = page[page.index("function payload() {"):]
    body = body[:body.index("\n}\n")]
    posted = set(re.findall(r"\bd\.([a-z_]+) = ", body))
    assert set(REPORT_KEYS[kind]) <= posted, sorted(set(REPORT_KEYS[kind]) - posted)


@pytest.mark.parametrize("kind", ["funnel", "retention"])
def test_a_blank_page_is_the_default_form(client, kind):
    """Nothing to lose on a fresh screen: New report and Open ask nothing."""
    assert reports.same_form(kind, PAGE[kind], DEFAULTS)
    assert client.post(SCREEN_SAVE[kind], json=PAGE[kind]).json()["ok"]
    _save(client, "events", name="Elsewhere")
    assert _post(client, "new", kind=kind, form=PAGE[kind]) == {"ok": True, "url": "/" + kind}


FUNNEL_SAME = [
    {"funnel_chart_title": "Funnel signup to paid"},
    {"funnel_steps": FUNNEL_PAGE["funnel_steps"] * 2},
    {"funnel_range": {"range_mode": "last", "range_n": "30", "range_unit": "day"}},
    {"funnel_range": {**FUNNEL_PAGE["funnel_range"], "start_date": "2020-01-01", "custom_kind": "relative"}},
]
FUNNEL_CHANGED = [
    {"funnel_chart_title": "Mine", "funnel_chart_title_locked": True},
    {"funnel_steps": [{"mode": "event", "event": "signup"}]},
    {"funnel_steps": [{"mode": "sql", "sql": "amount > 0"}]},
    {"funnel_no_limit": True},
    {"funnel_window_days": "8"},
    {"funnel_range": {**FUNNEL_PAGE["funnel_range"], "include_current": False}},
    {"funnel_range": {"range_mode": "custom", "range_unit": "day", "custom_kind": "relative",
                      "rel_start_n": 9, "rel_end_n": 0}},
]
RETENTION_SAME = [
    {"retention_chart_title": "Retention signup"},
    {"retention_source": {**RETENTION_PAGE["retention_source"], "dataset": "billing", "entity": "x"}},
    {"retention_start": {**RETENTION_PAGE["retention_start"], "sql": "left over"}},
    {"retention_return": {"mode": "event", "event": "", "filters": [], "sql": "left over"}},
    {"retention_period_days": "1", "retention_n_periods": 7},
]
RETENTION_CHANGED = [
    {"retention_chart_title": "Mine", "retention_chart_title_locked": True},
    {"retention_source": OTHER_SOURCE},
    {"retention_start": {"mode": "event", "event": "signup", "filters": [], "sql": "", "entry_time": ""}},
    {"retention_start": {**RETENTION_PAGE["retention_start"], "entry_time": "signed_up_at"}},
    {"retention_return": {"mode": "sql", "event": "", "filters": [], "sql": "offset_days > 0"}},
    {"retention_period_days": 7},
    {"retention_n_periods": "8"},
    {"retention_on_or_after": True},
    {"retention_cohort_bucket": "week"},
    {"retention_range": {"range_mode": "this", "range_unit": "month"}},
]


@pytest.mark.parametrize(("kind", "change", "same"), [
    *(("funnel", c, True) for c in FUNNEL_SAME), *(("funnel", c, False) for c in FUNNEL_CHANGED),
    *(("retention", c, True) for c in RETENTION_SAME), *(("retention", c, False) for c in RETENTION_CHANGED),
], ids=lambda v: "+".join(v) if isinstance(v, dict) else str(v))
def test_what_the_funnel_and_retention_pages_derive_is_not_a_change(client, kind, change, same):
    """Mutation: compare the stored form as it is (the essence function skipped) -> red."""
    _save(client, kind, PAGE[kind], name="One")
    state = _post(client, "state", kind=kind, form={**PAGE[kind], **change})["report"]["state"]
    assert state == ("saved" if same else "changed")


@pytest.mark.parametrize("unit", ["day", "hour", "week", "month", "quarter", "year"])
@pytest.mark.parametrize(("include", "exclude"), [
    (None, None), (True, None), (False, None), ("false", None), (None, True), (None, False)])
def test_a_stored_range_reads_back_the_way_the_run_reads_it(unit, include, exclude):
    """Mutation: a missing include taken as true whatever the unit (the old default) -> red on week."""
    from factcat_app.query import _include_current, _report_range_form

    obj = {"range_mode": "last", "range_n": 4, "range_unit": unit}
    if include is not None:
        obj["include_current"] = include
    if exclude is not None:
        obj["exclude_current"] = exclude
    ran = _include_current(_report_range_form({"funnel_range": obj}, "funnel_range"), "day", unit)
    assert reports._range_object(obj)["include"] is ran


# A stored card with no mode and both an event and SQL text runs as the SQL
# condition (``query.card_mode``); the page's spelling of that is the same form.
NO_MODE = {"event": "signup", "sql": "plan = 'pro'", "filters": []}


@pytest.mark.parametrize(("kind", "key", "wrap"), [
    ("funnel", "funnel_steps", lambda card: [card, {"mode": "event", "event": "paid"}]),
    ("retention", "retention_return", lambda card: card),
])
def test_a_card_with_no_mode_is_compared_as_the_run_reads_it(client, kind, key, wrap):
    """Mutation: the essence decides a missing mode by the event, not the run's rule -> red."""
    stored = {**PAGE[kind], key: wrap(NO_MODE)}
    _save(client, kind, stored, name="Hand made")

    def state(card):
        return _post(client, "state", kind=kind, form={**PAGE[kind], key: wrap(card)})["report"]["state"]

    assert state({"mode": "sql", "event": "", "filters": [], "sql": "plan = 'pro'"}) == "saved"
    assert state({"mode": "SQL", "sql": "plan = 'pro'"}) == "saved"
    assert state({"mode": "event", "event": "signup", "filters": [], "sql": ""}) == "changed"
    assert state({"mode": "sql", "sql": "plan = 'team'"}) == "changed"


def test_what_retentions_pickers_work_out_about_another_table_is_not_a_change(client):
    form = {**RETENTION_PAGE, "retention_source": OTHER_SOURCE}
    _save(client, "retention", form, name="Payments")
    worked_out = {**OTHER_SOURCE, "lists": {}, "columns": [], "location": "US", "event_time_epoch": "s"}
    assert _post(client, "state", kind="retention",
                 form={**form, "retention_source": worked_out})["report"]["state"] == "saved"
    picked = {**OTHER_SOURCE, "entity": "customer_id"}
    assert _post(client, "state", kind="retention",
                 form={**form, "retention_source": picked})["report"]["state"] == "changed"


@pytest.mark.parametrize("kind", ["funnel", "retention"])
def test_a_screen_save_keeps_the_working_copy_and_its_layout_and_never_a_report(client, kind):
    """Mutation: keep_working_copy also saves the open report -> red."""
    first, second = SAMPLE[kind]
    saved = _save(client, kind, name="One")
    stored, before = reports.reports_path().read_bytes(), _raw_mapping()
    layout = {key: DEFAULTS[key] if isinstance(DEFAULTS[key], bool) else 300 for key in LAYOUT_KEYS[kind]}
    layout = {key: (not value) if isinstance(value, bool) else value for key, value in layout.items()}
    posted = {
        **second, **layout, TITLE_KEYS[kind]: "Typed", TITLE_KEYS[kind] + "_locked": True,
        reports.SHOWN_KEY: saved["id"],
        # What the page posts beside its form: none of it is kept.
        "table": "evil.table", "chart_title": "Events' own", "grain": "hour", "override_cap": True,
    }
    kept = client.post(SCREEN_SAVE[kind], json=posted).json()
    assert kept["ok"] and kept["report"]["state"] == "changed" and kept["report"]["id"] == saved["id"]
    assert reports.reports_path().read_bytes() == stored
    after = _raw_mapping()
    moved = {key for key in before if key in after and before[key] != after[key]}
    assert moved == set(second) | set(layout) | {TITLE_KEYS[kind], TITLE_KEYS[kind] + "_locked"}
    # The layout alone is not an edit, and has no strip to answer.
    assert client.post(SCREEN_SAVE[kind], json={next(iter(layout)): False}).json() == {"ok": True}
    # A tab left behind on another report is told, and writes nothing.
    other = _save(client, kind, name="Two", as_new=True)
    before = _raw_mapping()
    res = client.post(SCREEN_SAVE[kind], json={**second, reports.SHOWN_KEY: saved["id"]})
    assert res.status_code == 400 and res.json()["error"] == reports.MOVED_ON
    assert _raw_mapping() == before and load()[OPEN_REPORT_KEYS[kind]] == other["id"]


@pytest.mark.parametrize("kind", KINDS)
def test_a_page_that_was_reloaded_saves_nothing_more(client, kind):
    """Mutation: keep_working_copy does not ask ``_latest`` -> red."""
    first, second = SAMPLE[kind]
    url, key = f"/api/{kind}/save", next(iter(first))
    old = {reports.PAGE_KEY: f"old-{kind}"}
    assert client.post(url, json={**first, **old}).json()["ok"]
    # Its last form, sent by the page that replaced it, is written once.
    assert client.post(url, json={**second, **old, reports.PAGE_LEFT_KEY: True}).json()["ok"]
    assert load()[key] == second.get(key, first[key])
    assert client.post(url, json={**first, **old}).json()["ok"]
    assert client.post(url, json={**first, **old, reports.PAGE_LEFT_KEY: True}).json()["ok"]
    assert load()[key] == second.get(key, first[key])
    # The page that replaced it saves as usual, and neither key is ever stored.
    assert client.post(url, json={**first, reports.PAGE_KEY: f"new-{kind}"}).json()["ok"]
    assert load()[key] == first[key] and not {reports.PAGE_KEY, reports.PAGE_LEFT_KEY} & set(_raw_mapping())


@pytest.mark.parametrize("kind", KINDS)
def test_a_save_that_lands_behind_a_newer_one_from_its_page_is_ignored(client, kind):
    """Mutation: keep_working_copy does not compare the order -> red."""
    first, second = SAMPLE[kind]
    url, key = f"/api/{kind}/save", next(iter(first))

    def send(form, order, page=f"one-{kind}"):
        assert client.post(url, json={**form, reports.PAGE_KEY: page, reports.PAGE_ORDER_KEY: order}).json()["ok"]
        return load()[key]

    assert send(first, 2) == first[key]
    assert send({key: second.get(key, "elsewhere")}, 1) == first[key]
    # Another page's saves have an order of their own.
    assert send({key: second.get(key, "elsewhere")}, 1, page=f"two-{kind}") != first[key]
    assert send(first, 3) == first[key] and reports.PAGE_ORDER_KEY not in _raw_mapping()


@pytest.mark.parametrize("kind", ["funnel", "retention"])
def test_a_refused_hand_over_can_be_sent_again(client, kind, monkeypatch):
    """Mutation: the page is marked as left before its form is written -> red."""
    first, second = SAMPLE[kind]
    key = next(iter(first))
    client.post(SCREEN_SAVE[kind], json=first)
    last = {**second, reports.PAGE_KEY: f"retry-{kind}", reports.PAGE_LEFT_KEY: True}

    def refuse(data, undo=None):
        raise reports.ReportsWriteError("read-only")

    with monkeypatch.context() as m:
        m.setattr(reports, "_save_mapping", refuse)
        assert client.post(SCREEN_SAVE[kind], json=last).status_code == 400
    assert client.post(SCREEN_SAVE[kind], json=last).json()["ok"]
    assert load()[key] == second[key]


@pytest.mark.parametrize("kind", ["funnel", "retention"])
def test_opening_leaves_setup_and_events_byte_identical(client, kind):
    """Mutation: Open copies the stored form as it is (``_replace``) -> red."""
    form = {**PAGE[kind], **SAMPLE[kind][0]}
    if kind == "retention":
        form["retention_source"] = OTHER_SOURCE
    one = _save(client, kind, form, name="One")
    _save(client, "events", name="Events one")
    # A hand-edited stored form that names Setup's and Events' keys.
    data = _file()
    data["reports"][0]["form"].update({"table": "evil.table", "grain": "hour", "chart_title": "x"})
    reports.reports_path().write_text(json.dumps(data), encoding="utf-8")
    _post(client, "new", kind=kind, force=True)
    before = _raw_mapping()
    assert _post(client, "open", id=one["id"]) == {"ok": True, "url": "/" + kind}
    after = _raw_mapping()
    moved = {key for key in before if before[key] != after[key]}
    assert moved and moved <= set(REPORT_KEYS[kind]) | {OPEN_REPORT_KEYS[kind], TURN_KEYS[kind]}
    others = set(DEFAULTS) - set(REPORT_KEYS[kind]) - {OPEN_REPORT_KEYS[kind], TURN_KEYS[kind]}
    assert {key: after[key] for key in others} == {key: before[key] for key in others}
    if kind == "retention":
        assert load()["retention_source"] == OTHER_SOURCE
        assert load()["table"] == MAPPING["table"]


@pytest.mark.parametrize("kind", ["funnel", "retention"])
def test_a_report_is_named_after_its_chart_title(client, kind):
    typed = _save(client, kind, {**PAGE[kind], TITLE_KEYS[kind]: "Trial to paid"})
    assert typed["name"] == "Trial to paid"
    untitled = _save(client, kind, {**PAGE[kind], TITLE_KEYS[kind]: ""}, as_new=True)
    assert untitled["name"] == reports.KIND_LABELS[kind] + " · Last 30 days"


@pytest.mark.parametrize("kind", ["funnel", "retention"])
def test_the_strip_and_the_title_are_rendered_on_the_screen(client, kind):
    def strip() -> str:
        page = client.get("/" + kind).text
        return page[page.index('id="report-strip"'):page.index('id="report-ask"')]

    assert ">Not saved<" in strip() and f'placeholder="{reports.KIND_LABELS[kind]}"' in strip()
    _save(client, kind, {**PAGE[kind], TITLE_KEYS[kind]: "Kept", TITLE_KEYS[kind] + "_locked": True}, name="Mine")
    page = client.get("/" + kind).text
    assert 'value="Mine"' in strip() and 'placeholder="Kept"' in strip()
    assert f'id="chart-title" class="chart-title" name="{TITLE_KEYS[kind]}" value="Kept"' in page
    assert 'id="chart_title_locked" value="true"' in page and 'id="reset-title"' in page

# --- the log -------------------------------------------------------------------


def test_a_failed_write_is_logged_and_a_refusal_is_one_line(monkeypatch, tmp_path):
    def strip() -> None:
        for handler in [h for h in logger.handlers if isinstance(h, RotatingFileHandler)]:
            logger.removeHandler(handler)
            handler.close()

    strip()
    log = tmp_path / "factcat.log"
    try:
        with TestClient(app) as client:
            assert client.post("/api/reports/open", json={"id": "nope"}).status_code == 400
            refused = log.read_text(encoding="utf-8")
            assert "report request refused: That report no longer exists." in refused
            assert "Traceback" not in refused

            def refuse(src, dst):
                raise PermissionError(13, "Access is denied")

            monkeypatch.setattr(os, "replace", refuse)
            assert client.post("/api/reports/save", json={"kind": "events", "form": {}}).status_code == 400
            text = log.read_text(encoding="utf-8")
            assert "report write failed" in text and "PermissionError" in text and "Traceback" in text
    finally:
        strip()


def test_a_chart_saved_before_the_axis_format_matches_one_whose_axis_follows_values():
    """The axis format is new: an older report has none and draws its axis like its values.

    Mutation: compare chart_axis_format without falling back to chart_value_format -> red.
    """
    old = {**LEGACY, "chart_value_format": "dp2"}
    assert "chart_axis_format" not in old
    assert reports.same_form("events", old, {**old, "chart_axis_format": "dp2"})
    assert not reports.same_form("events", old, {**old, "chart_axis_format": "int"})
    assert not reports.same_form("events", {**old, "chart_axis_format": "int"},
                                 {**old, "chart_axis_format": "compact"})


def test_a_chart_saved_before_the_scale_setting_is_linear():
    """An older report reads as linear (the defaults fill the key). Mutation: leave chart_y_scale out of the essence -> red."""
    old = dict(LEGACY)
    assert "chart_y_scale" not in old
    assert reports.same_form("events", old, {**old, "chart_y_scale": "linear"})
    assert not reports.same_form("events", old, {**old, "chart_y_scale": "log10"})


def test_a_chart_saved_before_the_legend_settings_has_the_default_legend():
    """Missing legend keys read as Auto, Top, Largest first; where a hidden legend sits is not a change,
    but its order is, because the order still sorts the lines and the table.

    Mutation: leave the legend out of the essence -> red. Compare position while hidden -> red.
    Drop the order while hidden -> red.
    """
    old = dict(LEGACY)
    assert not {"chart_legend", "chart_legend_position", "chart_legend_order"} & set(old)
    assert reports.same_form("events", old, {**old, "chart_legend": "auto", "chart_legend_position": "top",
                                             "chart_legend_order": "largest"})
    for key, value in (("chart_legend", "show"), ("chart_legend_position", "right"), ("chart_legend_order", "az")):
        assert not reports.same_form("events", old, {**old, key: value}), key
    hidden = {**old, "chart_legend": "hide"}
    assert not reports.same_form("events", old, hidden)
    assert reports.same_form("events", hidden, {**hidden, "chart_legend_position": "bottom"})
    assert not reports.same_form("events", hidden, {**hidden, "chart_legend_order": "za"})


def test_only_a_picked_colour_marks_a_report_changed():
    """A run remembers colours by itself; that is not a change. A pick is.

    Mutation: compare the whole colour map in the essence -> red.
    """
    old = dict(LEGACY)
    auto = {"team": {"c": 2, "seen": "2026-12-23T10:00:00Z"}, "free": {"c": 1, "seen": "2026-12-23T10:00:00Z"}}
    assert reports.same_form("events", old, {**old, "chart_series_colors": auto})
    picked = {**auto, "team": {"c": 7, "picked": True, "auto": 2, "seen": "2026-12-23T10:00:00Z"}}
    assert not reports.same_form("events", old, {**old, "chart_series_colors": picked})
    assert reports.same_form("events", {**old, "chart_series_colors": picked},
                             {**old, "chart_series_colors": {**picked, "pro": {"c": 4, "seen": "x"}}})
    assert reports.same_form("events", old, {**old, "chart_series_colors": "not a map"})


def test_remembered_colours_follow_the_working_copy_into_the_open_report(client):
    """A run's colours reach the saved report while it says the same, and its saved time stays.

    Mutation: keep_working_copy writes no ride-along key -> red.
    Mutation: ride along even when the working copy has changed -> red.
    """
    saved = _save(client, "events", name="Plans")
    saved_at = _stored(saved["id"])["saved_at"]
    colours = {"team": {"c": 2, "seen": "2026-12-23T10:00:00Z"}}
    kept = client.post("/api/events/save", json={**load(), "chart_series_colors": colours,
                                                 reports.SHOWN_KEY: saved["id"]}).json()
    assert kept["ok"] and kept["report"]["state"] == "saved", kept
    stored = _stored(saved["id"])
    assert stored["form"]["chart_series_colors"] == colours
    assert stored["saved_at"] == saved_at
    # Once the working copy says something else, the report is left as saved.
    edited = {**load(), "grain": "month", "chart_series_colors": {**colours, "pro": {"c": 4, "seen": "x"}},
              reports.SHOWN_KEY: saved["id"]}
    assert client.post("/api/events/save", json=edited).json()["report"]["state"] == "changed"
    assert _stored(saved["id"])["form"]["chart_series_colors"] == colours


def _page_save(client, kind, form, page, order, shown="", name="Mine", turn=None, **more):
    """Save as a page posts it; ``turn`` is the one it was drawn with, now unless given."""
    return client.post("/api/reports/save", json={reports.TURN_KEY: reports.turn(kind) if turn is None else turn,
        "kind": kind, "form": form, "name": name, reports.SHOWN_KEY: shown, reports.PAGE_KEY: page,
        reports.PAGE_ORDER_KEY: order, **more}).json()


@pytest.mark.parametrize("kind", KINDS)
def test_two_saves_that_land_in_the_wrong_order_leave_the_later_one(client, kind):
    """Mutation: an earlier Save still writes the report (``_saves`` not asked) -> red."""
    first, second = SAMPLE[kind]
    page = f"twice-{kind}"
    made = _page_save(client, kind, second, page, 2)["report"]["id"]
    assert _page_save(client, kind, first, page, 1)["report"]["id"] == made
    assert [r["id"] for r in reports.listing()["rows"]] == [made]
    assert reports.same_form(kind, _stored(made)["form"], second)
    assert reports.same_form(kind, load(), second)


@pytest.mark.parametrize("kind", KINDS)
def test_a_first_save_that_lands_after_new_report_opens_nothing(client, kind):
    """Its form was replaced on purpose. Mutation: the turn does not change when a report is opened -> red."""
    form, page, turn = SAMPLE[kind][0], f"left-{kind}", reports.turn(kind)
    assert client.post("/api/reports/new", json={
        "kind": kind, "force": True, reports.SHOWN_KEY: "", reports.PAGE_KEY: page}).json()["ok"]
    blank = {key: load()[key] for key in (*REPORT_KEYS[kind], OPEN_REPORT_KEYS[kind])}
    made = _page_save(client, kind, form, page, 1, turn=turn)["report"]
    assert made["name"] == "Mine" and {key: load()[key] for key in blank} == blank
    assert reports.same_form(kind, _stored(made["id"])["form"], form)


@pytest.mark.parametrize("kind", KINDS)
def test_a_page_is_told_about_the_report_it_shows(client, kind):
    """Mutation: the open report's state is answered whatever the page shows -> red."""
    form = SAMPLE[kind][0]
    mine = _save(client, kind, form, name="Mine")
    _save(client, kind, SAMPLE[kind][1], name="Elsewhere", as_new=True)

    def told(shown):
        return client.post("/api/reports/state", json={"kind": kind, "form": form, reports.SHOWN_KEY: shown}).json()

    assert (told(mine["id"])["report"]["name"], told(mine["id"])["report"]["state"]) == ("Mine", "saved")
    assert told("")["report"]["state"] == "unsaved"
    # Deleted elsewhere: refused, so the page keeps what it shows and its next edit is refused aloud.
    reports.delete(mine["id"])
    assert told(mine["id"]) == {"ok": False, "error": reports.MOVED_ON}


def test_delete_and_undo_name_the_report_the_page_had(client):
    """Mutation: the answer to Delete or Undo is about the id the page posted -> red."""
    form = SAMPLE["funnel"][0]
    mine = _save(client, "funnel", form, name="Mine")
    page = {"kind": "funnel", "form": form, "id": mine["id"], reports.PAGE_KEY: "p"}
    gone = client.post("/api/reports/delete", json={**page, reports.SHOWN_KEY: mine["id"]}).json()
    assert gone["ok"] and gone["report"]["state"] == "unsaved"
    back = client.post("/api/reports/undo", json={**page, reports.SHOWN_KEY: ""}).json()
    assert back["ok"] and (back["report"]["id"], back["report"]["state"]) == (mine["id"], "saved")


def test_a_page_opened_by_new_is_not_about_the_report_saved_before_it(client):
    """Mutation: the turn does not change when a report is opened -> red."""
    form = SAMPLE["funnel"][0]
    made = _page_save(client, "funnel", form, "before-new", 1)["report"]["id"]
    assert client.post("/api/reports/new", json={
        "kind": "funnel", "force": True, reports.SHOWN_KEY: made, reports.PAGE_KEY: "before-new"}).json()["ok"]
    turn = reports.turn("funnel")
    reports.open_report(made, force=True)
    # The blank page still names the one it replaced; another tab has opened the report since.
    res = client.post("/api/funnel/save", json={
        **form, reports.TURN_KEY: turn, reports.SHOWN_KEY: "", reports.PAGE_KEY: "blank", reports.PAGE_BEFORE_KEY: "before-new"})
    assert res.json() == {"ok": False, "error": reports.MOVED_ON}


@pytest.mark.parametrize("kind", KINDS)
def test_a_page_whose_report_was_deleted_is_not_about_it_again(client, kind):
    """Undone, and opened by another tab: that tab's work is not this page's to write over.

    Mutation: the turn does not change when a report is opened -> red."""
    form, edit = SAMPLE[kind]
    page = f"deleted-{kind}"
    made = _page_save(client, kind, form, page, 1)["report"]["id"]
    about = {reports.SHOWN_KEY: "", reports.PAGE_KEY: page}
    gone = client.post("/api/reports/delete", json={
        "kind": kind, "form": form, "id": made, reports.TURN_KEY: reports.turn(kind), **about}).json()
    about[reports.TURN_KEY] = gone["report"]["turn"]
    assert about[reports.TURN_KEY] == reports.turn(kind)
    assert client.post(f"/api/{kind}/save", json={**edit, **about, reports.PAGE_ORDER_KEY: 2}).json()["ok"]
    assert client.post("/api/reports/undo", json={"kind": kind, "form": edit, "id": made, **about}).json()["ok"]
    reports.open_report(made, force=True)
    theirs = {key: load()[key] for key in REPORT_KEYS[kind]}
    res = client.post(f"/api/{kind}/save", json={**edit, **about, reports.PAGE_ORDER_KEY: 3})
    assert res.json() == {"ok": False, "error": reports.MOVED_ON}
    assert {key: load()[key] for key in theirs} == theirs


@pytest.mark.parametrize("kind", KINDS)
def test_a_save_that_lands_after_new_writes_its_own_report(client, kind):
    """The report made since is not the one that page was about, and the late Save is not lost.

    Mutation: a Save goes to the open report -> red."""
    first, second = SAMPLE[kind]
    old, blank, turn = f"old-{kind}", f"blank-{kind}", reports.turn(kind)
    assert client.post("/api/reports/new", json={
        "kind": kind, "force": True, reports.SHOWN_KEY: "", reports.PAGE_KEY: f"between-{kind}",
        reports.PAGE_BEFORE_KEY: f"nearer-{kind} {old}"}).json()["ok"]
    after = _page_save(client, kind, second, blank, 1, name="After")["report"]["id"]
    late = _page_save(client, kind, first, old, 1, turn=turn)["report"]
    assert late["name"] == "Mine" and late["id"] != after
    assert load()[OPEN_REPORT_KEYS[kind]] == after and reports.same_form(kind, load(), second)
    assert reports.same_form(kind, _stored(after)["form"], second)
    assert reports.same_form(kind, _stored(late["id"])["form"], first)


def test_a_save_that_lands_after_another_report_was_saved_is_not_lost(client):
    """The page that followed saved another report, which says nothing of this one.

    Mutation: ``_saves`` is asked without the report it was for -> red."""
    first, second = SAMPLE["funnel"]
    mine, turn = _save(client, "funnel", first, name="Mine")["id"], reports.turn("funnel")
    assert client.post("/api/reports/new", json={
        "kind": "funnel", "force": True, reports.SHOWN_KEY: mine, reports.PAGE_KEY: "going"}).json()["ok"]
    _page_save(client, "funnel", first, "gone-to", 1, name="After")
    late = _page_save(client, "funnel", second, "going", 1, shown=mine, turn=turn,
                      **{reports.SHOWN_AT_KEY: _stored(mine)["saved_at"]})["report"]
    assert late["id"] == mine and reports.same_form("funnel", _stored(mine)["form"], second)


@pytest.mark.parametrize("saved", [True, False], ids=["saved-before", "first-save"])
@pytest.mark.parametrize("reloaded", [False, True], ids=["same-page", "reloaded"])
@pytest.mark.parametrize("kind", KINDS)
def test_a_save_that_lands_after_save_then_start_new_is_older(client, kind, reloaded, saved):
    """The newer form is in no other place by then.

    Mutation: ``_replace`` saves without the page -> red.
    Mutation: a replaced page's Save does not know the report made for it -> red."""
    first, second = SAMPLE[kind]
    page, shown, turn = f"going-{kind}-{reloaded}-{saved}", "", reports.turn(kind)
    known = {}
    if saved:
        made = _page_save(client, kind, first, page, 1)["report"]
        shown, known = made["id"], {reports.SHOWN_AT_KEY: made["saved_at"]}
    pages = {reports.PAGE_KEY: f"next-{page}", reports.PAGE_BEFORE_KEY: page} if reloaded else {reports.PAGE_KEY: page}
    assert client.post("/api/reports/new", json={
        "kind": kind, "form": second, "name": "Mine", "save_first": True, reports.SHOWN_KEY: shown,
        reports.TURN_KEY: turn, **pages}).json()["ok"]
    blank = {key: load()[key] for key in (*REPORT_KEYS[kind], OPEN_REPORT_KEYS[kind])}
    assert _page_save(client, kind, first, page, 2, shown=shown, turn=turn, **known)["ok"]
    (mine,) = reports.listing()["rows"]
    assert reports.same_form(kind, _stored(mine["id"])["form"], second)
    assert {key: load()[key] for key in blank} == blank


def test_a_second_save_that_lands_after_new_is_about_the_report_the_first_made(client):
    """The page had not heard of it yet. Mutation: it looks for the report it named alone -> red."""
    first, second = SAMPLE["funnel"]
    turn = reports.turn("funnel")
    _page_save(client, "funnel", first, "twice-new", 1)
    assert client.post("/api/reports/new", json={
        "kind": "funnel", "force": True, reports.SHOWN_KEY: "", reports.PAGE_KEY: "twice-new"}).json()["ok"]
    _page_save(client, "funnel", second, "twice-new", 2, turn=turn)
    (mine,) = reports.listing()["rows"]
    assert reports.same_form("funnel", _stored(mine["id"])["form"], second)


@pytest.mark.parametrize("kind", KINDS)
def test_a_save_lands_on_its_own_report_whatever_was_opened_since(client, kind):
    """Pressed on "Mine", then "Elsewhere" opened from the list before it landed.

    Mutation: Save writes the open report -> red."""
    first, second = SAMPLE[kind]
    other = _save(client, kind, second, name="Elsewhere")["id"]
    client.post("/api/reports/new", json={"kind": kind, "force": True})
    mine, turn = _save(client, kind, first, name="Mine"), reports.turn(kind)
    reports.open_report(other, force=True)
    before = _stored(other)
    late = _page_save(client, kind, {**first, "range_n": 11, "funnel_window_days": 11, "retention_n_periods": 11}, "slow", 1,
                      shown=mine["id"], turn=turn, **{reports.SHOWN_AT_KEY: _stored(mine["id"])["saved_at"]})["report"]
    assert late["id"] == mine["id"] and _stored(other) == before and load()[OPEN_REPORT_KEYS[kind]] == other
    assert not reports.same_form(kind, _stored(mine["id"])["form"], first)


@pytest.mark.parametrize("kind", KINDS)
def test_a_save_that_lands_after_save_as_new_is_about_the_first_report(client, kind):
    """The page was reloaded in between, and its copy is the open one.

    Mutation: a late Save opens its report over the one that is open -> red."""
    first, second = SAMPLE[kind]
    mine = _page_save(client, kind, first, f"slow-{kind}", 1)["report"]
    known = {"shown": mine["id"], reports.SHOWN_AT_KEY: mine["saved_at"]}
    copy = _page_save(client, kind, second, f"copy-{kind}", 1, as_new=True, **known,
                      **{reports.PAGE_BEFORE_KEY: f"slow-{kind}"})["report"]["id"]
    late = _page_save(client, kind, {**first, "range_n": 11, "funnel_window_days": 11, "retention_n_periods": 11},
                      f"slow-{kind}", 2, **known)["report"]
    assert late["id"] == mine["id"] != copy
    assert reports.same_form(kind, _stored(copy)["form"], second) and load()[OPEN_REPORT_KEYS[kind]] == copy
    assert reports.same_form(kind, load(), second)


def test_two_saves_that_land_after_new_leave_the_later_one(client):
    """The second was sent before the first was answered: the report it finds was changed by this page.

    Mutation: its own last Save counts as another tab's -> red."""
    first, second = SAMPLE["funnel"]
    mine = _page_save(client, "funnel", first, "two-late", 1)["report"]
    known = {"shown": mine["id"], reports.SHOWN_AT_KEY: mine["saved_at"], "turn": reports.turn("funnel")}
    assert client.post("/api/reports/new", json={
        "kind": "funnel", "force": True, reports.SHOWN_KEY: mine["id"], reports.PAGE_KEY: "two-late"}).json()["ok"]
    for order, form in ((2, {**first, "funnel_window_days": 9}), (3, second)):
        assert _page_save(client, "funnel", form, "two-late", order, **known)["ok"]
    assert reports.same_form("funnel", _stored(mine["id"])["form"], second)


@pytest.mark.parametrize("gone", [False, True], ids=["there", "deleted"])
def test_a_left_behind_save_that_does_not_say_what_it_knows_is_refused(client, gone):
    """It cannot be told from one that would undo another tab's Save. Its edit is refused as any other is.

    Mutation: Save goes through without the saved time -> red."""
    first, second = SAMPLE["funnel"]
    mine = _save(client, "funnel", first, name="Mine")["id"]
    _save(client, "funnel", second, name="Elsewhere", as_new=True)
    if gone:
        reports.delete(mine)
    stored = reports.listing()["rows"]
    assert _page_save(client, "funnel", second, "old", 1, shown=mine, turn="") == {"ok": False, "error": reports.CHANGED_ELSEWHERE}
    assert reports.listing()["rows"] == stored
    edit = client.post("/api/funnel/save", json={**first, reports.SHOWN_KEY: mine}).json()
    assert edit == {"ok": False, "error": reports.CHANGED_ELSEWHERE if gone else reports.MOVED_ON}


@pytest.mark.parametrize("before", ("saved", "opened", "opened-told", "deleted", "deleted-told", "deleted-undone", "deleted-opened"))
def test_a_form_handed_over_at_a_reload_is_refused_for_the_reason_there_is(client, before):
    """What another tab did before the reloaded page's form arrives, and what that page is then told.

    Mutations: ``page_left`` or ``page_told`` not asked in ``keep_working_copy`` -> red."""
    first, second = SAMPLE["funnel"]
    mine = _save(client, "funnel", first, name="Mine")["id"]
    left = {**second, reports.SHOWN_KEY: mine, reports.TURN_KEY: reports.turn("funnel"),
            reports.PAGE_KEY: f"left-{before}", reports.PAGE_LEFT_KEY: True}
    if before == "saved":
        _save(client, "funnel", {**first, "funnel_window_days": 9})
    if before.startswith("deleted"):
        reports.delete(mine)
    if before == "deleted-undone":
        reports.undo_delete(mine)
    if "opened" in before:
        _save(client, "funnel", {**first, "funnel_window_days": 9}, name="Elsewhere", as_new=True)
    if before == "opened-told":
        left[reports.PAGE_TOLD_KEY] = reports.MOVED_ON
    if before == "deleted-told":
        left[reports.PAGE_TOLD_KEY] = reports.CHANGED_ELSEWHERE
    said = client.post("/api/funnel/save", json=left).json().get("error", "")
    assert said == {
        "saved": "", "deleted-undone": "", "opened-told": reports.MOVED_ON, "deleted-told": reports.CHANGED_ELSEWHERE,
        "opened": "Another tab opened a different report here, so your last change was not kept.",
    }.get(before, "This report was deleted in another tab, so your last change was not kept.")


@pytest.mark.parametrize("kind", KINDS)
def test_revert_in_a_tab_left_behind_is_refused(client, kind):
    """Mutation: Revert does not ask which report the page shows -> red."""
    first, second = SAMPLE[kind]
    mine = _save(client, kind, first, name="Mine")["id"]
    other = _save(client, kind, second, name="Elsewhere", as_new=True)["id"]
    client.post(f"/api/{kind}/save", json={**first, reports.SHOWN_KEY: other})
    before = load()
    res = client.post("/api/reports/revert", json={"kind": kind, reports.SHOWN_KEY: mine})
    assert res.json() == {"ok": False, "error": reports.NOT_REVERTED} and load() == before
    assert client.post("/api/reports/revert", json={"kind": kind, reports.SHOWN_KEY: other}).json()["ok"]
    assert reports.same_form(kind, load(), second)


def test_two_saves_of_a_reloaded_page_that_land_after_new_leave_the_later_one(client):
    """The second page knows the report as it was before the first page's Save.

    Mutation: a Save of the page before counts as another tab's -> red."""
    first, second = SAMPLE["funnel"]
    mine, turn = _page_save(client, "funnel", first, "begin", 1)["report"], reports.turn("funnel")
    known = {"shown": mine["id"], reports.SHOWN_AT_KEY: mine["saved_at"], "turn": turn}
    assert client.post("/api/reports/new", json={"kind": "funnel", "force": True}).json()["ok"]
    assert _page_save(client, "funnel", {**first, "funnel_window_days": 9}, "one", 1, **known)["ok"]
    assert _page_save(client, "funnel", second, "two", 1, **known, **{reports.PAGE_BEFORE_KEY: "one"})["ok"]
    assert reports.same_form("funnel", _stored(mine["id"])["form"], second)


def test_a_save_that_lands_after_delete_is_what_undo_brings_back(client):
    """The page that pressed it had been reloaded. Mutation: the form is dropped with the refusal -> red."""
    first, second = SAMPLE["funnel"]
    mine, turn = _page_save(client, "funnel", first, "gone", 1)["report"], reports.turn("funnel")
    assert client.post("/api/reports/delete", json={"id": mine["id"], reports.PAGE_BEFORE_KEY: "gone"}).json()["ok"]
    late = _page_save(client, "funnel", second, "gone", 2, shown=mine["id"], turn=turn,
                      **{reports.SHOWN_AT_KEY: mine["saved_at"]})
    assert late == {"ok": False, "error": reports.CHANGED_ELSEWHERE} and reports.listing()["rows"] == []
    reports.undo_delete(mine["id"])
    assert reports.same_form("funnel", _stored(mine["id"])["form"], second)


@pytest.mark.parametrize("kind", KINDS)
def test_a_page_open_while_the_app_restarts_carries_on(client, kind):
    """Its first Save landed and the restart took the answer: the page still names no report.

    Mutation: the turn is not kept in the mapping file -> red."""
    # As a page posts them: every key of the form.
    first, second = (reports.form_of(kind, form) for form in SAMPLE[kind])
    client.post("/api/reports/new", json={"kind": kind, "force": True})
    turn = json.loads(config_path().read_text(encoding="utf-8"))[TURN_KEYS[kind]]
    assert turn
    made = _page_save(client, kind, first, "before", 1, turn=turn)["report"]["id"]
    for memory in (reports._latest, reports._saves, reports._deleted, reports._ever_deleted):
        memory.clear()
    page = {reports.SHOWN_KEY: "", reports.TURN_KEY: turn, reports.PAGE_KEY: "before", reports.PAGE_ORDER_KEY: 2}
    kept = client.post(f"/api/{kind}/save", json={**second, **page}).json()
    assert kept["ok"] and kept["report"]["id"] == made and reports.same_form(kind, load(), second)
    # Another report opened since is still told apart.
    reports.new_report(kind, force=True)
    late = client.post(f"/api/{kind}/save", json={**first, **page, reports.PAGE_ORDER_KEY: 3})
    assert late.json() == {"ok": False, "error": reports.MOVED_ON}


@pytest.mark.parametrize("kind", KINDS)
def test_a_mapping_or_a_page_from_before_there_was_a_turn_works_as_it_did(client, kind):
    """Mutation: a page that says no turn is taken as left behind -> red."""
    # As a page posts them: every key of the form.
    first, second = (reports.form_of(kind, form) for form in SAMPLE[kind])
    made = _save(client, kind, first, name="Mine")["id"]
    old = {key: value for key, value in json.loads(config_path().read_text(encoding="utf-8")).items() if key not in TURN_KEYS.values()}
    config_path().write_text(json.dumps(old), encoding="utf-8")
    assert reports.state(kind)["id"] == made and reports.turn(kind) == ""
    for page in ({reports.SHOWN_KEY: made}, {reports.SHOWN_KEY: made, reports.TURN_KEY: ""}, {}):
        for form in (second, first):
            assert client.post(f"/api/{kind}/save", json={**form, **page}).json()["ok"]
            assert reports.same_form(kind, load(), form)
    wrong = client.post(f"/api/{kind}/save", json={**second, reports.SHOWN_KEY: "another"}).json()
    assert not wrong["ok"] and reports.same_form(kind, load(), first)


@pytest.mark.parametrize("kind", KINDS)
def test_save_as_new_in_one_tab_does_not_move_another_tab_to_the_copy(client, kind):
    """Neither the tab that names the report nor the one that has not heard its first Save landed.

    Mutation: a page that names a report is about the open one while its turn lasts -> red.
    Mutation: Save as new leaves the turn as it was -> red."""
    # As a page posts them: every key of the form.
    first, second = (reports.form_of(kind, form) for form in SAMPLE[kind])
    client.post("/api/reports/new", json={"kind": kind, "force": True})
    turn = reports.turn(kind)
    mine = _page_save(client, kind, first, "one", 1)["report"]
    copy = _page_save(client, kind, first, "one", 2, shown=mine["id"], as_new=True)["report"]
    assert load()[OPEN_REPORT_KEYS[kind]] == copy["id"] != mine["id"] and copy["turn"] == reports.turn(kind)
    for shown in ("", mine["id"]):
        res = client.post(f"/api/{kind}/save", json={
            **second, reports.SHOWN_KEY: shown, reports.TURN_KEY: turn, reports.PAGE_KEY: "one", reports.PAGE_ORDER_KEY: 3})
        assert res.json() == {"ok": False, "error": reports.MOVED_ON}
        assert reports.same_form(kind, load(), first)


def test_save_as_new_that_lands_after_a_reload_opens_nothing(client):
    """The page drawn in between is about the first report, and has kept a newer form there.

    Mutation: a late Save opens its report over the open one -> red."""
    first, second = SAMPLE["funnel"]
    mine = _page_save(client, "funnel", first, "copying", 1)["report"]
    known = {"shown": mine["id"], reports.SHOWN_AT_KEY: mine["saved_at"]}
    after = {**reports.form_of("funnel", second), reports.SHOWN_KEY: mine["id"], reports.PAGE_KEY: "after-copying",
             reports.PAGE_ORDER_KEY: 1, reports.PAGE_BEFORE_KEY: "copying", reports.TURN_KEY: reports.turn("funnel")}
    assert client.post("/api/funnel/save", json=after).json()["ok"]
    copy = _page_save(client, "funnel", first, "copying", 2, as_new=True, **known)["report"]
    assert copy["id"] != mine["id"] and load()["open_report_funnel"] == mine["id"]
    assert reports.same_form("funnel", load(), second)


@pytest.mark.parametrize("kind", KINDS)
def test_two_tabs_on_one_unsaved_report_do_not_share_the_first_save(client, kind):
    """The other tab saved it. This one never did: its Save makes its own, and its edit is refused.

    Mutation: a page that names no report is about the open one whoever saved it -> red."""
    first, second = SAMPLE[kind]
    client.post("/api/reports/new", json={"kind": kind, "force": True})
    turn = reports.turn(kind)
    theirs = _page_save(client, kind, first, "theirs", 1, turn=turn)["report"]
    assert reports.turn(kind) == turn + " theirs"
    page = {reports.SHOWN_KEY: "", reports.TURN_KEY: turn, reports.PAGE_KEY: "mine", reports.PAGE_ORDER_KEY: 1}
    refused = client.post(f"/api/{kind}/save", json={**second, **page}).json()
    assert refused == {"ok": False, "error": reports.MOVED_ON} and reports.same_form(kind, load(), first)
    mine = _page_save(client, kind, second, "mine", 2, turn=turn)["report"]
    assert mine["id"] != theirs["id"] and load()[OPEN_REPORT_KEYS[kind]] == theirs["id"]
    assert reports.same_form(kind, _stored(theirs["id"])["form"], first)
    assert reports.same_form(kind, load(), first)


@pytest.mark.parametrize("why", ["pressed-late", "older"])
def test_undo_brings_back_the_last_save_and_nothing_older(client, why):
    """Mutations: a refused Save changes the deleted report whoever sent it, or whatever it knew -> red."""
    first, second = SAMPLE["funnel"]
    mine = _page_save(client, "funnel", first, f"held-{why}", 1)["report"]
    known, before = {reports.SHOWN_AT_KEY: mine["saved_at"]}, {reports.PAGE_BEFORE_KEY: f"held-{why}"}
    if why == "older":
        assert _page_save(client, "funnel", first, f"next-{why}", 1, shown=mine["id"], **known, **before)["ok"]
    else:
        before = {}
    assert client.post("/api/reports/delete", json={"id": mine["id"], **before}).json()["ok"]
    assert not _page_save(client, "funnel", second, f"held-{why}", 2, shown=mine["id"], **known)["ok"]
    reports.undo_delete(mine["id"])
    assert reports.same_form("funnel", _stored(mine["id"])["form"], first)


@pytest.mark.parametrize("deleted", [False, True], ids=["there", "deleted"])
def test_a_reloaded_page_that_never_heard_of_its_report_saves_no_second_one(client, deleted):
    """Its first Save landed after it was drawn, and another tab has opened something else.

    Mutation: only the page's own Save is looked up -> red.
    Mutation: a first Save older than a deleted report makes it again -> red."""
    first, second = SAMPLE["funnel"]
    turn = reports.turn("funnel")
    if not deleted:
        mine = _page_save(client, "funnel", first, f"unheard-{deleted}", 1, turn=turn)["report"]["id"]
        reports.new_report("funnel", force=True)
        again = _page_save(client, "funnel", second, f"drawn-{deleted}", 1, turn=turn, **{reports.PAGE_BEFORE_KEY: f"unheard-{deleted}"})["report"]
        assert again["id"] == mine and reports.same_form("funnel", _stored(mine)["form"], second)
    else:
        mine = _page_save(client, "funnel", second, f"drawn-{deleted}", 1, turn=turn, **{reports.PAGE_BEFORE_KEY: f"unheard-{deleted}"})["report"]["id"]
        reports.delete(mine)
        assert not _page_save(client, "funnel", first, f"unheard-{deleted}", 1, turn=turn)["ok"]
    assert len(reports.listing()["rows"]) == (0 if deleted else 1)


@pytest.mark.parametrize("press", ["save", "new"])
def test_a_tab_that_never_heard_of_its_report_does_not_save_over_another_tabs_save(client, press):
    """It still says "Not saved", so its Save makes a report of its own.

    Mutation: the other tab's newer save is not looked at -> red."""
    first, second = SAMPLE["funnel"]
    turn = reports.turn("funnel")
    page = {"shown_report": "", reports.SHOWN_AT_KEY: "", reports.TURN_KEY: turn, reports.PAGE_KEY: f"unanswered-{press}"}
    body = {"kind": "funnel", "form": first, **page, reports.PAGE_ORDER_KEY: 1}
    mine = client.post("/api/reports/save", json=body).json()["report"]["id"]
    other = {"shown_report": mine, reports.SHOWN_AT_KEY: _stored(mine)["saved_at"], reports.TURN_KEY: reports.turn("funnel")}
    reports.save_current("funnel", second, page={**other, reports.PAGE_KEY: f"other-{press}", reports.PAGE_ORDER_KEY: 1})
    reports.new_report("funnel", force=True)
    again = {**body, reports.PAGE_ORDER_KEY: 2, **({"save_first": True} if press == "new" else {})}
    answer = client.post(f"/api/reports/{press}", json=again).json()
    assert answer["ok"] and "ask" not in answer
    assert reports.same_form("funnel", _stored(mine)["form"], second)
    own = [row["id"] for row in reports.listing()["rows"] if row["id"] != mine]
    assert len(own) == 1 and reports.same_form("funnel", _stored(own[0])["form"], first)


def test_an_answer_about_an_unsaved_report_is_not_used_for_another_one(client):
    """Both are not saved, so neither has an id: the turn tells them apart.

    Mutations: what an unsaved question is about leaves out the turn, or the Reports list does
    not pass it on -> red."""
    first, second = SAMPLE["funnel"]
    target = reports.save_current("funnel", first, "Target")["id"]
    reports.new_report("funnel", force=True)
    client.post("/api/funnel/save", json=second)
    asked = client.post("/api/reports/open", json={"id": target}).json()["ask"]["about"]
    reports.new_report("funnel", force=True)
    client.post("/api/funnel/save", json=second)
    for answer in ("force", "save_first"):
        moved = client.post("/api/reports/open", json={"id": target, answer: True, "asked": asked}).json()
        assert moved["moved"] and "url" not in moved and "ask" not in moved
        assert reports.same_form("funnel", load(), second) and len(reports.listing()["rows"]) == 1
    # Asked again, it is about what is there now, and goes ahead.
    asked = client.post("/api/reports/open", json={"id": target}).json()["ask"]["about"]
    assert client.post("/api/reports/open", json={"id": target, "force": True, "asked": asked}).json()["url"]


def test_an_answer_holds_when_the_pages_own_first_save_lands_meanwhile(client):
    """The question said "not saved", then the report got its id: it is the same report.

    Mutation: the answer is compared with the report's id alone -> red."""
    first, second = SAMPLE["funnel"]
    turn = reports.turn("funnel")
    page = {"kind": "funnel", "form": second, "shown_report": "", reports.SHOWN_AT_KEY: "", reports.TURN_KEY: turn,
            reports.PAGE_KEY: "redrawn", reports.PAGE_BEFORE_KEY: "pressed", reports.PAGE_ORDER_KEY: 1}
    asked = client.post("/api/reports/new", json=page).json()["ask"]["about"]
    mine = _page_save(client, "funnel", first, "pressed", 1, turn=turn)["report"]["id"]
    assert client.post("/api/reports/new", json={**page, "save_first": True, "asked": asked}).json()["url"]
    assert reports.same_form("funnel", _stored(mine)["form"], second) and len(reports.listing()["rows"]) == 1


@pytest.mark.parametrize("kind", KINDS)
def test_delete_leaves_the_other_tabs_behind(client, kind):
    """What stays on the screen is the unsaved form of the tab that deleted.

    Mutation: Delete leaves the turn as it was -> red.
    Mutation: Delete hands the turn to a tab left behind -> red."""
    first, second = (reports.form_of(kind, form) for form in SAMPLE[kind])
    client.post("/api/reports/new", json={"kind": kind, "force": True})
    turn = reports.turn(kind)
    mine = _page_save(client, kind, first, f"deleter-{kind}", 1)["report"]
    keep = lambda **page: client.post(f"/api/{kind}/save", json={**second, **page}).json()  # noqa: E731
    page = {"kind": kind, "form": first, reports.TURN_KEY: turn, reports.SHOWN_KEY: mine["id"], reports.PAGE_KEY: f"deleter-{kind}"}
    gone = client.post("/api/reports/delete", json={**page, "id": mine["id"]}).json()["report"]
    unsaved = {reports.SHOWN_KEY: "", reports.PAGE_KEY: f"other-{kind}", reports.TURN_KEY: turn}
    assert not keep(**unsaved)["ok"] and reports.same_form(kind, load(), first)
    assert keep(**{**unsaved, reports.PAGE_KEY: f"deleter-{kind}", reports.TURN_KEY: gone["turn"]})["ok"]
    # A tab left behind by New deletes its own report, and is still behind.
    mine = _page_save(client, kind, first, f"deleter-{kind}", 3, turn=gone["turn"])["report"]
    client.post("/api/reports/new", json={"kind": kind, "force": True})
    gone = client.post("/api/reports/delete", json={
        **page, reports.TURN_KEY: mine["turn"], reports.SHOWN_KEY: mine["id"], "id": mine["id"]}).json()["report"]
    assert gone["turn"] == ""


def test_revert_ends_the_pages_before_it_too(client):
    """Mutation: ``finish_page`` ends only the page itself -> red."""
    first, second = (reports.form_of("funnel", form) for form in SAMPLE["funnel"])
    mine = _page_save(client, "funnel", first, "reverted-from", 1)["report"]["id"]
    page = {reports.SHOWN_KEY: mine, reports.TURN_KEY: reports.turn("funnel")}
    assert client.post("/api/reports/revert", json={
        "kind": "funnel", **page, reports.PAGE_KEY: "reverted-in", reports.PAGE_BEFORE_KEY: "reverted-from"}).json()["ok"]
    late = {**second, **page, reports.PAGE_KEY: "reverted-from", reports.PAGE_ORDER_KEY: 5}
    assert client.post("/api/funnel/save", json=late).json()["ok"] and reports.same_form("funnel", load(), first)
