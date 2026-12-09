"""One filter row, one predicate, on every report screen.

Events, Funnel and Retention share the filter row component, and the server
compiles each screen's filters through the same function. These tests post the
same rows to each screen and hold the compiled predicate equal, so a field one
screen drops on the way in (a date part, a list, the case rule) shows up here.

Mutations that must fail:
- drop ``date_part`` from a Funnel step's filters before compiling -> test_funnel_and_retention_compile_the_events_predicate
- compile Retention's start card without its filters -> same test
- the Funnel autosave stops writing its steps -> test_rows_are_saved_as_posted
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from factcat_app.main import app
from factcat_app.query import _card_predicate, funnel_spec_from_form, retention_spec_from_form

ROWS = [
    {"column": "signup_date", "type": "DATE", "op": "is", "date_part": "month",
     "value": "2026-05-01", "values": [], "value_to": "", "json_key": "", "expr": "",
     "value_time": "", "value_to_time": "", "case_sensitive": False},
    {"column": "country", "type": "STRING", "op": "is_any_of", "date_part": "",
     "value": "GB\nUS", "values": ["GB", "US"], "value_to": "", "json_key": "", "expr": "",
     "value_time": "", "value_to_time": "", "case_sensitive": True},
    {"column": "plan", "type": "STRING", "op": "is", "date_part": "",
     "value": "Pro", "values": [], "value_to": "", "json_key": "", "expr": "",
     "value_time": "", "value_to_time": "", "case_sensitive": False},
]
MAPPING = {
    "kind": "bigquery", "project": "p", "location": "EU", "table": "analytics.events",
    "entity": "account_id", "event_time": "occurred_at", "event_column": "event_name",
}
RANGE = {"range_mode": "custom", "custom_kind": "absolute",
         "start_date": "2026-11-01", "end_date": "2026-11-30"}


def _events_form():
    return {**MAPPING, "series": [{"event": "signup_completed", "measure": "uniques", "filters": ROWS}],
            "measure": "uniques", "grain": "day", "lookback_days": 30}


def _funnel_form():
    return {**MAPPING, "funnel_window_days": 7, "funnel_range": RANGE, "funnel_steps": [
        {"mode": "event", "event": "signup_completed", "filters": ROWS, "sql": ""},
        {"mode": "event", "event": "invoice_paid", "filters": [], "sql": ""},
    ]}


def _retention_form():
    return {**MAPPING, "retention_period_days": 7, "retention_n_periods": 4, "retention_range": RANGE,
            "retention_start": {"mode": "event", "event": "signup_completed", "filters": ROWS, "sql": ""},
            "retention_return": {"mode": "event", "event": "invoice_paid", "filters": [], "sql": ""}}


@pytest.fixture()
def expected():
    pred, _ = _card_predicate({"event": "signup_completed", "filters": ROWS}, "event_name", MAPPING)
    # Each field the rows carry reaches the predicate, or the comparison proves nothing.
    assert "DATE_TRUNC" in pred.upper() and "'GB', 'US'" in pred and "LOWER(plan)" in pred
    return pred


def test_funnel_and_retention_compile_the_events_predicate(expected):
    assert funnel_spec_from_form(_funnel_form()).steps[0] == expected
    assert retention_spec_from_form(_retention_form()).entry_where == expected


def _pane_predicate(url, form):
    body = TestClient(app).post(url, json=form).json()
    assert body["ok"] is True, body
    flat = " ".join(body["sql"].split())
    start = flat.index("event_name = 'signup_completed'")
    return flat[start:flat.index("('Pro')", start) + len("('Pro')")]


def test_every_screen_shows_the_same_predicate_in_its_sql():
    events = _pane_predicate("/api/sql", _events_form())
    assert "month" in events.lower() and "('GB', 'US')" in events and "lower(plan)" in events.lower()
    assert _pane_predicate("/api/funnel/sql", _funnel_form()) == events
    assert _pane_predicate("/api/retention/sql", _retention_form()) == events


@pytest.mark.parametrize(("url", "key", "form"), [
    ("/api/funnel/save", "funnel_steps", _funnel_form),
    ("/api/retention/save", "retention_start", _retention_form),
])
def test_rows_are_saved_as_posted(tmp_path, monkeypatch, url, key, form):
    cfg = tmp_path / "cfg.json"
    monkeypatch.setenv("FACTCAT_CONFIG", str(cfg))
    sent = form()[key]
    assert TestClient(app).post(url, json={key: sent}).json()["ok"] is True
    assert json.loads(cfg.read_text(encoding="utf-8"))[key] == sent
