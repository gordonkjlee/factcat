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
- a page's anchor is trusted after the report was saved again (``_changed``):
  ``test_a_page_compares_against_its_own_load_of_the_saved_form``;
- a rename counts as a save (``rename``): ``test_rename_is_immediate_and_not_a_change``;
- the write failure is not logged (``_reports_fail``):
  ``test_a_failed_write_is_logged_and_a_refusal_is_one_line``.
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
    "layout_config_collapsed", "layout_chart_px",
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
        PANE_AND_LAYOUT_KEYS, LEGACY_KEYS, set(OPEN_REPORT_KEYS.values()),
    ]
    for i, one in enumerate(groups):
        for other in groups[i + 1:]:
            assert not one & other, sorted(one & other)
    assert set().union(*groups) == set(DEFAULTS)
    assert len(EVENTS_KEYS) == len(set(EVENTS_KEYS))


def _events_page_posts() -> set[str]:
    page = (TEMPLATES / "index.html").read_text(encoding="utf-8")
    form = page[page.index('<form id="f"'):page.index("</form>")]
    for partial in re.findall(r'{% include "(_[a-z_]+\.html)" %}', form):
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
    assert state["label"] == "Not saved" and path.name in state["error"]
    page = client.get("/events").text
    assert re.search(r'id="report-save"[^>]*\bdisabled', page)
    listed = client.get("/reports").text
    assert 'id="reports-unreadable"' in listed and path.name in listed
    assert "Factcat will not write over it" in listed
    assert path.read_bytes() == before


def test_a_newer_file_says_so(client):
    reports.reports_path().write_text(json.dumps({"version": 2, "reports": []}), encoding="utf-8")
    assert "newer Factcat" in _post(client, "state", kind="funnel")["report"]["error"]


def test_a_missing_file_is_an_empty_list(client):
    assert not reports.reports_path().exists()
    assert reports.listing() == {"error": "", "rows": []}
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


def test_a_page_compares_against_its_own_load_of_the_saved_form(client):
    """A page posts keys it derives; its load of the saved form is the yardstick."""
    saved = _save(client, "events", {"grain": "week"})
    page = {"grain": "week", "chart_title": "Derived by the page", "series": [{"event": "", "measure": "uniques"}]}

    def state(form, anchor=None):
        return _post(client, "state", kind="events", form=form, anchor=anchor)["report"]["state"]

    assert saved["saved_at"] == _stored(saved["id"])["saved_at"]
    assert state(page) == "changed"
    anchor = {"id": saved["id"], "saved_at": saved["saved_at"], "form": page}
    assert state(page, anchor) == "saved"
    assert state({**page, "grain": "month"}, anchor) == "changed"
    assert state(page, {**anchor, "id": "another"}) == "changed"
    assert state(page, {**anchor, "form": None}) == "changed"
    # Saved again since (another tab): the anchor is of a save that is gone.
    again = _save(client, "events", {"grain": "day"})
    assert again["saved_at"] != saved["saved_at"]
    assert state(page, anchor) == "changed"
    asked = _post(client, "new", kind="events", form=page, anchor=anchor)
    assert asked["ask"]["saved"] is True
    fresh = {"id": again["id"], "saved_at": again["saved_at"], "form": page}
    assert _post(client, "new", kind="events", form=page, anchor=fresh) == {"ok": True, "url": "/events"}


def test_revert_with_nothing_saved_is_refused(client):
    res = client.post("/api/reports/revert", json={"kind": "funnel"})
    assert res.status_code == 400 and "not been saved" in res.json()["error"]


@pytest.mark.parametrize("kind", KINDS)
def test_save_as_new_makes_a_second_report_and_opens_it(client, kind):
    first, second = SAMPLE[kind]
    saved = _save(client, kind, name="One")
    copy = _save(client, kind, {**first, **second}, name="One", as_new=True)
    assert copy["id"] != saved["id"] and copy["name"] == "One"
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
    assert moved and moved <= set(EVENTS_KEYS) | {"open_report_events"}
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


def test_a_blank_page_is_measured_from_what_it_loaded_with(client):
    """A blank Events page posts more than the defaults; that alone is not work."""
    blank = {"chart_title": "Unique Users · Last 30 days", "include_current": True, "series": [{"event": ""}]}
    assert _post(client, "new", kind="events", form=blank, baseline=blank) == {"ok": True, "url": "/events"}
    moved = {**blank, "grain": "week"}
    asked = _post(client, "new", kind="events", form=moved, baseline=blank, name="Typed")
    assert asked["ask"]["saved"] is False
    made = _post(client, "new", kind="events", form=moved, baseline=blank, name="Typed", save_first=True)
    assert made == {"ok": True, "url": "/events"}
    assert [(r["name"], r["form"]["grain"]) for r in _file()["reports"]] == [("Typed", "week")]
    assert load()["open_report_events"] == "" and load()["grain"] == DEFAULTS["grain"]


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
    assert client.post(path, json=second).json() == {"ok": True}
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


def test_the_empty_reports_page_is_two_lines_and_no_mascot(client):
    page = client.get("/reports").text
    assert "No saved reports yet." in page and "press Save" in page
    assert not re.search(r"<img[^>]+(waiting|sniff|cat-|settled|unimpressed|running)", page)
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
    assert 'data-saved-at="' + saved["saved_at"] + '"' in shown
    assert ">" + saved["label"] + "<" in shown and re.search(r'id="report-save"[^>]*disabled', shown)
    assert re.search(r'data-action="revert"[^>]*aria-disabled="true"', shown)
    assert re.search(r'data-action="delete"[^>]*aria-disabled="false"', shown)
    save({"grain": "month"})
    changed = strip()
    assert 'class="report-state changed" role="status">Unsaved changes<' in changed
    assert not re.search(r'id="report-save"[^>]*disabled', changed)
    assert re.search(r'data-action="revert"[^>]*aria-disabled="false"', changed)


def test_funnel_and_retention_pages_are_not_given_the_strip_yet(client):
    for path in ("/funnel", "/retention"):
        assert 'id="report-strip"' not in client.get(path).text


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
            assert "reports file not written" in text and "PermissionError" in text and "Traceback" in text
    finally:
        strip()
