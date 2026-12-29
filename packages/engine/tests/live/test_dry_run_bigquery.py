"""Every statement shape the product emits, compiled by the sandbox
warehouse itself. Dry runs only, after one bootstrap: they bill nothing.

Why the hermetic suite is not enough: sqlglot does not type-check, and
DuckDB coerces where BigQuery refuses. Proof that this tier earns its
place - drop the CAST from the folded ``'(other)'`` branch in
``factcat/events.py`` (the CASE that ``tests/test_dialects.py`` guards by
text alone). The hermetic suite keeps passing everywhere but that one
textual assertion, and would be entirely green without it; here the
numeric-breakdown variant goes red, because BigQuery rejects a CASE whose
arms have no common type. A dry run is the warehouse's own compile and
type-check, priced at zero bytes billed.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any, Callable

import pytest

from factcat import FunnelSpec, RetentionSpec, funnel_sql, retention_sql
from factcat.warehouses import (
    ADAPTERS,
    CAP_DRY_RUN,
    AdapterError,
    capabilities,
    is_missing_relation,
)
from factcat_app import managed
from factcat._emit import transpile
from factcat.dialects import splice_placeholders
from tests.test_filter_date_parts import DATE_PART_VALUES, HOUR_PARTS
from factcat_app.query import (
    _filters_from_form,
    event_name_cache_census_sql,
    event_name_cache_read_sql,
    event_name_cache_rebuild_sql,
    event_values_sql,
    events_sql_from_form,
    funnel_sql_from_form,
    qualified_table,
    retention_sql_from_form,
    volume_sql_from_form,
)

pytestmark = pytest.mark.live

# An event name the sandbox need not contain: name-scoped statements only
# have to compile, and a dry run never looks for rows.
PROBE_EVENT = "fc_live_probe"


def _ready(kind: str, live: Any) -> None:
    if CAP_DRY_RUN not in capabilities(kind):
        pytest.skip(f"{kind} cannot dry-run")
    if kind != live.kind:
        pytest.skip(f"the mapping is {live.kind}, not {kind}")


def _dry(live: Any, sql: str, sqlglot_warnings: Any) -> None:
    assert sqlglot_warnings.messages == [], sqlglot_warnings.messages
    result = live.adapter.run(sql, dry_run=True)
    # A dry run reports an estimate in bytes_processed and bills nothing;
    # an empty sandbox estimates 0, a populated one does not, so only the
    # billed figure is pinned.
    assert result.rows == []
    assert result.bytes_processed is not None, "the warehouse returned no estimate"
    assert result.bytes_billed in (None, 0), result.bytes_billed


def _text(live: Any, n: int) -> list[str]:
    cols = live.columns("event_column")
    if len(cols) < n:
        pytest.skip(f"the mapping lists {len(cols)} text column(s); this shape needs {n}")
    return cols[:n]


# ---------------------------------------------------------------- bootstrap


@pytest.mark.parametrize("kind", list(ADAPTERS))
def test_00_bootstrap(kind, live):
    """The managed relations the later dry runs reference, created by the
    product's own DDL: the column index empty, the event-name cache as the
    app would build it (materialized view first, table when refused)."""
    _ready(kind, live)
    form = live.form()
    live.adapter.run(managed.ensure_table_sql(form))
    live.adapter.run(managed.ensure_table_sql(form))  # IF NOT EXISTS: idempotent
    # The index's own recovery read: no rows means no column was ever built
    # here, which is what a sandbox destination must look like.
    assert live.adapter.run(managed.recovered_columns_sql(form)).rows == []
    last: AdapterError | None = None
    for materialized in (True, False):
        try:
            live.adapter.run(event_name_cache_rebuild_sql(form, materialized=materialized))
            break
        except AdapterError as exc:
            last = exc
    else:
        raise last or AdapterError("could not create the event-name cache")


# ---------------------------------------------------------------- events


def _base(live: Any) -> dict[str, Any]:
    return live.form()


def _week(live: Any) -> dict[str, Any]:
    return live.form(grain="week", range_mode="last", range_n=8, range_unit="week")


def _hour(live: Any) -> dict[str, Any]:
    return live.form(grain="hour", range_mode="last", range_n=24, range_unit="hour")


def _hour_complete(live: Any) -> dict[str, Any]:
    return {**_hour(live), "include_current": False}


def _day_of_week(live: Any) -> dict[str, Any]:
    return live.form(grain="day_of_week")


def _hour_of_day(live: Any) -> dict[str, Any]:
    return live.form(grain="hour_of_day")


def _one_breakdown(live: Any) -> dict[str, Any]:
    (col,) = _text(live, 1)
    return live.form(breakdown_column=col)


def _two_breakdowns(live: Any) -> dict[str, Any]:
    a, b = _text(live, 2)
    return live.form(breakdowns=[{"breakdown_column": a}, {"breakdown_column": b}])


def _overlay_group_by(live: Any) -> dict[str, Any]:
    """Two series folded against one shared pick: an outer WITH referenced
    from inside each arm's own WITH."""
    (col,) = _text(live, 1)
    return live.form(
        breakdown_column=col,
        series=[{"event": PROBE_EVENT}, {"event": PROBE_EVENT + "_b"}],
    )


