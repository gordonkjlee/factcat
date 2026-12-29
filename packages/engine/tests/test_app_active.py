"""Active users through the app's form: lookback, Week and Month points,
overlay labels. Ground truth is counted by brute force from the fixture rows
(distinct entities with a row in the N days ending on each day), not from
the SQL under test.

Mutations that turn this file red:
- drop the ``lookback_days`` widening in ``_time_clauses``: the first days
  of the range undercount (``test_first_day_counts_the_days_before_the_range``);
- keep every daily row at Week grain (skip ``collapse_active_rows``): the
  week test sees seven points per week;
- say "the current week shows today's value" whatever the range: the
  caption tests with the current period left out see the clause;
- take a period's last day as its as-of day even past the range's end: the
  cut-short week of ``test_a_range_ending_inside_a_week...`` reads 0;
- drop a period's days when none is its as-of day: the midweek-only tests
  lose the line;
- write the grain refusal or the snap note out again in the page or a
  raise, or with "users" for the label: the same-words tests;
- let ``collapse_active_rows`` or ``active_caption`` read the clock itself
  in ``/api/run``: the crosses-midnight test.
"""

from __future__ import annotations

import random
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

import duckdb
import pytest

from factcat_app.config import DEFAULTS
from factcat_app.query import (
    ACTIVE_GRAIN_REASON,
    ACTIVE_GRAIN_SNAP_NOTE,
    WAREHOUSE_KINDS,
    active_grain_reason,
    active_caption,
    active_name,
    annotate_incomplete,
    collapse_active_rows,
    events_sql_from_form,
    fill_periods,
    spec_from_form,
    window_days,
)

# The app reports in UTC here (no reporting time zone set), so the fixture's
# today is the UTC date, not the machine's local one.
TODAY = datetime.now(timezone.utc).date()


def _fixture_rows() -> list[tuple[str, str, date]]:
    rng = random.Random(54)
    rows = []
    for i in range(14):
        for _ in range(rng.randint(1, 5)):
            rows.append((f"u{i}", rng.choice(["view", "buy"]), TODAY - timedelta(days=rng.randint(0, 80))))
    return rows


ROWS = _fixture_rows()


def _truth(day: date, window: int, event: str | None = None) -> int:
    first = day - timedelta(days=window - 1)
    return len({e for e, ev, d in ROWS if first <= d <= day and (event is None or ev == event)})


@pytest.fixture()
def con(monkeypatch) -> duckdb.DuckDBPyConnection:
    monkeypatch.setattr("factcat_app.query.WAREHOUSE_KINDS", (*WAREHOUSE_KINDS, "duckdb"))
    connection = duckdb.connect()
    connection.execute(
        "CREATE TABLE main.events (user_id VARCHAR, event_name VARCHAR, occurred_at TIMESTAMP)"
    )
    connection.executemany(
        "INSERT INTO main.events VALUES (?, ?, ?)",
        [(e, ev, f"{d} 12:00:00") for e, ev, d in ROWS],
    )
    return connection


def _form(**extra) -> dict:
    base = {
        "kind": "duckdb",
        "table": "memory.main.events",
        "entity": "user_id",
        "entity_label": "User",
        "entity_label_plural": "Users",
        "event_time": "occurred_at",
        "event_time_tz": "reporting",
        "measure": "active",
        "window_days": 7,
        "grain": "day",
        "range_mode": "last",
        "range_unit": "day",
        "range_n": 14,
        "exact": True,
    }
    base.update(extra)
    return base


def _run(con, form) -> list[dict]:
    cur = con.execute(events_sql_from_form(form))
    names = [c[0] for c in cur.description]
    return [dict(zip(names, r)) for r in cur.fetchall()]


def _iso(b) -> str:
    return b if isinstance(b, str) else (b.date() if hasattr(b, "date") else b).isoformat()


def _by_day(rows, key="value") -> dict[date, int]:
    return {r["bucket"] if isinstance(r["bucket"], date) else r["bucket"].date(): r[key] for r in rows}


@pytest.mark.parametrize("window", [1, 7, 30])
def test_each_day_matches_brute_force(con, window):
    got = _by_day(_run(con, _form(window_days=window)))
    days = [TODAY - timedelta(days=k) for k in range(15)]
    assert set(got) <= set(days)
    for d in days:
        assert got.get(d, 0) == _truth(d, window), d


