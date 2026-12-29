"""Hourly Compare across a clock change: each hour sits over the same clock hour.

The expected rows are counted by hand, and the sweep checks the pairing with
its own arithmetic: it walks real minutes with zoneinfo and never calls the
app's helpers for an expected value.

Mutations that turn this file red:
- pair hours by position (``zip(grid, old_grid)`` at Hour grain);
- go back by elapsed hours (``_elapsed_hours`` returns ``n + back``);
- say the clocks changed when both windows hold the same odd hour
  (drop ``if here == there``).
"""

from __future__ import annotations

import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import duckdb
import pytest

from factcat_app import prefs
from factcat_app.query import (
    REPORTING_TIMEZONES,
    WAREHOUSE_KINDS,
    _window_instants,
    _window_recipes,
    annotate_incomplete,
    compare_sentence,
    earlier_form,
    events_sql_from_form,
    fill_periods,
    pair_compare,
    split_compare_rows,
)

BERLIN = "Europe/Berlin"
BACK = "The clocks went back on 25 Oct, so 02:00 that day covers two hours."
NOTHING_UNDER = "The clocks went forward on 29 Mar, so there was no 02:00 that day to compare with."
LEFT_OUT = (
    "The clocks went forward on 29 Mar, so there was no 02:00 that day, "
    "and 02:00 on 28 Mar is left out."
)
FORM = {
    "kind": "duckdb", "table": "memory.main.events", "entity": "account_id",
    "event_time": "occurred_at", "event_time_tz": "instant", "event_column": "event_name",
    "event_value": "ping", "measure": "total", "exact": True, "reporting_timezone": BERLIN,
    "grain": "hour", "range_mode": "last", "range_unit": "hour", "range_n": 24,
    "compare": "previous",
}
YEAR = {"compare": "offset", "compare_n": 52, "compare_unit": "week"}


def _at(local: str, zone: str = BERLIN, fold: int = 0) -> datetime:
    return datetime.fromisoformat(local).replace(tzinfo=ZoneInfo(zone), fold=fold)


@pytest.fixture(autouse=True)
def hour_style():
    prefs.save({"hour_style": "03:00"})


@pytest.fixture()
def chart(monkeypatch):
    """The Events run over DuckDB, its clock and the app's both at ``now``.

    Every real hour holds as many events as its clock hour plus two: one on
    each minute from 0, and the last at :50. So 08:00 is 10, read up to :40
    it is 9, and the 02:00 that happens twice is 8 where another is 4.
    """
    monkeypatch.setattr("factcat_app.query.WAREHOUSE_KINDS", (*WAREHOUSE_KINDS, "duckdb"))
    con = duckdb.connect()

    def run(now: datetime, **extra):
        form = {**FORM, **extra}
        zone = form["reporting_timezone"]
        monkeypatch.setattr("factcat_app.query._now_in_zone", lambda _form: now)
        con.execute(f"SET TimeZone = '{zone}'")
        utc = now.astimezone(timezone.utc)
        con.execute("CREATE OR REPLACE TABLE main.events AS "
                    "SELECT 'a' AS account_id, 'ping' AS event_name, "
                    "h + to_minutes(CASE WHEN i > hour(h) THEN 50 ELSE i END) AS occurred_at "
                    f"FROM range(TIMESTAMPTZ '{utc.replace(minute=0) - timedelta(days=70)}', "
                    f"TIMESTAMPTZ '{utc}', INTERVAL 1 HOUR) t(h), range(25) n(i) "
                    f"WHERE i <= hour(h) + 1 AND occurred_at < TIMESTAMPTZ '{utc}'")
        cur = con.execute(events_sql_from_form(form).replace("CURRENT_TIMESTAMP", f"TIMESTAMPTZ '{utc}'"))
        names = [c[0] for c in cur.description]
        got = [dict(zip(names, r)) for r in cur.fetchall()]
        own, old = split_compare_rows([{**r, "bucket": str(r["bucket"])} for r in got])
        rows = annotate_incomplete(fill_periods(own, form, now=now), form, now=now)
        return pair_compare(rows, old, form, now=now)

    return run