def _overlay_filter_names(live: Any) -> dict[str, Any]:
    """Two series on one event told apart by a filter: each arm's series name
    carries the filter value, apostrophe and backslash included."""
    (col,) = _text(live, 1)
    return live.form(
        series=[
            {"event": PROBE_EVENT, "filters": [{"column": col, "op": "is", "value": "O'Brien\\x"}]},
            {"event": PROBE_EVENT, "filters": [{"column": col, "op": "is", "value": "plain"}]},
        ],
    )


def _overlay_per_series(live: Any) -> dict[str, Any]:
    (col,) = _text(live, 1)
    return live.form(
        breakdown_by_series=True,
        series=[{"event": PROBE_EVENT, "breakdown_column": col}, {"event": PROBE_EVENT + "_b"}],
    )


def _value_semantics(live: Any) -> dict[str, Any]:
    """Value at x If missing x Fill from, on as many slots as the mapping
    has text columns for (at least one)."""
    _text(live, 1)
    cols = live.columns("event_column")[:3]
    slots = [
        {
            "breakdown_column": cols[0],
            "value_at": "event",
            "if_missing": "fill",
            "fill_from_event": PROBE_EVENT,
        },
        {"breakdown_column": cols[min(1, len(cols) - 1)], "value_at": "range_start"},
        {
            "breakdown_column": cols[min(2, len(cols) - 1)],
            "value_at": "range_end",
            "if_missing": "fill",
        },
    ][: len(cols)]
    return live.form(
        range_mode="custom",
        custom_kind="absolute",
        start_date="2026-01-01",
        end_date="2026-01-31",
        breakdowns=slots,
    )


def _numeric_fold(live: Any) -> dict[str, Any]:
    """The proof shape: a numeric breakdown folded into '(other)'."""
    cols = live.columns(numeric=True)
    if not cols:
        pytest.skip("the mapping lists no numeric column")
    return live.form(breakdown_column=cols[0], include_other=True, top_n=8)


def _epoch_millis(live: Any) -> dict[str, Any]:
    cols = live.columns("event_time_unix")
    if not cols:
        pytest.skip("the mapping lists no integer column to read as epoch milliseconds")
    return live.form(event_time=cols[0], event_time_epoch="milliseconds", event_time_tz="utc")


def _named_zone(live: Any) -> dict[str, Any]:
    cols = live.columns("event_time_wallclock")
    if not cols:
        pytest.skip("the mapping lists no wall-clock column to read in a named zone")
    return live.form(event_time=cols[0], event_time_epoch="", event_time_tz="Europe/Berlin")


def _active_day(live: Any) -> dict[str, Any]:
    """Weekly active users by day: the lookback widens the scan, the fan-out
    joins the period grid, and the report bounds are DATEs."""
    return live.form(measure="active", window_days=7)


def _active_week_future(live: Any) -> dict[str, Any]:
    """A custom range ending in the future, at Week grain: the reported end
    is LEAST(range end, tomorrow)."""
    end = date.today().replace(day=1).replace(year=date.today().year + 1)
    return live.form(
        measure="active",
        window_days=30,
        grain="week",
        range_mode="custom",
        custom_kind="absolute",
        start_date="2026-01-05",
        end_date=end.isoformat(),
    )


def _active_breakdown(live: Any) -> dict[str, Any]:
    (col,) = _text(live, 1)
    return live.form(measure="active", window_days=7, breakdown_column=col)


