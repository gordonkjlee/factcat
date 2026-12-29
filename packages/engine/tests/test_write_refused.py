"""A file the app keeps that cannot be written is said, never a bare 500.

A read-only mapping file, or on Windows another program holding it open
past the retries, refuses the swap. Every route that writes the mapping or
the preferences answers with the one sentence that names the file, and the
log keeps the cause.

Mutations that must fail: remove the ``WriteRefused`` exception handler from
the app (every ``test_a_refused_mapping_write`` case and the preferences
one); drop the log call from ``_write_fail``
(``test_a_refused_write_is_logged_with_its_cause``); let the plain refusal
out of ``apply_plan`` after a backfill, or out of the save that follows a
DROP TABLE (the two ``does_not_say_nothing_changed`` tests); write the preferences
file in place (``test_a_failed_preferences_write_leaves_the_old_file``); take
the lock out of ``prefs.save``
(``test_preferences_saved_at_once_lose_no_key``); let the refusal out of the
preferences' project-file tidy-up
(``test_a_page_still_renders_when_the_project_file_cannot_be_tidied``).
"""

from __future__ import annotations

import json
import os
import threading
import time
from logging.handlers import RotatingFileHandler

import pytest
from fastapi.testclient import TestClient

from factcat.warehouses import QueryResult
from factcat_app import config, managed, prefs, reports
from factcat_app.config import config_path, load, save
from factcat_app.main import app, logger
from tests.test_app import _RECENT, _ManagedWarehouse, _managed_body
from tests.test_app_funnel import _form as _funnel_form
from tests.test_app_retention import _form as _retention_form

EVENTS_FORM = {
    "project": "p",
    "location": "EU",
    "table": "analytics.events",
    "entity": "account_id",
    "event_time": "occurred_at",
    "measure": "uniques",
    "grain": "day",
    "lookback_days": 30,
}
MAPPING = {"table": "analytics.events", "grain": "week", "top_n": 5}


class _Warehouse:
    def run(self, sql: str, *, dry_run: bool = False) -> QueryResult:
        return QueryResult(rows=[], bytes_processed=0)


def _registry() -> dict:
    entry = {"expr": "plan", "label": "plan", "built_at": _RECENT, "refreshed_at": _RECENT,
             "last_used_at": _RECENT, "bookmark": _RECENT, "use_count": 1}
    return {
        "v": 1,
        "fp": managed.config_fingerprint({**_managed_body(), "kind": "bigquery"}),
        "columns": {"plan": dict(entry), "tier": {**entry, "expr": "tier", "label": "tier"}},
    }


# Every route that writes the mapping file, with a request that reaches the write.
WRITERS = {
    "/api/save": {"catalog_lists": {}, "grain": "month"},
    "/api/run": EVENTS_FORM,
    "/api/funnel/save": {"funnel_window_days": 3},
    "/api/funnel/run": _funnel_form(),
    "/api/retention/save": {"retention_n_periods": 3},
    "/api/retention/run": _retention_form(),
    "/api/events/save": {"grain": "month"},
    "/api/columns": EVENTS_FORM,
    "/api/layout": EVENTS_FORM,
    "/api/write_access": EVENTS_FORM,
    "/api/infer_epoch": EVENTS_FORM,
    "/api/event_values": {**EVENTS_FORM, "catalog": True},
    "/api/managed": _managed_body(),
    "/api/managed/action": {**_managed_body(), "action": "drop", "key": "plan"},
}


@pytest.fixture()
def client(monkeypatch) -> TestClient:
    save({**MAPPING, "managed_tables": _registry()})
    warehouse = _Warehouse()
    monkeypatch.setattr("factcat_app.main.connect", lambda kind, **kw: warehouse)
    # The catalog answers; what is under test is the write that follows it.
    monkeypatch.setattr("factcat_app.main.columns_from_form", lambda form: {"columns": [{"name": "plan"}]})
    monkeypatch.setattr("factcat_app.main.assemble_layout", lambda form, stored, **kw: ({}, {"relation": {}}))
    monkeypatch.setattr("factcat_app.main.write_access_from_form", lambda form: {"status": "ok"})
    monkeypatch.setattr("factcat_app.main.infer_epoch_from_form", lambda form: "ms")
    monkeypatch.setattr(
        "factcat_app.main.catalog_event_values",
        lambda form, run: (QueryResult(rows=[{"fc_value": "signup"}]), None, None),
    )
    monkeypatch.setattr(managed, "_stats", lambda form, table: {"name": table, "bytes": 1, "rows": 1})
    return TestClient(app)


def _refuse(monkeypatch) -> None:
    def refuse(src, dst):
        raise PermissionError(13, "Access is denied")

    monkeypatch.setattr(os, "replace", refuse)