# One word per hour: day of the month, clock hour, events then the events
# compared with, which are always the same clock hour the day before.
FORWARD_DAY = """
    28T09=11/11 28T10=12/12 28T11=13/13 28T12=14/14 28T13=15/15 28T14=16/16 28T15=17/17
    28T16=18/18 28T17=19/19 28T18=20/20 28T19=21/21 28T20=22/22 28T21=23/23 28T22=24/24
    28T23=25/25 29T00=2/2 29T01=3/3 29T03=5/5 29T04=6/6 29T05=7/7 29T06=8/8 29T07=9/9
    29T08=10/10 29T09=11/11 29T10=11/11"""
FORWARD_DAY_AFTER = """
    29T10=12/12 29T11=13/13 29T12=14/14 29T13=15/15 29T14=16/16 29T15=17/17 29T16=18/18
    29T17=19/19 29T18=20/20 29T19=21/21 29T20=22/22 29T21=23/23 29T22=24/24 29T23=25/25
    30T00=2/2 30T01=3/3 30T02=4/- 30T03=5/5 30T04=6/6 30T05=7/7 30T06=8/8 30T07=9/9
    30T08=10/10 30T09=11/11 30T10=11/11"""
BACK_DAY = """
    24T11=13/13 24T12=14/14 24T13=15/15 24T14=16/16 24T15=17/17 24T16=18/18 24T17=19/19
    24T18=20/20 24T19=21/21 24T20=22/22 24T21=23/23 24T22=24/24 24T23=25/25 25T00=2/2
    25T01=3/3 25T02=8/4 25T03=5/5 25T04=6/6 25T05=7/7 25T06=8/8 25T07=9/9 25T08=10/10
    25T09=11/11 25T10=11/11"""
BACK_DAY_AFTER = """
    25T10=12/12 25T11=13/13 25T12=14/14 25T13=15/15 25T14=16/16 25T15=17/17 25T16=18/18
    25T17=19/19 25T18=20/20 25T19=21/21 25T20=22/22 25T21=23/23 25T22=24/24 25T23=25/25
    26T00=2/2 26T01=3/3 26T02=4/8 26T03=5/5 26T04=6/6 26T05=7/7 26T06=8/8 26T07=9/9
    26T08=10/10 26T09=11/11 26T10=11/11"""


@pytest.mark.parametrize("current", [True, False], ids=["with this hour", "without it"])
@pytest.mark.parametrize(("today", "counted", "odd", "sentence"), [
    ("2026-03-29", FORWARD_DAY, [], LEFT_OUT),
    ("2026-03-30", FORWARD_DAY_AFTER, ["2026-03-30 02:00:00"], NOTHING_UNDER),
    ("2026-10-25", BACK_DAY, ["2026-10-25 02:00:00"], BACK),
    ("2026-10-26", BACK_DAY_AFTER, ["2026-10-26 02:00:00"], BACK),
])
def test_the_day_of_a_change_and_the_day_after(chart, current, today, counted, odd, sentence):
    rows, meta = chart(_at(f"{today}T10:40"), include_current=current)
    want = counted.split()[: None if current else -1]
    assert [f"{r['bucket'][8:10]}T{r['bucket'][11:13]}={r['value']}/{'-' if r['fc_prev'] is None else r['fc_prev']}"
            for r in rows] == want
    for r in rows:
        if r["fc_prev_bucket"]:
            day_before = datetime.fromisoformat(r["bucket"]) - timedelta(days=1)
            assert r["fc_prev_bucket"] == str(day_before)
    assert meta["clock_changed"] == odd
    assert meta["sentence"].split(". ", 1)[1] == sentence


@pytest.mark.parametrize("today", ["2026-03-28", "2026-03-31", "2026-10-24", "2026-10-27"])
def test_the_days_around_say_nothing(chart, today):
    rows, meta = chart(_at(f"{today}T10:40"))
    assert len(rows) == 25 and all(r["value"] == r["fc_prev"] for r in rows)
    assert meta["clock_changed"] == []
    assert "clocks" not in meta["sentence"]


def _custom(first: str, last: str, **extra) -> dict:
    return {**FORM, "kind": "bigquery", "range_mode": "custom", "custom_kind": "absolute",
            "start_date": first, "end_date": last, **extra}


@pytest.mark.parametrize(("local", "told"), [
    ("2026-03-27T10:40", False), ("2026-03-29T01:30", False), ("2026-03-29T03:10", True),
])
def test_a_change_still_to_come_is_not_told(local, told):
    """Mutation: walk to the range's end instead of now."""
    for form in (_custom("2026-03-23", "2026-03-29"), {**FORM, "range_mode": "this", "range_unit": "week"},
                 {**FORM, "range_unit": "day", "range_n": 7}):
        assert ("The clocks went forward on 29 Mar" in compare_sentence(form, _at(local))) is told