def _active_overlay_breakdown(live: Any) -> dict[str, Any]:
    """Weekly and Monthly active users split by one shared group list."""
    (col,) = _text(live, 1)
    return live.form(
        breakdown_column=col,
        series=[
            {"event": PROBE_EVENT, "measure": "active", "window_days": 7},
            {"event": PROBE_EVENT, "measure": "active", "window_days": 30},
        ],
    )


def _active_overlay_mixed(live: Any) -> dict[str, Any]:
    """Daily and Monthly active users beside Volume: arms of different
    windows and measures in one UNION ALL, with the fc_roll flag column."""
    return live.form(
        grain="week",
        range_mode="last",
        range_n=6,
        range_unit="week",
        series=[
            {"event": PROBE_EVENT, "measure": "active", "window_days": 1},
            {"event": PROBE_EVENT, "measure": "active", "window_days": 30},
            {"event": PROBE_EVENT + "_b", "measure": "total"},
        ],
    )


def _compared(shape: Callable[[Any], dict[str, Any]], **keys: Any) -> Callable[[Any], dict[str, Any]]:
    """``shape`` with an earlier window in the same statement: every arm
    twice under its own row limit, and each pick named once at the top."""
    keys = keys or {"compare": "previous"}
    return lambda live: {**shape(live), **keys}


_YEAR_EARLIER = {"compare": "offset", "compare_n": 52, "compare_unit": "week"}


EVENT_SHAPES: dict[str, Callable[[Any], dict[str, Any]]] = {
    "base": _base,
    "week": _week,
    "hour": _hour,
    "day_of_week": _day_of_week,
    "hour_of_day": _hour_of_day,
    "one_breakdown": _one_breakdown,
    "two_breakdowns": _two_breakdowns,
    "overlay_group_by": _overlay_group_by,
    "overlay_per_series": _overlay_per_series,
    "overlay_filter_names": _overlay_filter_names,
    "value_semantics": _value_semantics,
    "numeric_fold": _numeric_fold,
    "epoch_millis": _epoch_millis,
    "named_zone": _named_zone,
    "active_day": _active_day,
    "active_week_future": _active_week_future,
    "active_breakdown": _active_breakdown,
    "active_overlay_mixed": _active_overlay_mixed,
    "active_overlay_breakdown": _active_overlay_breakdown,
    "compare_base": _compared(_base),
    "compare_year_earlier": _compared(_base, **_YEAR_EARLIER),
    "compare_week": _compared(_week),
    "hour_complete": _hour_complete,
    "compare_hour": _compared(_hour),
    "compare_hour_year_earlier": _compared(_hour, **_YEAR_EARLIER),
    "compare_day_of_week": _compared(_day_of_week),
    "compare_one_breakdown": _compared(_one_breakdown),
    "compare_overlay_group_by": _compared(_overlay_group_by),
    "compare_overlay_per_series": _compared(_overlay_per_series),
    "compare_value_semantics": _compared(_value_semantics),
    "compare_numeric_fold": _compared(_numeric_fold),
    "compare_epoch_millis": _compared(_epoch_millis),
    "compare_named_zone": _compared(_named_zone),
    "compare_active_week_future": _compared(_active_week_future),
    "compare_active_breakdown": _compared(_active_breakdown),
    "compare_active_overlay_mixed": _compared(_active_overlay_mixed),
}


@pytest.mark.parametrize("kind", list(ADAPTERS))
@pytest.mark.parametrize("shape", list(EVENT_SHAPES))
def test_events_shapes_dry_run(kind, shape, live, sqlglot_warnings):
    _ready(kind, live)
    form = EVENT_SHAPES[shape](live)
    _dry(live, events_sql_from_form(form), sqlglot_warnings)


def _column_type(live: Any, name: str) -> str:
    for col in live.mapping.get("columns") or []:
        if isinstance(col, dict) and col.get("name") == name:
            return str(col.get("type") or "").upper().split("(", 1)[0].strip()
    return ""


def _date_column(live: Any) -> str:
    taken = {str(live.mapping.get(k) or "") for k in ("entity", "event_time", "event_column")}
    for col in live.mapping.get("columns") or []:
        name = str(col.get("name") or "") if isinstance(col, dict) else ""
        if name and name not in taken and _column_type(live, name) == "DATE":
            return name
    pytest.skip("the mapping lists no DATE column")


# Every date part on the mapped event time (its own type and zone), every
# part but the hour ones on a DATE column, and the Sunday week on both.
DATE_PART_FILTERS = (
    [(part, "event_time", "monday") for part in DATE_PART_VALUES]
    + [(part, "date_column", "monday") for part in DATE_PART_VALUES if part not in HOUR_PARTS]
    + [("week", "event_time", "sunday"), ("week", "date_column", "sunday")]
)