def test_first_day_counts_the_days_before_the_range(con):
    # 14 days shown, 30-day window: the earliest day reaches 29 days back.
    got = _by_day(_run(con, _form(window_days=30)))
    first = TODAY - timedelta(days=14)
    assert min(got) == first
    assert got[first] == _truth(first, 30)
    assert got[first] > _truth(first, 1)  # not just the day's own rows


def test_range_bounds_the_days_shown_not_the_scan(con):
    got = _by_day(_run(con, _form(window_days=30, range_n=3)))
    assert set(got) == {TODAY - timedelta(days=k) for k in range(4)}


def test_excluding_the_current_day_drops_it(con):
    got = _by_day(_run(con, _form(window_days=7, exclude_current=True)))
    assert TODAY not in got and TODAY - timedelta(days=1) in got


def test_week_points_are_the_last_days_value(con):
    form = _form(window_days=7, grain="week", range_unit="week", range_n=4, include_current=True)
    rows = collapse_active_rows(_run(con, form), form)
    got = {r["bucket"]: r["value"] for r in rows}
    this_week = TODAY - timedelta(days=TODAY.weekday())
    weeks = [this_week - timedelta(weeks=k) for k in range(3, -1, -1)]
    assert sorted(got) == [w.isoformat() for w in weeks]
    for w in weeks:
        as_of = min(w + timedelta(days=6), TODAY)
        assert got[w.isoformat()] == _truth(as_of, 7), w
    marked = annotate_incomplete(rows, form)
    assert [r["bucket"] for r in marked if r["incomplete"]] == [this_week.isoformat()]


def test_month_points_are_the_last_days_value(con):
    first = TODAY.replace(day=1) - timedelta(days=40)
    form = _form(
        window_days=30, grain="month", range_mode="custom", custom_kind="absolute",
        start_date=first.isoformat(), end_date=TODAY.isoformat(), include_current=True,
    )
    rows = collapse_active_rows(_run(con, form), form)
    got = {r["bucket"]: r["value"] for r in rows}
    this_month = TODAY.replace(day=1)
    assert this_month.isoformat() in got
    for key, value in got.items():
        start = date.fromisoformat(key)
        nxt = (start.replace(day=28) + timedelta(days=4)).replace(day=1)
        as_of = min(nxt - timedelta(days=1), TODAY)
        assert value == _truth(as_of, 30), key


def test_overlay_names_each_window_and_keeps_values_apart(con):
    form = _form(
        event_column="event_name",
        entity_label_plural="Users",
        series=[
            {"event": "view", "measure": "active", "window_days": 7},
            {"event": "view", "measure": "active", "window_days": 30},
            {"event": "buy", "measure": "total"},
        ],
    )
    rows = collapse_active_rows(_run(con, form), form)
    assert all("fc_roll" not in r for r in rows)
    series = {r["series"] for r in rows}
    assert series == {
        "view · Weekly active users (7 days)",
        "view · Monthly active users (30 days)",
        "buy",
    }
    for r in rows:
        if r["series"].startswith("view · Weekly"):
            d = r["bucket"] if isinstance(r["bucket"], date) else r["bucket"].date()
            assert r["value"] == _truth(d, 7, "view")


def test_overlay_mixing_active_and_volume_at_week_grain(con):
    form = _form(
        grain="week", range_unit="week", range_n=3, include_current=True,
        event_column="event_name",
        series=[
            {"event": "view", "measure": "active", "window_days": 7},
            {"event": "view", "measure": "total"},
        ],
    )
    rows = collapse_active_rows(_run(con, form), form)
    per = defaultdict(list)
    for r in rows:
        per[r["series"]].append(_iso(r["bucket"]))
    for buckets in per.values():
        assert len(buckets) == len(set(buckets)) <= 4
    assert len(per) == 2


def test_overlay_of_active_cards_takes_a_shared_breakdown(con):
    """A chart-wide group-by ranks one top-N pick over every arm; an Active
    arm must not carry its window into that volume ranking."""
    form = _form(
        event_column="event_name",
        breakdown_column="event_name",
        series=[
            {"event": "view", "measure": "active", "window_days": 7},
            {"event": "buy", "measure": "active", "window_days": 7},
        ],
    )
    rows = collapse_active_rows(_run(con, form), form)
    weekly = [r for r in rows if r["series"].startswith("view")]
    assert {r["event_name"] for r in weekly} == {"view"}
    assert weekly
    for r in weekly:
        d = r["bucket"] if isinstance(r["bucket"], date) else r["bucket"].date()
        assert r["value"] == _truth(d, 7, "view")


