"""Ground truth for cohort entry, the elapsed-day clock and On / On or after.

Every expected value below was counted by hand from the fixture rows, which
are built from the cases the definition has to get right, not from the SQL.
"""

from __future__ import annotations

from datetime import datetime

import duckdb
import pytest

from factcat import RetentionSpec, retention_sql
from factcat.retention import DERIVED_NAMES, derived_names_used

from ._clickhouse import fill_unmatched

# entity_id, event_name, occurred_at. Seven-day periods, entry at a signup.
EVENTS = [
    # P skips period 2: returns on day 8 (period 1) and day 23 (period 3).
    ("P", "signup", "2026-03-02 10:00:00"),
    ("P", "session", "2026-03-10 10:00:00"),
    ("P", "session", "2026-03-25 10:00:00"),
    # Q returns two hours after entry: period 0.
    ("Q", "signup", "2026-03-05 10:00:00"),
    ("Q", "session", "2026-03-05 12:00:00"),
    # R was active before it signed up; that row precedes its entry.
    ("R", "session", "2026-02-20 10:00:00"),
    ("R", "signup", "2026-03-09 10:00:00"),
    ("R", "session", "2026-03-17 10:00:00"),  # day 8: period 1
    # S first signed up in February and signed up again in March.
    ("S", "signup", "2026-02-25 10:00:00"),
    ("S", "signup", "2026-03-10 10:00:00"),
    ("S", "session", "2026-03-12 10:00:00"),  # day 15 from 25 Feb: period 2
]

SIGNUP = "event_name = 'signup'"
MARCH = "cohort_ts >= TIMESTAMP '2026-03-01' AND cohort_ts < TIMESTAMP '2026-04-01'"


@pytest.fixture()
def con() -> duckdb.DuckDBPyConnection:
    c = duckdb.connect()
    c.execute("CREATE TABLE ev (entity_id VARCHAR, event_name VARCHAR, occurred_at TIMESTAMP)")
    c.executemany("INSERT INTO ev VALUES (?, ?, ?)", EVENTS)
    return c


def _spec(**overrides) -> RetentionSpec:
    base = dict(
        table="ev",
        entity="entity_id",
        entity_time="occurred_at",
        event_time="occurred_at",
        period_days=7,
        n_periods=3,
        retained="event_name = 'session'",
    )
    base.update(overrides)
    return RetentionSpec(**base)


def _grid(con, spec: RetentionSpec) -> dict[str, tuple[int, list[float]]]:
    """cohort month -> (cohort size, retention % by period)."""
    out: dict[str, tuple[int, list[float]]] = {}
    for cohort, period, size, _, pct, *_ in con.execute(retention_sql(spec)).fetchall():
        key = str(cohort)[:7]
        _, pcts = out.setdefault(key, (int(size), []))
        assert int(period) == len(pcts)
        pcts.append(float(pct))
    return out


def test_entry_where_picks_entries_but_not_returns(con):
    # Feb: S (25 Feb); its 12 Mar session is day 15, period 2.
    # Mar: P, Q, R. P0 Q; P1 P and R (day 8 each); P2 nobody; P3 P (day 23).
    # R's 20 Feb session is before its entry and never counts.
    assert _grid(con, _spec(entry_where=SIGNUP)) == {
        "2026-02": (1, [0.0, 0.0, 100.0, 0.0]),
        "2026-03": (3, [33.33, 66.67, 0.0, 33.33]),
    }


def test_without_entry_where_the_first_row_ever_is_the_entry(con):
    # R enters on its 20 Feb session (period 0, retained) and returns on day 25
    # (period 3); S enters on 25 Feb. March keeps P and Q.
    assert _grid(con, _spec()) == {
        "2026-02": (2, [50.0, 0.0, 50.0, 50.0]),
        "2026-03": (2, [50.0, 50.0, 0.0, 50.0]),
    }


def test_cohort_where_reports_by_first_entry_ever(con):
    """S's first signup is in February, so its March signup does not put it in
    the March cohort. First entry inside the range would make March four
    entities, with S retained in period 0."""
    assert _grid(con, _spec(entry_where=SIGNUP, cohort_where=MARCH)) == {
        "2026-03": (3, [33.33, 66.67, 0.0, 33.33]),
    }