@pytest.mark.parametrize("kind", list(ADAPTERS))
@pytest.mark.parametrize(
    ("part", "target", "week_start"),
    DATE_PART_FILTERS,
    ids=[f"{p}-{t}-{w}" for p, t, w in DATE_PART_FILTERS],
)
def test_date_part_filter_dry_run(kind, part, target, week_start, live, sqlglot_warnings):
    _ready(kind, live)
    if target == "event_time":
        column = str(live.mapping["event_time"])
        typ = _column_type(live, column) or "TIMESTAMP"
    else:
        column, typ = _date_column(live), "DATE"
    row = {"column": column, "type": typ, "date_part": part, **DATE_PART_VALUES[part]}
    form = live.form(week_start=week_start, filters=[row])
    _dry(live, events_sql_from_form(form), sqlglot_warnings)


# A plain filter on the event time (no date part), with and without a time of
# day: the column as stored against the chart range's own bound.
EVENT_TIME_FILTERS = {
    "after-time": {"op": "after", "value": "2026-05-18", "value_time": "14:00"},
    "between-times": {"op": "between", "value": "2026-05-18", "value_to": "2026-05-19",
                      "value_time": "09:00", "value_to_time": "17:30"},
    "is-day": {"op": "is", "value": "2026-05-18"},
}


@pytest.mark.parametrize("tz", ["utc", "America/New_York", "reporting"])
@pytest.mark.parametrize("shape", list(EVENT_TIME_FILTERS))
def test_a_datetime_event_time_filter_dry_runs(tz, shape, live, sqlglot_warnings):
    """A DATETIME event time, over a literal row so the sandbox's own type does
    not matter: a converted TIMESTAMP compared with a DATETIME bound is refused."""
    _ready("bigquery", live)
    form = {"kind": "bigquery", "event_time": "occurred_at", "event_time_tz": tz,
            "reporting_timezone": "Europe/Berlin",
            "filters": [{"column": "occurred_at", "type": "DATETIME",
                         **EVENT_TIME_FILTERS[shape]}]}
    sql = splice_placeholders(
        transpile(
            "SELECT 1 AS n FROM (SELECT TIMESTAMP '2026-05-18 15:00:00' AS occurred_at) "
            f"WHERE {_filters_from_form(form)}",
            "bigquery",
        ),
        "bigquery",
    )
    _dry(live, sql, sqlglot_warnings)


@pytest.mark.parametrize("kind", list(ADAPTERS))
@pytest.mark.parametrize("shape", list(EVENT_TIME_FILTERS))
def test_event_time_filter_dry_run(kind, shape, live, sqlglot_warnings):
    _ready(kind, live)
    column = str(live.mapping["event_time"])
    row = {"column": column, "type": _column_type(live, column) or "TIMESTAMP",
           **EVENT_TIME_FILTERS[shape]}
    _dry(live, events_sql_from_form(live.form(filters=[row])), sqlglot_warnings)



# ---------------------------------------------------------------- event volume

VOLUME_SHAPES: dict[str, Callable[[Any], dict[str, Any]]] = {
    "base": _base,
    "week": _week,
    "hour": _hour,
    "hour_of_day": _hour_of_day,
    "named_zone": _named_zone,
    "epoch_millis": _epoch_millis,
}


def _two_events(live: Any, **extra: Any) -> dict[str, Any]:
    return live.form(
        grain="day", range_mode="last", range_n=30, range_unit="day", include_current=True,
        series=[{"event": PROBE_EVENT}, {"event": PROBE_EVENT + "_2", "measure": "total"}],
        **extra,
    )


@pytest.mark.parametrize("kind", list(ADAPTERS))
@pytest.mark.parametrize("shape", list(VOLUME_SHAPES))
def test_volume_shapes_dry_run(kind, shape, live, sqlglot_warnings):
    _ready(kind, live)
    form = VOLUME_SHAPES[shape](live)
    _dry(live, volume_sql_from_form(form), sqlglot_warnings)


