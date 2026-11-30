"""Ground truth for the elapsed-day retention clock.

Every expected value below was counted by hand from the fixture rows, which
are built from the cases the definition has to get right, not from the SQL.
"""

from __future__ import annotations

from datetime import datetime

import duckdb
import pytest

from factcat import RetentionSpec, retention_sql

def _grid(con, spec: RetentionSpec) -> dict[str, tuple[int, list[float]]]:
    """cohort month -> (cohort size, retention % by period)."""
    out: dict[str, tuple[int, list[float]]] = {}
    for cohort, period, size, _, pct, *_ in con.execute(retention_sql(spec)).fetchall():
        key = str(cohort)[:7]
        _, pcts = out.setdefault(key, (int(size), []))
        assert int(period) == len(pcts)
        pcts.append(float(pct))
    return out


# entity_id, event_name, occurred_at. Counted against the elapsed clock.
CLOCK = [
    # One-day periods.
    ("A", "start", "2026-03-10 23:00:00"), ("A", "ret", "2026-03-11 01:00:00"),  # 2 h: period 0
    ("B", "start", "2026-03-10 09:00:00"), ("B", "ret", "2026-03-11 09:00:00"),  # exactly 24 h: period 1
    ("C", "start", "2026-03-10 09:00:00"), ("C", "ret", "2026-03-11 08:59:59"),  # 1 s short: period 0
    # Seven-day periods (April, so the two groups are separate cohorts).
    ("D", "start", "2026-04-01 23:59:00"), ("D", "ret", "2026-04-08 00:01:00"),  # 6 d 2 min: period 0
    ("E", "start", "2026-04-01 10:00:00"), ("E", "ret", "2026-04-08 10:00:00"),  # exactly 7 x 24 h: period 1
    ("F", "start", "2026-04-01 10:00:00"), ("F", "ret", "2026-04-08 09:59:59"),  # 1 s short: period 0
]


@pytest.fixture()
def clock() -> duckdb.DuckDBPyConnection:
    c = duckdb.connect()
    c.execute("CREATE TABLE clock (entity_id VARCHAR, event_name VARCHAR, occurred_at TIMESTAMP)")
    c.executemany("INSERT INTO clock VALUES (?, ?, ?)", CLOCK)
    return c


def _clock_spec(**overrides) -> RetentionSpec:
    base = dict(
        table="clock",
        entity="entity_id",
        entity_time="occurred_at",
        event_time="occurred_at",
        n_periods=1,
        retained="event_name = 'ret'",
    )
    base.update(overrides)
    return RetentionSpec(**base)


def test_one_day_periods_are_24_hours_from_entry(clock):
    # March: A and C in period 0 (a calendar clock puts all three in period 1).
    got = _grid(clock, _clock_spec(period_days=1))
    assert got["2026-03"] == (3, [66.67, 33.33])


def test_seven_day_periods_are_168_hours_from_entry(clock):
    # April: D and F in period 0, E at exactly 168 h in period 1. D crossed
    # seven midnights in 6 days 2 minutes.
    got = _grid(clock, _clock_spec(period_days=7))
    assert got["2026-04"] == (3, [66.67, 33.33])


def test_offset_days_is_elapsed_days(clock):
    # D (6 d 2 min) and F (6 d 23 h 59 min 59 s) are at offset 6; E is at 7.
    # A calendar clock puts all three at 7.
    spec = _clock_spec(period_days=7, retained="event_name = 'ret' AND offset_days = 6")
    assert _grid(clock, spec)["2026-04"] == (3, [66.67, 0.0])


def test_a_day_is_24_hours_across_a_clock_change():
    """On 29 Mar 2026 in London a calendar day is 23 hours and on 25 Oct it is
    25. Periods stay 24 hours of elapsed time either way."""
    con = duckdb.connect()
    con.execute("SET TimeZone = 'Europe/London'")
    con.execute("CREATE TABLE z (entity_id VARCHAR, event_name VARCHAR, occurred_at TIMESTAMPTZ)")
    con.executemany("INSERT INTO z VALUES (?, ?, CAST(? AS TIMESTAMPTZ))", [
        # 23 h 30 min across the spring change: period 0 (one calendar day later).
        ("Z", "start", "2026-03-28 12:00:00+00"), ("Z", "ret", "2026-03-29 11:30:00+00"),
        # Exactly 24 h: period 1.
        ("Y", "start", "2026-03-28 12:00:00+00"), ("Y", "ret", "2026-03-29 12:00:00+00"),
        # 24 h 30 min inside one 25-hour London day: period 1 (same calendar day).
        ("X", "start", "2026-10-24 23:10:00+00"), ("X", "ret", "2026-10-25 23:40:00+00"),
    ])
    spec = RetentionSpec(table="z", entity="entity_id", entity_time="occurred_at",
                         event_time="occurred_at", period_days=1, n_periods=1,
                         retained="event_name = 'ret'")
    got = {(str(c)[:7], int(p)): float(pct) for c, p, _, _, pct, *_ in
           con.execute(retention_sql(spec)).fetchall()}
    assert got == {
        ("2026-03", 0): 50.0, ("2026-03", 1): 50.0,
        ("2026-10", 0): 0.0, ("2026-10", 1): 100.0,
    }


def test_a_date_entry_with_a_timestamp_return_counts_from_midnight():
    con = duckdb.connect()
    con.execute("CREATE TABLE d (entity_id VARCHAR, sub_start DATE, paid_at TIMESTAMP)")
    con.executemany("INSERT INTO d VALUES (?, ?, ?)", [
        ("S", "2026-03-01", "2026-03-01 18:00:00"),  # 18 h after midnight: period 0
        ("S", "2026-03-01", "2026-03-02 00:00:00"),  # exactly 24 h: period 1
    ])
    spec = RetentionSpec(table="d", entity="entity_id", entity_time="sub_start",
                         event_time="paid_at", period_days=1, n_periods=2,
                         retained="paid_at >= TIMESTAMP '2026-03-02'")
    got = [float(pct) for _, _, _, _, pct, *_ in con.execute(retention_sql(spec)).fetchall()]
    assert got == [0.0, 100.0, 0.0]