def test_where_still_narrows_entries_and_returns(con):
    # P's 25 Mar session is filtered out with the rest of the source.
    spec = _spec(entry_where=SIGNUP, cohort_where=MARCH,
                 where="occurred_at < TIMESTAMP '2026-03-20'")
    assert _grid(con, spec) == {"2026-03": (3, [33.33, 66.67, 0.0, 0.0])}


def test_on_counts_only_the_period_returned_in(con):
    # P skipped period 2 and is not counted there.
    spec = _spec(entry_where=SIGNUP, cohort_where=MARCH, on_or_after=False)
    assert _grid(con, spec)["2026-03"][1][2] == 0.0


def test_on_or_after_counts_every_period_up_to_the_latest_return(con):
    # P (latest period 3) counts in 0-3, Q (0) in 0, R (1) in 0-1.
    spec = _spec(entry_where=SIGNUP, cohort_where=MARCH, on_or_after=True)
    assert _grid(con, spec) == {"2026-03": (3, [100.0, 66.67, 33.33, 33.33])}


def test_on_or_after_sees_returns_past_the_last_period_shown(con):
    # Periods 0-2 only: P's period-3 return still counts it in all three.
    spec = _spec(entry_where=SIGNUP, cohort_where=MARCH, on_or_after=True, n_periods=2)
    assert _grid(con, spec) == {"2026-03": (3, [100.0, 66.67, 33.33])}


def test_cohort_first_and_last_entry_are_appended(con):
    cur = con.execute(retention_sql(_spec(entry_where=SIGNUP, cohort_where=MARCH)))
    assert [d[0] for d in cur.description] == [
        "cohort", "period_index", "cohort_size", "retained_entities", "retention_pct",
        "cohort_first_at", "cohort_last_at",
    ]
    # March entries: P on 2 Mar, Q on 5 Mar, R on 9 Mar; every period row says so.
    assert {(r[5], r[6]) for r in cur.fetchall()} == {
        (datetime(2026, 3, 2, 10), datetime(2026, 3, 9, 10)),
    }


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


def test_a_row_with_no_entity_or_no_entry_time_never_enters():
    """A NULL entity would join a cohort it can never be retained in, and a
    NULL entry time would make a cohort of its own."""
    con = duckdb.connect()
    con.execute("CREATE TABLE n (entity_id VARCHAR, event_name VARCHAR, occurred_at TIMESTAMP)")
    con.executemany("INSERT INTO n VALUES (?, ?, ?)", [
        ("A", "start", "2026-03-01 09:00:00"), ("A", "ret", "2026-03-02 10:00:00"),
        (None, "start", "2026-03-01 08:00:00"), (None, "ret", "2026-03-02 09:00:00"),
        ("B", "start", None),
    ])
    spec = RetentionSpec(table="n", entity="entity_id", entity_time="occurred_at",
                         event_time="occurred_at", period_days=1, n_periods=1,
                         retained="event_name = 'ret'")
    rows = con.execute(retention_sql(spec)).fetchall()
    # One cohort (March), one entity, retained in period 1; its first entry is
    # A's, not the NULL entity's earlier one.
    assert [(str(c)[:7], int(p), int(size), float(pct), first) for c, p, size, _, pct, first, _ in rows] == [
        ("2026-03", 0, 1, 0.0, datetime(2026, 3, 1, 9)),
        ("2026-03", 1, 1, 100.0, datetime(2026, 3, 1, 9)),
    ]


@pytest.mark.parametrize("field", ["entry_where", "cohort_where"])
def test_a_blank_condition_is_refused(field):
    with pytest.raises(ValueError, match=field):
        _spec(**{field: "  "})


# Seven-day periods. The January quarter holds all three; A and B are also in
# the January month, which starts on the same day.
QUARTER_EVENTS = [
    ("A", "signup", "2026-01-10 10:00:00"),
    ("A", "session", "2026-01-18 10:00:00"),  # day 8: period 1
    ("B", "signup", "2026-01-20 10:00:00"),
    ("C", "signup", "2026-02-05 10:00:00"),
    ("C", "session", "2026-02-06 10:00:00"),  # day 1: period 0
]