@pytest.mark.parametrize("kind", list(ADAPTERS))
def test_volume_bills_no_more_than_the_chart(kind, live, sqlglot_warnings):
    """The cost decision rests on this: the panel reads the time and
    event-name columns over the chart's range, a subset of what the chart
    reads, so its estimate is never the larger."""
    _ready(kind, live)
    if not str(live.mapping.get("event_column") or "").strip():
        pytest.skip("the mapping has no event-name column")
    form = _two_events(live)
    panel = live.adapter.run(volume_sql_from_form(form), dry_run=True).bytes_processed
    chart = live.adapter.run(events_sql_from_form(form), dry_run=True).bytes_processed
    assert sqlglot_warnings.messages == [], sqlglot_warnings.messages
    assert panel is not None and chart is not None
    assert panel <= chart, (panel, chart)


@pytest.mark.parametrize("kind", list(ADAPTERS))
def test_volume_entity_column_is_pruned(kind, live, sqlglot_warnings):
    """``EventsSpec`` needs an entity that ``COUNT(*)`` never reads. With the
    event-name column standing in as the entity, the query reads only the
    time and event-name columns; the real entity must cost the same."""
    _ready(kind, live)
    event_column = str(live.mapping.get("event_column") or "").strip()
    if not event_column:
        pytest.skip("the mapping has no event-name column")
    # All history, so a sandbox whose rows are old still estimates above zero.
    form = {**_two_events(live), "range_mode": "custom", "custom_kind": "absolute",
            "start_date": "2000-01-01", "end_date": date.today().isoformat()}
    real = live.adapter.run(volume_sql_from_form(form), dry_run=True).bytes_processed
    floor = live.adapter.run(
        volume_sql_from_form({**form, "entity": event_column}), dry_run=True
    ).bytes_processed
    if not floor:
        pytest.skip("the sandbox table estimates 0 bytes; pruning cannot be told apart")
    assert real == floor, (real, floor)


# ---------------------------------------------------------------- funnel


@pytest.mark.parametrize("kind", list(ADAPTERS))
@pytest.mark.parametrize("time_of", ["instant", "date"])
@pytest.mark.parametrize("within_days", [7, None])
def test_funnel_dry_run(kind, within_days, time_of, live, sqlglot_warnings):
    """The elapsed window adds an hour interval to the mapped time column's own
    type; only the warehouse can say that type accepts it."""
    _ready(kind, live)
    form = live.form()
    event_column, event_time = form.get("event_column"), form["event_time"]
    if not event_column:
        pytest.skip("the mapping has no event column")
    if form.get("event_time_epoch"):
        pytest.skip("an epoch time column reaches the library through the app's instant wrapper")
    if time_of == "date":
        event_time = f"DATE({event_time})"
    step = f"{event_column} = '{PROBE_EVENT}'"
    spec = FunnelSpec(
        table=qualified_table(form),
        entity=form["entity"],
        event_time=event_time,
        steps=(step, step, step),
        within_days=within_days,
        entry_where=f"{event_time} IS NOT NULL",
    )
    _dry(live, funnel_sql(spec, dialect=live.adapter.dialect), sqlglot_warnings)


# ---------------------------------------------------------------- retention


@pytest.mark.parametrize("kind", list(ADAPTERS))
@pytest.mark.parametrize("time_of", ["instant", "date", "date_entry"])
@pytest.mark.parametrize("entry", [False, True])
def test_retention_dry_run(kind, entry, time_of, live, sqlglot_warnings):
    """The elapsed clock differences two instants that may be DATEs, or a DATE
    entry and an instant return; only the warehouse can say both types fit."""
    _ready(kind, live)
    form = live.form()
    event_column, event_time = form.get("event_column"), form["event_time"]
    if form.get("event_time_epoch"):
        pytest.skip("an epoch time column reaches the library through the app's instant wrapper")
    entity_time = event_time
    if time_of == "date":
        event_time = entity_time = f"DATE({event_time})"
    elif time_of == "date_entry":
        entity_time = f"DATE({event_time})"
    probe = f"{event_column} = '{PROBE_EVENT}'" if event_column else "TRUE"
    extra: dict[str, Any] = {}
    if entry:
        extra = dict(entry_where=probe, cohort_where="cohort_ts IS NOT NULL", on_or_after=True)
    spec = RetentionSpec(
        table=qualified_table(form),
        entity=form["entity"],
        entity_time=entity_time,
        event_time=event_time,
        period_days=7,
        n_periods=8,
        retained=f"{probe} AND within_period_offset <= 5",
        **extra,
    )
    _dry(live, retention_sql(spec, dialect=live.adapter.dialect), sqlglot_warnings)