def test_a_day_whose_midnight_was_skipped_starts_at_one():
    """São Paulo, 4 November 2018: the clock went from 23:59 to 01:00.
    Mutation: start the day at 00:00 whatever the clock did."""
    zone = "America/Sao_Paulo"
    now = _at("2018-12-01T10:40", zone)
    after = "The clocks went forward on 4 Nov, so there was no 00:00 that day"
    form = _custom("2018-11-04", "2018-11-04", reporting_timezone=zone)
    rows, meta = pair_compare(fill_periods([{"bucket": "2018-11-04 01:00:00", "value": 1}], form, now=now),
                              [{"bucket": "2018-11-03 01:00:00", "value": 5}], form, now=now)
    assert len(rows) == 23
    assert (rows[0]["bucket"], rows[0]["fc_prev"], rows[0]["fc_prev_bucket"]) == (
        "2018-11-04 01:00:00", 5, "2018-11-03 01:00:00")
    assert meta["sentence"].endswith(f"{after}, and 00:00 on 3 Nov is left out.")
    form = _custom("2018-11-05", "2018-11-05", reporting_timezone=zone)
    rows, meta = pair_compare(fill_periods([{"bucket": "2018-11-05 01:00:00", "value": 1}], form, now=now),
                              [{"bucket": "2018-11-04 01:00:00", "value": 5}], form, now=now)
    assert [r["fc_prev_bucket"] for r in rows[:2]] == [None, "2018-11-04 01:00:00"]
    assert (rows[1]["fc_prev"], meta["clock_changed"]) == (5, ["2018-11-05 00:00:00"])
    assert meta["sentence"].endswith(f"{after} to compare with.")


@pytest.mark.parametrize("day", ["0001-01-05", "9999-12-30"])
def test_the_ends_of_the_calendar_still_have_a_sentence(day):
    said = compare_sentence(_custom(day, day), _at("2026-12-01T10:40"))
    assert said.startswith("Compared with ") and "clocks" not in said


def _paired(now: datetime, **extra):
    """The pairing alone, on made-up rows of 1."""
    form = {**FORM, "kind": "bigquery", **extra}
    old = earlier_form(form)
    start, stop = (x.astimezone(timezone.utc) for x in _window_instants(old, now))
    hours = int((stop - start) / timedelta(hours=1)) + 1
    seen = {(start + timedelta(hours=i)).astimezone(now.tzinfo).replace(tzinfo=None) for i in range(hours)}
    one = fill_periods([{"bucket": str(now.replace(tzinfo=None, minute=0)), "value": 1}], form, now=now)
    return pair_compare(one, [{"bucket": str(k), "value": 1} for k in seen], form, now=now)


def test_a_year_earlier_keeps_its_hours_when_only_one_year_has_changed():
    """New York, 10 March 2027: 364 days earlier is 11 March 2026, after that
    year's change on the 8th; this year's is on the 14th."""
    rows, meta = _paired(_at("2027-03-10T10:40", "America/New_York"),
                         reporting_timezone="America/New_York", **YEAR)
    assert (rows[0]["bucket"], rows[0]["fc_prev_bucket"]) == ("2027-03-09 10:00:00", "2026-03-10 10:00:00")
    assert (rows[-1]["bucket"], rows[-1]["fc_prev_bucket"]) == ("2027-03-10 10:00:00", "2026-03-11 10:00:00")
    assert meta["sentence"] == "Compared with 10 Mar to 11 Mar 2026, 52 weeks earlier."


@pytest.mark.parametrize("today", ["2026-10-25", "2026-10-26", "2026-03-29", "2026-03-30"])
def test_an_odd_hour_in_both_windows_is_alike_and_said_nothing_about(today):
    """Berlin's 2025 changes were 364 days before its 2026 ones."""
    _alike(_at(f"{today}T10:40"))


def test_a_year_earlier_stops_in_the_same_pass_of_a_repeated_hour():
    """Mutation: always the first pass (``fold = 0``)."""
    now = _at("2026-10-25T02:40", fold=1)
    _alike(now)
    stop = _window_instants(earlier_form({**FORM, **YEAR}), now)[1]
    assert stop.astimezone(timezone.utc) == datetime(2025, 10, 26, 1, 40, tzinfo=timezone.utc)