@pytest.mark.parametrize(
    ("on_or_after", "january"),
    [
        (False, [(0, 3, 1, 33.33), (1, 3, 1, 33.33)]),  # C, then A
        (True, [(0, 3, 2, 66.67), (1, 3, 1, 33.33)]),  # A and C, then A
    ],
)
def test_an_entity_put_in_one_cohort_twice_counts_once(on_or_after, january):
    """A bucket of several rows names 1 January twice for A and B. Without the
    DISTINCT on ``cohorts`` January reads 5 entities."""
    con = duckdb.connect()
    con.execute("CREATE TABLE ev (entity_id VARCHAR, event_name VARCHAR, occurred_at TIMESTAMP)")
    con.executemany("INSERT INTO ev VALUES (?, ?, ?)", QUARTER_EVENTS)
    spec = _spec(
        entry_where=SIGNUP,
        n_periods=1,
        on_or_after=on_or_after,
        cohort_bucket="unnest([date_trunc('month', cohort_ts), date_trunc('quarter', cohort_ts)])",
    )
    rows = con.execute(retention_sql(spec)).fetchall()
    assert [(str(c)[:10], p, size, n, float(pct)) for c, p, size, n, pct, *_ in rows] == [
        *(("2026-01-01", *row) for row in january),
        ("2026-02-01", 0, 1, 1, 100.0),
        ("2026-02-01", 1, 1, 0, 0.0),
    ]


@pytest.mark.parametrize("on_or_after", [False, True])
def test_an_unmatched_row_filled_with_defaults_is_not_a_return(con, on_or_after):
    """Counting ``r.fc_entity`` reads one retained entity too many here with
    DISTINCT, and the whole cohort without it."""
    spec = _spec(entry_where=SIGNUP, cohort_where=MARCH, on_or_after=on_or_after)
    rows = con.execute(fill_unmatched(retention_sql(spec))).fetchall()
    # P returns in periods 1 and 3, Q in 0, R in 1.
    expected = [3, 2, 1, 1] if on_or_after else [1, 2, 0, 1]
    assert [(size, n) for _, _, size, n, *_ in rows] == [(3, n) for n in expected]
    assert [float(pct) for *_, pct, _, _ in rows] == [round(100 * n / 3, 2) for n in expected]


# --- a source column named like one of Retention's own -----------------------

NAMES = list(DERIVED_NAMES)
SESSION = "event_name = 'session'"


@pytest.fixture()
def taken(con):
    """``EVENTS`` with the caller's own columns under all three names, and one
    table per single name. Every row holds 2, but P's last session holds 9."""
    for table, names in {"every_name": NAMES, **{f"has_{n}": [n] for n in NAMES}}.items():
        own = ", ".join(
            f"CASE WHEN occurred_at = TIMESTAMP '2026-03-25 10:00:00' THEN 9 ELSE 2 END AS {n}"
            for n in names
        )
        con.execute(f"CREATE TABLE {table} AS SELECT *, {own} FROM ev")
    return con


def _kept(con, **overrides) -> dict[str, list[int]]:
    """cohort month -> retained entities by period."""
    out: dict[str, list[int]] = {}
    spec = _spec(**{"entry_where": SIGNUP, **overrides})
    for cohort, _, _, kept, *_ in con.execute(retention_sql(spec)).fetchall():
        out.setdefault(str(cohort)[:7], []).append(kept)
    return out


@pytest.mark.parametrize("on_or_after", [False, True])
@pytest.mark.parametrize("table", ["ev", "every_name", *(f"has_{n}" for n in NAMES)])
def test_a_source_column_with_our_name_changes_nothing(taken, table, on_or_after):
    """Feb: S returns in period 2. Mar: P in 1 and 3, Q in 0, R in 1.
    Mutation: read ``period_index`` instead of ``fc_period`` -> red."""
    expected = (
        {"2026-02": [1, 1, 1, 0], "2026-03": [3, 2, 1, 1]}
        if on_or_after
        else {"2026-02": [0, 0, 1, 0], "2026-03": [1, 2, 0, 1]}
    )
    assert _kept(taken, table=table, on_or_after=on_or_after) == expected