OWN_NAMES = ("offset_days", "period_index", "within_period_offset")


@pytest.mark.parametrize("kind", list(ADAPTERS))
@pytest.mark.parametrize("on_or_after", [False, True])
@pytest.mark.parametrize("used", ["", *OWN_NAMES])
def test_retention_on_a_table_with_our_column_names_dry_run(
    kind, used, on_or_after, live, sqlglot_warnings
):
    """A made-up relation that has all three names: it compiles while
    ``retained`` names none of them, and is refused as ambiguous for each."""
    _ready(kind, live)
    own = ", ".join(f"2 AS {name}" for name in OWN_NAMES)
    spec = RetentionSpec(
        table=f"(SELECT 'a' AS account, TIMESTAMP '2026-01-01 00:00:00' AS ts, {own}) AS p",
        entity="account",
        entity_time="ts",
        event_time="ts",
        period_days=7,
        n_periods=2,
        retained=f"{used} >= 0" if used else "account = 'a'",
        on_or_after=on_or_after,
    )
    sql = retention_sql(spec, dialect=live.adapter.dialect)
    if not used:
        _dry(live, sql, sqlglot_warnings)
        return
    with pytest.raises(AdapterError, match="(?i)ambiguous"):
        live.adapter.run(sql, dry_run=True)


def _funnel_form(live: Any, **extra: Any) -> dict[str, Any]:
    base = {
        "funnel_steps": [{"event": PROBE_EVENT}, {"event": PROBE_EVENT}],
        "funnel_window_days": 7,
    }
    base.update(extra)
    return live.form(**base)


def _funnel_chips(live: Any) -> dict[str, Any]:
    col = _text(live, 1)[0]
    chip = {"column": col, "type": "STRING", "op": "is_any_of", "value": "a, b"}
    return _funnel_form(live, funnel_steps=[
        {"event": PROBE_EVENT}, {"event": PROBE_EVENT, "filters": [chip]}, {"event": PROBE_EVENT},
    ])


FUNNEL_SHAPES: dict[str, Callable[[Any], dict[str, Any]]] = {
    "events": lambda live: _funnel_form(live),
    "chips": _funnel_chips,
    "sql_step": lambda live: _funnel_form(live, funnel_steps=[
        {"event": PROBE_EVENT}, {"mode": "sql", "sql": f"{live.mapping['event_time']} IS NOT NULL"},
    ]),
    "no_limit": lambda live: _funnel_form(live, funnel_no_limit=True),
    "custom_range": lambda live: _funnel_form(live, funnel_range={
        "range_mode": "custom", "custom_kind": "absolute",
        "start_date": "2026-11-01", "end_date": "2026-11-30",
    }),
    "previous_month": lambda live: _funnel_form(live, funnel_range={"range_mode": "previous", "range_unit": "month"}),
}


@pytest.mark.parametrize("kind", list(ADAPTERS))
@pytest.mark.parametrize("shape", list(FUNNEL_SHAPES))
def test_funnel_screen_shapes_dry_run(kind, shape, live, sqlglot_warnings):
    _ready(kind, live)
    _dry(live, funnel_sql_from_form(FUNNEL_SHAPES[shape](live)), sqlglot_warnings)


# ---------------------------------------------------------------- retention screen


def _retention_form(live: Any, **extra: Any) -> dict[str, Any]:
    base = {
        "retention_start": {"mode": "event", "event": PROBE_EVENT},
        "retention_return": {"mode": "event", "event": PROBE_EVENT},
        "retention_period_days": 7,
        "retention_n_periods": 8,
    }
    base.update(extra)
    if not live.mapping.get("event_column"):
        base["retention_start"] = {"mode": "any"}
        base["retention_return"] = {"mode": "any"}
    return live.form(**base)


def _retention_other_table(live: Any, **extra: Any) -> dict[str, Any]:
    """The mapped table read as another table: the screen's own source keys,
    no event-name column, SQL cards."""
    m = live.mapping
    source = {
        "mode": "table",
        "table": m["table"],
        "entity": m["entity"],
        "event_time": m["event_time"],
        "entry_time": "",
        "event_time_tz": m.get("event_time_tz") or "utc",
        "event_time_epoch": m.get("event_time_epoch") or "",
        "columns": m.get("columns") or [],
        "location": m["location"],
    }
    return live.form(
        retention_source=source,
        retention_start={"mode": "any"},
        retention_return={"mode": "sql", "sql": f"{m['event_time']} IS NOT NULL AND within_period_offset <= 5"},
        retention_period_days=35,
        retention_n_periods=6,
        retention_cohort_bucket="month",
        **extra,
    )