def test_hour_and_cyclic_grains_are_refused():
    for grain in ("hour", "hour_of_day", "day_of_week"):
        with pytest.raises(ValueError, match="Choose Day, Week or Month"):
            spec_from_form(_form(grain=grain, kind="bigquery"))


@pytest.mark.parametrize("n", [0, 366, "x", "", None, 1.5, True])
def test_window_days_is_validated(n):
    with pytest.raises(ValueError, match="Days must be a whole number from 1 to 365"):
        spec_from_form(_form(window_days=n, kind="bigquery"))


MIXED = [{"event": "view", "measure": "active"}, {"event": "buy", "measure": "total"}]


def test_collapse_leaves_other_measures_and_day_grain_alone():
    rows = [{"bucket": "2026-11-02", "value": 3}]
    assert collapse_active_rows(rows, {"measure": "total", "grain": "week"}) is rows
    flagged = [{"bucket": "2026-11-02", "series": "a", "fc_roll": 1, "value": 3}]
    out = collapse_active_rows(flagged, {"grain": "day", "series": MIXED})
    assert out == [{"bucket": "2026-11-02", "series": "a", "value": 3}]


@pytest.mark.parametrize("cards", [[], [MIXED[0]], [MIXED[1], MIXED[1]]])
def test_collapse_keeps_a_callers_fc_roll_where_the_query_added_no_flag(cards):
    """One card, or an overlay with no Active arm, has no flag column: a
    column called ``fc_roll`` is the caller's group, whatever it holds."""
    rows = [{"bucket": "2026-11-08", "fc_roll": group, "value": 3} for group in (0, 1)]
    form = {"grain": "week", "measure": "active", "series": cards,
            "breakdown_column": "fc_roll", "range_mode": "previous", "range_unit": "month"}
    at = datetime(2026, 12, 16, 12, tzinfo=timezone.utc)
    bucket = "2026-11-02" if len(cards) < 2 else "2026-11-08"
    assert collapse_active_rows(rows, form, now=at) == [{**row, "bucket": bucket} for row in rows]


def test_collapse_keeps_as_of_day_and_today():
    form = {
        "measure": "active", "grain": "week", "week_start": "monday", "series": [],
        "range_mode": "this", "range_unit": "month",
    }
    rows = [{"bucket": f"2026-11-{d:02d}", "value": d} for d in range(2, 12)]
    out = collapse_active_rows(rows, form, now=datetime(2026, 11, 11, 12, tzinfo=timezone.utc))
    # Mon 2 Nov week ends Sun 8 Nov; Mon 9 Nov week is current, as of Wed 11.
    assert out == [
        {"bucket": "2026-11-02", "value": 8},
        {"bucket": "2026-11-09", "value": 11},
    ]


def test_names_and_defaults():
    assert active_name(1, "users") == "Daily active users (1 day)"
    assert active_name(7, "users") == "Weekly active users (7 days)"
    assert active_name(30, "members") == "Monthly active members (30 days)"
    assert active_name(7, "ACCOUNT_ID") == "Weekly active ACCOUNT_ID (7 days)"
    assert active_name(14, "users") == "Active users (14 days)"
    assert DEFAULTS["window_days"] == 7


def _api_run(monkeypatch, tmp_path, rows, **form):
    from unittest.mock import MagicMock

    from fastapi.testclient import TestClient

    from factcat.warehouses import QueryResult
    from factcat_app.main import app

    monkeypatch.setenv("FACTCAT_CONFIG", str(tmp_path / "cfg.json"))
    warehouse = MagicMock()
    warehouse.run.return_value = QueryResult(rows=rows)
    monkeypatch.setattr("factcat_app.main.connect", lambda kind, **kw: warehouse)
    body = {
        "project": "p", "location": "EU", "table": "analytics.events",
        "entity": "account_id", "event_time": "occurred_at", "measure": "active",
        "window_days": 7, "grain": "week", "range_mode": "last", "range_unit": "week",
        "range_n": 4, "include_current": True, "credentials": "/tmp/sa.json",
    }
    body.update(form)
    res = TestClient(app).post("/api/run", json=body)
    return res.json(), warehouse