@pytest.mark.parametrize("on_or_after", [False, True])
@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("spelled", ["{}", "{} + 0", '"{}"', "observations.{}"])
def test_retained_naming_a_column_the_table_has_is_refused(taken, name, spelled, on_or_after):
    """DuckDB would read the source's column and answer wrongly.
    Mutation: drop DuckDB from ``refuse_taken_names`` -> red."""
    for used in (spelled.format(name), spelled.format(name.upper())):
        spec = _spec(table=f"has_{name}", retained=f"{SESSION} AND {used} >= 0",
                     on_or_after=on_or_after)
        with pytest.raises(duckdb.BinderException, match=f'(?i)ambiguous.*"{name}"'):
            taken.execute(retention_sql(spec))


@pytest.mark.parametrize(
    ("retained", "march"),
    [
        # Days since entry of the March returns: P 8 and 23, Q 0, R 8.
        ("offset_days < 20", [1, 2, 0, 0]),
        ("period_index <> 1", [1, 0, 0, 1]),
        ("within_period_offset = 1", [0, 2, 0, 0]),
        ("PERIOD_INDEX = 1 AND \"offset_days\" = 8", [0, 2, 0, 0]),
    ],
)
def test_the_three_names_still_mean_ours_on_any_other_table(con, retained, march):
    assert _kept(con, retained=f"{SESSION} AND {retained}")["2026-03"] == march


def test_only_the_name_retained_uses_has_to_be_free(taken):
    # Within one day of a period opening: S day 15, P day 8 (not 23), Q day 0, R day 8.
    got = _kept(taken, table="has_period_index", retained=f"{SESSION} AND within_period_offset <= 1")
    assert got == {"2026-02": [0, 0, 1, 0], "2026-03": [1, 2, 0, 0]}


def test_a_name_inside_quoted_text_is_not_a_use(taken):
    got = _kept(taken, table="every_name", retained=f"{SESSION} AND event_name <> 'period_index'")
    assert got == {"2026-02": [0, 0, 1, 0], "2026-03": [1, 2, 0, 1]}


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize(
    "caller",
    [
        {"where": "{} = 2"},
        {"entity": "CASE WHEN {} = 2 THEN entity_id END"},
        {"event_time": "occurred_at + to_days(7 * CAST({} - 2 AS INTEGER))"},
    ],
    ids=["where", "entity", "event_time"],
)
def test_elsewhere_the_name_is_the_tables_own_column(taken, name, caller):
    """P's last session, the one row holding 9, is filtered out, loses its
    entity, or moves past the last period. Everything else stays."""
    caller = {k: v.format(name) for k, v in caller.items()}
    assert _kept(taken, table=f"has_{name}", **caller)["2026-03"] == [1, 2, 0, 0]


@pytest.mark.parametrize("name", NAMES)
def test_the_start_reads_the_tables_own_column(taken, name):
    # Only P's last session holds 9, so P alone enters, on that day.
    table = f"has_{name}"
    assert _kept(taken, table=table, entry_where=f"{name} = 9") == {"2026-03": [1, 0, 0, 0]}
    # Every entry a week early. Feb: S (18th) returns on day 22, P (23rd) on day
    # 15 and past the grid, Q (26th) on day 7. Mar: R (2nd) on day 15.
    early = f"occurred_at - to_days(7 * CAST({name} - 1 AS INTEGER))"
    assert _kept(taken, table=table, entity_time=early) == {
        "2026-02": [0, 1, 1, 1], "2026-03": [0, 0, 1, 0],
    }


def test_a_caller_can_use_their_own_column_under_another_name(taken):
    copy = "(SELECT *, period_index AS billing_period FROM has_period_index) AS p"
    # Theirs: 9 only on P's last session.
    got = _kept(taken, table=copy, retained=f"{SESSION} AND billing_period = 9")
    assert got == {"2026-02": [0, 0, 0, 0], "2026-03": [0, 0, 0, 1]}
    # Both: the relation renames theirs, so the name is free for ours.
    renamed = "(SELECT * RENAME (period_index AS billing_period) FROM has_period_index) AS p"
    got = _kept(taken, table=renamed,
                retained=f"{SESSION} AND billing_period = 2 AND period_index = 1")
    assert got == {"2026-02": [0, 0, 0, 0], "2026-03": [0, 2, 0, 0]}


def test_sql_that_cannot_be_split_into_words_counts_as_using_every_name():
    assert derived_names_used("status = 'open") == DERIVED_NAMES