def _retention_chips(live: Any) -> dict[str, Any]:
    col = _text(live, 1)[0]
    chip = {"column": col, "type": "STRING", "op": "is_any_of", "value": "a, b"}
    return _retention_form(live, retention_start={"mode": "event", "event": PROBE_EVENT, "filters": [chip]})


RETENTION_SHAPES: dict[str, Callable[[Any], dict[str, Any]]] = {
    "events": lambda live: _retention_form(live),
    "chips": _retention_chips,
    "any_event": lambda live: _retention_form(
        live, retention_start={"mode": "any"}, retention_return={"mode": "any"}
    ),
    "sql_cards": lambda live: _retention_form(
        live,
        retention_start={"mode": "sql", "sql": f"{live.mapping['event_time']} IS NOT NULL"},
        retention_return={"mode": "sql", "sql": "within_period_offset <= 5 AND period_index >= 0"},
    ),
    "on_or_after": lambda live: _retention_form(live, retention_on_or_after=True),
    "daily_by_day": lambda live: _retention_form(
        live, retention_period_days=1, retention_n_periods=7, retention_cohort_bucket="day"
    ),
    "custom_range": lambda live: _retention_form(live, retention_range={
        "range_mode": "custom", "custom_kind": "absolute",
        "start_date": "2026-06-01", "end_date": "2026-11-30",
    }),
    "previous_month": lambda live: _retention_form(
        live, retention_range={"range_mode": "previous", "range_unit": "month"}
    ),
    "another_table": lambda live: _retention_other_table(live),
    "another_table_on_or_after": lambda live: _retention_other_table(live, retention_on_or_after=True),
}


@pytest.mark.parametrize("kind", list(ADAPTERS))
@pytest.mark.parametrize("shape", list(RETENTION_SHAPES))
def test_retention_screen_shapes_dry_run(kind, shape, live, sqlglot_warnings):
    _ready(kind, live)
    _dry(live, retention_sql_from_form(RETENTION_SHAPES[shape](live)), sqlglot_warnings)


# ---------------------------------------------------------------- managed


def _indexed_form(live: Any, col: str, now: datetime) -> dict[str, Any]:
    """A form whose registry says ``col`` is indexed, so the chart reads
    the index and the live tail (values relation and watermark are
    fragments; they reach the warehouse only through this statement)."""
    stamp = now.isoformat()
    form = live.form(
        breakdowns=[
            {
                "breakdown_column": col,
                "value_at": "event",
                "if_missing": "fill",
                "fill_from_event": "__charted__",
            }
        ],
        event_values=[PROBE_EVENT],
    )
    form["managed_tables"] = {
        "v": 1,
        "fp": managed.config_fingerprint(form),
        "columns": {
            col: {
                "expr": col,
                "label": col,
                "built_at": stamp,
                "refreshed_at": stamp,
                "last_used_at": stamp,
                "bookmark": stamp,
                "use_count": 1,
                "pinned": False,
                "overrides": {},
            }
        },
    }
    return form


def _attached_chart(live: Any, col: str, today: date) -> str:
    now = datetime(today.year, today.month, today.day, tzinfo=timezone.utc)
    form = _indexed_form(live, col, now)
    plan = managed.build_plan(form, None, now=now)
    assert [c.action for c in plan.columns] == ["attach"]
    return events_sql_from_form(form, managed=plan)


MANAGED_SHAPES: dict[str, Callable[[Any, dict[str, Any], str, date], str]] = {
    "ensure_table": lambda live, f, col, today: managed.ensure_table_sql(f),
    "backfill_select": lambda live, f, col, today: managed.backfill_select_sql(f, col, col),
    "backfill": lambda live, f, col, today: managed.backfill_sql(f, col, col),
    "backfill_names": lambda live, f, col, today: managed.backfill_sql(
        f, col, col, names=[PROBE_EVENT]
    ),
    "bookmarks": lambda live, f, col, today: managed.bookmarks_sql(f, col),
    "recovered_columns": lambda live, f, col, today: managed.recovered_columns_sql(f),
    "refresh": lambda live, f, col, today: managed.refresh_sql(
        f, col, col, bookmarks={PROBE_EVENT: today, None: today}, lookback_days=3
    ),
    "delete_column": lambda live, f, col, today: managed.delete_column_sql(f, col),
    "delete_column_names": lambda live, f, col, today: managed.delete_column_sql(
        f, col, names=[PROBE_EVENT]
    ),
    "density_probe": lambda live, f, col, today: managed.density_probe_sql(f, col, today=today),
    "drop_table": lambda live, f, col, today: managed.drop_table_sql(f),
    "attached_chart": lambda live, f, col, today: _attached_chart(live, col, today),
    "event_name_cache_census": lambda live, f, col, today: event_name_cache_census_sql(f),
    "event_name_cache_read": lambda live, f, col, today: event_name_cache_read_sql(f),
    "event_values_catalog": lambda live, f, col, today: event_values_sql({**f, "catalog": True}),
    "event_values_window": lambda live, f, col, today: event_values_sql(f),
}