def test_run_endpoint_reduces_days_to_week_points(monkeypatch, tmp_path):
    monday = TODAY - timedelta(days=TODAY.weekday() + 14)
    rows = [{"bucket": str(monday + timedelta(days=k)), "value": k + 1} for k in range(7)]
    body, warehouse = _api_run(monkeypatch, tmp_path, rows)
    assert body["ok"] is True
    # The other weeks of the range had no active days in this result: 0.
    weeks = [monday + timedelta(days=7 * k) for k in (-1, 0, 1, 2)]
    assert body["rows"] == [
        {"bucket": w.isoformat(), "value": 7 if w == monday else 0, "incomplete": w == weeks[-1]}
        for w in weeks
    ]
    sql = warehouse.run.call_args.args[0]
    assert "COUNT(DISTINCT" in sql.upper().replace("APPROX_COUNT_DISTINCT", "COUNT(DISTINCT")
    # The caption is a header for the pane; the warehouse gets the bare SQL.
    assert not sql.lstrip().startswith("--")
    assert body["sql"].startswith("-- Weekly active account_id (WAU):")
    assert body["active_note"].endswith("the current week shows today's value.")


def test_run_endpoint_truncation_counts_fetched_rows(monkeypatch, tmp_path):
    monday = TODAY - timedelta(days=TODAY.weekday() + 14)
    rows = [{"bucket": str(monday + timedelta(days=k)), "value": 1} for k in range(7)]
    body, _ = _api_run(monkeypatch, tmp_path, rows, query_row_limit_run="7")
    # The fuse cut the earliest rows, so the week before is not filled; the
    # weeks after had no rows at all.
    assert [r["bucket"] for r in body["rows"]] == [
        (monday + timedelta(days=7 * k)).isoformat() for k in (0, 1, 2)
    ]
    assert body["truncated"] is True


def test_run_endpoint_refuses_hour_grain(monkeypatch, tmp_path):
    body, warehouse = _api_run(monkeypatch, tmp_path, [], grain="hour", range_unit="hour")
    assert body["ok"] is False
    assert "Choose Day, Week or Month" in body["error"]
    warehouse.run.assert_not_called()