def _alike(now: datetime) -> None:
    rows, meta = _paired(now, **YEAR)
    assert all(r["fc_prev_bucket"] for r in rows)
    assert meta["clock_changed"] == []
    assert meta["sentence"].endswith("52 weeks earlier.")


@pytest.mark.parametrize(("local", "fold", "odd", "said"), [
    # The first 02:00 of the day: it has happened once so far.
    ("2026-10-25T02:40", 0, [], ""),
    ("2026-10-25T02:40", 1, ["2026-10-25 02:00:00"], BACK),
    # The earlier window stops 40 minutes into the first 02:00.
    ("2026-10-26T02:40", 0, [], ""),
    # One change, met from both sides, is told once.
    ("2026-03-30T02:40", 0, ["2026-03-30 02:00:00"], LEFT_OUT),
])
def test_a_run_inside_the_changed_hour(local, fold, odd, said):
    rows, meta = _paired(_at(local, fold=fold))
    assert meta["clock_changed"] == odd
    assert meta["sentence"].partition("before.")[2].strip() == said


def test_hours_in_the_sentence_follow_the_chosen_style():
    now = _at("2026-10-26T10:40")
    want = {"3": "2:00", "3h": "2h", "3:00": "2:00", "03:00": "02:00"}
    for style in prefs.HOUR_STYLES:
        prefs.save({"hour_style": style})
        said = compare_sentence(FORM, now)
        hour = want.get(style) or prefs.format_hour(2, style)
        assert said.endswith(f"so {hour} that day covers two hours."), style


def test_an_hour_missing_from_the_chart_names_the_hour_it_leaves_out():
    """Last 6 hours sits over the 6 before, so the two hours differ."""
    said = compare_sentence({**FORM, "range_n": 6}, _at("2026-03-29T06:40"))
    assert said.endswith("no 02:00 that day, and 20:00 on 28 Mar is left out.")


@pytest.mark.parametrize(("now", "start", "end"), [
    ("2026-10-26T10:40", 49, 24), ("2026-03-30T10:40", 47, 24),
    ("2026-03-31T10:40", 48, 24), ("2026-07-01T10:40", 48, 24),
])
@pytest.mark.parametrize("tk", ["instant", "reporting"])
@pytest.mark.parametrize("kind", ["bigquery", "snowflake"])
def test_both_warehouses_get_the_earlier_start_in_elapsed_hours(monkeypatch, kind, tk, now, start, end):
    monkeypatch.setattr("factcat_app.query._now_in_zone", lambda _form: _at(now))
    table = "p.d.events" if kind == "bigquery" else "D.S.EVENTS"
    sql = events_sql_from_form({**FORM, "kind": kind, "table": table, "event_time_tz": tk})
    pattern = r"INTERVAL '?(\d+)'? HOUR" if kind == "bigquery" else r"DATEADD\('?hour'?, -(\d+)"
    assert Counter(map(int, re.findall(pattern, sql, re.I))) == Counter({24: 1 + (end == 24), start: 1})


# ---- the sweep ---------------------------------------------------------------


def _changes(zone: str) -> list[datetime]:
    """The UTC hours of 2026 and 2027 in which this zone's offset moves."""
    z, out = ZoneInfo(zone), []
    at = datetime(2026, 1, 1, tzinfo=timezone.utc)
    while at.year < 2028:
        after = at + timedelta(hours=1)
        if at.astimezone(z).utcoffset() != after.astimezone(z).utcoffset():
            out.append(after)
        at = after
    return out


