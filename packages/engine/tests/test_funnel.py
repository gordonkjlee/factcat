"""Ground-truth tests for ordered funnels.

The fixture is built to exercise the two things funnels get wrong: **ordering**
(a step only counts if it happens at or after the previous one) and the
**completion window** (measured from the first step, not the previous one).
"""

from __future__ import annotations

import duckdb
import pytest

from factcat import FunnelSpec, funnel_sql

# entity_id, event_name, occurred_at
EVENTS = [
    # E1 completes the whole funnel inside the window.
    ("E1", "view", "2026-03-01"),
    ("E1", "cart", "2026-03-02"),
    ("E1", "checkout", "2026-03-03"),
    # E2 stops at the cart.
    ("E2", "view", "2026-03-01"),
    ("E2", "cart", "2026-03-02"),
    # E3 checks out without ever adding to cart - must not skip a step.
    ("E3", "view", "2026-03-01"),
    ("E3", "checkout", "2026-03-02"),
    # E4 carts on day 10, outside a 7-day window.
    ("E4", "view", "2026-03-01"),
    ("E4", "cart", "2026-03-11"),
    ("E4", "checkout", "2026-03-12"),
    # E5 carted BEFORE viewing, so the cart does not count.
    ("E5", "cart", "2026-03-01"),
    ("E5", "view", "2026-03-02"),
    ("E5", "checkout", "2026-03-03"),
]


@pytest.fixture()
def events() -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    con.execute(
        "CREATE TABLE events (entity_id VARCHAR, event_name VARCHAR, occurred_at DATE)"
    )
    con.executemany("INSERT INTO events VALUES (?, ?, ?)", EVENTS)
    return con


def _spec(**overrides) -> FunnelSpec:
    base = dict(
        table="events",
        entity="entity_id",
        event_time="occurred_at",
        steps=(
            "event_name = 'view'",
            "event_name = 'cart'",
            "event_name = 'checkout'",
        ),
        step_labels=("viewed", "carted", "checked out"),
        within_days=7,
    )
    base.update(overrides)
    return FunnelSpec(**base)


def test_ordered_funnel_counts(events):
    rows = events.execute(funnel_sql(_spec())).fetchall()
    counts = {int(i): (label, int(n), pct) for i, label, n, pct in rows}

    # Every entity has a view.
    assert counts[0] == ("viewed", 5, 100.00)
    # E1 and E2 only: E3 never carted, E4's cart is outside the window,
    # and E5 carted before viewing.
    assert counts[1] == ("carted", 2, 40.00)
    # E1 alone reaches checkout through the ordered path.
    assert counts[2] == ("checked out", 1, 20.00)


def test_a_step_cannot_be_skipped(events):
    """E3 checked out but never carted, so it must not reach the final step."""
    rows = events.execute(funnel_sql(_spec())).fetchall()
    checkout = next(int(n) for i, _, n, _ in rows if int(i) == 2)
    assert checkout == 1, "an out-of-order checkout was counted as a completion"


def test_widening_the_window_admits_the_late_cart(events):
    """Mutation guard: E4's day-10 cart is excluded only by the window."""
    rows = events.execute(funnel_sql(_spec(within_days=30))).fetchall()
    counts = {int(i): int(n) for i, _, n, _ in rows}

    assert counts[1] == 3, "widening the window should admit E4's late cart"
    assert counts[2] == 2, "E4 should now complete the funnel too"


def test_unbounded_window_is_allowed(events):
    rows = events.execute(funnel_sql(_spec(within_days=None))).fetchall()
    counts = {int(i): int(n) for i, _, n, _ in rows}
    assert counts[1] == 3
    assert counts[2] == 2


def test_labels_default_when_not_supplied(events):
    rows = events.execute(funnel_sql(_spec(step_labels=None))).fetchall()
    assert [label for _, label, _, _ in rows] == ["step_0", "step_1", "step_2"]


def test_a_funnel_needs_two_steps():
    with pytest.raises(ValueError, match="at least two steps"):
        FunnelSpec(
            table="events",
            entity="entity_id",
            event_time="occurred_at",
            steps=("event_name = 'view'",),
        )


# entity_id, event_name, occurred_at (timestamps). Counted by hand below.
TIMED = [
    # Window group (w1 -> w2), elapsed time from w1.
    ("A", "w1", "2026-03-10 23:59:00"), ("A", "w2", "2026-03-11 00:01:00"),  # 2 minutes
    ("B", "w1", "2026-03-10 00:01:00"), ("B", "w2", "2026-03-11 23:59:00"),  # 47 h 58 min, next calendar day
    ("C", "w1", "2026-03-01 10:00:00"), ("C", "w2", "2026-03-08 10:00:00"),  # exactly 7 x 24 h
    ("D", "w1", "2026-03-01 10:00:00"), ("D", "w2", "2026-03-08 10:00:01"),  # 7 x 24 h + 1 s
    # Entry group (e1 -> e2), entry range [5 Mar, 11 Mar).
    ("E", "e1", "2026-03-10 22:00:00"), ("E", "e2", "2026-03-11 09:00:00"),  # enters on the last day, converts after it
    ("F", "e1", "2026-03-01 09:00:00"), ("F", "e1", "2026-03-06 09:00:00"),  # first e1 before the range
    ("F", "e2", "2026-03-09 09:00:00"),  # 8 days after the 1 Mar e1, 3 after the 6 Mar one
    ("G", "e1", "2026-03-12 09:00:00"),  # after the range: never enters
    ("H", "e1", "2026-03-07 09:00:00"),  # enters, never converts
]