def test_events_page_offers_the_active_options(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient

    from factcat_app.main import app

    monkeypatch.setenv("FACTCAT_CONFIG", str(tmp_path / "cfg.json"))
    (tmp_path / "cfg.json").write_text(
        '{"project":"p","location":"EU","table":"a.events","dataset":"a",'
        '"table_name":"events","entity":"id","entity_label":"User","event_time":"t"}',
        encoding="utf-8",
    )
    html = TestClient(app).get("/events").text
    for value in ("active_1", "active_7", "active_30", "active_n"):
        assert f'value="{value}"' in html
    assert ">Weekly active users</option>" in html
    assert 'title="Weekly active users (WAU): distinct users with a row in the 7 days' in html
    assert 'id="active-note"' in html


def test_sql_wording_keeps_the_names_spelled_out(monkeypatch, tmp_path):
    import re

    from fastapi.testclient import TestClient

    from factcat_app.main import app
    from factcat_app.prefs import save as save_prefs

    monkeypatch.setenv("FACTCAT_CONFIG", str(tmp_path / "cfg.json"))
    (tmp_path / "cfg.json").write_text(
        '{"project":"p","location":"EU","table":"a.events","dataset":"a",'
        '"table_name":"events","entity":"id","entity_label":"User","event_time":"t"}',
        encoding="utf-8",
    )
    save_prefs({"vocab": "sql"})
    html = TestClient(app).get("/events").text
    titles = dict(re.findall(r'<option value="(active_\w+)" title="([^"]*)"', html))
    assert set(titles) == {"active_1", "active_7", "active_30", "active_n"}
    assert titles["active_7"].startswith("Weekly active users (WAU): ")
    assert not any("`" in t for t in titles.values())
    assert ">Weekly active users</option>" in html


def test_caption_names_the_window_in_words_and_the_tag():
    from factcat_app.query import active_caption

    assert active_caption(_form(window_days=7, kind="bigquery")) == (
        "Weekly active users (WAU): each point counts distinct users active "
        "in the 7 days ending that day."
    )
    assert active_caption(_form(window_days=1, kind="bigquery")) == (
        "Daily active users (DAU): each point counts distinct users active on that day."
    )
    custom = active_caption(_form(window_days=14, entity_label_plural="Accounts", kind="bigquery"))
    assert custom == (
        "Active accounts over 14 days: each point counts distinct accounts active "
        "in the 14 days ending that day."
    )
    assert active_caption(_form(measure="uniques", kind="bigquery")) is None


def test_caption_lists_every_window_and_the_as_of_rule():
    from factcat_app.query import active_caption

    form = _form(
        kind="bigquery",
        grain="month",
        include_current=True,
        series=[
            {"measure": "active", "window_days": 30},
            {"measure": "active", "window_days": 1},
            {"measure": "total"},
            {"measure": "active", "window_days": 30},
        ],
    )
    assert active_caption(form) == (
        "Daily active users (DAU), Monthly active users (MAU): each point counts "
        "distinct users active in that series' window (1 or 30 days) ending that day. "
        "A month shows the value on its last day in the range; the current month shows today's value."
    )


def test_sql_pane_carries_the_caption_but_the_warehouse_does_not(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient

    from factcat_app.main import app

    monkeypatch.setenv("FACTCAT_CONFIG", str(tmp_path / "cfg.json"))
    body = {
        "project": "p", "location": "EU", "table": "analytics.events",
        "entity": "account_id", "event_time": "occurred_at", "measure": "active",
        "window_days": 7, "grain": "day", "range_mode": "last", "range_unit": "day",
        "range_n": 30,
    }
    res = TestClient(app).post("/api/sql", json=body).json()
    assert res["ok"] is True
    assert res["active_note"].startswith("Weekly active account_id (WAU):")
    first, rest = res["sql"].split("\n", 1)
    assert first == "-- " + res["active_note"]
    assert rest == events_sql_from_form(body)
    assert not events_sql_from_form(body).lstrip().startswith("--")
    plain = TestClient(app).post("/api/sql", json={**body, "measure": "uniques"}).json()
    assert plain["active_note"] is None
    assert not plain["sql"].startswith("--")


def test_caption_header_cannot_break_out_of_the_comment(monkeypatch, tmp_path):
    from factcat_app.main import _pane_sql

    out = _pane_sql("SELECT 1", "Weekly active a\nDROP TABLE x: ...")
    assert out.count("\n") == 1
    assert out.endswith("\nSELECT 1")


def test_estimate_prices_the_lookback(monkeypatch, tmp_path):
    """The estimate is a dry run of the same SQL, so it scans N - 1 extra days."""
    from unittest.mock import MagicMock

    from fastapi.testclient import TestClient

    from factcat.warehouses import QueryResult
    from factcat_app.main import app

    monkeypatch.setenv("FACTCAT_CONFIG", str(tmp_path / "cfg.json"))
    warehouse = MagicMock()
    warehouse.run.return_value = QueryResult(rows=[], bytes_processed=10)
    monkeypatch.setattr("factcat_app.main.connect", lambda kind, **kw: warehouse)
    body = {
        "project": "p", "location": "EU", "table": "analytics.events",
        "entity": "account_id", "event_time": "occurred_at", "measure": "active",
        "window_days": 30, "grain": "day", "range_mode": "last", "range_unit": "day",
        "range_n": 30, "credentials": "/tmp/sa.json",
    }
    res = TestClient(app).post("/api/estimate", json=body).json()
    assert res["ok"] is True
    priced = [c for c in warehouse.run.call_args_list if c.kwargs.get("dry_run")]
    assert priced and "INTERVAL (-29) DAY" in priced[-1].args[0]
    warehouse.run.reset_mock()
    TestClient(app).post("/api/estimate", json={**body, "window_days": 1})
    priced = [c for c in warehouse.run.call_args_list if c.kwargs.get("dry_run")]
    assert priced and "INTERVAL (-" not in priced[-1].args[0]


# ---- the caption's current-period clause ------------------------------------


@pytest.mark.parametrize("grain", ["week", "month"])
def test_caption_speaks_of_the_current_period_only_when_the_range_has_it(grain):
    last_day = f"A {grain} shows the value on its last day in the range"
    current = f"{last_day}; the current {grain} shows today's value."
    ranged = dict(kind="bigquery", grain=grain, range_unit=grain, range_n=4)
    assert active_caption(_form(**ranged, include_current=True)).endswith(current)
    assert active_caption(_form(**ranged, range_mode="this")).endswith(current)
    for off in (
        _form(**ranged, include_current=False),
        _form(**ranged),  # the toggle's default at Week and Month is off
        _form(**ranged, range_mode="previous"),
    ):
        text = active_caption(off)
        assert text.endswith(last_day + "."), text
        assert "today" not in text


def test_run_endpoint_caption_follows_the_include_toggle(monkeypatch, tmp_path):
    body, _ = _api_run(monkeypatch, tmp_path, [], include_current=False)
    assert body["active_note"].endswith("A week shows the value on its last day in the range.")
    body, _ = _api_run(monkeypatch, tmp_path, [], include_current=True)
    assert body["active_note"].endswith("the current week shows today's value.")


# ---- a range that ends before today -----------------------------------------


def _period_end(day: date, grain: str) -> date:
    if grain == "week":
        return day - timedelta(days=day.weekday()) + timedelta(days=6)
    return (day.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)


@pytest.mark.parametrize("grain,window", [("week", 7), ("month", 30)])
def test_a_custom_range_is_snapped_to_whole_periods(con, grain, window):
    """Why the page cannot end a Week or Month chart inside a period: the
    server widens a custom range to the periods it touches, so the last
    point is still that period's own last day."""
    # A day that is never its period's last one, in a period that is over.
    end = _period_end(TODAY - timedelta(days=45), grain) - timedelta(days=2)
    form = _form(
        window_days=window, grain=grain, range_mode="custom", custom_kind="absolute",
        start_date=(end - timedelta(days=3)).isoformat(), end_date=end.isoformat(),
    )
    snapped = _period_end(end, grain)
    assert window_days(form)[1] == snapped
    points = fill_periods(collapse_active_rows(_run(con, form), form), form)
    assert len(points) == 1
    assert points[0]["value"] == _truth(snapped, window)


def test_a_range_ending_inside_a_week_shows_that_week_as_of_its_last_day(monkeypatch):
    """No picker offers it, but the form takes a range coarser than the
    grain: last month by week ends inside a week unless the month ended on
    a Sunday. That week is the value on the month's last day, not 0."""
    # A fixed clock: November 2026 ends on a Monday, whenever this runs.
    now = datetime(2026, 12, 16, 12, tzinfo=timezone.utc)
    month_start, month_end = date(2026, 11, 1), date(2026, 11, 30)
    rng = random.Random(3)
    seen = [
        (f"u{i}", month_end - timedelta(days=rng.randint(0, 45)))
        for i in range(12) for _ in range(3)
    ] + [("u0", month_end - timedelta(days=1))]

    def truth(day: date) -> int:
        return len({e for e, d in seen if day - timedelta(days=6) <= d <= day})

    monkeypatch.setattr("factcat_app.query.WAREHOUSE_KINDS", (*WAREHOUSE_KINDS, "duckdb"))
    con = duckdb.connect()
    con.execute(
        "CREATE TABLE main.events (user_id VARCHAR, event_name VARCHAR, occurred_at TIMESTAMP)"
    )
    con.executemany(
        "INSERT INTO main.events VALUES (?, 'view', ?)", [(e, f"{d} 12:00:00") for e, d in seen]
    )
    form = _form(window_days=7, grain="week", range_mode="previous", range_unit="month")
    assert window_days(form, now) == (month_start, month_end)
    # The same days through a custom range: the test database has no
    # month arithmetic for the relative one.
    days = _form(
        window_days=7, range_mode="custom", custom_kind="absolute",
        start_date=month_start.isoformat(), end_date=month_end.isoformat(),
    )
    rows = fill_periods(collapse_active_rows(_run(con, days), form, now=now), form, now=now)
    got = {date.fromisoformat(_iso(r["bucket"])): r["value"] for r in rows}
    assert max(got) == month_end  # the Monday its week starts on
    assert got[month_end] == truth(month_end) > 0
    for start, value in got.items():
        assert value == truth(min(start + timedelta(days=6), month_end)), start


def test_collapse_takes_the_ranges_last_day_for_a_week_it_cuts_short():
    # Mon 2 Nov to Sun 8 Nov is whole; November ends on Mon 30.
    form = {"measure": "active", "grain": "week", "range_mode": "previous", "range_unit": "month"}
    rows = [{"bucket": f"2026-11-{d:02d}", "value": d} for d in (7, 8, 29, 30)]
    out = collapse_active_rows(rows, form, now=datetime(2026, 12, 16, 12, tzinfo=timezone.utc))
    assert out == [
        {"bucket": "2026-11-02", "value": 8},
        {"bucket": "2026-11-23", "value": 29},
        {"bucket": "2026-11-30", "value": 30},
    ]


# ---- a period whose as-of day has no rows -----------------------------------


@pytest.fixture()
def midweek(monkeypatch):
    """One entity, active on one day that is never a period's last: the
    Wednesday three weeks back, or the day before it when that Wednesday
    ends its month."""
    monkeypatch.setattr("factcat_app.query.WAREHOUSE_KINDS", (*WAREHOUSE_KINDS, "duckdb"))
    day = TODAY - timedelta(days=TODAY.weekday() + 19)
    if day == _period_end(day, "month"):
        day -= timedelta(days=1)
    connection = duckdb.connect()
    connection.execute(
        "CREATE TABLE main.events (user_id VARCHAR, event_name VARCHAR, occurred_at TIMESTAMP)"
    )
    connection.execute("INSERT INTO main.events VALUES ('u', 'view', ?)", [f"{day} 12:00:00"])
    return connection, day


@pytest.mark.parametrize("grain,n", [("week", 6), ("month", 3)])
@pytest.mark.parametrize("window", [1, 7, 30])
def test_a_period_whose_last_day_has_no_rows_is_zero_not_missing(midweek, grain, n, window):
    con, day = midweek
    first = TODAY - timedelta(days=TODAY.weekday() + 35)
    if grain == "month":
        first = (TODAY.replace(day=1) - timedelta(days=40)).replace(day=1)
    form = _form(
        window_days=window, grain=grain, range_mode="custom", custom_kind="absolute",
        start_date=first.isoformat(), end_date=TODAY.isoformat(),
    )
    rows = annotate_incomplete(fill_periods(collapse_active_rows(_run(con, form), form), form), form)
    got = {date.fromisoformat(_iso(r["bucket"])): r["value"] for r in rows}
    # Every period of the range is on the chart, counted or 0.
    assert len(got) == n
    for start, value in got.items():
        as_of = min(_period_end(start, grain), TODAY)
        active = day <= as_of < day + timedelta(days=window)
        assert value == (1 if active else 0), (start, as_of)
    # The entity's own period is there even when its last day counted nobody.
    assert any(start <= day <= _period_end(start, grain) for start in got)


def test_run_endpoint_keeps_a_week_whose_last_day_has_no_rows(monkeypatch, tmp_path):
    monday = TODAY - timedelta(days=TODAY.weekday() + 14)
    rows = [{"bucket": str(monday + timedelta(days=2)), "value": 5}]
    body, _ = _api_run(monkeypatch, tmp_path, rows, window_days=1)
    weeks = [monday + timedelta(days=7 * k) for k in (-1, 0, 1, 2)]
    assert body["rows"] == [
        {"bucket": w.isoformat(), "value": 0, "incomplete": w == weeks[-1]} for w in weeks
    ]


def test_collapse_zeroes_each_line_apart_and_drops_days_after_the_as_of_day():
    form = {
        "series": MIXED, "grain": "week", "range_mode": "previous", "range_unit": "month",
    }
    rows = [
        {"bucket": "2026-11-04", "series": "a", "fc_roll": 1, "value": 3},
        {"bucket": "2026-11-05", "series": "a", "fc_roll": 1, "value": 2},
        {"bucket": "2026-11-05", "series": "b", "fc_roll": 0, "value": 9},
        {"bucket": "2026-11-08", "series": "c", "fc_roll": 1, "value": 4},
        # Past the range's last day (Mon 30 Nov): never a point, never a 0.
        {"bucket": "2026-12-01", "series": "a", "fc_roll": 1, "value": 7},
    ]
    out = collapse_active_rows(rows, form, now=datetime(2026, 12, 16, 12, tzinfo=timezone.utc))
    assert out == [
        {"bucket": "2026-11-02", "series": "a", "value": 0},
        {"bucket": "2026-11-05", "series": "b", "value": 9},
        {"bucket": "2026-11-02", "series": "c", "value": 4},
    ]


# ---- one sentence for the grain refusal -------------------------------------


LABEL = "Kids' & Co"  # what a page escapes, and the server must not


def test_the_page_and_the_server_refuse_a_grain_in_the_same_words(monkeypatch, tmp_path):
    import json
    import re
    from pathlib import Path

    from fastapi.testclient import TestClient

    import factcat_app
    from factcat_app.main import app

    said = "Active kids' & co are counted over days. Choose Day, Week or Month."
    assert active_grain_reason({"entity_label": "Kid", "entity_label_plural": LABEL}) == said
    # No label: the id column's own name, never a guessed "users".
    assert active_grain_reason({"entity": "user_id"}) == said.replace("kids' & co", "user_id")
    for grain in ("hour", "hour_of_day", "day_of_week"):
        with pytest.raises(ValueError) as refused:
            spec_from_form(_form(grain=grain, kind="bigquery", entity_label_plural=LABEL))
        assert str(refused.value) == said
    body, _ = _api_run(
        monkeypatch, tmp_path, [], grain="hour", range_unit="hour",
        entity_label="Kid", entity_label_plural=LABEL,
    )
    assert body["error"] == said
    # The page is handed both sentences with the label and grain left open,
    # and the caption names the entity the same way.
    for copy in (ACTIVE_GRAIN_REASON, ACTIVE_GRAIN_SNAP_NOTE):
        assert "{plural}" in copy and "users" not in copy
    assert "{grain}" in ACTIVE_GRAIN_SNAP_NOTE
    assert active_caption(_form(entity_label_plural=LABEL)).startswith("Weekly active kids' & co (")
    (tmp_path / "cfg.json").write_text(
        json.dumps({
            "project": "p", "location": "EU", "table": "a.events", "dataset": "a",
            "table_name": "events", "entity": "id", "event_time": "t",
            "entity_label": "Kid", "entity_label_plural": LABEL,
        }),
        encoding="utf-8",
    )
    html = TestClient(app).get("/events").text
    # Read as the browser reads it: the page's JSON escapes are not the server's.
    literal = re.search(r"const copy = (\{.*?\});\n", html).group(1)
    assert json.loads(literal) == {
        "grain_reason": ACTIVE_GRAIN_REASON, "grain_snap": ACTIVE_GRAIN_SNAP_NOTE,
    }
    # Written once: every raise and the page read the server's copy.
    app_dir = Path(factcat_app.__file__).parent
    source = (app_dir / "query.py").read_text(encoding="utf-8")
    assert source.count("are counted over days") == 2
    assert source.count("Choose Day, Week or Month") == 1
    for template in (app_dir / "templates").glob("*.html"):
        assert "counted over days" not in template.read_text(encoding="utf-8")


def test_a_run_that_crosses_midnight_keeps_the_day_it_asked_about(monkeypatch, tmp_path):
    """/api/run reads the clock once, before the job. A run asked at 23:59
    that returns at 00:01 reduces to the points, and says of the current
    week, what held when it was asked."""
    import factcat_app.query as query

    def ask(asked: datetime, rows, **form):
        clock = iter([asked])
        later = asked + timedelta(minutes=2)
        monkeypatch.setattr("factcat_app.main._now_in_zone", lambda form: next(clock, later))
        monkeypatch.setattr(query, "_now_in_zone", lambda form: later)
        return _api_run(monkeypatch, tmp_path, rows, **form)[0]

    def days(first: date, n: int) -> list[dict]:
        return [{"bucket": str(first + timedelta(days=k)), "value": k + 1} for k in range(n)]

    # Asked on a Tuesday: the current week is as of Tuesday. A day later it
    # would be as of a Wednesday the job never returned, and read 0.
    tuesday = datetime(2026, 3, 10, 23, 59, tzinfo=timezone.utc)
    body = ask(tuesday, days(date(2026, 3, 2), 9), range_n=2)
    assert [(r["bucket"], r["value"], r["incomplete"]) for r in body["rows"]] == [
        ("2026-03-02", 7, False),
        ("2026-03-09", 9, True),
    ]
    # Asked on the Sunday a custom range ends: that week is still current.
    # A day later the range no longer reaches today.
    sunday = datetime(2026, 3, 15, 23, 59, tzinfo=timezone.utc)
    body = ask(
        sunday, days(date(2026, 3, 9), 7), range_mode="custom", custom_kind="absolute",
        start_date="2026-03-09", end_date="2026-03-15",
    )
    assert body["active_note"].endswith("the current week shows today's value.")
    assert [(r["bucket"], r["value"]) for r in body["rows"]] == [("2026-03-09", 7)]