@pytest.mark.parametrize("route", sorted(WRITERS))
def test_every_writer_reaches_the_file(client, monkeypatch, route):
    """The other half of the proof below: unrefused, each request does write."""
    swapped = []
    real = os.replace
    monkeypatch.setattr(os, "replace", lambda src, dst: (swapped.append(dst), real(src, dst))[1])
    res = client.post(route, json=WRITERS[route])
    assert res.status_code == 200 and res.json()["ok"], res.text
    assert config_path() in swapped, "this request never wrote the mapping"


@pytest.mark.parametrize("route", sorted(WRITERS))
def test_a_refused_mapping_write_is_answered_with_the_file(client, monkeypatch, route):
    before = config_path().read_bytes()
    _refuse(monkeypatch)
    res = client.post(route, json=WRITERS[route])
    assert res.status_code == 400, res.text
    body = res.json()
    assert body["ok"] is False
    assert body["error"] == f"Could not write {config_path()}: Access is denied. Nothing was changed."
    assert config_path().read_bytes() == before
    assert [p.name for p in config_path().parent.iterdir() if ".tmp" in p.name] == []


def test_a_read_only_mapping_file_is_answered_the_same_way(client):
    import stat

    os.chmod(config_path(), stat.S_IREAD)
    try:
        res = client.post("/api/save", json={"catalog_lists": {}, "grain": "month"})
    finally:
        os.chmod(config_path(), stat.S_IREAD | stat.S_IWRITE)
    assert res.status_code == 400
    assert str(config_path()) in res.json()["error"] and "Nothing was changed" in res.json()["error"]
    assert load()["grain"] == "week"


def test_a_refused_write_is_logged_with_its_cause(client, monkeypatch, tmp_path):
    def strip() -> None:
        for handler in [h for h in logger.handlers if isinstance(h, RotatingFileHandler)]:
            logger.removeHandler(handler)
            handler.close()

    strip()
    try:
        with client:
            _refuse(monkeypatch)
            assert client.post("/api/funnel/save", json={"funnel_window_days": 3}).status_code == 400
            text = (tmp_path / "factcat.log").read_text(encoding="utf-8")
            assert "write failed: Could not write" in text
            assert "PermissionError" in text and "Traceback" in text
    finally:
        strip()


def test_a_drop_whose_record_cannot_be_written_deletes_nothing(monkeypatch):
    """The record goes first: refused, the rows it describes are left alone."""
    save({"managed_tables": _registry()})
    wh = _ManagedWarehouse()
    monkeypatch.setattr("factcat_app.main.connect", lambda kind, **kw: wh)
    _refuse(monkeypatch)
    res = TestClient(app).post("/api/managed/action", json={**_managed_body(), "action": "drop", "key": "plan"})
    assert res.status_code == 400 and "Nothing was changed" in res.json()["error"]
    assert wh.calls == []
    assert set(load()["managed_tables"]["columns"]) == {"plan", "tier"}


@pytest.mark.parametrize("route", [r for r in sorted(WRITERS) if r.endswith("run")])
def test_a_run_from_a_page_still_answers(client, monkeypatch, route):
    """The page's own save says the file cannot be written; the run has nothing to write."""
    prefs.save({})
    _refuse(monkeypatch)
    res = client.post(route, json={**WRITERS[route], reports.PAGE_KEY: "a-page"})
    assert res.status_code == 200 and res.json()["ok"], res.text


@pytest.mark.parametrize("warehouse", [
    {"kind": "bigquery"},
    {"kind": "snowflake", "table": "ANALYTICS.MARTS.EVENTS", "write_database": "DEST", "write_schema": "FC"},
], ids=["bigquery", "snowflake"])
def test_a_run_from_a_page_builds_no_index_it_could_not_record(monkeypatch, warehouse):
    """Mutation: drop the write ahead of the managed steps in /api/run -> red."""
    wh = _ManagedWarehouse()
    monkeypatch.setattr("factcat_app.main.connect", lambda kind, **kw: wh)
    _refuse(monkeypatch)
    res = TestClient(app).post("/api/run", json={**_managed_body(), **warehouse, reports.PAGE_KEY: "a-page"})
    assert res.status_code == 400 and "Nothing was changed" in res.json()["error"]
    assert wh.calls == []


class _RefusedAfter(_ManagedWarehouse):
    """The file takes writes until the warehouse has run ``statement``."""

    def __init__(self, monkeypatch, statement: str) -> None:
        super().__init__()
        self.monkeypatch, self.statement = monkeypatch, statement

    def run(self, sql: str, *, dry_run: bool = False):
        out = super().run(sql, dry_run=dry_run)
        if not dry_run and sql.lstrip().upper().startswith(self.statement):
            _refuse(self.monkeypatch)
        return out