RANGE = "occurred_at >= TIMESTAMP '2026-03-05' AND occurred_at < TIMESTAMP '2026-03-11'"


@pytest.fixture()
def timed() -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    con.execute("CREATE TABLE timed (entity_id VARCHAR, event_name VARCHAR, occurred_at TIMESTAMP)")
    con.executemany("INSERT INTO timed VALUES (?, ?, ?)", TIMED)
    return con


def _counts(con, **spec) -> list[int]:
    base = dict(table="timed", entity="entity_id", event_time="occurred_at")
    base.update(spec)
    return [int(n) for _, _, n, _ in con.execute(funnel_sql(FunnelSpec(**base))).fetchall()]


WINDOW_STEPS = ("event_name = 'w1'", "event_name = 'w2'")
ENTRY_STEPS = ("event_name = 'e1'", "event_name = 'e2'")


def test_the_window_is_elapsed_time_not_calendar_days(timed):
    # One day: A (2 minutes) only. B crossed one midnight but took 47 h 58 min.
    assert _counts(timed, steps=WINDOW_STEPS, within_days=1) == [4, 1]
    # Seven days: A, B, and C at exactly 168 h; D is one second over.
    assert _counts(timed, steps=WINDOW_STEPS, within_days=7) == [4, 3]


def test_entry_where_picks_who_enters_and_later_steps_may_land_after_it(timed):
    # E, F (at its 6 Mar e1) and H enter; G is after the range.
    # E converts the morning after the range ends; F converts 3 days after its entry.
    assert _counts(timed, steps=ENTRY_STEPS, within_days=7, entry_where=RANGE) == [3, 2]


def test_without_entry_where_the_earliest_step_one_is_the_entry(timed):
    # G enters; F enters on 1 Mar, so its 9 Mar e2 is outside 7 days.
    assert _counts(timed, steps=ENTRY_STEPS, within_days=7) == [4, 1]


def test_where_still_applies_to_every_step(timed):
    # Same range as a source filter: E's e2 on 11 Mar is filtered out with it.
    assert _counts(timed, steps=ENTRY_STEPS, within_days=7, entry_where=RANGE, where=RANGE) == [3, 1]


def test_a_day_is_24_hours_across_a_clock_change():
    """A DAY interval on a zoned timestamp follows the calendar: on 29 Mar 2026
    in London a day is 23 hours. The window must stay 24 hours."""
    con = duckdb.connect()
    con.execute("SET TimeZone = 'Europe/London'")
    con.execute("CREATE TABLE z (entity_id VARCHAR, event_name VARCHAR, occurred_at TIMESTAMPTZ)")
    con.executemany(
        "INSERT INTO z VALUES (?, ?, CAST(? AS TIMESTAMPTZ))",
        [("Z", "w1", "2026-03-28 12:00:00+00"), ("Z", "w2", "2026-03-29 11:30:00+00")],  # 23 h 30 min
    )
    spec = FunnelSpec(table="z", entity="entity_id", event_time="occurred_at",
                      steps=WINDOW_STEPS, within_days=1)
    assert [int(n) for _, _, n, _ in con.execute(funnel_sql(spec)).fetchall()] == [1, 1]


def test_a_row_with_no_entity_or_no_time_never_enters():
    """A NULL entity would be one extra entrant that can never convert, and a
    NULL time one that cannot be ordered; both always read as drop-off."""
    con = duckdb.connect()
    con.execute("CREATE TABLE n (entity_id VARCHAR, event_name VARCHAR, occurred_at TIMESTAMP)")
    con.executemany("INSERT INTO n VALUES (?, ?, ?)", [
        ("A", "w1", "2026-03-01 09:00:00"), ("A", "w2", "2026-03-01 10:00:00"),
        (None, "w1", "2026-03-01 09:00:00"), (None, "w1", "2026-03-02 09:00:00"),
        ("B", "w1", None),
    ])
    spec = FunnelSpec(table="n", entity="entity_id", event_time="occurred_at",
                      steps=WINDOW_STEPS, within_days=7)
    assert [int(x) for _, _, x, _ in con.execute(funnel_sql(spec)).fetchall()] == [1, 1]