def _minutes(start: datetime, stop: datetime, zone: ZoneInfo) -> Counter:
    """Real minutes the span covers of each clock hour; both ends in UTC."""
    held: Counter = Counter()
    while start < stop:
        after = min(start.replace(minute=0) + timedelta(hours=1), stop)
        held[start.astimezone(zone).strftime("%Y-%m-%d %H:00:00")] += int((after - start).total_seconds() // 60)
        start = after
    return held


def test_a_month_after_the_clocks_went_forward():
    """28 April, Last 30 days by hour: 29 March, a day with no 02:00, is in the
    chart's own window; 02:00 on 26 February is left out of the earlier one."""
    now, z = _at("2026-04-28T10:40"), ZoneInfo(BERLIN)
    form = {**FORM, "kind": "bigquery", "range_unit": "day", "range_n": 30}
    own = _minutes(datetime(2026, 3, 28, 23, tzinfo=timezone.utc), now.astimezone(timezone.utc), z)
    old = _minutes(datetime(2026, 2, 25, 23, tzinfo=timezone.utc),
                   datetime(2026, 3, 28, 23, tzinfo=timezone.utc), z)
    rows, meta = pair_compare(fill_periods([{"bucket": k, "value": v} for k, v in own.items()], form, now=now),
                              [{"bucket": k, "value": v} for k, v in old.items()], form, now=now)
    assert (len(rows), rows[0]["bucket"], rows[0]["fc_prev_bucket"]) == (
        730, "2026-03-29 00:00:00", "2026-02-26 00:00:00")
    for r in rows:
        assert r["fc_prev_bucket"] == str(datetime.fromisoformat(r["bucket"]) - timedelta(days=31))
        assert r["fc_prev"] == 60
    assert meta["clock_changed"] == []
    assert meta["sentence"].endswith(
        "so there was no 02:00 that day, and 02:00 on 26 Feb is left out.")


def _happened(hour: datetime, zone: ZoneInfo) -> bool:
    there = hour.replace(tzinfo=zone).astimezone(timezone.utc)
    return there.astimezone(zone).replace(tzinfo=None) == hour


def _sql_span(form: dict, now: datetime) -> tuple[datetime, datetime]:
    """What a warehouse makes of the emitted bounds, worked here from their text."""
    ends = []
    for kind, n in _window_recipes(form):
        at = now.astimezone(timezone.utc) - timedelta(hours=n)
        ends.append(at.replace(minute=0) if kind == "hour_start" else at)
    return ends[0], ends[1]


@pytest.mark.parametrize("zone", REPORTING_TIMEZONES)
def test_every_hour_near_a_change_sits_over_its_own_clock_hour(monkeypatch, zone):
    z = ZoneInfo(zone)
    changes = _changes(zone) or [datetime(2026, 3, 29, 1, tzinfo=timezone.utc)]
    # Each hour around a change and around the same time on the next two nights;
    # then once a day, for the week in which a year earlier straddles it.
    near = (*range(-4, 6), *range(20, 30), *range(45, 52))
    clocks = {c + timedelta(hours=h, minutes=-20) for c in changes for h in near}
    clocks |= {c + timedelta(hours=25 * n, minutes=-20) for c in changes for n in range(-9, 10)}
    for clock in sorted(clocks):
        now = clock.astimezone(z)
        monkeypatch.setattr("factcat_app.query._now_in_zone", lambda _form, now=now: now)
        for keys, back in (({}, timedelta(days=1)), (YEAR, timedelta(days=364)),
                           ({"include_current": False}, timedelta(days=1))):
            form = {**FORM, "kind": "bigquery", "reporting_timezone": zone, **keys}
            where = (zone, str(now), back.days)
            whole = not keys.get("include_current", True)
            stop = clock.replace(minute=0) if whole else clock
            own = _minutes(clock.replace(minute=0) - timedelta(hours=24), stop, z)
            old = _minutes(*_sql_span(earlier_form(form), now), z)
            rows, meta = pair_compare(
                fill_periods([{"bucket": k, "value": v} for k, v in own.items()], form, now=now),
                [{"bucket": k, "value": v} for k, v in old.items()], form, now=now)
            assert [r["bucket"] for r in rows] == list(own), where
            this_hour, odd = rows[-1]["bucket"], []
            for r in rows:
                twin = datetime.fromisoformat(r["bucket"]) - back
                real = _happened(twin, z)
                if whole and now.fold and r["bucket"] == this_hour == str(now.replace(tzinfo=None, minute=0)):
                    # Known gap: left out mid-repeat, the hour's first pass has nothing under it.
                    assert r["fc_prev"] is None, where
                    continue
                assert r["fc_prev_bucket"] == (str(twin) if real else None), where
                assert r["fc_prev"] == (old[str(twin)] if real else None), where
                if not whole and r["bucket"] == this_hour and real and own[this_hour] <= 60:
                    # The hour in progress stops at the same minute on both sides.
                    assert r["fc_prev"] == r["value"], where
                elif r["fc_prev"] != r["value"]:
                    odd.append(r["bucket"])
            assert meta["clock_changed"] == odd, where
            # Earlier hours whose own twin on the chart's day never happened.
            left_out = [k for k in old if not _happened(datetime.fromisoformat(k) + back, z)]
            assert ("clocks" in meta["sentence"]) == bool(odd or left_out), where
            assert meta["sentence"].count("The clocks") <= 1, where