def test_a_build_that_cannot_be_recorded_does_not_say_nothing_changed(monkeypatch):
    """The rows landed; only the record of them did not."""
    wh = _RefusedAfter(monkeypatch, "INSERT INTO")
    monkeypatch.setattr("factcat_app.main.connect", lambda kind, **kw: wh)
    res = TestClient(app).post("/api/run", json=_managed_body())
    assert res.status_code == 400, res.text
    assert res.json()["error"] == (
        f"Could not write {config_path()}: Access is denied. "
        "`plan` was indexed but could not be recorded, so the next run indexes it again."
    )


def test_a_dropped_table_that_cannot_be_recorded_does_not_say_nothing_changed(monkeypatch):
    registry = _registry()
    del registry["columns"]["tier"]
    save({"managed_tables": registry})
    wh = _RefusedAfter(monkeypatch, "DROP TABLE")
    monkeypatch.setattr("factcat_app.main.connect", lambda kind, **kw: wh)
    res = TestClient(app).post("/api/managed/action", json={**_managed_body(), "action": "drop", "key": "plan"})
    assert res.status_code == 400, res.text
    assert res.json()["error"] == (
        f"Could not write {config_path()}: Access is denied. "
        "The indexed table was dropped; the next run rebuilds it."
    )
    # The record went first, so nothing on file claims the dropped rows.
    assert load()["managed_tables"]["columns"] == {}


# --- the preferences file --------------------------------------------------------


def test_a_failed_preferences_write_leaves_the_old_file(monkeypatch):
    prefs.save({"vocab": "sql"})
    path = prefs.prefs_path()
    before = path.read_bytes()
    _refuse(monkeypatch)
    with pytest.raises(config.WriteRefused, match="Access is denied"):
        prefs.save({"theme": "dark"})
    assert path.read_bytes() == before
    assert [p.name for p in path.parent.iterdir() if ".tmp" in p.name] == []


def test_a_preferences_write_cut_short_leaves_the_old_file(monkeypatch):
    """Half a file is what an in-place write leaves when the disk fills."""
    prefs.save({"vocab": "sql"})
    path = prefs.prefs_path()
    before = path.read_bytes()
    real = type(path).write_text

    def cut_short(self, text, *args, **kwargs):
        real(self, text[: len(text) // 2], *args, **kwargs)
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(type(path), "write_text", cut_short)
    with pytest.raises(config.WriteRefused, match="No space left"):
        prefs.save({"theme": "dark"})
    monkeypatch.setattr(type(path), "write_text", real)
    assert path.read_bytes() == before and prefs.load()["vocab"] == "sql"
    assert [p.name for p in path.parent.iterdir() if ".tmp" in p.name] == []


def test_a_refused_preferences_write_is_answered_with_the_file(client, monkeypatch):
    prefs.save({"vocab": "sql"})
    _refuse(monkeypatch)
    res = client.post("/api/preferences", json={"theme": "dark"})
    assert res.status_code == 400
    assert res.json() == {
        "ok": False,
        "error": f"Could not write {prefs.prefs_path()}: Access is denied. Nothing was changed.",
    }


def test_preferences_saved_at_once_lose_no_key(monkeypatch):
    marks = {
        "vocab": "sql", "theme": "dark", "sql_case": "lower", "sql_neq": "!=",
        "weekday_style": "short", "month_style": "short", "week_start": "sunday", "pad_day": True,
    }
    prefs.save({})
    swap = config.swap_file

    def slow(path, text):
        time.sleep(0.01)
        swap(path, text)

    monkeypatch.setattr(config, "swap_file", slow)
    errors: list[BaseException] = []

    def one(key: str) -> None:
        try:
            prefs.save({key: marks[key]})
        except BaseException as exc:  # noqa: BLE001 - reported below
            errors.append(exc)

    threads = [threading.Thread(target=one, args=(key,)) for key in marks]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    kept = prefs.load()
    assert {key: kept[key] for key in marks} == marks


def test_a_page_still_renders_when_the_project_file_cannot_be_tidied(client, monkeypatch):
    """Preferences that once lived in the mapping file are adopted, then taken
    out of it. A mapping file closed to writing keeps its copy; no page fails."""
    config_path().write_text(json.dumps({**MAPPING, "week_start": "sunday"}), encoding="utf-8")
    real = config.swap_file

    def refuse_mapping(path, text):
        if path == config_path():
            raise config.refused(path, PermissionError(13, "Access is denied"))
        real(path, text)

    monkeypatch.setattr(config, "swap_file", refuse_mapping)
    assert client.get("/preferences").status_code == 200
    assert prefs.load()["week_start"] == "sunday"
    assert json.loads(config_path().read_text(encoding="utf-8"))["week_start"] == "sunday"
