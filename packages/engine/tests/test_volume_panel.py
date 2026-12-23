"""The event volume panel: rows per charted event per period, under the chart.

Ground truth is the hand-written ``PER_WEEKDAY`` table below, not the code
under test. The range is the 28 days before today plus today, built from the
clock at collection time, so every weekday appears four times in the complete
days and the partial day is always the real today. The DuckDB cases execute
the real emitted SQL.

Mutations that turn this file red:
- return the warehouse's rows unfilled from ``volume_rows`` (no zero-fill):
  ``test_every_period_and_name_is_present_with_zero_where_nothing_arrived``;
- build the panel's WHERE from a card predicate (card filters applied):
  ``test_card_filters_and_group_by_do_not_reach_the_panel``;
- drop ``annotate_incomplete`` from ``volume_rows``:
  ``test_today_is_partial_and_never_flagged``;
- compare at Day grain against the plain median (no same-weekday baseline):
  ``test_weekends_do_not_flag_at_day_grain``;
- give the panel the Active users lookback:
  ``test_active_users_lookback_is_not_counted``;
- ``<`` for ``<=`` in the low test: ``test_exactly_half_flags_and_just_over_does_not``;
- flag empty periods of a sparse event too:
  ``test_a_mostly_empty_event_flags_its_swings_but_not_its_gaps``;
- Python's ``round`` (half to even) in ``_approx``: ``test_a_half_rounds_up_as_the_page_does``;
- compare at Hour grain against the plain median (no same-hour baseline):
  ``test_a_daily_curve_does_not_flag_at_hour_grain_but_a_dead_hour_does``.
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta, timezone
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

import duckdb
import pytest
from fastapi.testclient import TestClient

from factcat.warehouses import AdapterError, BytesCapError, QueryResult
from factcat_app.main import app
from factcat_app.query import (
    WAREHOUSE_KINDS,
    volume_note,
    volume_rows,
    volume_spec_from_form,
    volume_sql_from_form,
    volume_unusual,
)

NOW = datetime.now(timezone.utc)
TODAY = NOW.date()
START = TODAY - timedelta(days=28)
DAYS = [START + timedelta(days=k) for k in range(29)]

# Rows per event per weekday (Monday first), written by hand.
PER_WEEKDAY = {
    "signup_completed": (40, 42, 44, 40, 38, 10, 8),
    "session_started": (12, 12, 13, 12, 11, 3, 3),
    "invoice_paid": (4, 4, 5, 4, 4, 1, 1),
}
EVENTS = list(PER_WEEKDAY)
DELETED = TODAY - timedelta(days=9)  # signup_completed only
OUTAGE = TODAY - timedelta(days=5)  # nothing at all
PARTIAL_TODAY = {"signup_completed": 2, "session_started": 5, "invoice_paid": 1}


def _expected(event: str, day: date) -> int:
    if day == OUTAGE or (event == "signup_completed" and day == DELETED):
        return 0
    if day == TODAY:
        return PARTIAL_TODAY[event]
    return PER_WEEKDAY[event][day.weekday()]


def _fixture_rows() -> list[tuple]:
    rows = []
    for day in DAYS:
        for event in EVENTS:
            for i in range(_expected(event, day)):
                at = datetime.combine(day, datetime.min.time()) + timedelta(minutes=i)
                rows.append((f"acme-{i % 5}", event, at, "pro" if i % 2 else "free"))
    # Outside the range: the panel must not count them.
    rows.append(("acme-1", "signup_completed", datetime.combine(START - timedelta(days=3), datetime.min.time()), "pro"))
    return rows


@pytest.fixture()
def con(monkeypatch) -> duckdb.DuckDBPyConnection:
    # DuckDB is the reference dialect, not an adapter: admitted for this file only.
    monkeypatch.setattr("factcat_app.query.WAREHOUSE_KINDS", (*WAREHOUSE_KINDS, "duckdb"))
    connection = duckdb.connect()
    connection.execute(
        "CREATE TABLE main.events (account_id VARCHAR, event_name VARCHAR,"
        " occurred_at TIMESTAMP, plan VARCHAR)"
    )
    connection.executemany("INSERT INTO main.events VALUES (?, ?, ?, ?)", _fixture_rows())
    return connection


def _form(**extra) -> dict:
    base = {
        "kind": "duckdb",
        "table": "memory.main.events",
        "entity": "account_id",
        "event_time": "occurred_at",
        "event_time_tz": "reporting",
        "event_column": "event_name",
        "grain": "day",
        "range_mode": "custom",
        "custom_kind": "absolute",
        "start_date": START.isoformat(),
        "end_date": TODAY.isoformat(),
        "series": [
            {"event": "signup_completed", "measure": "uniques"},
            {"event": "session_started", "measure": "uniques",
             "filters": [{"column": "plan", "type": "STRING", "op": "is_any_of", "value": "pro"}]},
            {"kind": "any_of", "members": [{"event": "invoice_paid"}, {"event": "signup_completed"}]},
        ],
    }
    base.update(extra)
    return base


def _raw(con, form) -> list[dict]:
    cur = con.execute(volume_sql_from_form(form))
    names = [c[0] for c in cur.description]
    out = []
    for raw in cur.fetchall():
        row = dict(zip(names, raw))
        row["bucket"] = str(row["bucket"])
        out.append(row)
    return out


def _panel(con, form, now=NOW) -> list[dict]:
    _spec, names, _grain = volume_spec_from_form(form)
    return volume_rows(_raw(con, form), form, names, now)


def _cell(rows, event, day) -> dict:
    hits = [r for r in rows if r["event"] == event and r["bucket"][:10] == day.isoformat()]
    assert len(hits) == 1, (event, day, hits)
    return hits[0]


# --- the panel spec ---------------------------------------------------------


def test_names_are_deduped_in_card_order_with_any_of_split():
    _spec, names, grain = volume_spec_from_form(_form(kind="bigquery", table="analytics.events"))
    assert names == ["signup_completed", "session_started", "invoice_paid"]
    assert grain == "day"


@pytest.mark.parametrize(("chart", "panel"), [("day_of_week", "day"), ("hour_of_day", "hour"),
                                              ("week", "week"), ("hour", "hour")])
def test_a_cyclic_grain_is_unrolled_into_time(chart, panel):
    form = _form(kind="bigquery", table="analytics.events", grain=chart,
                 range_mode="last", range_n=7, range_unit="day")
    spec, _names, grain = volume_spec_from_form(form)
    assert grain == panel
    assert spec.measure == "total" and spec.on == "events" and spec.of is None


def test_no_event_column_counts_every_row_in_one_line(con):
    form = _form(event_column="", series=[{"event": ""}])
    spec, names, _grain = volume_spec_from_form(form)
    assert names == [] and spec.breakdowns == ()
    rows = _panel(con, form)
    day = TODAY - timedelta(days=1)
    assert _cell(rows, None, day)["rows"] == sum(_expected(e, day) for e in EVENTS)


# --- rows: grid, zero-fill, partial, flags -----------------------------------


def test_every_period_and_name_is_present_with_zero_where_nothing_arrived(con):
    rows = _panel(con, _form())
    assert len(rows) == len(DAYS) * len(EVENTS)
    for day in DAYS:
        for event in EVENTS:
            assert _cell(rows, event, day)["rows"] == _expected(event, day), (event, day)
    assert _cell(rows, "signup_completed", DELETED)["rows"] == 0
    assert all(_cell(rows, e, OUTAGE)["rows"] == 0 for e in EVENTS)


def test_card_filters_and_group_by_do_not_reach_the_panel(con):
    form = _form(breakdown_column="plan", breakdowns=[{"breakdown_column": "plan"}])
    rows = _panel(con, form)
    day = TODAY - timedelta(days=1)
    # session_started's card is filtered to plan = pro; the panel counts every row.
    assert _cell(rows, "session_started", day)["rows"] == _expected("session_started", day)
    assert {r["event"] for r in rows} == set(EVENTS)


def test_today_is_partial_and_never_flagged(con):
    rows = _panel(con, _form())
    for event in EVENTS:
        today = _cell(rows, event, TODAY)
        assert today["rows"] == PARTIAL_TODAY[event]
        assert today["incomplete"] is True and today["flag"] is None
    assert not any(r["incomplete"] for r in rows if r["bucket"][:10] != TODAY.isoformat())


def test_the_gap_and_the_outage_are_the_only_flags(con):
    rows = _panel(con, _form())
    flagged = {(r["event"], r["bucket"][:10], r["flag"]) for r in rows if r["flag"]}
    assert flagged == {
        ("signup_completed", DELETED.isoformat(), "empty"),
        *((e, OUTAGE.isoformat(), "empty") for e in EVENTS),
    }
    gap = _cell(rows, "signup_completed", DELETED)
    assert gap["same_weekday"] is True
    assert gap["typical"] == PER_WEEKDAY["signup_completed"][DELETED.weekday()]
    assert volume_unusual(rows) == 2


def test_weekends_do_not_flag_at_day_grain(con):
    rows = _panel(con, _form())
    weekend = [r for r in rows if date.fromisoformat(r["bucket"][:10]).weekday() >= 5 and not r["incomplete"]]
    assert weekend and not any(r["flag"] for r in weekend if r["rows"])


def test_active_users_lookback_is_not_counted(con):
    form = _form(series=[{"event": "signup_completed", "measure": "active", "window_days": 7}])
    spec, _names, _grain = volume_spec_from_form(form)
    assert spec.window_days == 1 and spec.report_from is None
    raw = _raw(con, form)
    assert min(r["bucket"] for r in raw) == START.isoformat()


def test_a_named_zone_hour_grid_follows_the_wall_clock():
    london = ZoneInfo("Europe/London")
    form = {"grain": "hour_of_day", "reporting_timezone": "Europe/London", "range_mode": "custom",
            "custom_kind": "absolute", "start_date": "2026-10-25", "end_date": "2026-10-25",
            "event_column": "event_name", "series": [{"event": "signup_completed"}]}
    rows = volume_rows([{"bucket": "2026-10-25 01:00:00", "fc_event": "signup_completed", "value": 3}],
                       form, ["signup_completed"], datetime(2026, 11, 2, tzinfo=london))
    # The clock goes back: one wall hour 01:00, named once, 24 in all.
    assert [r["bucket"][11:13] for r in rows] == [f"{h:02d}" for h in range(24)]
    assert [r["rows"] for r in rows if r["bucket"][11:13] == "01"] == [3]


def _synthetic(values: list[int], grain: str = "week") -> list[dict]:
    """Complete weekly periods (no weekday baseline) ending well before now."""
    first = date(2026, 1, 5)
    form = {"grain": grain, "range_mode": "custom", "custom_kind": "absolute",
            "start_date": first.isoformat(),
            "end_date": (first + timedelta(weeks=len(values)) - timedelta(days=1)).isoformat(),
            "event_column": "event_name", "series": [{"event": "e"}], "week_start": "monday"}
    raw = [{"bucket": (first + timedelta(weeks=i)).isoformat(), "fc_event": "e", "value": v}
           for i, v in enumerate(values)]
    return volume_rows(raw, form, ["e"], datetime(2026, 6, 1, tzinfo=timezone.utc))


def test_exactly_half_flags_and_just_over_does_not():
    assert _synthetic([100, 100, 100, 100, 50])[-1]["flag"] == "low"
    assert _synthetic([100, 100, 100, 100, 51])[-1]["flag"] is None
    assert _synthetic([100, 100, 100, 100, 150])[-1]["flag"] == "high"
    assert _synthetic([100, 100, 100, 100, 149])[-1]["flag"] is None
    assert _synthetic([100, 100, 100, 100, 0])[-1]["flag"] == "empty"


def test_a_mostly_empty_event_flags_its_swings_but_not_its_gaps():
    # Rows in 4 of 9 periods: sparse. Its 30 is three times its usual 10.
    rows = _synthetic([0, 10, 0, 10, 0, 0, 10, 0, 30])
    assert [r["flag"] for r in rows] == [None] * 8 + ["high"]
    # Rows in exactly half: not sparse, so its empty periods flag.
    rows = _synthetic([0, 10, 0, 10, 0, 10, 0, 10])
    assert [r["flag"] for r in rows] == ["empty", None] * 4


# Rows per hour of a normal day, written by hand: quiet nights, busy afternoons.
HOURLY = (4, 3, 3, 2, 2, 3, 6, 12, 24, 36, 44, 50, 52, 54, 52, 50, 46, 40, 32, 24, 16, 10, 7, 5)
HOUR_DAYS = [date(2026, 1, 5) + timedelta(days=i) for i in range(4)]
DEAD = (HOUR_DAYS[2], 14)


def test_a_daily_curve_does_not_flag_at_hour_grain_but_a_dead_hour_does():
    form = {"grain": "hour", "range_mode": "custom", "custom_kind": "absolute",
            "start_date": HOUR_DAYS[0].isoformat(), "end_date": HOUR_DAYS[-1].isoformat(),
            "event_column": "event_name", "series": [{"event": "e"}]}
    raw = [
        {"bucket": f"{d.isoformat()} {h:02d}:00:00", "fc_event": "e",
         "value": 0 if (d, h) == DEAD else n}
        for d in HOUR_DAYS for h, n in enumerate(HOURLY)
    ]
    rows = volume_rows(raw, form, ["e"], datetime(2026, 2, 1, tzinfo=timezone.utc))
    assert len(rows) == 96 and sum(r["rows"] for r in rows) == 4 * sum(HOURLY) - HOURLY[14]
    flagged = [(r["bucket"], r["flag"]) for r in rows if r["flag"]]
    assert flagged == [(f"{DEAD[0].isoformat()} 14:00:00", "empty")]
    dead = next(r for r in rows if r["flag"])
    assert dead["same_hour"] is True and dead["typical"] == HOURLY[14]
    note = volume_note(rows, "hour", date(2026, 2, 1))
    assert note[2] == {"text": " on Wed 7 Jan at 14:00, no rows; 14:00 is usually ~52"}


def test_fewer_than_four_complete_periods_flag_nothing():
    assert not any(r["flag"] for r in _synthetic([100, 100, 0]))
    assert _synthetic([100, 100, 100, 0])[-1]["flag"] == "empty"


def test_a_name_with_no_rows_in_the_range_is_one_fact_not_many_flags():
    rows = _synthetic([0, 0, 0, 0, 0])
    assert all(r["rows"] == 0 and r["flag"] is None for r in rows)
    assert volume_note(rows, "week", date(2026, 6, 1)) is None


# --- the sentence -----------------------------------------------------------


def test_the_sentence_names_the_event_the_period_and_the_numbers():
    day = date(2026, 11, 24)  # a Tuesday
    rows = [{"bucket": day.isoformat(), "event": "signup_completed", "rows": 38, "incomplete": False,
             "flag": "low", "typical": 4100.0, "same_weekday": True}]
    note = volume_note(rows, "day", date(2026, 12, 5))
    assert note == [
        {"text": "Unusual: "},
        {"event": "signup_completed"},
        {"text": " on Tue 24 Nov, 38 rows; a Tuesday is usually ~4,100 (−99 %)"},
        {"text": "."},
    ]


def test_a_half_rounds_up_as_the_page_does():
    rows = [{"bucket": "2026-11-24", "event": "e", "rows": 100, "incomplete": False,
             "flag": "low", "typical": 292.5, "same_weekday": False}]
    note = volume_note(rows, "day", date(2026, 12, 5))
    assert note[2] == {"text": " on Tue 24 Nov, 100 rows; usually ~293 (−66 %)"}


def test_the_sentence_lists_three_then_counts_the_rest():
    rows = [{"bucket": f"2026-11-{d:02d}", "event": "e", "rows": 0, "incomplete": False,
             "flag": "empty", "typical": 10.0, "same_weekday": False} for d in range(2, 7)]
    note = volume_note(rows, "week", date(2026, 12, 5))
    assert sum(1 for s in note if "event" in s) == 3
    assert note[-1] == {"text": ", and 2 more."}
    assert note[2] == {"text": " in the week of 2 Nov, no rows; usually ~10"}


def test_nothing_flagged_is_no_sentence():
    assert volume_note([{"bucket": "2026-11-02", "event": "e", "rows": 3, "flag": None}], "day", TODAY) is None


# --- /api/volume and /api/estimate ------------------------------------------

APP_FORM = {
    "project": "p", "location": "EU", "table": "analytics.events", "entity": "account_id",
    "event_time": "occurred_at", "event_column": "event_name", "grain": "day",
    "range_mode": "last", "range_n": 7, "range_unit": "day", "include_current": True,
    "series": [{"event": "signup_completed"}],
}


def _is_panel(sql: str) -> bool:
    return re.search(r"\bfc_event\b", sql) is not None


def _warehouse(rows=None, side_effect=None):
    wh = MagicMock()
    if side_effect is not None:
        wh.run.side_effect = side_effect
    else:
        wh.run.return_value = QueryResult(rows=rows or [], bytes_processed=100)
    return wh


def test_api_volume_writes_nothing(monkeypatch, tmp_path):
    cfg = tmp_path / "factcat.json"
    cfg.write_text(json.dumps({"chart_title": "kept", "series": []}), encoding="utf-8")
    before = cfg.read_bytes()
    yesterday = (datetime.now(timezone.utc).date() - timedelta(days=1)).isoformat()
    wh = _warehouse([{"bucket": yesterday, "fc_event": "signup_completed", "value": 7}])
    monkeypatch.setattr("factcat_app.main.connect", lambda kind, **kw: wh)
    body = TestClient(app).post("/api/volume", json=APP_FORM).json()
    assert body["ok"] is True
    assert cfg.read_bytes() == before
    assert body["names"] == [{"event": "signup_completed", "card": 0}]
    got = {r["bucket"]: r["rows"] for r in body["rows"]}
    assert got[yesterday] == 7 and len(got) == 8
    assert _is_panel(body["sql"])


def test_api_volume_fails_on_its_own(monkeypatch, tmp_path):
    wh = _warehouse(side_effect=AdapterError("Access Denied: spoke_b"))
    monkeypatch.setattr("factcat_app.main.connect", lambda kind, **kw: wh)
    res = TestClient(app).post("/api/volume", json=APP_FORM)
    assert res.status_code == 400
    assert res.json()["error"] == "Access Denied: spoke_b"


def test_api_volume_over_the_cap_reports_the_figures(monkeypatch, tmp_path):
    wh = _warehouse(side_effect=BytesCapError("too big", bytes_processed=20, maximum_bytes_billed=10))
    monkeypatch.setattr("factcat_app.main.connect", lambda kind, **kw: wh)
    body = TestClient(app).post("/api/volume", json=APP_FORM).json()
    assert body["over_cap"] is True and body["bytes"] == 20 and body["cap"] == 10


def test_a_failing_panel_leaves_the_chart_run_intact(monkeypatch, tmp_path):
    """The two requests share no state: the panel's failure is not the chart's."""
    def run(sql, **kw):
        if _is_panel(sql):
            raise AdapterError("panel only")
        return QueryResult(rows=[{"bucket": TODAY.isoformat(), "value": 3}])

    wh = MagicMock()
    wh.run.side_effect = run
    monkeypatch.setattr("factcat_app.main.connect", lambda kind, **kw: wh)
    client = TestClient(app)
    assert client.post("/api/volume", json=APP_FORM).status_code == 400
    chart = client.post("/api/run", json=APP_FORM).json()
    assert chart["ok"] is True and chart["rows"]


def _estimate(monkeypatch, volume_open, volume_effect=None):
    seen: list[str] = []

    def run(sql, dry_run=False, **kw):
        seen.append(sql)
        if _is_panel(sql):
            if volume_effect is not None:
                raise volume_effect
            return QueryResult(rows=[], bytes_processed=300)
        return QueryResult(rows=[], bytes_processed=1000)

    wh = MagicMock()
    wh.run.side_effect = run
    monkeypatch.setattr("factcat_app.main.connect", lambda kind, **kw: wh)
    body = TestClient(app).post("/api/estimate", json={**APP_FORM, "volume_open": volume_open}).json()
    return body, seen


def test_estimate_adds_the_panel_only_while_it_is_open(monkeypatch, tmp_path):
    open_body, open_seen = _estimate(monkeypatch, True)
    assert open_body["bytes"] == 1300 and open_body["volume_bytes"] == 300
    assert len(open_seen) == 2
    closed_body, closed_seen = _estimate(monkeypatch, False)
    assert closed_body["bytes"] == 1000 and "volume_bytes" not in closed_body
    assert len(closed_seen) == 1


def test_estimate_judges_each_job_against_the_cap(monkeypatch, tmp_path):
    body, _seen = _estimate(
        monkeypatch, True, BytesCapError("too big", bytes_processed=20 * 1024**3, maximum_bytes_billed=10)
    )
    assert body["over_cap"] is False
    assert body["volume_over_cap"] is True


def test_pane_volume_open_persists_and_is_server_rendered(monkeypatch, tmp_path):
    monkeypatch.setattr("factcat_app.main.bootstrap_project", lambda: "p")
    client = TestClient(app)
    html = client.get("/events").text
    assert 'class="pane pane-volume"' in html
    assert '<span id="volume-summary" class="volume-summary"></span>' in html
    client.post("/api/save", json={"pane_volume_open": False})
    stored = json.loads((tmp_path / "factcat.json").read_text(encoding="utf-8"))
    assert stored["pane_volume_open"] is False
    html = client.get("/events").text
    assert 'class="pane pane-volume closed"' in html
    assert '<span id="volume-summary" class="volume-summary">Not counted while this panel is closed.</span>' in html
    # The table still sits under the chart, so the resize handle stays.
    assert 'aria-label="Resize the chart">' in html
    client.post("/api/save", json={"pane_table_open": False})
    html = client.get("/events").text
    assert 'aria-label="Resize the chart" hidden>' in html
    client.post("/api/save", json={"pane_volume_open": True})
    html = client.get("/events").text
    assert 'aria-label="Resize the chart">' in html


def test_the_closed_head_says_the_same_thing_server_side_and_in_js():
    from pathlib import Path

    templates = Path(__file__).resolve().parents[1] / "factcat_app" / "templates"
    html = (templates / "components" / "volume-pane" / "volume-pane.html").read_text(encoding="utf-8")
    js = (templates / "components" / "volume-pane" / "volume-pane.js").read_text(encoding="utf-8")
    copy = "Not counted while this panel is closed."
    assert copy in html and f'el.textContent = "{copy}";' in js


def test_api_volume_sends_the_days_each_cut_week_covers(monkeypatch, tmp_path):
    """Worked by hand: previous month seen on Wed 23 Dec 2026 is November, whose
    Monday weeks of 26 Oct and 30 Nov it covers for one day each.
    Mutation that must fail: leave ``partial_days`` out of the panel's answer."""

    class Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 23, 12, tzinfo=timezone.utc).astimezone(tz)

    monkeypatch.setattr("factcat_app.query.datetime", Frozen)
    wh = _warehouse([{"bucket": "2026-11-02", "fc_event": "signup_completed", "value": 7}])
    monkeypatch.setattr("factcat_app.main.connect", lambda kind, **kw: wh)
    form = {**APP_FORM, "grain": "week", "week_start": "monday", "reporting_timezone": "UTC",
            "range_mode": "previous", "range_unit": "month"}
    body = TestClient(app).post("/api/volume", json=form).json()
    assert body["ok"] is True, body
    assert body["partial_days"] == {
        "2026-10-26": ["2026-11-01", "2026-11-01"],
        "2026-11-30": ["2026-11-30", "2026-11-30"],
    }
    assert [r["bucket"][:10] for r in body["rows"] if r["incomplete"]] == ["2026-10-26", "2026-11-30"]