@pytest.mark.parametrize("kind", list(ADAPTERS))
@pytest.mark.parametrize("shape", list(MANAGED_SHAPES))
def test_managed_shapes_dry_run(kind, shape, live, sqlglot_warnings):
    _ready(kind, live)
    (col,) = _text(live, 1)
    form = live.form()
    sql = MANAGED_SHAPES[shape](live, form, col, date.today())
    _dry(live, sql, sqlglot_warnings)


# ------------------------------------------------ the event-name cache's two shapes


@pytest.mark.parametrize("kind", list(ADAPTERS))
def test_one_event_name_cache_shape_is_always_legal(kind, live, sqlglot_warnings):
    """The cache is a materialized view or a table at one destination, and the
    app picks by trying one shape and falling back when the warehouse refuses
    it (`catalog_event_values` -> `create_then_read`). A dry run is validated
    against the object that is already there, so on a destination that holds
    one shape the other is refused for its type. What must hold is the property
    the fallback rests on: at least one shape estimates at zero billed bytes,
    and a refusal names the type rather than the SQL.

    This replaces two cases that dry-ran both shapes unconditionally. They
    passed on 2026-09-06 only because the destination did not exist yet; the
    first run after the app had built the cache reported the second shape's
    type refusal as a release-blocking failure.

    Mutation: accept `is_missing_relation` as a type refusal, and a destination
    that has vanished reads as a healthy fallback.
    """
    _ready(kind, live)
    form = live.form()
    legal, refusals = [], []
    for name, materialized in (("materialized_view", True), ("table", False)):
        sql = event_name_cache_rebuild_sql(form, materialized=materialized)
        try:
            _dry(live, sql, sqlglot_warnings)
        except AdapterError as exc:
            assert not is_missing_relation(exc), f"{name}: {exc}"
            message = str(exc).lower()
            assert "type" in message or "not allowed" in message, f"{name}: {exc}"
            refusals.append(name)
        else:
            legal.append(name)
    assert legal, f"the warehouse refused both cache shapes: {refusals}"


# ---------------------------------------------------------------- connection


@pytest.mark.parametrize("kind", list(ADAPTERS))
def test_select_one(kind, live):
    """The one statement that executes rather than dry-runs: a constant,
    so it reads no table and bills nothing."""
    _ready(kind, live)
    result = live.adapter.run("SELECT 1 AS n")
    assert result.rows[0]["n"] == 1


@pytest.mark.parametrize("typ", ["TIMESTAMP", "DATETIME"])
def test_a_filter_on_another_timestamp_column_dry_runs(typ, live, sqlglot_warnings):
    """A column other than the event time, over a literal row so the sandbox
    needs no such column: BigQuery refuses TIMESTAMP compared with DATETIME."""
    _ready("bigquery", live)
    value = "TIMESTAMPTZ '2026-05-18 15:00:00+00'" if typ == "TIMESTAMP" else "TIMESTAMP '2026-05-18 15:00:00'"
    form = {"kind": "bigquery", "event_time": "occurred_at",
            "filters": [{"column": "renewed_at", "type": typ, "op": "after",
                         "value": "2026-05-18", "value_time": "14:00"},
                        {"column": "renewed_at", "type": typ, "date_part": "day_of_week",
                         "op": "is", "value": "Monday"}]}
    sql = splice_placeholders(
        transpile(
            f"SELECT 1 AS n FROM (SELECT {value} AS renewed_at) WHERE {_filters_from_form(form)}",
            "bigquery",
        ),
        "bigquery",
    )
    _dry(live, sql, sqlglot_warnings)
