"""Turn the form into an EventsSpec. Identifiers only — no free SQL."""

from __future__ import annotations

import dataclasses
import json
import math
import re
from typing import Any, Callable

from datetime import date, datetime, timedelta, timezone

from factcat import (
    EVENT_MEASURES,
    PROPERTY_MEASURES,
    Breakdown,
    EventsSpec,
    FunnelSpec,
    RetentionSpec,
    events_sql,
    funnel_sql,
    retention_sql,
    shared_top_labels_sql,
)
from factcat.spec import BREAKDOWN_AT, MAX_WINDOW_DAYS, OTHER_LABEL
from factcat.warehouses import (
    AdapterError,
    CAP_SCAN_CAP,
    QueryResult,
    capabilities,
    is_missing_relation,
)
from factcat.warehouses.bigquery import DEFAULT_MAXIMUM_BYTES_BILLED
from factcat.warehouses.snowflake import _ident_key as sf_ident_key
from factcat.warehouses.snowflake import passphrase_from_env
from factcat._emit import transpile
from factcat.retention import derived_names_used
from factcat.dialects import (
    as_text,
    create_or_replace_relation,
    json_value_sql,
    splice_placeholders,
)
from factcat_app.config import DEFAULTS, WAREHOUSE_KINDS, entity_words, with_article
import sqlglot
from sqlglot import exp
from .filters import (
    EXACT_STRING_OPS,
    FILTER_FAMILY_OPS,
    FILTER_INTEGER_TYPES,
    FILTER_OP_META,
    FILTER_TYPE_FAMILY,
    LIKE_OPS,
    MONTHS,
    WEEKDAYS,
    date_part,
    explain_copy,
)
from .sql_display import SQL_MARK, apply_sql_keyword_case

_TABLE = re.compile(r"^[A-Za-z0-9_-]+(\.[A-Za-z0-9_]+)+$")
_COLUMN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_JSON_KEY = re.compile(
    r"^[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*$"
)
_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ISO_TIME = re.compile(r"^\d{2}:\d{2}(?::\d{2})?$")
_GRAINS = ("day", "week", "month", "hour", "day_of_week", "hour_of_day")
_CHRONO_GRAINS = frozenset({"day", "week", "month", "hour"})
_CYCLIC_GRAINS = frozenset({"day_of_week", "hour_of_day"})
_RANGE_COUPLED = frozenset({"day", "week", "month"})
_GRAIN_RANK = {"day": 0, "week": 1, "month": 2, "quarter": 3, "year": 4}
_UNITS = frozenset({"day", "week", "month", "quarter", "year", "hour"})
_MODES = frozenset({"last", "this", "previous", "custom"})
_LAST_N = frozenset({"7", "30", "90", "365"})
# Last-N defaults when the saved window unit does not match the chart grain.
_DEFAULT_LAST = {
    "day": 30,
    "week": 8,
    "month": 6,
    "hour": 30,
    "day_of_week": 8,
    "hour_of_day": 14,
}
_RANGE_WINDOW = {
    "hour": "day",
    "day_of_week": "week",
    "hour_of_day": "day",
}
EVENT_VALUE_LIMIT = 1000
# Crash fuse, not a display cap. Slice-and-dice (grain × property)
# is routinely tens of thousands of rows; grouping by a near-unique
# key is when you hit seven figures. No product max: a report can
# double the LIMIT until the result fits or the process/tab dies.
DEFAULT_QUERY_ROW_LIMIT = 1_000_000
# Catalog DISTINCT default window. 0 in the form is all-time. The catalog
# job does not use the report scan cap; lookback is the cost control.
CATALOG_LOOKBACK_DAYS = 90
EVENT_NAME_CACHE_TABLE = "fc_event_names"
# Materialized-view auto-refresh cadence (BigQuery). Daily: a census is
# read a few times a day, and each refresh over a replace-daily base is
# a full recompute. Never the 30-minute warehouse default.
EVENT_NAME_CACHE_REFRESH_MINUTES = 1440
EVENT_NAME_CACHE_VERSION = 2


def _ident_table(value: str, label: str) -> str:
    value = (value or "").strip()
    if not _TABLE.match(value):
        raise ValueError(
            f"{label} must be dataset.table, project.dataset.table, "
            "or database.schema.table"
        )
    # DuckDB-quoted so sqlglot can parse hyphenated GCP project ids, then
    # emit BigQuery backticks. Unquoted my-proj.ds.t is subtraction.
    return ".".join(f'"{part}"' for part in value.split("."))


def _ident_column(value: str, label: str) -> str:
    value = (value or "").strip()
    if not _COLUMN.match(value):
        raise ValueError(f"{label} must be a column name")
    return value


def _sql_string(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _lookback_days(form: dict[str, Any]) -> int:
    raw_lookback = form.get("lookback_days", 30)
    if raw_lookback in (None, ""):
        raw_lookback = 30
    try:
        lookback = int(raw_lookback)
    except (TypeError, ValueError) as exc:
        raise ValueError("lookback_days must be an integer") from exc
    if lookback < 1 or lookback > 3650:
        raise ValueError("lookback_days must be between 1 and 3650")
    return lookback


def _iso_date(value: str, label: str) -> str:
    value = (value or "").strip()
    if re.fullmatch(r"\d{4}-\d{2}$", value):
        value = value + "-01"
    if not _ISO_DATE.match(value):
        raise ValueError(f"{label} must be YYYY-MM-DD")
    return value


def _week_start(form: dict[str, Any]) -> str:
    raw = str(form.get("week_start") or "monday").strip().lower()
    if raw not in {"monday", "sunday"}:
        raise ValueError("week_start must be monday or sunday")
    return raw


REPORTING_TIMEZONES = (
    "UTC",
    "Europe/London",
    "Europe/Berlin",
    "Europe/Paris",
    "Europe/Amsterdam",
    "America/New_York",
    "America/Chicago",
    "America/Denver",
    "America/Los_Angeles",
    "America/Sao_Paulo",
    "Asia/Dubai",
    "Asia/Singapore",
    "Asia/Tokyo",
    "Australia/Sydney",
    "Pacific/Auckland",
)


def _reporting_timezone(form: dict[str, Any]) -> str:
    raw = str(form.get("reporting_timezone") or "UTC").strip() or "UTC"
    if raw not in REPORTING_TIMEZONES:
        raise ValueError("reporting_timezone must be an IANA name from Preferences")
    return raw


_EPOCH = {
    "seconds": "unix_s",
    "s": "unix_s",
    "unix_s": "unix_s",
    "milliseconds": "unix_ms",
    "ms": "unix_ms",
    "unix_ms": "unix_ms",
    "microseconds": "unix_us",
    "us": "unix_us",
    "unix_us": "unix_us",
}
# Median |n| thresholds. 2026 is ~1.8e9 s, ~1.8e12 ms, ~1.8e15 µs.
_EPOCH_MS = 1e11
_EPOCH_US = 1e14
_EPOCH_SAMPLE = 1000


def classify_unix_epoch(values: list[Any]) -> str:
    """Seconds / milliseconds / microseconds from sample magnitudes."""
    nums: list[float] = []
    for raw in values:
        if raw is None or raw is True or raw is False:
            continue
        try:
            nums.append(abs(float(raw)))
        except (TypeError, ValueError):
            continue
    if not nums:
        return "seconds"
    nums.sort()
    mid = nums[len(nums) // 2]
    if mid >= _EPOCH_US:
        return "microseconds"
    if mid >= _EPOCH_MS:
        return "milliseconds"
    return "seconds"


def _setup_columns(form: dict[str, Any]) -> list[Any]:
    """Setup's saved column list. A report page does not post it."""
    from factcat_app.config import load as load_cfg

    cols = form.get("columns")
    if not isinstance(cols, list) or not cols:
        cols = load_cfg().get("columns") or []
    return cols


def _event_time_is_unix(form: dict[str, Any]) -> bool:
    from factcat_app.catalog import type_sets

    name = str(form.get("event_time") or "").strip()
    if not name:
        return False
    typ = ""
    for col in _setup_columns(form):
        if str(col.get("name") or "") == name:
            typ = str(col.get("type") or "").upper()
            break
    if not typ:
        return False
    if "(" in typ:
        typ = typ.split("(", 1)[0].strip()
    return typ in type_sets(form_kind(form))["event_time_unix"]


def infer_epoch_sql(form: dict[str, Any]) -> str:
    table = qualified_table(form)
    event_time = _ident_column(str(form.get("event_time") or ""), "event_time")
    sql = (
        f"SELECT {event_time} AS fc_n FROM {table} "
        f"WHERE {event_time} IS NOT NULL LIMIT {_EPOCH_SAMPLE}"
    )
    dialect = form_kind(form)
    return splice_placeholders(transpile(sql, dialect), dialect)


def infer_epoch_from_form(form: dict[str, Any]) -> str:
    """Sample the timestamp column and classify the Unix unit. Catalog-like job."""
    from factcat.warehouses import connect

    if not _event_time_is_unix(form):
        return ""
    existing = str(form.get("event_time_epoch") or "").strip().lower()
    if existing in _EPOCH:
        return {
            "unix_s": "seconds",
            "unix_ms": "milliseconds",
            "unix_us": "microseconds",
        }.get(_EPOCH[existing], existing)
    conn = connection_from_form(form, apply_scan_cap=False)
    warehouse = connect(form_kind(form), **conn)
    result = warehouse.run(infer_epoch_sql(form))
    values = [row.get("fc_n") for row in (result.rows or [])]
    return classify_unix_epoch(values)


def ensure_epoch(form: dict[str, Any]) -> dict[str, Any]:
    """Carry the recorded ``event_time_epoch`` when the mapped timestamp is a
    Unix integer, and refuse when there is none.

    The unit is inferred once, in Setup (``/api/infer_epoch``), where the
    answer is shown and saved. Guessing here was silent, persisted, and wrong
    for every millisecond column whose sample failed; compiling is never a
    warehouse round-trip.
    """
    if not _event_time_is_unix(form):
        return form
    raw = str(form.get("event_time_epoch") or "").strip().lower()
    if raw in _EPOCH:
        return form
    from factcat_app.config import load as load_cfg

    stored = str(load_cfg().get("event_time_epoch") or "").strip().lower()
    if stored in _EPOCH:
        return {**form, "event_time_epoch": stored}
    name = str(form.get("event_time") or "").strip()
    raise ValueError(
        f"Timestamp column {name} is a Unix epoch but its unit is not set. "
        "Open Setup, which samples the column once and saves the unit."
    )


def _event_time_kind(form: dict[str, Any]) -> str:
    epoch = str(form.get("event_time_epoch") or "").strip().lower()
    if epoch:
        mapped = _EPOCH.get(epoch)
        if mapped is None:
            raise ValueError(
                "event_time_epoch must be seconds, milliseconds, or microseconds"
            )
        return mapped
    raw = str(form.get("event_time_tz") or "utc").strip()
    lowered = raw.lower()
    if lowered in {"utc", "reporting", "instant"}:
        return lowered
    for tz in REPORTING_TIMEZONES:
        if tz.lower() == lowered:
            return tz
    raise ValueError(
        "event_time_tz must be utc, reporting, instant, or an IANA name from Setup"
    )


def _range_unit(form: dict[str, Any], default: str = "day") -> str:
    raw = str(form.get("range_unit") or default).strip().lower()
    if raw not in _UNITS:
        raise ValueError(
            "range_unit must be day, week, month, quarter, year, or hour"
        )
    return raw


def _range_n(form: dict[str, Any]) -> int:
    raw = form.get("range_n", 30)
    if raw in (None, ""):
        raw = 30
    try:
        n = int(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError("range_n must be an integer") from exc
    if n < 1 or n > 3650:
        raise ValueError("range_n must be between 1 and 3650")
    return n


def _rel_n(form: dict[str, Any], key: str, default: int) -> int:
    raw = form.get(key, default)
    if raw in (None, ""):
        raw = default
    try:
        n = int(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{key} must be an integer") from exc
    if n < 0 or n > 3650:
        raise ValueError(f"{key} must be between 0 and 3650")
    return n


def _grain(form: dict[str, Any]) -> str:
    raw = str(form.get("grain") or "day").strip().lower()
    if raw not in _GRAINS:
        raise ValueError(
            "grain must be day, week, month, hour, day_of_week, or hour_of_day"
        )
    return raw


def _window_grain(grain: str) -> str:
    """Calendar unit used to bound the query. Cyclic grains use a date filter."""
    return _RANGE_WINDOW.get(grain, grain)


def _include_current(
    form: dict[str, Any], grain: str, unit: str | None = None
) -> bool:
    """Last-N: include the in-progress *window* (today / this month / …).

    Unset defaults follow the effective window unit, not a mismatched form
    unit: day and hour include the current period; week / month / quarter /
    year are complete. Cyclic grains still honour this — it is the filter
    window, not a trailing bar. Not a library period enum.
    """
    raw = form.get("include_current")
    if raw is not None and raw != "":
        return raw in (True, "true", "on", "1", 1)
    if "exclude_current" in form:
        return form.get("exclude_current") not in (True, "true", "on", "1", 1)
    effective = (unit or str(form.get("range_unit") or "")).strip().lower()
    if effective in {"day", "hour"}:
        return True
    if effective in {"week", "month", "quarter", "year"}:
        return False
    return grain in {"day", "hour", "hour_of_day"}


def _exclude_current(form: dict[str, Any], unit: str | None = None) -> bool:
    """Last-N complete periods. Inverse of ``_include_current``."""
    grain = str(form.get("grain") or "day").strip().lower()
    if grain not in _GRAINS:
        grain = "day"
    return not _include_current(form, grain, unit)


def _grain_start(d: date, grain: str, week_start: str) -> date:
    snap = grain if grain in {"day", "week", "month"} else "day"
    if snap == "day":
        return d
    if snap == "month":
        return d.replace(day=1)
    weekday = d.weekday()
    delta = (weekday + 1) % 7 if week_start == "sunday" else weekday
    return d - timedelta(days=delta)


def _grain_next(d: date, grain: str, week_start: str) -> date:
    snap = grain if grain in {"day", "week", "month"} else "day"
    start = _grain_start(d, snap, week_start)
    if snap == "day":
        return start + timedelta(days=1)
    if snap == "week":
        return start + timedelta(days=7)
    month = 1 if start.month == 12 else start.month + 1
    year = start.year + 1 if start.month == 12 else start.year
    return date(year, month, 1)


def _parse_bucket(value: Any) -> date | None:
    raw = str(value or "")
    match = _ISO_DATE.match(raw[:10]) if raw else None
    if not match:
        return None
    return date.fromisoformat(match.group(0))


def form_kind(form: dict[str, Any]) -> str:
    raw = str(form.get("kind") or "bigquery").strip().lower() or "bigquery"
    if raw not in WAREHOUSE_KINDS:
        raise ValueError("kind must be " + ", ".join(WAREHOUSE_KINDS))
    return raw


def _today_sql(form: dict[str, Any]) -> str:
    return _ps("current_date", "day", form, 0)


def _as_event_time(date_sql: str, form: dict[str, Any]) -> str:
    """Bound an event_time column with a DATE (midnight) or a wall-clock TIMESTAMP
    in the reporting zone, in the column's type."""
    tz = _reporting_timezone(form)
    kind = _event_time_kind(form)
    return f"factcat_ts_at_date({date_sql}, {_sql_string(tz)}, '{kind}')"


def _event_time_lhs(event_time: str, form: dict[str, Any]) -> str:
    """Canonical instant for SELECT ``fc_event_ts`` and extract filters.

    DATETIME stored as UTC CASTs to TIMESTAMP here. Window compares use
    ``_window_time_lhs`` so they do not wrap the column. sqlglot rewrites
    a raw CAST to DATETIME; ``factcat_as_instant`` is spliced after
    transpile.
    """
    kind = _event_time_kind(form)
    if kind == "reporting":
        return event_time
    if kind.startswith("unix_") or "/" in kind or kind == "instant":
        return f"factcat_as_instant({event_time}, '{kind}')"
    return f"factcat_as_instant({event_time})"


def _window_time_lhs(event_time: str, form: dict[str, Any]) -> str:
    """Time-window filter LHS. Isolate the column so the warehouse can prune.

    Unix epochs are integers, so they still wrap. CAST on DATETIME or
    TIMESTAMP is not required for the compare and defeats BigQuery
    partition pruning and Snowflake micro-partition pruning. Unpartitioned
    tables get the same SQL; pruning is a benefit when the column is the
    partition (or clustering) key, not a requirement.
    """
    kind = _event_time_kind(form)
    if kind.startswith("unix_"):
        return f"factcat_as_instant({event_time}, '{kind}')"
    return event_time


def _instant_kind(kind: str) -> str:
    """The time kind of a value ``_event_time_lhs`` has already converted."""
    return "reporting" if kind == "reporting" else "instant"


def _ps(
    expr: str, unit: str, form: dict[str, Any], n: int, kind: str | None = None
) -> str:
    """``kind`` overrides the column's own time kind. None means "use the
    column's"; an empty string is a caller error, not a fallback."""
    return (
        f"factcat_period_start_shifted({expr}, '{unit}', "
        f"'{_week_start(form)}', {n}, "
        f"{_sql_string(_reporting_timezone(form))}, "
        f"'{_event_time_kind(form) if kind is None else kind}')"
    )


def _normalize_range(
    form: dict[str, Any],
) -> tuple[str, str, int]:
    grain = str(form.get("grain") or "day").strip().lower()
    if grain not in _GRAINS:
        grain = "day"
    window = _window_grain(grain)
    mode = str(form.get("range_mode") or "").strip().lower()
    if mode not in _MODES:
        preset = str(form.get("range_preset") or "").strip()
        if preset in _LAST_N:
            mode, unit, n = "last", "day", int(preset)
        elif preset == "this_week":
            mode, unit, n = "this", "week", 1
        elif preset == "this_month":
            mode, unit, n = "this", "month", 1
        elif preset == "custom":
            mode, unit, n = "custom", "day", 1
        else:
            mode, unit, n = "last", "day", _lookback_days(form)
    else:
        unit = _range_unit(form, default=window)
        n = _range_n(form) if mode == "last" else 1
    if mode == "custom":
        kind = str(form.get("custom_kind") or "absolute").strip().lower()
        if kind == "relative":
            unit = _range_unit(form, default=window)
            if grain in _RANGE_COUPLED:
                unit = grain
            elif unit not in {"day", "week", "month", "quarter", "year"}:
                unit = window if window in _UNITS else "day"
            return mode, unit, 1
        snap = grain if grain in _RANGE_COUPLED else window
        if snap not in {"day", "week", "month"}:
            snap = "day"
        return mode, snap, 1
    if mode == "last":
        if unit == "hour":
            if grain != "hour":
                unit, n = window, _DEFAULT_LAST[grain]
            return mode, unit, n
        if grain in _RANGE_COUPLED and unit != grain:
            n = _DEFAULT_LAST[grain]
            return mode, grain, n
        if grain not in _RANGE_COUPLED and unit not in {"day", "week", "month", "quarter", "year"}:
            unit, n = window, _DEFAULT_LAST[grain]
        return mode, unit, n
    # this / previous: window may be coarser than the chart grain
    # (this week, daily bars). A finer window than the grain is the
    # partial-bucket trap — bump it up. Cyclic / hour windows are dates.
    rank_grain = window if grain not in _RANGE_COUPLED else grain
    if _GRAIN_RANK.get(unit, -1) < _GRAIN_RANK.get(rank_grain, 0):
        unit = rank_grain
    return mode, unit, 1


def _window_bounds(
    form: dict[str, Any],
) -> tuple[tuple[str, Any], tuple[str, Any] | None]:
    """The chart window as abstract boundaries: (start, end-exclusive).

    Each is ``("period", (unit, shift))`` - the start of today's ``unit``
    shifted ``shift`` units - ``("day", date)``, ``("hours_ago", n)`` or
    ``("hour_start", n)``, the start of the hour ``n`` hours back; the end is
    ``None`` when the window runs to now. An earlier window's hours are
    ``(n, back)``, as ``_elapsed_hours`` reads them. The SQL recipes and the
    calendar dates both evaluate these.

    A form from ``earlier_form`` answers with the window it is compared to.
    """
    if form.get(_WINDOW_KEY) == _EARLIER:
        return _compare_bounds(form)
    return _chart_bounds(form)


def _chart_bounds(
    form: dict[str, Any],
) -> tuple[tuple[str, Any], tuple[str, Any] | None]:
    mode, unit, n = _normalize_range(form)
    if mode == "custom":
        kind = str(form.get("custom_kind") or "absolute").strip().lower()
        if kind == "relative":
            start_n = _rel_n(form, "rel_start_n", 12)
            end_n = _rel_n(form, "rel_end_n", 0)
            if start_n < end_n:
                raise ValueError("relative from must be at least as far back as to")
            start = ("period", (unit, -start_n))
            if end_n > 0:
                return start, ("period", (unit, -(end_n - 1)))
            return start, None
        start_d = date.fromisoformat(
            _iso_date(str(form.get("start_date") or ""), "start_date")
        )
        end_d = date.fromisoformat(
            _iso_date(str(form.get("end_date") or ""), "end_date")
        )
        if start_d > end_d:
            raise ValueError("start_date must be on or before end_date")
        week_start = _week_start(form)
        return (
            ("day", _grain_start(start_d, unit, week_start)),
            ("day", _grain_next(end_d, unit, week_start)),
        )
    if mode == "this":
        return ("period", (unit, 0)), None
    if mode == "previous":
        return ("period", (unit, -1)), ("period", (unit, 0))
    if unit == "hour":
        end = ("hour_start", 0) if _exclude_current(form, unit) else None
        return ("hour_start", n), end
    if unit == "day":
        end = ("period", ("day", 0)) if _exclude_current(form, unit) else None
        return ("period", ("day", -n)), end
    if _exclude_current(form, unit):
        return ("period", (unit, -n)), ("period", (unit, 0))
    return ("period", (unit, -(n - 1))), None


COMPARE_MODES = ("", "previous", "offset")
COMPARE_UNITS = ("day", "week", "month", "quarter", "year")
_WINDOW_KEY = "fc_window"
# A tuple, which no posted JSON form can carry.
_EARLIER = ("earlier",)
_DAYS_IN = {"day": 1, "week": 7}
_MONTHS_IN = {"month": 1, "quarter": 3, "year": 12}


def compare_mode(form: dict[str, Any]) -> str:
    """``""`` (no comparison), ``"previous"`` or ``"offset"``."""
    raw = str(form.get("compare") or "").strip().lower()
    if raw not in COMPARE_MODES:
        raise ValueError('Compare must be "previous", "offset" or empty.')
    return raw


def _compare_offset(form: dict[str, Any]) -> tuple[int, str]:
    unit = str(form.get("compare_unit") or "").strip().lower()
    if unit not in COMPARE_UNITS:
        raise ValueError("Compare unit must be day, week, month, quarter or year.")
    raw = form.get("compare_n")
    try:
        if isinstance(raw, (bool, float)):
            raise ValueError
        n = int(str(raw).strip())
    except (TypeError, ValueError) as exc:
        raise ValueError("Compare count must be a whole number.") from exc
    if not 1 <= n <= 3650:
        raise ValueError("Compare count must be between 1 and 3650.")
    return n, unit


def earlier_form(form: dict[str, Any]) -> dict[str, Any]:
    """The form whose window is the one ``form`` is compared with.

    Everything that reads ``_window_bounds`` follows it there: the time
    clauses, the breakdown anchors, the Active look-back, the grid.
    """
    return {**form, _WINDOW_KEY: _EARLIER}


COMPARE_RANGE_REASON = "The earlier period falls outside the dates a chart can show."


def _days_back(d: date, days: int) -> date:
    try:
        return d - timedelta(days=days)
    except OverflowError:
        raise ValueError(COMPARE_RANGE_REASON) from None


def _months_back(first: date, months: int) -> date:
    """A month's first day, moved back by whole months."""
    try:
        return _period_start_shifted(first, "month", "", -months)
    except ValueError:
        raise ValueError(COMPARE_RANGE_REASON) from None


def _offset_in(n: int, unit: str, into: str) -> int | None:
    """``n`` units as a whole count of ``into``, or None when it is not one."""
    for sizes in (_DAYS_IN, _MONTHS_IN):
        if unit in sizes and into in sizes:
            whole, rest = divmod(n * sizes[unit], sizes[into])
            return None if rest else whole
    return None


def _closed_bounds(form: dict[str, Any]) -> tuple[tuple[str, Any], tuple[str, Any]]:
    """The chart's own window with an open end closed after the current unit."""
    start, end = _chart_bounds(form)
    if end is None:
        end = ("period", (start[1][0], 1)) if start[0] == "period" else ("hours_ago", 0)
    return start, end


def _window_counted_in(form: dict[str, Any]) -> str:
    """The unit the chart's window is counted in: a calendar unit or ``hour``."""
    start, _end = _chart_bounds(form)
    if start[0] == "period":
        return start[1][0]
    return _normalize_range(form)[1] if start[0] == "day" else "hour"


def year_earlier_offset(form: dict[str, Any]) -> tuple[int, str]:
    """The offset "a year earlier" means for this window, as (count, unit).

    Whole weeks for a window counted in days, weeks or hours, so weekdays
    line up; calendar units for one counted in months, quarters or years.
    """
    unit = _window_counted_in(form)
    if unit in _MONTHS_IN:
        return 12 // _MONTHS_IN[unit], unit
    return 52, "week"


def _compare_bounds(
    form: dict[str, Any],
) -> tuple[tuple[str, Any], tuple[str, Any]]:
    """The earlier window, as ``_window_bounds`` spells one. Always closed."""
    mode = compare_mode(form)
    if not mode:
        raise ValueError("This chart has no comparison.")
    start, end = _closed_bounds(form)
    counted = _window_counted_in(form)
    if mode == "previous":
        if start[0] == "period":
            unit, first = start[1]
            return ("period", (unit, 2 * first - end[1][1])), start
        if start[0] == "day":
            first, stop = start[1], end[1]
            if counted == "month":
                months = (stop.year - first.year) * 12 + stop.month - first.month
                return ("day", _months_back(first, months)), start
            return ("day", _days_back(first, (stop - first).days)), start
        return _hours_earlier(start, end, start[1])
    n, unit = _compare_offset(form)
    refused = ValueError(
        f"A range counted in {counted}s cannot be compared "
        f"{n} {unit}{'' if n == 1 else 's'} back."
    )
    if start[0] == "period":
        back = _offset_in(n, unit, counted)
        if back is None:
            raise refused
        return (
            ("period", (counted, start[1][1] - back)),
            ("period", (counted, end[1][1] - back)),
        )
    if start[0] == "day":
        if unit in _DAYS_IN:
            days = n * _DAYS_IN[unit]
            return ("day", _days_back(start[1], days)), ("day", _days_back(end[1], days))
        # Only whole months move by months: days would pair with other dates.
        if counted != "month":
            raise refused
        months = n * _MONTHS_IN[unit]
        return ("day", _months_back(start[1], months)), ("day", _months_back(end[1], months))
    if unit not in _DAYS_IN:
        raise refused
    return _hours_earlier(start, end, 24 * n * _DAYS_IN[unit])


def _hours_earlier(
    start: tuple[str, Any], end: tuple[str, Any], hours: int
) -> tuple[tuple[str, Any], tuple[str, Any]]:
    """Both ends back by ``hours`` on the reporting zone's clock, so each hour
    pairs with the same clock hour even when a clock change lies between them."""
    return (start[0], (start[1], hours)), (end[0], (end[1], hours))


def _clock_shows(hour: datetime, zone: Any) -> int:
    """How often the clock shows this hour: 0 or 2 where the clocks change."""
    first, second = (hour.replace(tzinfo=zone, fold=f).utcoffset() for f in (0, 1))
    return 1 if first == second else 2 if first > second else 0


def _elapsed_hours(payload: int | tuple[int, int], now: datetime) -> int:
    """An hour bound's payload as elapsed hours before ``now``.

    ``(n, back)`` is ``n`` elapsed hours, then ``back`` hours by the clock.
    """
    if isinstance(payload, int):
        return payload
    n, back = payload
    zone, utc = now.tzinfo, now.astimezone(timezone.utc)
    try:
        at = (utc - timedelta(hours=n)).astimezone(zone)
        then = at.replace(tzinfo=None) - timedelta(hours=back)
        # The same pass of an hour that both days repeat.
        fold = at.fold if _clock_shows(then, zone) else 0
        gone = utc - then.replace(tzinfo=zone, fold=fold).astimezone(timezone.utc)
    except OverflowError:
        raise ValueError(COMPARE_RANGE_REASON) from None
    return round(gone / timedelta(hours=1))


def _bound_recipe(bound: tuple[str, Any], form: dict[str, Any]) -> tuple[str, Any]:
    kind, payload = bound
    if kind == "period":
        unit, shift = payload
        return ("date", _ps("current_date", unit, form, shift))
    if kind == "day":
        return ("date", "DATE " + _sql_string(payload.isoformat()))
    if isinstance(payload, tuple):
        payload = _elapsed_hours(payload, _now_in_zone(form))
    return kind, payload


def _window_recipes(
    form: dict[str, Any],
) -> tuple[tuple[str, Any], tuple[str, Any] | None]:
    """``_window_bounds`` as SQL recipes: (start, end-exclusive).

    Each recipe is ``("date", date_sql)``, ``("hours_ago", n)``, or
    ``("hour_start", n)``; the end is ``None`` when the window runs to
    now. The window WHERE clauses and the breakdown anchor expressions both
    render from these, so they cannot drift.
    """
    start, end = _window_bounds(form)
    return _bound_recipe(start, form), (
        None if end is None else _bound_recipe(end, form)
    )


def _period_start_shifted(d: date, unit: str, week_start: str, shift: int) -> date:
    """``factcat_period_start_shifted`` on a calendar date."""
    if unit == "day":
        return d + timedelta(days=shift)
    if unit == "week":
        return _grain_start(d, "week", week_start) + timedelta(days=7 * shift)
    size = {"month": 1, "quarter": 3, "year": 12}[unit]
    months = d.year * 12 + d.month - 1
    months = months - months % size + shift * size
    return date(months // 12, months % 12 + 1, 1)


def window_days(
    form: dict[str, Any], now: datetime | None = None
) -> tuple[date, date | None]:
    """The window's first and last day in the reporting time zone, inclusive.

    The last day is ``None`` when the window runs to now. ``now`` defaults
    to the reporting zone's clock.
    """
    if now is None:
        now = _now_in_zone(form)
    first, stop = _window_instants(form, now)
    if isinstance(first, datetime):
        first = first.date()
    if stop is None:
        return first, None
    if isinstance(stop, datetime):
        return first, (stop - timedelta(microseconds=1)).date()
    return first, stop - timedelta(days=1)


def _window_instants(
    form: dict[str, Any], now: datetime
) -> tuple[datetime | date, datetime | date | None]:
    """``_window_bounds`` evaluated at ``now``: (start, end-exclusive).

    A date is the start of that day in the reporting zone; a datetime is
    zone-aware; the end is ``None`` when the window runs to now.
    """
    today = now.date()
    week_start = _week_start(form)

    def instant(bound: tuple[str, Any]) -> datetime | date:
        kind, payload = bound
        if kind == "period":
            unit, shift = payload
            return _period_start_shifted(today, unit, week_start, shift)
        if kind == "day":
            return payload
        # Through UTC, so an hour across a clock change is an elapsed hour.
        back = now.astimezone(timezone.utc) - timedelta(hours=_elapsed_hours(payload, now))
        back = back.astimezone(now.tzinfo)
        if kind == "hours_ago":
            return back
        return back.replace(minute=0, second=0, microsecond=0)

    start, end = _window_bounds(form)
    return instant(start), (None if end is None else instant(end))


def _window_rhs(recipe: tuple[str, Any], form: dict[str, Any]) -> str:
    """A recipe in the event_time column's own type (prune-friendly)."""
    kind, payload = recipe
    if kind == "date":
        return _as_event_time(payload, form)
    tz = _sql_string(_reporting_timezone(form))
    tk = _event_time_kind(form)
    if kind == "hours_ago":
        return f"factcat_hours_ago({payload}, {tz}, '{tk}')"
    return f"factcat_current_hour_start({tz}, '{tk}', {payload})"


def _anchor_rhs(recipe: tuple[str, Any], form: dict[str, Any]) -> str:
    """A recipe as an instant comparable with the spec's ``event_time``.

    Breakdown anchor bounds compare against the canonical instant
    (``_event_time_lhs``), not the raw window column, so the boundary is
    rendered in the instant type — ``reporting`` columns stay naive.
    """
    tz = _sql_string(_reporting_timezone(form))
    tk = "reporting" if _event_time_kind(form) == "reporting" else "instant"
    kind, payload = recipe
    if kind == "date":
        return f"factcat_ts_at_date({payload}, {tz}, '{tk}')"
    if kind == "hours_ago":
        return f"factcat_hours_ago({payload}, {tz}, '{tk}')"
    return f"factcat_current_hour_start({tz}, '{tk}', {payload})"


def _time_clauses(
    form: dict[str, Any], event_time: str, *, lookback_days: int = 0
) -> list[str]:
    """Sugar on event_time. Window unit is the range filter, not always the grain.

    ``lookback_days`` widens the start earlier by that many days: a rolling
    active-users value needs the days before the first one it reports.
    """
    lhs = _window_time_lhs(event_time, form)
    start, end = _window_recipes(form)
    if lookback_days:
        if start[0] != "date":
            raise ValueError(active_grain_reason(form))
        start = ("date", f"factcat_date_shift({start[1]}, {-lookback_days})")
    clauses = [f"{lhs} >= {_window_rhs(start, form)}"]
    if end is not None:
        clauses.append(f"{lhs} < {_window_rhs(end, form)}")
    return clauses


def _now_in_zone(form: dict[str, Any]) -> datetime:
    tz = _reporting_timezone(form)
    if tz == "UTC":
        return datetime.now(timezone.utc)
    from zoneinfo import ZoneInfo

    return datetime.now(ZoneInfo(tz))


def _parse_hour_bucket(value: Any) -> datetime | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    raw = raw.replace("T", " ").replace("Z", "+00:00")
    for fmt, n in (("%Y-%m-%d %H:%M:%S", 19), ("%Y-%m-%d %H:%M", 16)):
        try:
            return datetime.strptime(raw[:n], fmt)
        except ValueError:
            continue
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if parsed.tzinfo is not None:
        return parsed.replace(tzinfo=None)
    return parsed


def cut_periods(
    form: dict[str, Any], now: datetime, grain: str | None = None
) -> dict[str, tuple[date, date]]:
    """The past periods the range covers only part of, as start -> (first, last day covered).

    A week or month the range starts or ends inside covers fewer days than a
    full period. The current period is left out: it is still collecting,
    and is marked "through today" instead.
    """
    grain = grain or _grain(form)
    if grain not in ("week", "month"):
        return {}
    week_start = _week_start(form)
    first, last = window_days(form, now)
    today = now.date()
    stop = today if last is None else min(last, today)
    out: dict[str, tuple[date, date]] = {}
    for key in _period_grid(form, grain, now):
        if not isinstance(key, date):
            continue
        end = _grain_next(key, grain, week_start) - timedelta(days=1)
        if key <= today <= end and (last is None or last >= today):
            continue
        covered = (max(key, first), min(end, stop))
        if covered != (key, end):
            out[key.isoformat()] = covered
    return out


def annotate_incomplete(
    rows: list[dict[str, Any]],
    form: dict[str, Any],
    *,
    today: date | None = None,
    now: datetime | None = None,
    grain: str | None = None,
    counts: bool = False,
) -> list[dict[str, Any]]:
    """Mark the current grain when the window includes it, and a past period
    the range cuts short (``cut_periods``).

    A count is partial at either end. An Active point is read on its as-of
    day with a look-back reaching before the range, so a period the range
    starts inside is complete; only one ending before its last day is partial.
    ``counts`` says every row is a count whatever the chart's measures (the
    event volume panel).

    ``grain`` buckets the rows at another grain than the form's over the
    form's own range (the event volume panel's day or hour under a cyclic chart).
    """
    form_grain = str(form.get("grain") or "day").strip().lower()
    if form_grain not in _GRAINS:
        form_grain = "day"
    if grain is None:
        grain = form_grain
    if grain in _CYCLIC_GRAINS:
        return [dict(row, incomplete=False) for row in rows]
    if now is None:
        now = _now_in_zone(form)
    if today is None:
        today = now.date()
    mode, unit, _n = _normalize_range(form)
    hide_current = mode == "previous" or (
        mode == "last" and not _include_current(form, form_grain, unit)
    )
    out: list[dict[str, Any]] = []
    if grain == "hour":
        current = now.replace(minute=0, second=0, microsecond=0, tzinfo=None)
        for row in rows:
            bucket = _parse_hour_bucket(row.get("bucket"))
            item = dict(row)
            marked = False
            if bucket is not None and not hide_current:
                b = bucket.replace(minute=0, second=0, microsecond=0, tzinfo=None)
                marked = b == current.replace(tzinfo=None) or (
                    b.year,
                    b.month,
                    b.day,
                    b.hour,
                ) == (current.year, current.month, current.day, current.hour)
            item["incomplete"] = marked
            out.append(item)
        return out
    week_start = _week_start(form)
    current = _grain_start(today, grain, week_start)
    cuts = cut_periods(form, now, grain) if grain == form_grain else {}
    is_active = (
        (lambda _row: False) if counts
        else _by_series(form, lambda unit: _unit_is_active(form, unit))
    )
    for row in rows:
        bucket = _parse_bucket(row.get("bucket"))
        item = dict(row)
        marked = bucket is not None and bucket == current and not hide_current
        cut = cuts.get(bucket.isoformat()) if bucket is not None else None
        if cut is not None:
            ends_short = cut[1] < _grain_next(bucket, grain, week_start) - timedelta(days=1)
            marked = ends_short or not is_active(item)
        item["incomplete"] = bool(marked)
        out.append(item)
    return out


def collapse_active_rows(
    rows: list[dict[str, Any]],
    form: dict[str, Any],
    *,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """Reduce Active users rows from days to Week or Month points.

    The query returns one value per day. A Week or Month point is the value
    as of that period's last day, or as of the range's last day or today when
    the period runs past either, and carries the period's start as its
    bucket. A line with earlier days in a period but none on that day was
    active on none of the days it looks back over: its point is 0. Rows of
    other measures pass through. Day grain changes nothing but drops the
    overlay's flag column (``_roll_flag``).
    """
    grain = _grain(form)
    flag = _roll_flag(form)
    if not _active_present(form):
        return rows
    if now is None:
        now = _now_in_zone(form)
    week_start = _week_start(form)
    cutoff = now.date()
    if grain != "day":
        range_last = window_days(form, now)[1]
        if range_last is not None:
            cutoff = min(cutoff, range_last)

    def place(row: dict[str, Any]) -> tuple[date, int] | None:
        """The row's period start, and its day against the period's as-of day."""
        if grain == "day" or (flag and not row.get(flag)):
            return None
        day = _parse_bucket(row.get("bucket"))
        if day is None:
            return None
        start = _grain_start(day, grain, week_start)
        as_of = min(_grain_next(start, grain, week_start) - timedelta(days=1), cutoff)
        return start, (day > as_of) - (day < as_of)

    def line(item: dict[str, Any], start: date) -> str:
        rest = {k: v for k, v in item.items() if k not in ("bucket", "value")}
        return json.dumps([start.isoformat(), rest], default=str, sort_keys=True)

    placed = [
        ({k: v for k, v in row.items() if k != flag}, place(row)) for row in rows
    ]
    pointed = {line(item, at[0]) for item, at in placed if at is not None and at[1] == 0}
    out: list[dict[str, Any]] = []
    for item, at in placed:
        if at is None:
            out.append(item)
            continue
        start, side = at
        if side > 0:
            continue
        if side < 0:
            key = line(item, start)
            if key in pointed:
                continue
            pointed.add(key)
            item["value"] = 0
        item["bucket"] = start.isoformat()
        out.append(item)
    return out


_COUNT_MEASURES = frozenset({"total", "uniques", "active"})


def _fills_with_zero(form: dict[str, Any], unit: dict[str, Any] | None) -> bool:
    """A count of nothing is 0; a sum, average, median or distinct of nothing is no value."""
    on, measure = _measure_from_form(form, unit)
    return on == "events" and measure in _COUNT_MEASURES


def _empty_value(form: dict[str, Any]) -> Callable[[dict[str, Any]], int | None]:
    """What a period with no rows reads as, for the line a row belongs to."""
    return _by_series(form, lambda unit: 0 if _fills_with_zero(form, unit) else None)


def _by_series(
    form: dict[str, Any], of_unit: Callable[[dict[str, Any] | None], Any]
) -> Callable[[dict[str, Any]], Any]:
    """``of_unit`` for the series a row belongs to, matched by its longest label;
    None when no label or two equally long ones disagree."""
    units = _series_units(form)
    if len(units) <= 1:
        value = of_unit(units[0] if units else None)
        return lambda _row: value
    arms = [(label, of_unit(unit)) for unit, label in zip(units, series_labels(form))]
    if len({v for _label, v in arms}) == 1:
        value = arms[0][1]
        return lambda _row: value

    def pick(row: dict[str, Any]) -> Any:
        # Without shared group columns the groups are joined onto the label.
        series = str(row.get("series") or "")
        hits = [
            (len(label), v)
            for label, v in arms
            if series == label or series.startswith(label + " · ")
        ]
        if not hits:
            return None
        longest = max(n for n, _v in hits)
        found = {v for n, v in hits if n == longest}
        return found.pop() if len(found) == 1 else None

    return pick


def _hour_span(form: dict[str, Any], now: datetime) -> tuple[datetime, datetime]:
    """The window's start and end-exclusive on the reporting zone's clock."""

    def local(x: datetime | date) -> datetime:
        if isinstance(x, datetime):
            return x.astimezone(now.tzinfo)
        day = datetime.combine(x, datetime.min.time())
        # Some zones change at midnight: that day starts at 01:00.
        if not _clock_shows(day, now.tzinfo):
            day += timedelta(hours=1)
        return day.replace(tzinfo=now.tzinfo)

    start, end = _window_instants(form, now)
    return local(start), now if end is None else local(end)


def _period_grid(
    form: dict[str, Any], grain: str, now: datetime
) -> list[date | datetime | str]:
    """Every period of the chart's range, up to the current one, in axis order."""
    if grain == "hour_of_day":
        return [str(i) for i in range(24)]
    if grain == "day_of_week":
        order = (6, 0, 1, 2, 3, 4, 5) if _week_start(form) == "sunday" else range(7)
        return [str(i) for i in order]
    start, end = _window_instants(form, now)
    zone = now.tzinfo
    if grain == "hour":
        cur, stop = _hour_span(form, now)
        cur = cur.replace(minute=0, second=0, microsecond=0)
        keys: list[date | datetime | str] = []
        seen: set[datetime] = set()
        # Stepped in UTC: a local clock change repeats or skips a wall hour.
        while cur < stop or (end is None and cur <= stop):
            key = cur.replace(tzinfo=None)
            if key not in seen:
                seen.add(key)
                keys.append(key)
            cur = (cur.astimezone(timezone.utc) + timedelta(hours=1)).astimezone(zone)
            cur = cur.replace(minute=0, second=0, microsecond=0)
        return keys
    week_start = _week_start(form)
    first = start.date() if isinstance(start, datetime) else start
    if end is None:
        last = now.date()
    elif isinstance(end, datetime):
        last = (end - timedelta(microseconds=1)).date()
    else:
        last = end - timedelta(days=1)
    # A custom range may end in the future; those periods have not happened.
    last = min(last, now.date())
    keys = []
    cur_d = _grain_start(first, grain, week_start)
    while cur_d <= _grain_start(last, grain, week_start):
        keys.append(cur_d)
        cur_d = _grain_next(cur_d, grain, week_start)
    return keys


def _period_key(value: Any, grain: str) -> date | datetime | str | None:
    if grain in _CYCLIC_GRAINS:
        raw = str(value or "").strip()
        try:
            return str(int(float(raw)))
        except (TypeError, ValueError):
            return None
    if grain == "hour":
        parsed = _parse_hour_bucket(value)
        return None if parsed is None else parsed.replace(minute=0, second=0, microsecond=0)
    return _parse_bucket(value)


_NOT_A_LINE = frozenset({"bucket", "value", "incomplete"})


def _line_of(row: dict[str, Any]) -> str:
    # A line is its series AND its groups, never either alone.
    extras = {k: row[k] for k in row if k not in _NOT_A_LINE}
    return json.dumps(extras, default=str, sort_keys=True) if extras else ""


def _bucket_text(key: date | datetime | str) -> str:
    """A grid period as the ``bucket`` a row carries."""
    if isinstance(key, datetime):
        return key.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(key, date):
        return key.isoformat()
    return key


def fill_periods(
    rows: list[dict[str, Any]],
    form: dict[str, Any],
    *,
    truncated: bool = False,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """Every period of the range on every line the result has, in axis order.

    A missing period is 0 for a count and None (a gap) for a property
    measure. Lines come only from the rows: no group or series is invented.
    Under the row fuse the earliest periods were cut, so nothing at or
    before the earliest returned period is filled; on a cyclic grain the cut
    is arbitrary, so the rows are put in cycle order and nothing is filled.
    """
    if not rows:
        return rows
    grain = str(form.get("grain") or "day").strip().lower()
    if grain not in _GRAINS:
        grain = "day"
    keyed: list[tuple[Any, dict[str, Any]]] = []
    for row in rows:
        key = _period_key(row.get("bucket"), grain)
        if key is None:
            return rows
        keyed.append((key, row))
    grid = _period_grid(form, grain, now or _now_in_zone(form))
    if truncated and grain in _CYCLIC_GRAINS:
        # Which slots the fuse cut is unknowable on a cycle: order what came back, fill nothing.
        slot = {key: i for i, key in enumerate(grid)}
        return [row for _key, row in sorted(keyed, key=lambda kr: slot.get(kr[0], len(grid)))]
    if truncated:
        earliest = min(key for key, _row in keyed)
        grid = [key for key in grid if key > earliest]
    lines: dict[str, dict[Any, dict[str, Any]]] = {}
    for key, row in keyed:
        lines.setdefault(_line_of(row), {})[key] = row
    empty_value = _empty_value(form)
    if grain in _CYCLIC_GRAINS:
        order = grid
    else:
        order = sorted(set(grid) | {key for key, _row in keyed})
    in_grid = set(grid)
    out: list[dict[str, Any]] = []
    for key in order:
        for got in lines.values():
            if key in got:
                item = dict(got[key])
                if grain in _CYCLIC_GRAINS:
                    item["bucket"] = key
                out.append(item)
                continue
            if key not in in_grid:
                continue
            template = next(iter(got.values()))
            filled = {k: v for k, v in template.items() if k not in _NOT_A_LINE}
            filled.update({"bucket": _bucket_text(key), "value": empty_value(template)})
            out.append(filled)
    return out


COMPARE_FLAG = "fc_cmp"
COMPARE_PREV = "fc_prev"
COMPARE_PREV_BUCKET = "fc_prev_bucket"
# fc_change is the key the page exports the change under.
_COMPARE_RESERVED = frozenset(
    {COMPARE_FLAG, COMPARE_PREV, COMPARE_PREV_BUCKET, "fc_change"}
)
COMPARE_CUT_NOTE = (
    "The earlier period returned more rows than the result row limit, "
    "so the comparison is not shown."
)


def split_compare_rows(
    rows: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """A compare run's rows as (current, earlier), without the flag column."""
    current: list[dict[str, Any]] = []
    earlier: list[dict[str, Any]] = []
    for row in rows:
        item = {k: v for k, v in row.items() if k != COMPARE_FLAG}
        (earlier if row.get(COMPARE_FLAG) in (1, "1", True) else current).append(item)
    return current, earlier


def _plural(n: int, unit: str) -> str:
    return f"{n} {unit}" + ("" if n == 1 else "s")


def _span_text(first: date, last: date, today: date) -> str:
    tail = _caption_day(last, today)
    if first == last:
        return tail
    head = _caption_day(first, first if first.year == last.year else today)
    return f"{head} to {tail}"


_THIS_WORDS = {"day": "Today", "hour": "Today"}
_PREVIOUS_WORDS = {"day": "Yesterday"}


def range_words(
    form: dict[str, Any], key: str | None = None, today: date | None = None
) -> dict[str, Any]:
    """A saved date range in words, and whether its dates are typed (fixed)
    and so do not move with today. ``key`` names a report screen's own range
    object; without it the Events range keys are read."""
    scope = _report_range_form(form, key) if key else form
    try:
        mode, unit, n = _normalize_range(scope)
        if mode == "last":
            return {"text": f"Last {_plural(n, unit)}", "fixed": False}
        if mode == "this":
            return {"text": _THIS_WORDS.get(unit, f"This {unit}"), "fixed": False}
        if mode == "previous":
            return {"text": _PREVIOUS_WORDS.get(unit, f"Last {unit}"), "fixed": False}
        if str(scope.get("custom_kind") or "absolute").strip().lower() == "relative":
            first, last = int(scope.get("rel_start_n") or 0), int(scope.get("rel_end_n") or 0)
            return {"text": f"{first} to {_plural(last, unit)} ago", "fixed": False}
        first = date.fromisoformat(_iso_date(str(scope.get("start_date") or ""), "start_date"))
        last = date.fromisoformat(_iso_date(str(scope.get("end_date") or ""), "end_date"))
        return {"text": _span_text(first, last, today or _now_in_zone(scope).date()), "fixed": True}
    except (TypeError, ValueError):
        # A stored range the form would refuse still lists; Run says why.
        return {"text": "", "fixed": False}


def _compare_span(form: dict[str, Any], now: datetime) -> tuple[date, date]:
    """The earlier window's first and last day; refused when no date can hold them."""
    old = earlier_form(form)
    _window_bounds(old)
    try:
        first, last = window_days(old, now)
    except (ValueError, OverflowError):
        raise ValueError(COMPARE_RANGE_REASON) from None
    return first, first if last is None else max(first, last)


def compare_sentence(form: dict[str, Any], now: datetime | None = None) -> str | None:
    """Which earlier window the chart is compared with, or None without one.

    The one definition: the run and the SQL pane header both show it.
    """
    mode = compare_mode(form)
    if not mode:
        return None
    if now is None:
        now = _now_in_zone(form)
    span = _span_text(*_compare_span(form, now), now.date())
    clock = _clock_notes(form, now)[0] if _grain(form) == "hour" else []
    if mode == "offset":
        return " ".join(
            [f"Compared with {span}, {_plural(*_compare_offset(form))} earlier.", *clock]
        )
    start, end = _closed_bounds(form)
    counted = _window_counted_in(form)
    if start[0] == "period":
        size = end[1][1] - start[1][1]
    elif start[0] == "hour_start":
        size = start[1]
    elif counted == "month":
        size = (end[1].year - start[1].year) * 12 + end[1].month - start[1].month
    else:
        counted, size = "day", (end[1] - start[1]).days
    length = counted if size == 1 else _plural(size, counted)
    return " ".join([f"Compared with {span}, the {length} before.", *clock])


# The menu's choices by option value; the page's first paint uses the same names.
COMPARE_NAMES = {"": "No comparison", "previous": "Previous period", "year": "A year earlier"}


def compare_options(form: dict[str, Any], now: datetime | None = None) -> list[dict[str, Any]]:
    """The Compare menu for this form: each choice, the keys it posts, its dates."""
    if now is None:
        now = _now_in_zone(form)
    n, unit = year_earlier_offset(form)
    choices = (
        ("previous", COMPARE_NAMES["previous"], {"compare": "previous"}),
        ("year", COMPARE_NAMES["year"],
         {"compare": "offset", "compare_n": n, "compare_unit": unit}),
    )
    none = COMPARE_NAMES[""]
    out: list[dict[str, Any]] = [{"value": "", "name": none, "label": none, "compare": ""}]
    for value, name, keys in choices:
        item = {"value": value, "name": name, "label": name, **keys}
        try:
            span = _span_text(*_compare_span({**form, **keys}, now), now.date())
        except ValueError as exc:
            # One choice with no dates must not take the other one with it.
            item.update(disabled=True, reason=str(exc))
        else:
            item.update(label=f"{name}: {span}", dates=span)
        out.append(item)
    return out


def _clock_move(form: dict[str, Any], now: datetime) -> timedelta:
    """How far back on the clock an hour's compared hour is."""
    kind, payload = _compare_bounds(form)[0]
    if kind == "hour_start":
        return timedelta(hours=payload[1])
    return _window_instants(form, now)[0] - _window_instants(earlier_form(form), now)[0]


def _changed_hours(first: datetime, last: datetime, zone: Any) -> list[datetime]:
    """The clock hours from ``first`` to ``last`` that a clock change skipped or repeated."""
    week = first.replace(tzinfo=None, hour=0, minute=0, second=0, microsecond=0)
    last = last.replace(tzinfo=None)
    out = []
    while week <= last:
        after = week + timedelta(days=7)
        if week.replace(tzinfo=zone).utcoffset() != after.replace(tzinfo=zone).utcoffset():
            hours = (week + timedelta(hours=h) for h in range(7 * 24))
            out += [h for h in hours if h <= last and _clock_shows(h, zone) != 1]
        week = after
    return out


def _times_in(hour: datetime, span: tuple[datetime, datetime]) -> int:
    """How many times the span reaches this clock hour."""
    start, stop = span
    zone = start.tzinfo
    passes = (
        hour.replace(tzinfo=zone, fold=f).astimezone(timezone.utc)
        for f in range(_clock_shows(hour, zone))
    )
    return sum(start <= at < stop for at in passes)


def _clock_notes(form: dict[str, Any], now: datetime) -> tuple[list[str], set[datetime]]:
    """What a clock change did to an hourly comparison: a sentence for each
    change, and the chart's hours with no like-for-like pair because of it."""
    from .prefs import format_hour, load

    prefs = load()

    def clock(t: datetime) -> str:
        text = format_hour(t.hour, data=prefs)
        return text + ":00" if text.isdigit() else text

    def day(t: datetime) -> str:
        return _caption_day(t.date(), now.date())

    move = _clock_move(form, now)
    own, old = _hour_span(form, now), _hour_span(earlier_form(form), now)
    notes: dict[datetime, str] = {}
    marked: set[datetime] = set()
    # Only hours the chart has reached: a change still to come has done nothing.
    seen = _changed_hours(own[0], min(own[1], now), now.tzinfo)
    under = _changed_hours(old[0], min(old[1], now - move), now.tzinfo)
    for hour in sorted({*seen, *(h + move for h in under)}):
        base = hour - move
        here, there = _times_in(hour, own), _times_in(base, old)
        if here == there:
            continue
        if here and there:
            twice = hour if here > there else base
            told = f"The clocks went back on {day(twice)}, so {clock(twice)} that day covers two hours."
            notes.setdefault(twice, told)
        elif there and not _clock_shows(hour, now.tzinfo):
            notes.setdefault(hour, (
                f"The clocks went forward on {day(hour)}, so there was no {clock(hour)} that day, "
                f"and {clock(base)} on {day(base)} is left out."
            ))
        elif here and not _clock_shows(base, now.tzinfo):
            notes.setdefault(base, (
                f"The clocks went forward on {day(base)}, so there was no {clock(base)} "
                "that day to compare with."
            ))
        else:
            continue
        if here:
            marked.add(hour)
    return list(notes.values()), marked


def pair_compare(
    rows: list[dict[str, Any]],
    earlier_rows: list[dict[str, Any]],
    form: dict[str, Any],
    *,
    now: datetime,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """The chart's rows with ``fc_prev`` and ``fc_prev_bucket``, and the ``compare`` object.

    ``rows`` are the finished current rows; ``earlier_rows`` come straight
    from the query. An hour is paired with the same clock hour in the earlier
    window, which a clock change can skip. Every other period is paired with
    the one at its own position in the earlier window's grid, so a month sits
    over a month whatever their lengths. A cyclic grain pairs slot with slot.
    Earlier periods past the current axis are dropped; a current period past
    the earlier grid has nothing under it.
    """
    old = earlier_form(form)
    first, last = _compare_span(form, now)
    meta: dict[str, Any] = {
        "mode": compare_mode(form),
        "sentence": compare_sentence(form, now),
        "first": first.isoformat(),
        "last": last.isoformat(),
        "shown": True,
        "truncated": False,
        "options": compare_options(form, now),
    }
    if len(earlier_rows) >= query_row_limit(form):
        # A cut earlier window would pair real values with made-up gaps.
        meta.update(shown=False, truncated=True, note=COMPARE_CUT_NOTE)
        return rows, meta
    grain = _grain(form)
    before = fill_periods(collapse_active_rows(earlier_rows, old, now=now), old, now=now)
    old_grid = _period_grid(old, grain, now)
    grid = _period_grid(form, grain, now)
    if grain == "hour":
        move, known = _clock_move(form, now), set(old_grid)
        under = {key: key - move for key in grid if key - move in known}
        changed = _clock_notes(form, now)[1]
        # The rows' own spelling of the hour, which the page matches on.
        meta["clock_changed"] = list(dict.fromkeys(
            row.get("bucket") for row in rows if _period_key(row.get("bucket"), grain) in changed
        ))
    else:
        under = dict(zip(grid, old_grid))
    values = {
        (_line_of(row), _period_key(row.get("bucket"), grain)): row.get("value")
        for row in before
    }
    out: list[dict[str, Any]] = []
    for row in rows:
        pair = under.get(_period_key(row.get("bucket"), grain))
        item = {**row, COMPARE_PREV: None, COMPARE_PREV_BUCKET: None}
        if pair is not None:
            item[COMPARE_PREV] = values.get((_line_of(row), pair))
            item[COMPARE_PREV_BUCKET] = _bucket_text(pair)
        out.append(item)
    return out, meta


def _bool(form: dict[str, Any], key: str, default: bool = False) -> bool:
    raw = form.get(key)
    if raw in (None, ""):
        return default
    return raw in (True, "true", "on", "1", 1)


def _top_n(form: dict[str, Any]) -> int:
    raw = form.get("top_n", 8)
    if raw in (None, ""):
        raw = 8
    try:
        n = int(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError("top_n must be an integer") from exc
    if n < 1:
        raise ValueError("top_n must be at least 1")
    return n


def _json_path(key: str, label: str) -> str:
    raw = (key or "").strip()
    if raw.startswith("$."):
        raw = raw[2:]
    if not raw or not _JSON_KEY.match(raw):
        raise ValueError(f"{label} JSON key must be a dotted name (plan or user.plan)")
    return "$." + raw


def _json_value_sql(
    column: str, key: str, label: str, *, numeric: bool, dialect: str
) -> str:
    col = _ident_column(column, label)
    path = _json_path(key, label)
    return json_value_sql(col, path, dialect, numeric=numeric)


def _json_label(key: str) -> str:
    return key.strip().removeprefix("$.").replace(".", "_")


def _single_expr(raw: str, label: str) -> str:
    expr = (raw or "").strip()
    if not expr:
        return ""
    lowered = expr.lower()
    if ";" in expr or "--" in expr or "/*" in expr:
        raise ValueError(f"{label} must be a single SQL expression")
    if lowered.startswith("select ") or " drop " in f" {lowered} ":
        raise ValueError(f"{label} must be a single SQL expression")
    return expr


def _breakdown_slot(
    slot: dict[str, Any], dialect: str
) -> tuple[str, str | None] | None:
    """One Break down by slot. Expression wins. Empty is omitted."""
    expr = _single_expr(str(slot.get("breakdown_expr") or slot.get("expr") or ""), "breakdown expression")
    column = str(slot.get("breakdown_column") or slot.get("column") or "").strip()
    if expr:
        return expr, None
    if not column:
        return None
    json_key = str(slot.get("breakdown_json_key") or slot.get("json_key") or "").strip()
    if json_key:
        extracted = _json_value_sql(
            column, json_key, "breakdown", numeric=False, dialect=dialect
        )
        label = _json_label(json_key)
        if not _COLUMN.match(label):
            label = "json_key"
        return extracted, label
    return _ident_column(column, "breakdown"), column


VALUE_ATS = ("event", "range_start", "range_end", "first_record", "latest_record")

# Legacy spec-level breakdown_at, as a per-slot default for payloads that
# predate the Value at control.
_LEGACY_VALUE_AT = {
    "rows": ("event", "null"),
    "carried": ("event", "fill"),
    "first": ("first_record", "null"),
    "last": ("latest_record", "null"),
}


# Fill-from sugar sentinels the select can carry instead of an event name.
FILL_FROM_CHARTED = "__charted__"
FILL_FROM_SERIES = "__series__"


def _unit_event_names(unit: dict[str, Any]) -> list[str]:
    members = unit.get("members") if unit.get("kind") == "any_of" else None
    if members is None and "any_of" in unit:
        members = unit.get("any_of")
    if isinstance(members, list):
        return [
            str(m.get("event")).strip()
            for m in members
            if isinstance(m, dict) and str(m.get("event") or "").strip()
        ]
    event = str(unit.get("event") or "").strip()
    return [event] if event else []


def _charted_event_names(form: dict[str, Any]) -> list[str]:
    names: list[str] = []
    for unit in _series_units(form):
        for name in _unit_event_names(unit):
            if name not in names:
                names.append(name)
    if not names:
        names = _event_names_from_form(form)
    return names


def _slot_fill_names(
    slot: dict[str, Any],
    form: dict[str, Any],
    series_unit: dict[str, Any] | None = None,
) -> tuple[str, list[str] | None]:
    """Which rows may supply a value, as ``(kind, names)``: ``("any",
    None)`` for no narrowing, ``("names", [...])`` for an event pick or a
    sugar sentinel resolved to names, ``("expr", None)`` for a SQL
    predicate. One definition: the WHERE clause and the column index
    both narrow from this."""
    expr = _single_expr(str(slot.get("fill_from_expr") or ""), "fill from")
    if expr:
        return "expr", None
    event = str(slot.get("fill_from_event") or "").strip()
    if not event:
        return "any", None
    event_column = (form.get("event_column") or "").strip()
    if not event_column:
        raise ValueError("Fill from an event requires an event column")
    if event in (FILL_FROM_CHARTED, FILL_FROM_SERIES):
        # "This series' events" only means something when the slot rides
        # a series card; a stale sentinel on a chart-wide slot degrades
        # to the charted set rather than failing the run.
        names: list[str] = []
        if event == FILL_FROM_SERIES and series_unit is not None:
            names = _unit_event_names(series_unit)
        if not names:
            names = _charted_event_names(form)
        if not names:
            raise ValueError(
                "Fill from charted events needs a charted event name"
            )
        return "names", names
    return "names", [event]


def _slot_fill_from(
    slot: dict[str, Any],
    form: dict[str, Any],
    series_unit: dict[str, Any] | None = None,
) -> str | None:
    """Which rows may supply a value: an event pick, a sugar sentinel
    (charted events / this series' events), or a SQL predicate.

    Event names only — series property filters never narrow the value
    stream, and the date range never applies to it.
    """
    kind, names = _slot_fill_names(slot, form, series_unit)
    if kind == "expr":
        return _single_expr(str(slot.get("fill_from_expr") or ""), "fill from")
    if kind == "any":
        return None
    event_column = _ident_column(str(form.get("event_column") or ""), "event_column")
    return _event_names_clause(event_column, names or [])


def _slot_semantics(slot: dict[str, Any], form: dict[str, Any]) -> tuple[str, str]:
    """``(value_at, if_missing)`` for a slot, legacy spec-level
    ``breakdown_at`` folded in. Validated; shared with the column index."""
    value_at = str(slot.get("value_at") or "").strip().lower()
    missing = str(slot.get("if_missing") or "").strip().lower()
    if not value_at:
        legacy = str(form.get("breakdown_at") or "rows").strip().lower()
        value_at, legacy_missing = _LEGACY_VALUE_AT.get(legacy, ("event", "null"))
        missing = missing or legacy_missing
    if value_at not in VALUE_ATS:
        raise ValueError(
            "value_at must be event, range_start, range_end, "
            "first_record, or latest_record"
        )
    missing = missing or "null"
    if missing not in ("null", "fill"):
        raise ValueError("if_missing must be null or fill")
    return value_at, missing


def _slot_breakdown(
    expr: str,
    slot: dict[str, Any],
    form: dict[str, Any],
    anchors: tuple[str, str | None],
    series_unit: dict[str, Any] | None = None,
    *,
    label: str = "",
    managed: Any = None,
) -> str | Breakdown:
    """Map (Value at × If missing × Fill from) onto the library config.

    Chrome the UI hides for a combination (Fill from under each-event +
    leave, If missing on the ever anchors) is ignored, not an error —
    hidden fields keep whatever state they last had. The all-default slot
    returns the plain string so untouched reports build the same spec.

    ``managed`` is a ``managed.Plan``: when it holds an index for this
    column, the Breakdown reads its recorded values from that relation
    (``values_table``) plus the live rows after its bookmark.
    """
    value_at, missing = _slot_semantics(slot, form)
    if value_at == "event" and missing == "null":
        # The shipped default. Fill from is hidden chrome here, so it is
        # not even parsed — a stale fill_from_event must never fail a run
        # the code path is about to discard.
        return expr
    fill_from = _slot_fill_from(slot, form, series_unit)
    attach: dict[str, Any] = {}
    if managed is not None:
        fill_kind, fill_names = _slot_fill_names(slot, form, series_unit)
        found = managed.attachment(form, expr, label, fill_kind, fill_names)
        if found is not None:
            attach = {"values_table": found[0], "values_watermark": found[1]}
    if value_at == "event":
        # The app's contract is own-value-first: "Value at: each event"
        # stays literally true even when Fill from names an authoritative
        # source — the narrowed stream fills only rows with no value of
        # their own. (With no fill_from the flag is a no-op; omit it so
        # the plain carried SQL is unchanged.)
        return Breakdown(
            expr,
            at="carried",
            fill_from=fill_from,
            own_value_first=fill_from is not None,
            **attach,
        )
    if value_at == "first_record":
        return Breakdown(expr, at="first", fill_from=fill_from, **attach)
    if value_at == "latest_record":
        return Breakdown(expr, at="last", fill_from=fill_from, **attach)
    start_anchor, end_anchor = anchors
    if value_at == "range_start":
        # The start boundary is inside the window: inclusive until.
        return Breakdown(
            expr,
            at="last",
            until=start_anchor,
            fill_from=fill_from,
            backfill=missing == "fill",
            **attach,
        )
    if end_anchor is None:
        # The window runs to now: "at range end" is the latest record,
        # and there is no later value for If-missing to fill from.
        return Breakdown(expr, at="last", fill_from=fill_from, **attach)
    # The end boundary is EXCLUSIVE (the window is `< end`): strict
    # before, so a value recorded at exactly that instant stays outside
    # the window it closes and "never reads past the range" stays true.
    return Breakdown(
        expr,
        at="last",
        before=end_anchor,
        fill_from=fill_from,
        backfill=missing == "fill",
        **attach,
    )


def _breakdown_slot_dicts(src: dict[str, Any]) -> list[dict[str, Any]]:
    raw = src.get("breakdowns")
    if isinstance(raw, list) and raw:
        return [item for item in raw if isinstance(item, dict)][:BREAKDOWN_SLOT_CAP]
    return [
        {
            "breakdown_column": src.get("breakdown_column") or "",
            "breakdown_expr": src.get("breakdown_expr") or "",
            "breakdown_json_key": src.get("breakdown_json_key") or "",
        }
    ]


def _breakdown_from_form(
    form: dict[str, Any],
    *,
    unit: dict[str, Any] | None = None,
    managed: Any = None,
) -> tuple[tuple[str | Breakdown, ...], tuple[str, ...] | None]:
    """Fill ``breakdowns`` from slots (column, JSON key, or SQL). Expression wins.

    Each slot carries its own value semantics (Value at, If missing, Fill
    from); range anchors render from the same window recipes as the WHERE
    clauses, converted to the instant type.
    """
    src: dict[str, Any] = form
    per_series = unit is not None and _bool(form, "breakdown_by_series")
    if per_series:
        src = unit
    dialect = form_kind(form)
    entries: list[str | Breakdown] = []
    labels: list[str | None] = []
    anchors: tuple[str, str | None] | None = None
    for slot in _breakdown_slot_dicts(src):
        parsed = _breakdown_slot(slot, dialect)
        if parsed is None:
            continue
        expr, label = parsed
        if anchors is None:
            start, end = _window_recipes(form)
            anchors = (
                _anchor_rhs(start, form),
                _anchor_rhs(end, form) if end is not None else None,
            )
        # "This series' events" resolves against the card only in
        # per-series mode — a chart-wide overlay arm must not get an
        # arm-specific stamp stream (one legend label, one meaning).
        entries.append(
            _slot_breakdown(
                expr,
                slot,
                form,
                anchors,
                unit if per_series else None,
                label=label,
                managed=managed,
            )
        )
        labels.append(label)
    if not entries:
        return (), None
    if any(lab is None for lab in labels):
        return tuple(entries), None
    return tuple(entries), tuple(str(lab) for lab in labels)


def _of_from_form(form: dict[str, Any], *, measure: str) -> str:
    """Property ``of=``. Expression wins over JSON key over column. Empty if unused."""
    expr = _single_expr(str(form.get("of_expr") or ""), "of")
    if expr:
        return expr
    column = (form.get("of_column") or "").strip()
    if not column:
        return ""
    json_key = (form.get("of_json_key") or "").strip()
    if json_key:
        numeric = measure in {"sum", "average", "median"}
        return _json_value_sql(
            column, json_key, "of", numeric=numeric, dialect=form_kind(form)
        )
    return _ident_column(column, "of")


_FILTER_OPS = frozenset(FILTER_OP_META)
_NUMBER = re.compile(r"^-?[0-9]+(?:\.[0-9]+)?$")
_INT = re.compile(r"^-?[0-9]+$")
_LIKE_ESCAPE = "#"


def _event_names_from_form(form: dict[str, Any]) -> list[str]:
    raw = form.get("event_values")
    names: list[str] = []
    if isinstance(raw, list):
        names = [str(item).strip() for item in raw if str(item).strip()]
    elif isinstance(raw, str) and raw.strip():
        names = [raw.strip()]
    if not names:
        single = str(form.get("event_value") or "").strip()
        if single:
            names = [single]
    return names


def _event_names_clause(event_column: str, names: list[str]) -> str:
    col = _ident_column(event_column, "event_column")
    if len(names) == 1:
        return f"{col} = {_sql_string(names[0])}"
    return f"{col} IN ({', '.join(_sql_string(name) for name in names)})"


def _event_clause(form: dict[str, Any]) -> str | None:
    event_column = (form.get("event_column") or "").strip()
    names = _event_names_from_form(form)
    if names and not event_column:
        raise ValueError("event name requires an event column")
    if event_column and not names:
        raise ValueError("event name is required")
    if not event_column:
        return None
    return _event_names_clause(event_column, names)


def _split_literals(raw: str) -> list[str]:
    out: list[str] = []
    for chunk in (raw or "").replace("\n", ",").split(","):
        item = chunk.strip()
        if item:
            out.append(item)
    return out


def _sql_literal(token: str, *, numeric: bool) -> str:
    if numeric and _NUMBER.match(token):
        return token
    return _sql_string(token)


def _filter_family(row: dict[str, Any], form: dict[str, Any] | None) -> str:
    if str(row.get("json_key") or "").strip():
        return "string"
    raw = str(row.get("type") or "").strip().upper()
    if raw in FILTER_TYPE_FAMILY:
        return FILTER_TYPE_FAMILY[raw]
    col = str(row.get("column") or "").strip()
    if form and col and col == str(form.get("event_time") or "").strip():
        return "timestamp"
    if raw:
        return "other"
    return "string"


def _is_event_time_col(row: dict[str, Any], form: dict[str, Any] | None) -> bool:
    if not form or str(row.get("json_key") or "").strip():
        return False
    col = str(row.get("column") or "").strip()
    return bool(col) and col == str(form.get("event_time") or "").strip()


def _filter_lhs(
    row: dict[str, Any], form: dict[str, Any] | None
) -> tuple[str, str]:
    column = str(row.get("column") or "").strip()
    json_key = str(row.get("json_key") or "").strip()
    if json_key:
        return (
            _json_value_sql(
                column,
                json_key,
                "filter",
                numeric=False,
                dialect=form_kind(form or {}),
            ),
            "string",
        )
    ident = _ident_column(column, "filter")
    family = _filter_family(row, form)
    if _is_event_time_col(row, form) and form is not None:
        # The chart range's pair: the column as stored against a bound in its own type.
        return _window_time_lhs(ident, form), "timestamp"
    return ident, family


def _date_part_meta(row: dict[str, Any]) -> dict[str, Any] | None:
    raw = str(row.get("date_part") or row.get("part") or "").strip()
    if not raw:
        return None
    meta = date_part(raw)
    if meta is None:
        raise ValueError("date part is not supported")
    if not meta.get("id"):
        return None
    return meta


def _part_source(
    row: dict[str, Any], form: dict[str, Any] | None
) -> tuple[str, str, str]:
    """(column, zone, time kind) a date part reads its calendar from. The raw
    column, never the converted instant, so the splice converts it once."""
    column = _ident_column(str(row.get("column") or ""), "filter")
    if _is_event_time_col(row, form) and form is not None:
        return column, _reporting_timezone(form), _event_time_kind(form)
    if _is_instant_type(row, form):
        # Same zone as a plain filter on this column, whose bound is a UTC literal.
        return column, "UTC", "instant"
    return column, "UTC", "reporting"


def _part_week_start(form: dict[str, Any] | None) -> str:
    return _week_start(form) if form is not None else "monday"


def _part_date(row: dict[str, Any], form: dict[str, Any] | None, unit: str) -> str:
    """Start of ``unit`` (day … quarter) as a DATE, in the source's calendar."""
    column, tz, kind = _part_source(row, form)
    return (
        f"factcat_period_start_shifted({column}, '{unit}', "
        f"'{_part_week_start(form)}', 0, {_sql_string(tz)}, '{kind}')"
    )


def _part_clock(row: dict[str, Any], form: dict[str, Any] | None, name: str) -> str:
    column, tz, kind = _part_source(row, form)
    return f"{name}({column}, {_sql_string(tz)}, '{kind}')"


def _trunc_iso(iso: str, unit: str, form: dict[str, Any] | None) -> str:
    """The literal side of a "start of" compare, truncated here rather than in SQL."""
    day = date.fromisoformat(_iso_date(iso, "filter"))
    if unit == "week":
        back = day.weekday()
        if _part_week_start(form) == "sunday":
            back = (back + 1) % 7
        day -= timedelta(days=back)
    elif unit == "month":
        day = day.replace(day=1)
    elif unit == "quarter":
        day = date(day.year, 3 * ((day.month - 1) // 3) + 1, 1)
    return day.isoformat()


def _canon_name(token: str, names: tuple[str, ...], label: str) -> str:
    raw = (token or "").strip()
    if not raw:
        raise ValueError(f"filter value must be a {label}")
    lowered = raw.lower()
    for name in names:
        if name.lower() == lowered:
            return name
    abbrev = [name for name in names if name[:3].lower() == lowered]
    if len(abbrev) == 1:
        return abbrev[0]
    prefix = [name for name in names if name.lower().startswith(lowered)]
    if len(prefix) == 1:
        return prefix[0]
    raise ValueError(f"filter value must be a {label}")


def _enum_compare(
    lhs: str,
    tokens: list[str],
    *,
    names: tuple[str, ...],
    label: str,
    negated: bool,
    first: int,
) -> str:
    """Compare a part's number with the numbers of the named values. Names are
    never rendered in SQL: no warehouse spells them the same way."""
    canon = [str(names.index(_canon_name(tok, names, label)) + first) for tok in tokens]
    if len(canon) == 1:
        return f"{lhs} {'<>' if negated else '='} {canon[0]}"
    inner = ", ".join(canon)
    return f"{lhs} {'NOT IN' if negated else 'IN'} ({inner})"


def _apply_date_part(
    lhs: str,
    family: str,
    row: dict[str, Any],
    form: dict[str, Any] | None,
) -> tuple[str, str]:
    if family not in {"date", "timestamp"}:
        return lhs, family
    meta = _date_part_meta(row)
    if not meta:
        return lhs, family
    if meta.get("hour") and family == "date":
        raise ValueError("hour is not a date part")
    trunc = str(meta.get("trunc") or "")
    if trunc == "hour":
        # Wall clock without a zone on every kind: a Snowflake TIMESTAMP_TZ
        # compared with the literal would read the literal in the session zone.
        return f"CAST({_part_clock(row, form, 'factcat_hour_trunc')} AS TIMESTAMP)", "timestamp"
    if trunc:
        return _part_date(row, form, trunc), "date"
    extract = str(meta.get("extract") or "")
    if extract == "HOUR":
        return _part_clock(row, form, "factcat_hour_of_day"), "numeric"
    day = _part_date(row, form, "day")
    if extract == "ISOWEEK":
        return f"factcat_iso_week({day})", "numeric"
    if extract:
        return f"EXTRACT({extract} FROM {day})", str(meta.get("family") or "numeric")
    if meta["id"] == "day_of_week":
        return _part_clock(row, form, "factcat_dow"), "weekday"
    if meta["id"] == "month_of_year":
        return f"EXTRACT(MONTH FROM {day})", "monthname"
    return lhs, family


def _date_rhs(
    iso: str, row: dict[str, Any], form: dict[str, Any] | None
) -> str:
    meta = _date_part_meta(row)
    trunc = str(meta.get("trunc") or "") if meta else ""
    if trunc and trunc != "hour":
        return _date_lit(_trunc_iso(iso, trunc, form))
    return _date_lit(iso)


def _hour_trunc_lit(iso: str, time_raw: str) -> str:
    clock = _parse_time_value(time_raw) if time_raw else "00:00:00"
    stamp = f"{_iso_date(iso, 'filter')} {clock[:2]}:00:00"
    return "TIMESTAMP " + _sql_string(stamp)


def _part_numeric_lit(row: dict[str, Any], token: str) -> str:
    meta = _date_part_meta(row)
    if meta and meta.get("extract") == "YEAR":
        raw = token.strip()
        if not re.fullmatch(r"\d{4}", raw):
            raise ValueError("year must be four digits")
        return raw
    if meta and meta.get("extract") == "HOUR":
        from .prefs import parse_hour

        try:
            return str(parse_hour(token))
        except ValueError:
            pass
    integer = False
    lo = hi = None
    if meta and meta.get("extract"):
        integer = True
        lo = meta.get("min")
        hi = meta.get("max")
        if lo is not None:
            lo = int(lo)
        if hi is not None:
            hi = int(hi)
    elif str(row.get("type") or "").strip().upper() in FILTER_INTEGER_TYPES:
        integer = True
    return _numeric_lit(token, integer=integer, lo=lo, hi=hi)


def _case_sensitive(row: dict[str, Any], op: str) -> bool:
    raw = row.get("case_sensitive")
    if raw in (True, "true", "on", "1", 1):
        return True
    if raw in (False, "false", "off", "0", 0):
        return False
    return op in EXACT_STRING_OPS


def _like_escape(token: str) -> str:
    return (
        token.replace(_LIKE_ESCAPE, _LIKE_ESCAPE * 2)
        .replace("%", _LIKE_ESCAPE + "%")
        .replace("_", _LIKE_ESCAPE + "_")
    )


def _like_pattern(token: str, kind: str) -> str:
    body = _like_escape(token)
    if kind == "starts_with":
        return body + "%"
    if kind == "ends_with":
        return "%" + body
    return "%" + body + "%"


def _like_clause(lhs: str, tokens: list[str], *, kind: str, sensitive: bool, negated: bool) -> str:
    parts: list[str] = []
    esc = _sql_string(_LIKE_ESCAPE)
    for token in tokens:
        pat = _sql_string(_like_pattern(token, kind))
        if sensitive:
            pred = f"{lhs} LIKE {pat} ESCAPE {esc}"
        else:
            pred = f"LOWER({lhs}) LIKE LOWER({pat}) ESCAPE {esc}"
        parts.append(f"NOT ({pred})" if negated else pred)
    if len(parts) == 1:
        return parts[0]
    glue = " AND " if negated else " OR "
    return "(" + glue.join(parts) + ")"


def _string_eq(lhs: str, token: str, *, sensitive: bool, negated: bool = False) -> str:
    lit = _sql_string(token)
    cmp_op = "<>" if negated else "="
    if sensitive:
        return f"{lhs} {cmp_op} {lit}"
    return f"LOWER({lhs}) {cmp_op} LOWER({lit})"


def _string_in(lhs: str, tokens: list[str], *, sensitive: bool, negated: bool) -> str:
    if sensitive:
        inner = ", ".join(_sql_string(tok) for tok in tokens)
        return f"{lhs} {'NOT IN' if negated else 'IN'} ({inner})"
    inner = ", ".join(f"LOWER({_sql_string(tok)})" for tok in tokens)
    return f"LOWER({lhs}) {'NOT IN' if negated else 'IN'} ({inner})"


def _tokens_from_row(row: dict[str, Any]) -> list[str]:
    raw = row.get("values")
    if isinstance(raw, list):
        tokens = [str(item).strip() for item in raw if str(item).strip()]
        if tokens:
            return tokens
    return _split_literals(str(row.get("value") or ""))


def _require_tokens(row: dict[str, Any]) -> list[str]:
    tokens = _tokens_from_row(row)
    if not tokens:
        raise ValueError("filter value is required")
    return tokens


def _require_one(row: dict[str, Any]) -> str:
    value = str(row.get("value") or "").strip()
    if not value:
        raise ValueError("filter value is required")
    return value


def _require_two(row: dict[str, Any]) -> tuple[str, str]:
    left = str(row.get("value") or "").strip()
    right = str(row.get("value_to") or "").strip()
    if not left or not right:
        raise ValueError("filter value is required")
    return left, right


def _parse_time_value(raw: str, label: str = "filter") -> str:
    value = (raw or "").strip()
    if not value:
        return ""
    if not _ISO_TIME.match(value):
        raise ValueError(f"{label} time must be HH:MM or HH:MM:SS")
    if len(value) == 5:
        return value + ":00"
    return value


def _date_lit(iso: str) -> str:
    return "DATE " + _sql_string(_iso_date(iso, "filter"))


def _time_lit(raw: str) -> str:
    return "TIME " + _sql_string(_parse_time_value(raw))


def _plain_stamp(iso_date: str, time_raw: str, typ: str) -> str:
    clock = _parse_time_value(time_raw) if time_raw else "00:00:00"
    stamp = f"{_iso_date(iso_date, 'filter')} {clock}"
    if typ == "DATETIME":
        return "DATETIME " + _sql_string(stamp)
    if typ == "INSTANT":
        # An offset in the literal, so no warehouse reads it in a session zone.
        return "TIMESTAMPTZ " + _sql_string(stamp + "+00")
    return "TIMESTAMP " + _sql_string(stamp)


def _next_iso(iso: str) -> str:
    return (date.fromisoformat(_iso_date(iso, "filter")) + timedelta(days=1)).isoformat()


def _event_time_bound(form: dict[str, Any], iso_date: str, time_raw: str) -> str:
    if time_raw:
        stamp = f"{_iso_date(iso_date, 'filter')} {_parse_time_value(time_raw)}"
        return _as_event_time("TIMESTAMP " + _sql_string(stamp), form)
    return _as_event_time(_date_lit(iso_date), form)


def _is_instant_type(row: dict[str, Any], form: dict[str, Any] | None) -> bool:
    from factcat_app.catalog import type_sets

    raw = str(row.get("type") or "").strip().upper()
    return raw in type_sets(form_kind(form or {}))["event_time_instant"]


def _stamp_typ(row: dict[str, Any], form: dict[str, Any] | None) -> str:
    """A bound for a column other than the event time: an instant column
    takes a UTC instant, a wall-clock one a wall clock."""
    raw = str(row.get("type") or "").strip().upper()
    if _is_instant_type(row, form):
        return "INSTANT"
    if raw:
        return "DATETIME"
    if form and _event_time_kind(form) == "reporting":
        return "DATETIME"
    return "TIMESTAMP"


def _ts_bound(
    row: dict[str, Any],
    form: dict[str, Any] | None,
    iso_date: str,
    time_raw: str,
) -> str:
    if _is_event_time_col(row, form) and form is not None:
        return _event_time_bound(form, iso_date, time_raw)
    return _plain_stamp(iso_date, time_raw, _stamp_typ(row, form))


def _canonical_number(token: str) -> str:
    from .prefs import canonical_number

    return canonical_number(token)


def _numeric_lit(
    token: str, *, integer: bool = False, lo: int | None = None, hi: int | None = None
) -> str:
    raw = (token or "").strip()
    if integer:
        if not _INT.match(raw):
            try:
                raw = _canonical_number(raw)
            except ValueError:
                pass
            if raw.endswith(".0") and _INT.match(raw[:-2]):
                raw = raw[:-2]
        if not _INT.match(raw):
            raise ValueError("filter value must be a whole number")
        n = int(raw)
        if lo is not None and n < lo:
            raise ValueError(f"filter value must be at least {lo}")
        if hi is not None and n > hi:
            raise ValueError(f"filter value must be at most {hi}")
        return str(n)
    if not _NUMBER.match(raw):
        try:
            raw = _canonical_number(raw)
        except ValueError:
            pass
    if not _NUMBER.match(raw):
        raise ValueError("filter value must be a number")
    return raw


def _cmp(lhs: str, op: str, lit: str) -> str:
    return {
        "is": f"{lhs} = {lit}",
        "is_not": f"{lhs} <> {lit}",
        "gt": f"{lhs} > {lit}",
        "gte": f"{lhs} >= {lit}",
        "lt": f"{lhs} < {lit}",
        "lte": f"{lhs} <= {lit}",
        "before": f"{lhs} < {lit}",
        "on_or_before": f"{lhs} <= {lit}",
        "after": f"{lhs} > {lit}",
        "on_or_after": f"{lhs} >= {lit}",
    }[op]


def _day_predicate(
    lhs: str,
    op: str,
    lo: str,
    hi: str,
    lo2: str | None = None,
    hi2: str | None = None,
) -> str:
    """Date-only timestamp: [lo, hi) is that day. between uses [lo, hi2)."""
    day = f"{lhs} >= {lo} AND {lhs} < {hi}"
    if op == "is":
        return f"({day})"
    if op == "is_not":
        return f"NOT ({day})"
    if op == "before":
        return f"{lhs} < {lo}"
    if op == "on_or_before":
        return f"{lhs} < {hi}"
    if op == "after":
        return f"{lhs} >= {hi}"
    if op == "on_or_after":
        return f"{lhs} >= {lo}"
    if op == "between" and lo2 is not None and hi2 is not None:
        return f"{lhs} >= {lo} AND {lhs} < {hi2}"
    raise ValueError("filter operator is not supported")


def _filter_clause(
    row: dict[str, Any], form: dict[str, Any] | None = None
) -> str | None:
    expr = _single_expr(str(row.get("expr") or ""), "filter")
    if expr:
        return expr
    column = str(row.get("column") or "").strip()
    if not column:
        return None
    lhs, family = _filter_lhs(row, form)
    lhs, family = _apply_date_part(lhs, family, row, form)
    op = str(row.get("op") or "is").strip().lower()
    if op not in _FILTER_OPS:
        raise ValueError("filter operator is not supported")
    allowed = FILTER_FAMILY_OPS.get(family, FILTER_FAMILY_OPS["other"])
    if op not in allowed:
        raise ValueError("filter operator is not supported")
    kind = FILTER_OP_META[op]["value"]
    if op == "is_null":
        return f"{lhs} IS NULL"
    if op == "is_not_null":
        return f"{lhs} IS NOT NULL"
    if op == "is_true":
        return f"{lhs} IS TRUE"
    if op == "is_false":
        return f"{lhs} IS FALSE"
    if op == "is_empty":
        return f"{lhs} = ''"
    if op == "is_not_empty":
        return f"{lhs} <> ''"
    if kind == "none":
        raise ValueError("filter operator is not supported")
    if family == "string" and op in LIKE_OPS:
        tokens = _require_tokens(row)
        like_kind, negated = LIKE_OPS[op]
        return _like_clause(
            lhs,
            tokens,
            kind=like_kind,
            sensitive=_case_sensitive(row, op),
            negated=negated,
        )
    if family == "string" and op in {"is_any_of", "is_none_of"}:
        tokens = _require_tokens(row)
        return _string_in(
            lhs,
            tokens,
            sensitive=_case_sensitive(row, op),
            negated=op == "is_none_of",
        )
    if family == "string" and op in {"is", "is_not"}:
        token = _require_one(row)
        return _string_eq(
            lhs,
            token,
            sensitive=_case_sensitive(row, op),
            negated=op == "is_not",
        )
    if family == "numeric":
        if op in {"is_any_of", "is_none_of"}:
            tokens = _require_tokens(row)
            inner = ", ".join(_part_numeric_lit(row, tok) for tok in tokens)
            if op == "is_any_of":
                return f"{lhs} IN ({inner})"
            return f"{lhs} NOT IN ({inner})"
        if op == "between":
            lo, hi = _require_two(row)
            return (
                f"{lhs} >= {_part_numeric_lit(row, lo)} AND "
                f"{lhs} <= {_part_numeric_lit(row, hi)}"
            )
        return _cmp(lhs, op, _part_numeric_lit(row, _require_one(row)))
    if family == "weekday":
        tokens = _require_tokens(row) if op in {"is_any_of", "is_none_of"} else [_require_one(row)]
        return _enum_compare(
            lhs,
            tokens,
            names=WEEKDAYS,
            label="weekday",
            negated=op in {"is_not", "is_none_of"},
            first=0,
        )
    if family == "monthname":
        tokens = _require_tokens(row) if op in {"is_any_of", "is_none_of"} else [_require_one(row)]
        return _enum_compare(
            lhs,
            tokens,
            names=MONTHS,
            label="month",
            negated=op in {"is_not", "is_none_of"},
            first=1,
        )
    if family == "date":
        if op == "between":
            lo, hi = _require_two(row)
            return (
                f"{lhs} >= {_date_rhs(lo, row, form)} AND "
                f"{lhs} <= {_date_rhs(hi, row, form)}"
            )
        return _cmp(lhs, op, _date_rhs(_require_one(row), row, form))
    if family == "time":
        if op == "between":
            lo, hi = _require_two(row)
            return f"{lhs} >= {_time_lit(lo)} AND {lhs} <= {_time_lit(hi)}"
        return _cmp(lhs, op, _time_lit(_require_one(row)))
    if family == "timestamp":
        time_raw = _parse_time_value(str(row.get("value_time") or ""))
        time_to = _parse_time_value(str(row.get("value_to_time") or ""))
        meta = _date_part_meta(row)
        if meta and meta.get("trunc") == "hour":
            if op == "between":
                lo, hi = _require_two(row)
                return (
                    f"{lhs} >= {_hour_trunc_lit(lo, time_raw)} AND "
                    f"{lhs} <= {_hour_trunc_lit(hi, time_to)}"
                )
            return _cmp(lhs, op, _hour_trunc_lit(_require_one(row), time_raw))
        if op == "between":
            lo, hi = _require_two(row)
            start = _ts_bound(row, form, lo, time_raw)
            if time_to:
                return f"{lhs} >= {start} AND {lhs} <= {_ts_bound(row, form, hi, time_to)}"
            return f"{lhs} >= {start} AND {lhs} < {_ts_bound(row, form, _next_iso(hi), '')}"
        iso = _require_one(row)
        lo = _ts_bound(row, form, iso, time_raw)
        if time_raw:
            return _cmp(lhs, op, lo)
        hi = _ts_bound(row, form, _next_iso(iso), "")
        return _day_predicate(lhs, op, lo, hi)
    raise ValueError("filter operator is not supported")


def _filters_from_form(form: dict[str, Any]) -> str:
    raw = form.get("filters")
    if not raw:
        return ""
    if not isinstance(raw, list):
        raise ValueError("filters must be a list")
    parts: list[tuple[str, str]] = []
    for row in raw:
        if row is None:
            continue
        if not isinstance(row, dict):
            raise ValueError("filters must be objects")
        clause = _filter_clause(row, form)
        if not clause:
            continue
        join = str(row.get("join") or "AND").strip().upper()
        if join not in {"AND", "OR"}:
            join = "AND"
        if not parts:
            join = "AND"
        parts.append((join, clause))
    if not parts:
        return ""
    rest = {join for join, _ in parts[1:]}
    if not rest or rest == {"AND"}:
        return " AND ".join(clause for _, clause in parts)
    acc = parts[0][1]
    for join, clause in parts[1:]:
        acc = f"({acc} {join} {clause})"
    return acc


SERIES_CAP = 8
BREAKDOWN_SLOT_CAP = 3


def _and_filters(
    rows: list[Any], form: dict[str, Any] | None = None
) -> str:
    clauses: list[str] = []
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("filters must be objects")
        clause = _filter_clause(row, form)
        if clause:
            clauses.append(clause)
    return " AND ".join(clauses)


def _card_predicate(
    card: dict[str, Any],
    event_column: str,
    form: dict[str, Any] | None = None,
) -> tuple[str, str]:
    """Event + AND-filters for one card. Label is the event name."""
    event = str(card.get("event") or "").strip()
    names = [event] if event else _event_names_from_form(card)
    filters = card.get("filters") if isinstance(card.get("filters"), list) else []
    parts: list[str] = []
    if names and not event_column:
        raise ValueError("event name requires an event column")
    if event_column and not names:
        raise ValueError("event name is required")
    if event_column and names:
        parts.append(_event_names_clause(event_column, names))
    filt = _and_filters(filters, form)
    if filt:
        parts.append(filt)
    label = " or ".join(names) if names else "Events"
    if not parts:
        return "", label
    return " AND ".join(parts), label


def _unit_predicate(
    unit: dict[str, Any],
    event_column: str,
    form: dict[str, Any] | None = None,
) -> tuple[str, str]:
    """One event series: a card, or a combined (Any-of) series."""
    if not isinstance(unit, dict):
        raise ValueError("series must be objects")
    members = unit.get("members") if unit.get("kind") == "any_of" else None
    if members is None and "any_of" in unit:
        members = unit.get("any_of")
    if members is not None:
        if not isinstance(members, list) or not members:
            raise ValueError("Any of needs at least one event")
        if len(members) > SERIES_CAP:
            raise ValueError("at most 8 events in a series")
        bits: list[str] = []
        labels: list[str] = []
        for member in members:
            if not isinstance(member, dict):
                raise ValueError("series must be objects")
            pred, lab = _card_predicate(member, event_column, form)
            if not pred:
                raise ValueError("event name is required")
            bits.append(f"({pred})" if " AND " in pred else pred)
            labels.append(lab)
        if len(bits) == 1:
            return bits[0], labels[0]
        return "(" + " OR ".join(bits) + ")", " or ".join(labels)
    return _card_predicate(unit, event_column, form)


def _series_units(form: dict[str, Any]) -> list[dict[str, Any]]:
    raw = form.get("series")
    if not isinstance(raw, list) or not raw:
        return []
    if len(raw) > SERIES_CAP:
        raise ValueError("at most 8 event series")
    return raw


def _measure_from_form(
    form: dict[str, Any], unit: dict[str, Any] | None = None
) -> tuple[str, str]:
    """Return ``(on, measure)``. ``property_average`` is the form value for property Average."""
    src: dict[str, Any] = unit if isinstance(unit, dict) and unit.get("measure") else form
    raw = str(src.get("measure") or "uniques").strip().lower()
    on_raw = str(src.get("on") or form.get("on") or "").strip().lower()
    if raw == "property_average" or (on_raw == "property" and raw == "average"):
        return "property", "average"
    if raw in PROPERTY_MEASURES and raw != "average":
        return "property", raw
    if raw in EVENT_MEASURES:
        return "events", raw
    raise ValueError(
        "measure must be total, uniques, average, active, sum, median, or distinct"
    )


ACTIVE_NAMES = {1: "Daily active", 7: "Weekly active", 30: "Monthly active"}
ACTIVE_TAGS = {1: "DAU", 7: "WAU", 30: "MAU"}
ACTIVE_GRAINS = ("day", "week", "month")
# Written once: the Events page fills the same placeholders with the label
# and grain on screen.
ACTIVE_GRAIN_REASON = "Active {plural} are counted over days. Choose Day, Week or Month."
ACTIVE_GRAIN_SNAP_NOTE = (
    "Time grain moved from {grain} to Day: active {plural} are counted over days."
)


def _active_plural(form: dict[str, Any]) -> str:
    """The entity's plural label as Active users copy spells it."""
    words = entity_words(form)
    return words["many"].lower() if words["labelled"] else words["many"]


def active_grain_reason(form: dict[str, Any]) -> str:
    """Why an Active users series refuses a grain finer or other than days."""
    return ACTIVE_GRAIN_REASON.replace("{plural}", _active_plural(form))


def _active_window_days(
    form: dict[str, Any], unit: dict[str, Any] | None = None
) -> int:
    """Trailing window length of an Active users measure (1 to 365 days)."""
    src: dict[str, Any] = unit if isinstance(unit, dict) and unit.get("measure") else form
    raw = src.get("window_days")
    if isinstance(raw, str) and raw.strip().isdigit():
        raw = int(raw.strip())
    if isinstance(raw, bool) or not isinstance(raw, int) or not 1 <= raw <= MAX_WINDOW_DAYS:
        raise ValueError(f"Days must be a whole number from 1 to {MAX_WINDOW_DAYS}")
    return raw


def active_name(window_days: int, plural: str) -> str:
    """Spelled-out label of an Active users series: "Weekly active users (7 days)".
    ``plural`` is spelled as shown: a label lower-cased, an id column as it is."""
    head = ACTIVE_NAMES.get(window_days, "Active")
    days = f"{window_days} day" + ("" if window_days == 1 else "s")
    return f"{head} {plural.strip()} ({days})"


def _active_windows(form: dict[str, Any]) -> list[int]:
    """Window lengths of every Active users series, smallest first, no repeats."""
    units = _series_units(form) or [None]
    wins = {_active_window_days(form, u) for u in units if _unit_is_active(form, u)}
    return sorted(wins)


def active_caption(form: dict[str, Any], now: datetime | None = None) -> str | None:
    """What an Active users point means, or None when no series counts one.

    The one definition: the chart caption and the SQL pane header both show it.
    """
    wins = _active_windows(form)
    if not wins:
        return None
    plural = _active_plural(form)

    def name(w: int) -> str:
        if w in ACTIVE_NAMES:
            return f"{ACTIVE_NAMES[w]} {plural} ({ACTIVE_TAGS[w]})"
        return f"Active {plural} over {w} days"

    def span(w: int) -> str:
        return "on that day" if w == 1 else f"in the {w} days ending that day"

    if len(wins) == 1:
        text = f"{name(wins[0])}: each point counts distinct {plural} active {span(wins[0])}."
    else:
        days = ", ".join(str(w) for w in wins[:-1]) + f" or {wins[-1]}"
        text = (
            f"{', '.join(name(w) for w in wins)}: each point counts distinct {plural} "
            f"active in that series' window ({days} days) ending that day."
        )
    grain = _grain(form)
    if grain in ("week", "month"):
        text += f" A {grain} shows the value on its last day in the range"
        if now is None:
            now = _now_in_zone(form)
        # Only a range that reaches today has a current period to speak of.
        last = window_days(form, now)[1]
        if last is None or last >= now.date():
            text += f"; the current {grain} shows today's value"
        text += "."
    return text


def _unit_is_active(form: dict[str, Any], unit: dict[str, Any] | None) -> bool:
    return _measure_from_form(form, unit)[1] == "active"


def _active_present(form: dict[str, Any]) -> bool:
    """True when any series (or the lone chart-wide measure) is Active users."""
    units = _series_units(form)
    if not units:
        return _unit_is_active(form, None)
    return any(_unit_is_active(form, u) for u in units)


def _roll_flag(form: dict[str, Any]) -> str | None:
    """The column marking an overlay's Active users arms; None when no arm needs one.

    Read from the form, never guessed from a result's columns: a caller may
    group by a column called ``fc_roll``, so ours gives way to it.
    """
    units = _series_units(form)
    if len(units) < 2 or not _active_present(form):
        return None
    dialect = form_kind(form)
    slots = [_breakdown_slot(slot, dialect) for slot, _unit in _subtitle_slots(form)]
    taken = {str(slot[1]).lower() for slot in slots if slot}
    flag = "fc_roll"
    while flag in taken:
        flag += "_"
    return flag


def _bucket_expr(form: dict[str, Any], grain: str) -> str:
    """The x-axis expression over ``fc_event_ts`` at ``grain``.

    The chart and the event volume panel both bucket through this, so a bar
    always sits under its point.
    """
    tz = _sql_string(_reporting_timezone(form))
    kind = _event_time_kind(form)
    # `as_instant` has already applied the column's own zone or epoch, so the
    # bucket must not apply it again: it reads an instant (a TIMESTAMP on
    # BigQuery, a TIMESTAMP_TZ on Snowflake). "reporting" keeps its name,
    # because its wall clock was never converted.
    bucket_kind = _instant_kind(kind)
    if grain == "hour":
        return f"factcat_hour_trunc(fc_event_ts, {tz}, '{bucket_kind}')"
    if grain == "hour_of_day":
        return f"factcat_hour_of_day(fc_event_ts, {tz}, '{bucket_kind}')"
    if grain == "day_of_week":
        return f"factcat_dow(fc_event_ts, {tz}, '{bucket_kind}')"
    return f"CAST({_ps('fc_event_ts', grain, form, 0, bucket_kind)} AS DATE)"


def spec_from_form(
    form: dict[str, Any],
    *,
    unit: dict[str, Any] | None = None,
    managed: Any = None,
) -> EventsSpec:
    table = _ident_table(str(form.get("table") or ""), "table")
    entity = (form.get("entity") or "").strip()
    if not entity:
        raise ValueError("entity is required (no default column)")
    entity = _ident_column(entity, "entity")
    event_time_col = _ident_column(str(form.get("event_time") or ""), "event_time")
    grain = _grain(form)
    exact_raw = form.get("exact")
    exact = exact_raw in (True, "true", "on", "1", 1)

    event_column = (form.get("event_column") or "").strip()
    if unit is None:
        units = _series_units(form)
        if len(units) > 1:
            raise ValueError("overlay series need a UNION query")
        if len(units) == 1:
            unit = units[0]
    on, measure = _measure_from_form(form, unit)
    window_days = 1
    report_from = report_until = None
    if measure == "active":
        if grain not in ACTIVE_GRAINS:
            raise ValueError(active_grain_reason(form))
        window_days = _active_window_days(form, unit)
        start, end = _window_recipes(form)
        if start[0] != "date" or (end is not None and end[0] != "date"):
            raise ValueError(active_grain_reason(form))
        report_from = start[1]
        # Never report days after today: a window that runs to now, or a
        # custom range ending in the future, would otherwise show the days
        # while the window empties. Earlier ends stay as they are.
        tomorrow = f"factcat_date_shift({_today_sql(form)}, 1)"
        report_until = tomorrow if end is None else f"LEAST({end[1]}, {tomorrow})"
    clauses = _time_clauses(form, event_time_col, lookback_days=window_days - 1)
    if unit is not None:
        pred, _label = _unit_predicate(unit, event_column, form)
        if pred:
            clauses.append(pred)
    else:
        event_clause = _event_clause(form)
        if event_clause:
            clauses.append(event_clause)
        filter_group = _filters_from_form(form)
        if filter_group:
            clauses.append(filter_group)
    event_time = _event_time_lhs(event_time_col, form)

    of_src = unit if isinstance(unit, dict) and unit.get("measure") else form
    of = _of_from_form(of_src, measure=measure) if on == "property" else None
    if on == "property" and not of:
        raise ValueError("of is required for property measures")

    breakdowns, breakdown_labels = _breakdown_from_form(
        form, unit=unit, managed=managed
    )
    # The live-tail bound compares the stored column so partitions prune;
    # only set when an index is attached, so every other spec is unchanged.
    attached = any(
        isinstance(b, Breakdown) and b.values_table is not None for b in breakdowns
    )
    event_time_column = (
        _window_time_lhs(event_time_col, form) if attached else None
    )
    # Legacy payloads still send a spec-level breakdown_at; slots without
    # a value_at already folded it in (_slot_breakdown). The spec must NOT
    # receive the legacy value: a plain-string entry means an explicit
    # each-event + leave choice, and forwarding "first" would silently
    # promote it. Validate the incoming field for junk, forward "rows".
    breakdown_at = str(form.get("breakdown_at") or "rows").strip().lower()
    if breakdown_at not in BREAKDOWN_AT:
        raise ValueError("breakdown_at must be rows, first, last, or carried")

    # Days are the unit of an active count; Week and Month reduce to a
    # point per period afterwards (collapse_active_rows).
    bucket = _bucket_expr(form, "day" if measure == "active" else grain)
    return EventsSpec(
        table=table,
        entity=entity,
        event_time=event_time,
        measure=measure,  # type: ignore[arg-type]
        on=on,  # type: ignore[arg-type]
        of=of,
        bucket=bucket,
        where=" AND ".join(clauses),
        exact=exact,
        breakdowns=breakdowns,
        breakdown_at="rows",
        breakdown_labels=breakdown_labels,
        top_n=_top_n(form),
        include_other=_bool(form, "include_other", True),
        event_time_column=event_time_column,
        window_days=window_days,
        report_from=report_from,
        report_until=report_until,
    )


def query_row_limit(form: dict[str, Any]) -> int:
    """Crash fuse on aggregated result rows. Most recent N."""
    raw = form.get("query_row_limit_run")
    if raw in (None, ""):
        raw = form.get("query_row_limit", DEFAULT_QUERY_ROW_LIMIT)
    if raw in (None, ""):
        raw = DEFAULT_QUERY_ROW_LIMIT
    try:
        n = int(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError("query_row_limit must be an integer") from exc
    if n < 1:
        raise ValueError("query_row_limit must be at least 1")
    return n


def _indent_sql(sql: str, n: int = 4) -> str:
    pad = " " * n
    return "\n".join(pad + line if line else line for line in sql.splitlines())


def _series_arm_sql(
    inner: str,
    spec,
    label: str,
    alias: str,
    dialect: str,
    extra_cols: tuple[str, ...] = (),
    roll_flag: str | None = None,
    cmp: int | None = None,
    named: bool = True,
) -> str:
    """Wrap one Events aggregation so overlay UNION ALL has bucket, series, value.

    ``roll_flag`` names a flag column (``_roll_flag``): 1 marks an Active
    users arm, whose daily rows ``collapse_active_rows`` reduces at Week
    and Month grain. None adds no column.

    ``cmp`` (0 or 1) adds the ``fc_cmp`` flag column: 1 marks an arm over
    the earlier window of a comparison. ``named=False`` leaves ``series``
    out, for a chart of one card.

    With ``extra_cols`` the groups stay their own columns and ``series`` is the
    event label; without them the groups are joined into ``series``.
    """
    # Per dialect: BigQuery reads a backslash escape inside a string, so doubling quotes is not enough.
    quoted = exp.Literal.string(label).sql(dialect=dialect)
    body = _indent_sql(inner.rstrip(), 4)
    if spec.breakdowns and not extra_cols:
        # CONCAT of a NULL is NULL on BigQuery and Snowflake, which would
        # merge every event's missing group into one line.
        parts = [quoted] + [
            f"COALESCE({as_text(lab, dialect)}, '(null)')" for lab in spec.bd_labels()
        ]
        series_expr = "CONCAT(" + ", ' · ', ".join(parts) + ")"
    else:
        series_expr = quoted
    extra = "".join(f", {col}" for col in extra_cols)
    if roll_flag is not None:
        extra = f", {int(spec.measure == 'active')} AS {roll_flag}" + extra
    if cmp is not None:
        extra = f", {int(cmp)} AS {COMPARE_FLAG}" + extra
    if not named:
        return (
            f"SELECT\n"
            f"  bucket{extra},\n"
            f"  value\n"
            f"FROM (\n{body}\n) AS {alias}"
        )
    return (
        f"SELECT\n"
        f"  bucket,\n"
        f"  {series_expr} AS series{extra},\n"
        f"  value\n"
        f"FROM (\n{body}\n) AS {alias}"
    )


# --- Wording of a result: series names, subtitle, footnotes -------------------
#
# The server writes these from the form that ran. The words follow the user's
# Preferences, which the app adds to the form as ``vocab`` and ``sql_case``.


def form_wording(form: dict[str, Any]) -> tuple[str, str]:
    """``(vocab, sql_case)`` the form's result is worded in."""
    vocab = "sql" if str(form.get("vocab") or "") == "sql" else "plain"
    case = "lower" if str(form.get("sql_case") or "") == "lower" else "upper"
    return vocab, case


def _worded(template: str, values: dict[str, list[Segment]] | None = None) -> list[Segment]:
    """``template`` as segments, each ``{name}`` replaced by its own segments.

    Backtick marks in the template become ``sql`` segments; a value arrives
    as segments, so caller SQL is never put inside marks it might contain.
    """
    out: list[Segment] = []

    def add(seg: Segment) -> None:
        if "text" in seg and not seg["text"]:
            return
        if "text" in seg and out and "text" in out[-1]:
            out[-1] = {"text": out[-1]["text"] + seg["text"]}
        else:
            out.append(dict(seg))

    for piece in re.split(r"(\{\w+\})", template):
        name = piece[1:-1] if piece.startswith("{") and piece.endswith("}") else None
        if name is not None and values and name in values:
            for seg in values[name]:
                add(seg)
            continue
        for i, part in enumerate(SQL_MARK.split(piece)):
            add({"sql": part} if i % 2 else {"text": part})
    return out


def _named(name: str, vocab: str) -> Segment:
    """A column or event name: marked as SQL in the SQL wording only."""
    return {"sql": name} if vocab == "sql" else {"text": name}


def _worded_text(parts: list[Segment]) -> str:
    return "".join(seg.get("text", seg.get("sql", "")) for seg in parts)


def _filter_subject(row: dict[str, Any]) -> str:
    subject = str(row.get("column") or "").strip()
    key = str(row.get("json_key") or "").strip()
    if key:
        subject = f"{subject}.{key.removeprefix('$.')}"
    meta = _date_part_meta(row)
    if meta:
        part = re.sub(r"\s*\(.*\)$", "", str(meta.get("label") or "")).lower()
        subject = f"{part} of {subject}"
    return subject


def _filter_value_words(row: dict[str, Any], op: str) -> str:
    kind = FILTER_OP_META[op]["value"]
    if kind == "none":
        return ""
    if kind == "list":
        return ", ".join(_tokens_from_row(row))
    first = " ".join(
        v for v in (str(row.get("value") or "").strip(), str(row.get("value_time") or "").strip()) if v
    )
    if kind == "two":
        second = " ".join(
            v
            for v in (str(row.get("value_to") or "").strip(), str(row.get("value_to_time") or "").strip())
            if v
        )
        return f"{first} and {second}"
    return first


def filter_words(row: dict[str, Any], form: dict[str, Any]) -> tuple[str, list[Segment], str] | None:
    """One filter as ``(identity, plain, sql shown)``; None for a row with nothing set.

    The identity is the generated clause as sqlglot prints it: two series share
    a filter when theirs match, whatever spacing or keyword case was typed.
    """
    sql = _filter_clause(row, form)
    if not sql:
        return None
    kind = form_kind(form)
    key = _clause_identity(sql, kind)
    shown = apply_sql_keyword_case(sql, kind, form_wording(form)[1])
    if str(row.get("expr") or "").strip():
        return key, [{"sql": sql}], shown
    op = str(row.get("op") or "is").strip().lower()
    label = str(FILTER_OP_META[op]["label"]).replace(" (inclusive)", "")
    words = " ".join(w for w in (_filter_subject(row), label, _filter_value_words(row, op)) if w)
    return key, [{"text": words}], shown


def _clause_identity(sql: str, kind: str) -> str:
    try:
        return sqlglot.parse_one(sql, read=kind).sql(dialect=kind)
    except Exception:  # noqa: BLE001 - a clause sqlglot cannot read still has its own text
        return " ".join(sql.split())


def _unit_filter_words(unit: dict[str, Any], form: dict[str, Any]) -> list[tuple[str, list[Segment], str]]:
    """A series' own filters. An Any-of series has those every member shares."""
    members = unit.get("members") if unit.get("kind") == "any_of" else None
    if members is None and "any_of" in unit:
        members = unit.get("any_of")
    cards = [m for m in members if isinstance(m, dict)] if isinstance(members, list) else [unit]
    per_card: list[list[tuple[str, list[Segment], str]]] = []
    for card in cards:
        rows = card.get("filters") if isinstance(card.get("filters"), list) else []
        words = [w for w in (filter_words(r, form) for r in rows if isinstance(r, dict)) if w]
        per_card.append(words)
    if not per_card:
        return []
    common = set.intersection(*({w[0] for w in words} for words in per_card))
    seen: set[str] = set()
    out = []
    for w in per_card[0]:
        if w[0] in common and w[0] not in seen:
            seen.add(w[0])
            out.append(w)
    return out


def _chart_filter_words(form: dict[str, Any]) -> tuple[list[tuple[str, list[Segment], str]], list[list[tuple[str, list[Segment], str]]]]:
    """``(shared, own)``: filters every series has, and each series' others."""
    units = _series_units(form)
    if not units:
        rows = form.get("filters") if isinstance(form.get("filters"), list) else []
        return [w for w in (filter_words(r, form) for r in rows if isinstance(r, dict)) if w], []
    words = [_unit_filter_words(unit, form) for unit in units]
    common = set.intersection(*({w[0] for w in ws} for ws in words))
    shared = [w for w in words[0] if w[0] in common]
    return shared, [[w for w in ws if w[0] not in common] for ws in words]


def _arm_names(
    form: dict[str, Any],
    unit: dict[str, Any],
    own: list[tuple[str, list[Segment], str]],
) -> tuple[str, list[Segment]]:
    """One overlay card's name: the plain label its rows carry as ``series``,
    and the same name in SQL wording, for display only.

    ``own`` are the card's filters no other card shares: they are what tells
    two cards on one event apart, so they join its name.
    """
    _pred, event = _unit_predicate(
        unit, (form.get("event_column") or "").strip(), form
    )
    plain, sql = event, [{"text": event}]
    if own:
        plain += " · " + " and ".join(_worded_text(words) for _id, words, _shown in own)
        joiner = " and " if form_wording(form)[1] == "lower" else " AND "
        sql += [{"text": " · "}, {"sql": joiner.join(shown for _id, _words, shown in own)}]
    if _unit_is_active(form, unit):
        # Two cards on one event differ only by window; the name keeps
        # their lines apart.
        plural = _active_plural(form)
        tail = f" · {active_name(_active_window_days(form, unit), plural)}"
        plain += tail
        sql.append({"text": tail})
    return plain, sql


def _arm_label(form: dict[str, Any], unit: dict[str, Any], own=()) -> str:
    """The ``series`` value of one overlay card's rows: always plain wording,
    so a display preference never reaches the generated SQL."""
    return _arm_names(form, unit, list(own))[0]


def series_names(form: dict[str, Any]) -> list[dict[str, Any]]:
    """Each overlay arm's ``label`` (its ``series`` value) with its display name
    in each wording, ``plain`` and ``sql`` segments; [] for one series.

    Two cards left with one label (the same event, filters and window) are
    numbered, or their rows would merge into one line.
    """
    units = _series_units(form)
    if len(units) < 2:
        return []
    _shared, own = _chart_filter_words(form)
    names = [_arm_names(form, unit, mine) for unit, mine in zip(units, own)]
    seen: dict[str, int] = {}
    out = []
    for plain, sql in names:
        seen[plain] = seen.get(plain, 0) + 1
        tail = "" if seen[plain] == 1 else f" ({seen[plain]})"
        label = plain + tail
        out.append({"label": label, "plain": [{"text": label}],
                    "sql": sql + ([{"text": tail}] if tail else [])})
    return out


def series_labels(form: dict[str, Any]) -> list[str]:
    """The ``series`` value of each overlay arm, in card order; [] for one series.

    The run returns it so the chart can order lines by card, not by which
    row the warehouse happened to send first.
    """
    return [name["label"] for name in series_names(form)]


def _slot_name(slot: dict[str, Any], vocab: str) -> list[Segment] | None:
    """A breakdown slot's column as the subtitle names it."""
    expr = str(slot.get("breakdown_expr") or slot.get("expr") or "").strip()
    if expr:
        return [{"sql": expr}]
    column = str(slot.get("breakdown_column") or slot.get("column") or "").strip()
    if not column:
        return None
    key = str(slot.get("breakdown_json_key") or slot.get("json_key") or "").strip()
    if key:
        column = f"{column}.{key.removeprefix('$.')}"
    return [_named(column, vocab)]


def _subtitle_slots(form: dict[str, Any]) -> list[tuple[dict[str, Any], dict[str, Any] | None]]:
    """Every breakdown slot on the chart, with the card it rides in per-series mode."""
    units = _series_units(form)
    if units and _bool(form, "breakdown_by_series"):
        return [(slot, unit) for unit in units for slot in _breakdown_slot_dicts(unit)]
    return [(slot, None) for slot in _breakdown_slot_dicts(form)]


def _as_of_clause(
    slot: dict[str, Any], form: dict[str, Any], copy: dict[str, Any]
) -> list[Segment] | None:
    vocab = form_wording(form)[0]
    name = _slot_name(slot, vocab)
    if name is None:
        return None
    value_at, missing = _slot_semantics(slot, form)
    if value_at == "event" and missing != "fill":
        return None
    fill_expr = str(slot.get("fill_from_expr") or "").strip()
    fill_event = str(slot.get("fill_from_event") or "").strip()
    source: list[Segment] | None = None
    if fill_expr:
        source = _worded(copy["sub_fill_expr"], {"expr": [{"sql": fill_expr}]})
    elif fill_event == FILL_FROM_CHARTED:
        source = [{"text": copy["sub_fill_charted"]}]
    elif fill_event == FILL_FROM_SERIES:
        source = [{"text": copy["sub_fill_series"]}]
    elif fill_event:
        source = [_named(fill_event, vocab)]
    if value_at == "event":
        # Each event's own value, with a missing one filled: the fill decides grouping.
        return _worded(copy["sub_filled_only"], {"col": name, "source": source or [{"text": copy["sub_fill_any"]}]})
    parts = _worded(copy["sub_as_of"], {"col": name, "at": [{"text": copy[f"sub_at_{value_at}"]}]})
    if source:
        parts += _worded(copy["sub_filled"], {"source": source})
    return parts


def chart_subtitle(form: dict[str, Any], *, cut: bool = False) -> list[dict[str, Any]]:
    """What the chart counted that its picture does not show, as clauses.

    In order: filters every series shares (one clause each, so the page can
    fold the overflow into "+N more filters"), the Top N cut when ``cut``
    says the result may have had more values than N, then any value read as
    of a moment other than each event or filled from history. Empty when none
    applies. Each clause is
    ``{"kind", "parts"}``, its parts caption segments (``text`` or ``sql``).
    Funnel and Retention call this with their own forms.
    """
    vocab, case = form_wording(form)
    copy = explain_copy(vocab, case)
    clauses: list[dict[str, Any]] = []
    shared, _own = _chart_filter_words(form)
    for i, (_sql, plain, shown) in enumerate(shared):
        if vocab == "sql":
            lead = "WHERE " if i == 0 else "AND "
            lead = apply_sql_keyword_case(lead, form_kind(form), case)
            parts = [{"sql": lead + shown}]
        else:
            parts = plain
        clauses.append({"kind": "filter", "parts": parts})
    slots = _subtitle_slots(form)
    if cut:
        names: list[list[Segment]] = []
        for slot, _unit in slots:
            name = _slot_name(slot, vocab)
            if name and name not in names:
                names.append(name)
        if names:
            col: list[Segment] = []
            for i, name in enumerate(names):
                col += ([{"text": ", "}] if i else []) + name
            key = "sub_top_other" if _bool(form, "include_other", True) else "sub_top"
            clauses.append({
                "kind": "cut",
                "parts": _worded(copy[key], {"n": [{"text": str(_top_n(form))}], "col": col}),
            })
    seen: list[str] = []
    for slot, _unit in slots:
        parts = _as_of_clause(slot, form, copy)
        if parts and _worded_text(parts) not in seen:
            seen.append(_worded_text(parts))
            clauses.append({"kind": "as_of", "parts": parts})
    return clauses


def _row_groups(
    row: dict[str, Any], labels: list[str], flag: str | None
) -> tuple[str, tuple[Any, ...]]:
    """``(series label, group values)`` of one result row."""
    keys = [
        k for k in row
        if k not in ("bucket", "value", "series", "incomplete", flag)
    ]
    series = str(row.get("series") or "")
    arm = ""
    for label in labels:
        if (series == label or series.startswith(label + " · ")) and len(label) > len(arm):
            arm = label
    if keys:
        return arm, tuple(row.get(k) for k in keys)
    rest = series[len(arm) + 3:] if arm and series != arm else ("" if arm else series)
    return arm, tuple(rest.split(" · ")) if rest else ()


def top_n_cut(form: dict[str, Any], rows: list[dict[str, Any]]) -> bool:
    """Whether a breakdown kept only the top N of more values than N.

    With Show (other) on, an (other) group says so. With it off the rest is
    dropped in the warehouse, so a series that filled all N groups may or may
    not have been cut; the subtitle then names the Top N and claims nothing
    about the rest.
    """
    if not any(_slot_name(slot, "plain") for slot, _unit in _subtitle_slots(form)):
        return False
    labels = series_labels(form)
    flag = _roll_flag(form)
    groups: dict[str, set[tuple[Any, ...]]] = {}
    for row in rows:
        arm, values = _row_groups(row, labels, flag)
        if not values:
            continue
        if OTHER_LABEL in values:
            return True
        if all(v is None or v == "(null)" for v in values):
            continue
        groups.setdefault(arm, set()).add(values)
    if _bool(form, "include_other", True):
        return False
    n = _top_n(form)
    return any(len(found) >= n for found in groups.values())


_DISTINCT_COUNTS = {("events", "uniques"), ("events", "average"), ("events", "active"), ("property", "distinct")}


def chart_footnotes(form: dict[str, Any]) -> list[str]:
    """Caveats on how exact the numbers are, and calendar settings that move period edges."""
    copy = explain_copy(*form_wording(form))
    notes: list[str] = []
    units = _series_units(form) or [None]
    exact = form.get("exact") in (True, "true", "on", "1", 1)
    if not exact and any(_measure_from_form(form, u) in _DISTINCT_COUNTS for u in units):
        notes.append(copy["foot_approx"])
    zone = _reporting_timezone(form)
    if zone != "UTC":
        notes.append(copy["foot_zone"].replace("{zone}", zone))
    if _grain(form) == "week" and _week_start(form) != "monday":
        notes.append(copy["foot_week"].replace("{day}", _week_start(form).capitalize()))
    return notes


SHARED_TOP = "fc_shared_top"


def _shared_pick_sql(
    form: dict[str, Any], specs: list[EventsSpec], dialect: str
) -> str:
    """The overlay's one top-N pick, ranked by the chart-wide measure.

    A card's own measure still sets its values; it does not reorder the axis.
    An Active card ranks by volume over its scan, lookback included; its
    window and report days belong to the Active measure only.
    """
    on, measure = _measure_from_form(form)
    of = _of_from_form(form, measure=measure) if on == "property" else ""
    if not (on == "property" and measure == "sum" and of):
        on, measure, of = "events", "total", ""
    rank_specs = [
        dataclasses.replace(
            spec, on=on, measure=measure, of=of or None,
            window_days=1, report_from=None, report_until=None,
        )
        for spec in specs
    ]
    return shared_top_labels_sql(rank_specs, dialect)


ROW_CAP_NOTE = '-- safety cap, not meant to be hit; adjust "Most rows in a result" in Setup'


def events_sql_from_form(form: dict[str, Any], *, managed: Any = None) -> str:
    """Events SQL with a result-row crash fuse (most recent rows).

    ``managed`` is a ``managed.Plan`` (or None): columns it holds an index
    for read their recorded values from ``fc_column_index``.
    """
    dialect = form_kind(form)
    if compare_mode(form):
        return _compare_sql(form, dialect, managed)
    units = _series_units(form)
    if len(units) > 1:
        specs = [spec_from_form(form, unit=unit, managed=managed) for unit in units]
        label_sets = [spec.bd_labels() for spec in specs]
        shared = (
            label_sets[0]
            if label_sets and label_sets[0] and all(s == label_sets[0] for s in label_sets)
            else ()
        )
        # A chart-wide group-by is one axis: every arm folds against one pick
        # ranked over all arms' rows. Per-series mode keeps each card's own.
        pick = (
            _shared_pick_sql(form, specs, dialect)
            if specs[0].breakdowns and not _bool(form, "breakdown_by_series")
            else None
        )
        arms: list[str] = []
        roll_flag = _roll_flag(form)
        for i, (spec, label) in enumerate(zip(specs, series_labels(form))):
            inner = events_sql(
                spec,
                dialect=dialect,
                top_labels_sql=f"SELECT * FROM {SHARED_TOP}" if pick else None,
            )
            arms.append(
                _series_arm_sql(
                    inner,
                    spec,
                    label,
                    f"_fc_arm_{i}",
                    dialect,
                    extra_cols=shared,
                    roll_flag=roll_flag,
                )
            )
        sql = "\nUNION ALL\n".join(arms)
        if pick:
            sql = f"WITH {SHARED_TOP} AS (\n{_indent_sql(pick, 4)}\n)\n{sql}"
    elif len(units) == 1:
        sql = events_sql(
            spec_from_form(form, unit=units[0], managed=managed), dialect=dialect
        )
    else:
        sql = events_sql(spec_from_form(form, managed=managed), dialect=dialect)
    grain = str(form.get("grain") or "day").strip().lower()
    return _row_fused(sql, form, grain)


def _compare_sql(form: dict[str, Any], dialect: str, managed: Any) -> str:
    """One statement over both windows of a comparison, each under its own fuse.

    Every card is an arm twice, flagged ``fc_cmp`` 0 (the chart's window)
    and 1 (the earlier one). Each top-N pick reads the chart's window only
    and both windows fold against it, so a line means the same groups in both.
    """
    grain = _grain(form)
    units: list[dict[str, Any] | None] = list(_series_units(form)) or [None]
    overlay = len(units) > 1
    now_specs = [spec_from_form(form, unit=unit, managed=managed) for unit in units]
    old = earlier_form(form)
    old_specs = [spec_from_form(old, unit=unit, managed=managed) for unit in units]
    _compare_span(form, _now_in_zone(form))
    label_sets = [spec.bd_labels() for spec in now_specs]
    for label in (lab for labels in label_sets for lab in labels):
        if label.lower() in _COMPARE_RESERVED:
            raise ValueError(
                f'A chart grouped by a column named "{label}" cannot carry a '
                "comparison: the comparison uses that name."
            )
    shared = (
        label_sets[0]
        if label_sets[0] and all(s == label_sets[0] for s in label_sets)
        else ()
    )
    # Each arm reads its pick by name, as the chart-wide pick already is. A
    # warehouse that evaluated an approximate pick again per reference could
    # fold a borderline group differently in one arm; the exact pick cannot.
    picks: list[tuple[str, str]] = []
    tops: list[str | None]
    if overlay and now_specs[0].breakdowns and not _bool(form, "breakdown_by_series"):
        picks.append((SHARED_TOP, _shared_pick_sql(form, now_specs, dialect)))
        tops = [SHARED_TOP] * len(units)
    else:
        tops = []
        for i, spec in enumerate(now_specs):
            name = f"fc_pick_{i}" if spec.breakdowns else None
            if name:
                # A one-spec shared pick is the card's own pick, given a name.
                picks.append((name, shared_top_labels_sql([spec], dialect)))
            tops.append(name)
    labels = series_labels(form) if overlay else [""]
    roll_flag = _roll_flag(form)

    def window(specs: list[EventsSpec], cmp: int, tag: str) -> str:
        arms = []
        for i, (spec, label) in enumerate(zip(specs, labels)):
            inner = events_sql(
                spec,
                dialect=dialect,
                top_labels_sql=f"SELECT * FROM {tops[i]}" if tops[i] else None,
            )
            arms.append(
                _series_arm_sql(
                    inner,
                    spec,
                    label,
                    f"_fc_{tag}_arm_{i}",
                    dialect,
                    extra_cols=shared if overlay else spec.bd_labels(),
                    roll_flag=roll_flag,
                    cmp=cmp,
                    named=overlay,
                )
            )
        limited = _row_limited("\nUNION ALL\n".join(arms), form, grain)
        return f"SELECT * FROM (\n{limited}\n) AS _fc_{tag}"

    both = f"{window(now_specs, 0, 'now')}\nUNION ALL\n{window(old_specs, 1, 'before')}"
    sql = (
        f"SELECT * FROM (\n{_indent_sql(both, 2)}\n) AS _fc_windows\n"
        f"ORDER BY {COMPARE_FLAG}, {_fuse_order(grain)}"
    )
    if picks:
        ctes = ",\n".join(f"{name} AS (\n{_indent_sql(body, 4)}\n)" for name, body in picks)
        sql = f"WITH {ctes}\n{sql}"
    return sql


def _fuse_order(grain: str) -> str:
    return (
        "bucket"
        if grain == "hour" or grain in _CYCLIC_GRAINS
        else "CAST(bucket AS DATE)"
    )


def _row_limited(sql: str, form: dict[str, Any], grain: str) -> str:
    """The most recent rows of ``sql``, up to the result-row limit.

    A cyclic grain has no most recent: which of its rows are kept is arbitrary.
    """
    n = query_row_limit(form)
    inner = _indent_sql(sql.rstrip(), 4)
    recent = "" if grain in _CYCLIC_GRAINS else f"  ORDER BY {_fuse_order(grain)} DESC\n"
    return (
        f"  SELECT * FROM (\n{inner}\n  ) AS _fc_inner\n"
        f"{recent}"
        f"  LIMIT {n} {ROW_CAP_NOTE}"
    )


def _row_fused(sql: str, form: dict[str, Any], grain: str) -> str:
    """``sql`` under the result-row crash fuse, keeping the most recent rows."""
    return (
        f"SELECT * FROM (\n{_row_limited(sql, form, grain)}\n) AS _fc_recent\n"
        f"ORDER BY {_fuse_order(grain)}"
    )


# --- Event volume panel -------------------------------------------------------
#
# Rows per charted event name per period, unfiltered, over the chart's range,
# so a missing or partial load is visible beside the numbers it distorts.

VOLUME_EVENT = "fc_event"
VOLUME_MIN_PERIODS = 4
# A cycle folds time onto itself and would hide a gap, so the panel unrolls it.
_VOLUME_GRAIN = {"day_of_week": "day", "hour_of_day": "hour"}
_WEEKDAY_ABBR = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_WEEKDAY_NAME = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def volume_grain(form: dict[str, Any]) -> str:
    grain = _grain(form)
    return _VOLUME_GRAIN.get(grain, grain)


def volume_names(form: dict[str, Any]) -> list[str]:
    """Every event name on the cards, "Any of" members split, first card first.

    Empty when no event-name column is mapped: the panel then counts all rows.
    """
    if not str(form.get("event_column") or "").strip():
        return []
    names = _charted_event_names(form)
    if not names:
        raise ValueError("event name is required")
    return names


def volume_cards(form: dict[str, Any], names: list[str]) -> list[int]:
    """For each name, the index of the first card that names it (its colour)."""
    units = _series_units(form)
    out: list[int] = []
    for name in names:
        idx = next((i for i, u in enumerate(units) if name in _unit_event_names(u)), 0)
        out.append(idx)
    return out


def volume_spec_from_form(
    form: dict[str, Any],
) -> tuple[EventsSpec, list[str], str]:
    """The panel's query as an ``EventsSpec``: ``COUNT(*)`` per name per period.

    Card filters, the group-by, the measure and an Active users lookback are
    deliberately absent: the question is whether rows arrived in the range shown.
    """
    table = _ident_table(str(form.get("table") or ""), "table")
    entity = (form.get("entity") or "").strip()
    if not entity:
        raise ValueError("entity is required (no default column)")
    entity = _ident_column(entity, "entity")
    event_time_col = _ident_column(str(form.get("event_time") or ""), "event_time")
    grain = volume_grain(form)
    names = volume_names(form)
    clauses = _time_clauses(form, event_time_col)
    breakdowns: tuple[str, ...] = ()
    labels: tuple[str, ...] = ()
    if names:
        event_column = _ident_column(str(form.get("event_column")).strip(), "event_column")
        clauses.append(_event_names_clause(event_column, names))
        breakdowns = (event_column,)
        labels = (VOLUME_EVENT,)
    # ``COUNT(*)`` never reads the entity. Live verdict (BigQuery dry run,
    # 2026-12-06): it is pruned, and the panel bills only the time and event-name columns.
    spec = EventsSpec(
        table=table,
        entity=entity,
        event_time=_event_time_lhs(event_time_col, form),
        measure="total",
        bucket=_bucket_expr(form, grain),
        where=" AND ".join(clauses),
        exact=True,
        breakdowns=breakdowns,
        breakdown_labels=labels,
        top_n=max(1, len(names)),
        include_other=False,
    )
    return spec, names, grain


def volume_sql_from_form(form: dict[str, Any]) -> str:
    """Panel SQL under the same row fuse as the chart."""
    spec, names, grain = volume_spec_from_form(form)
    dialect = form_kind(form)
    top = None
    if names:
        # The names themselves are the pick, so no ranking pass scans the table.
        top = transpile(
            " UNION ALL ".join(f"SELECT {_sql_string(n)} AS fc_bd_0" for n in names),
            dialect,
        )
    return _row_fused(events_sql(spec, dialect=dialect, top_labels_sql=top), form, grain)


def _volume_key_text(key: date | datetime) -> str:
    if isinstance(key, datetime):
        return key.strftime("%Y-%m-%d %H:%M:%S")
    return key.isoformat()


def _volume_slot(bucket: str, grain: str) -> int | None:
    """The seasonal slot a period is compared within: weekday at Day, hour of day at Hour."""
    if grain == "day":
        return date.fromisoformat(bucket[:10]).weekday()
    if grain == "hour":
        return int(bucket[11:13])
    return None


def _median(values: list[int]) -> float:
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return float(ordered[mid])
    return (ordered[mid - 1] + ordered[mid]) / 2


def volume_rows(
    rows: list[dict[str, Any]],
    form: dict[str, Any],
    names: list[str],
    now: datetime,
    *,
    truncated: bool = False,
) -> list[dict[str, Any]]:
    """Every period of the range for every name, with flags.

    A period with no rows is 0, the current period is partial and never
    flagged, and a complete period is ``empty``, ``low`` (half or less) or
    ``high`` (one and a half times or more) against that name's typical
    period: the median of its other complete non-zero periods, of the same
    weekday at Day grain or the same hour of day at Hour grain when two or
    more of those exist. An event with rows in fewer than half its complete
    periods is sparse: its empty periods are not flagged.
    """
    grain = volume_grain(form)
    grid = _period_grid(form, grain, now)
    labels: list[str | None] = list(names) if names else [None]
    counts: dict[tuple[Any, str | None], int] = {}
    for row in rows:
        key = _period_key(row.get("bucket"), grain)
        if key is None:
            continue
        name = row.get(VOLUME_EVENT) if names else None
        if names and name not in names:
            continue
        counts[(key, name)] = counts.get((key, name), 0) + int(row.get("value") or 0)
    in_grid = set(grid)
    order = list(grid)
    if truncated and counts:
        # Under the fuse the earliest periods were cut: fill nothing before what came back.
        earliest = min(key for key, _name in counts)
        order = sorted({k for k in grid if k > earliest} | {k for k, _n in counts})
    out: list[dict[str, Any]] = []
    for key in order:
        for name in labels:
            if (key, name) not in counts and key not in in_grid:
                continue
            out.append(
                {
                    "bucket": _volume_key_text(key),
                    "event": name,
                    "rows": counts.get((key, name), 0),
                }
            )
    out = annotate_incomplete(out, form, now=now, grain=grain, counts=True)
    for row in out:
        row.update(flag=None, typical=None, same_weekday=False, same_hour=False)
    for name in labels:
        own = [r for r in out if r["event"] == name and not r["incomplete"]]
        if len(own) < VOLUME_MIN_PERIODS:
            continue
        # A mostly empty event has quiet periods by nature; only its swings flag.
        sparse = 2 * sum(1 for r in own if r["rows"] > 0) < len(own)
        for row in own:
            others = [r for r in own if r is not row and r["rows"] > 0]
            slot = _volume_slot(row["bucket"], grain)
            if slot is not None:
                same = [r for r in others if _volume_slot(r["bucket"], grain) == slot]
                if len(same) >= 2:
                    others = same
                    row["same_weekday" if grain == "day" else "same_hour"] = True
            if not others:
                continue
            typical = _median([r["rows"] for r in others])
            row["typical"] = typical
            if row["rows"] == 0:
                if not sparse:
                    row["flag"] = "empty"
            elif 2 * row["rows"] <= typical:
                row["flag"] = "low"
            elif 2 * row["rows"] >= 3 * typical:
                row["flag"] = "high"
    return out


def volume_unusual(rows: list[dict[str, Any]]) -> int:
    """How many periods carry at least one flag."""
    return len({r["bucket"] for r in rows if r.get("flag")})


def _approx(value: float) -> str:
    # Half up, as the page's Math.round, so the sentence and the tooltip agree.
    if value >= 10 or float(value).is_integer():
        return f"{math.floor(value + 0.5):,}"
    return f"{value:.1f}"


def _volume_when(bucket: str, grain: str, today: date) -> str:
    d = date.fromisoformat(bucket[:10])
    day = _caption_day(d, today)
    if grain == "week":
        return f"in the week of {day}"
    if grain == "month":
        month = _MONTH_ABBR[d.month - 1]
        return f"in {month}" if d.year == today.year else f"in {month} {d.year}"
    when = f"on {_WEEKDAY_ABBR[d.weekday()]} {day}"
    if grain == "hour":
        when += f" at {bucket[11:16]}"
    return when


def volume_note(
    rows: list[dict[str, Any]], grain: str, today: date, *, shown: int = 3
) -> list[dict[str, str]] | None:
    """The one sentence under the panel, as segments; None when nothing is flagged.

    ``{"text": …}`` is plain and ``{"event": …}`` is an event name.
    """
    flagged = [r for r in rows if r.get("flag")]
    if not flagged:
        return None
    out: list[dict[str, str]] = [{"text": "Unusual: "}]
    for i, row in enumerate(flagged[:shown]):
        if i:
            out.append({"text": ". "})
        out.append({"event": row["event"] if row["event"] is not None else "All rows"})
        typical = float(row["typical"])
        usual = "usually"
        if row.get("same_weekday"):
            d = date.fromisoformat(row["bucket"][:10])
            usual = f"a {_WEEKDAY_NAME[d.weekday()]} is usually"
        elif row.get("same_hour"):
            usual = f"{row['bucket'][11:16]} is usually"
        when = _volume_when(row["bucket"], grain, today)
        if row["flag"] == "empty":
            text = f" {when}, no rows; {usual} ~{_approx(typical)}"
        else:
            pct = round((row["rows"] - typical) / typical * 100)
            sign = "+" if pct > 0 else "\u2212"
            text = (
                f" {when}, {row['rows']:,} row{'' if row['rows'] == 1 else 's'};"
                f" {usual} ~{_approx(typical)} ({sign}{abs(pct)} %)"
            )
        out.append({"text": text})
    more = len(flagged) - shown
    out.append({"text": f", and {more} more." if more > 0 else "."})
    return out


FUNNEL_STEP_CAP = 10
FUNNEL_WINDOW_MAX = 365
# The Funnel screen's own refusals; the page shows the same sentences before it asks the server.
FUNNEL_COPY = {
    "needs_two": "Add a second step to run a funnel.",
    "step_empty": "Pick an event for step {n}, or write a condition.",
    "window": f"Pick 1 to {FUNNEL_WINDOW_MAX} days for Complete within, or No limit.",
    # An empty result, in the caller's word for them.
    "empty_named": "No {entities} did step 1 in these dates.",
}
# A caller's condition is one boolean expression; the guard's refusal says so in their words.
ONE_CONDITION = (
    "{label} must be one condition, such as plan = 'pro'. "
    "It cannot hold a semicolon, a comment or a SELECT."
)
# The Events range keys a Funnel range carries. It travels as one object
# (``funnel_range``) so a Funnel save can never write the Events range.
FUNNEL_RANGE_KEYS = (
    "range_mode",
    "range_n",
    "range_unit",
    "include_current",
    "exclude_current",
    "custom_kind",
    "start_date",
    "end_date",
    "rel_start_n",
    "rel_end_n",
)


def _funnel_range_form(form: dict[str, Any]) -> dict[str, Any]:
    """The form ``_time_clauses`` reads, with the Funnel's own range in place
    of any Events range keys. Day grain: a funnel has no buckets, so the range
    keeps whatever unit the preset names."""
    return _report_range_form(form, "funnel_range")


def _report_range_form(form: dict[str, Any], key: str) -> dict[str, Any]:
    """``form`` with the range object a report screen saves under ``key`` in
    place of the Events range keys, at day grain."""
    raw = form.get(key)
    chosen = raw if isinstance(raw, dict) and raw else DEFAULTS[key]
    scope = {
        k: v
        for k, v in form.items()
        if k not in FUNNEL_RANGE_KEYS and k not in ("range_preset", "lookback_days")
    }
    scope.update({k: chosen[k] for k in FUNNEL_RANGE_KEYS if k in chosen})
    scope.setdefault("range_mode", "last")
    scope["grain"] = "day"
    return scope


def funnel_range_days(
    form: dict[str, Any], now: datetime | None = None
) -> dict[str, str]:
    """The Funnel range's first and last day as ISO dates for the caption;
    a range that runs to now ends on ``now``'s day in the reporting zone."""
    scope = _funnel_range_form(form)
    # One clock read for both ends, in the zone the query's bounds use.
    if now is None:
        now = _now_in_zone(scope)
    first, last = window_days(scope, now)
    return {
        "range_first": first.isoformat(),
        "range_last": (now.date() if last is None else last).isoformat(),
    }


def funnel_provisional(form: dict[str, Any], now: datetime) -> bool:
    """Whether an entrant's completion window may still be open at ``now``.

    The window is 24-hour days added to the moment the range closes, the
    way the query adds them: elapsed hours for an instant, wall-clock hours
    for a column already in the reporting zone.
    """
    n = funnel_window_days(form)
    if n is None:
        return True
    _first, stop = _window_instants(_funnel_range_form(form), now)
    if stop is None:
        return True
    if type(stop) is date:
        stop = datetime.combine(stop, datetime.min.time(), tzinfo=now.tzinfo)
    if _event_time_kind(form) == "reporting":
        # A wall-clock column's hours are wall-clock hours, so its window
        # closes on the wall clock too.
        wall = stop.replace(tzinfo=None) + timedelta(days=n)
        return now.replace(tzinfo=None) < wall
    closes = stop.astimezone(timezone.utc) + timedelta(days=n)
    return now.astimezone(timezone.utc) < closes


def funnel_window_days(form: dict[str, Any]) -> int | None:
    """Elapsed days a later step may follow step 1, or None for no limit."""
    if _bool(form, "funnel_no_limit"):
        return None
    raw = form.get("funnel_window_days")
    if raw in (None, ""):
        raw = DEFAULTS["funnel_window_days"]
    try:
        n = int(raw)
        whole = float(raw) == n
    except (TypeError, ValueError) as exc:
        raise ValueError("Complete within must be a whole number of days") from exc
    if not whole:
        raise ValueError("Complete within must be a whole number of days")
    if n < 1 or n > FUNNEL_WINDOW_MAX:
        raise ValueError(FUNNEL_COPY["window"])
    return n


def _funnel_step(
    step: Any, n: int, event_column: str, form: dict[str, Any]
) -> tuple[str, str]:
    """One step as (predicate, label). ``n`` is 1-based, as the screen numbers it."""
    if not isinstance(step, dict):
        raise ValueError("funnel steps must be objects")
    label = str(step.get("label") or "").strip()
    sql = str(step.get("sql") or "")
    mode = card_mode(step)
    if mode == "sql":
        try:
            pred = _single_expr(sql, f"Step {n}")
        except ValueError:
            raise ValueError(ONE_CONDITION.format(label=f"Step {n}")) from None
        if not pred:
            raise ValueError(FUNNEL_COPY["step_empty"].format(n=n))
        return pred, label or f"Step {n} (SQL)"
    event = str(step.get("event") or "").strip()
    if not event:
        raise ValueError(FUNNEL_COPY["step_empty"].format(n=n))
    pred, name = _card_predicate(
        {"event": event, "filters": step.get("filters") or []}, event_column, form
    )
    return pred, label or name


def funnel_spec_from_form(form: dict[str, Any]) -> FunnelSpec:
    """Setup's table, entity and timestamp; the Funnel screen's steps, window
    and range. The range picks who enters, so it rides ``entry_where``."""
    raw = form.get("funnel_steps")
    steps = raw if isinstance(raw, list) else []
    if len(steps) < 2:
        raise ValueError(FUNNEL_COPY["needs_two"])
    if len(steps) > FUNNEL_STEP_CAP:
        raise ValueError(f"A funnel has at most {FUNNEL_STEP_CAP} steps")
    entity = str(form.get("entity") or "").strip()
    if not entity:
        raise ValueError("entity is required (no default column)")
    entity = _ident_column(entity, "entity")
    event_time_col = _ident_column(str(form.get("event_time") or ""), "event_time")
    event_column = str(form.get("event_column") or "").strip()
    preds: list[str] = []
    labels: list[str] = []
    for i, step in enumerate(steps, start=1):
        pred, label = _funnel_step(step, i, event_column, form)
        preds.append(pred)
        labels.append(label)
    entry = _time_clauses(_funnel_range_form(form), event_time_col)
    return FunnelSpec(
        table=qualified_table(form),
        entity=entity,
        event_time=_event_time_lhs(event_time_col, form),
        steps=tuple(preds),
        step_labels=tuple(labels),
        within_days=funnel_window_days(form),
        # Only the range start, so partitions prune: a later step is never
        # before its entity's step 1, so this cannot drop one the range admits.
        where=entry[0],
        entry_where=" AND ".join(entry),
    )


def funnel_sql_from_form(form: dict[str, Any]) -> str:
    """Funnel SQL for the mapped warehouse, with the same row fuse as Events."""
    dialect = form_kind(form)
    sql = splice_placeholders(funnel_sql(funnel_spec_from_form(form), dialect), dialect)
    inner = _indent_sql(sql.rstrip(), 2)
    return (
        f"SELECT * FROM (\n{inner}\n) AS _fc_inner\n"
        f"ORDER BY step_index\n"
        f"LIMIT {query_row_limit(form)} {ROW_CAP_NOTE}"
    )


def funnel_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Result rows in step order with the rates the table and tooltip share.

    ``pct_of_previous`` and ``dropped`` compare with the step before.
    Undefined rates are None, never 0.
    """
    ordered = sorted(rows, key=lambda r: int(r.get("step_index") or 0))
    out: list[dict[str, Any]] = []
    prev: int | None = None
    for row in ordered:
        n = int(row.get("entities") or 0)
        pct_first = row.get("pct_of_first")
        item = {
            "step_index": int(row.get("step_index") or 0),
            "step_label": str(row.get("step_label") or ""),
            "entities": n,
            "pct_of_first": None if pct_first is None else float(pct_first),
            "pct_of_previous": (
                round(100.0 * n / prev, 2) if prev else None
            ),
            "dropped": None if prev is None else prev - n,
        }
        out.append(item)
        prev = n
    return out


RETENTION_PERIOD_PRESETS = (1, 7, 14, 30)
RETENTION_PERIOD_MAX = 365
RETENTION_N_PERIODS_MAX = 60
RETENTION_GROUPINGS = ("day", "week", "month")
# Grouping only labels the rows; it never decides which period a return is in.
_RETENTION_AUTO_GROUPING = {1: "day", 7: "week", 30: "month"}
RETENTION_ENTERED = "Starts when"
RETENTION_RETAINED = "Comes back when"
# Nobody "comes back" to a condition: a SQL step counts the entity in a period instead.
RETENTION_RETAINED_SQL = "Counts in a period when"
# The return step's heading and the toolbar label beside In that period / Or later, by its mode.
RETENTION_COPY = {
    "retained_event": RETENTION_RETAINED + " it",
    "retained_sql": RETENTION_RETAINED_SQL,
    "mode_event": "Comes back",
    "mode_sql": "Counts",
}
# What each name `retained` may use means, where the table has a column called the same.
_DERIVED_MEANING = {
    "offset_days": "how many days a row is after the start",
    "period_index": "which period a row falls in",
    "within_period_offset": "how many days into its period a row falls",
}
_NAME_TAKEN_SQL = (
    "This table has its own column called `{name}`, and your condition under "
    f"\u201c{RETENTION_RETAINED_SQL}\u201d uses that name. Here `{{name}}` means {{meaning}}, "
    "so Factcat cannot tell which of the two you mean. "
)
_NAME_TAKEN_FILTER = (
    f"Your filter under \u201c{RETENTION_RETAINED}\u201d uses this table's own column called "
    "`{name}`. Retention already uses that name for {meaning}, so the filter cannot use it. "
)
_NAME_TAKEN_FIX = (
    "Create a view of the table where that column has another name, then pick the view {where}."
)


def retention_source(form: dict[str, Any]) -> dict[str, Any]:
    raw = form.get("retention_source")
    src = dict(raw) if isinstance(raw, dict) else {}
    mode = str(src.get("mode") or "setup").strip().lower()
    if mode not in ("setup", "table"):
        raise ValueError("The Retention source must be Setup's table or another table")
    src["mode"] = mode
    return src


def retention_source_form(form: dict[str, Any]) -> dict[str, Any]:
    """``form`` with the Retention screen's source in Setup's keys: Setup's
    own mapping as sent, or another table's. Another table has no event-name
    column, because the event-name list belongs to Setup's table."""
    src = retention_source(form)
    if src["mode"] == "setup":
        return form
    out = dict(form)
    out.update(
        table=str(src.get("table") or ""),
        entity=str(src.get("entity") or ""),
        event_time=str(src.get("event_time") or ""),
        event_time_tz=str(src.get("event_time_tz") or "utc"),
        event_time_epoch=str(src.get("event_time_epoch") or ""),
        event_column="",
        columns=src.get("columns") if isinstance(src.get("columns"), list) else [],
    )
    # A BigQuery job runs where its data is.
    location = str(src.get("location") or "").strip()
    if location:
        out["location"] = location
    return out


def _column_type(form: dict[str, Any], name: str) -> str:
    for col in form.get("columns") or []:
        if isinstance(col, dict) and str(col.get("name") or "") == name:
            return str(col.get("type") or "").upper().split("(", 1)[0].strip()
    return ""


def _is_unix_type(form: dict[str, Any], typ: str) -> bool:
    from factcat_app.catalog import type_sets

    return typ in type_sets(form_kind(form))["event_time_unix"]


def retention_ensure_epoch(form: dict[str, Any]) -> dict[str, Any]:
    """``ensure_epoch`` for the screen's source. Another table's unit is the
    one this screen inferred for it, never Setup's."""
    if retention_source(form)["mode"] == "setup":
        return ensure_epoch(form)
    sf = retention_source_form(form)
    name = sf["event_time"]
    if sf["event_time_epoch"] or not _is_unix_type(sf, _column_type(sf, name)):
        return form
    raise ValueError(
        f"Timestamp column {name} is a Unix epoch but its unit is not known yet. "
        "Pick the timestamp again under Another table, which samples it once."
    )


def retention_entities(form: dict[str, Any]) -> str:
    """What the screen calls its entities: Setup's plural label on Setup's
    table, the source's own label on another table, else that id column."""
    src = retention_source(form)
    if src["mode"] == "setup":
        return entity_words(form)["heading"]
    raw = str(src.get("entity_label_plural") or "").strip()
    if not raw:
        return str(src.get("entity") or "").strip()
    return raw[:1].upper() + raw[1:]


def _singular(word: str) -> str:
    """The page's singularToOne does the same; change them together."""
    if word.endswith("ies") and len(word) > 3:
        return word[:-3] + "y"
    if word.endswith(("sses", "shes", "ches", "xes", "zes")):
        return word[:-2]
    if word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def _retention_labelled(form: dict[str, Any]) -> bool:
    """Whether the screen's entities carry a label, or are named by their id column."""
    src = retention_source(form)
    if src["mode"] == "setup":
        return bool(entity_words(form)["labelled"])
    return bool(str(src.get("entity_label_plural") or "").strip())


def retention_entities_word(form: dict[str, Any]) -> str:
    """The same inside a sentence: a label lower-cased, an id column as it is spelled."""
    word = retention_entities(form)
    return word.lower() if _retention_labelled(form) else word


def retention_entity_one(form: dict[str, Any]) -> str:
    """One of them, in a sentence: Setup's singular label, or another table's plural less its s."""
    src = retention_source(form)
    if src["mode"] == "setup":
        words = entity_words(form)
        word = words["one"].lower() if words["labelled"] else words["one"]
    elif str(src.get("entity_label_plural") or "").strip():
        word = _singular(retention_entities(form).lower())
    else:
        word = retention_entities(form)
    return with_article(word)


def _retention_whole(
    form: dict[str, Any], key: str, lo: int, hi: int, refusal: str
) -> int:
    raw = form.get(key)
    if raw in (None, ""):
        raw = DEFAULTS[key]
    if isinstance(raw, bool):
        raise ValueError(refusal)
    try:
        n = int(raw)
        whole = float(raw) == n
    except (TypeError, ValueError):
        raise ValueError(refusal) from None
    if not whole or n < lo or n > hi:
        raise ValueError(refusal)
    return n


def retention_period_days(form: dict[str, Any]) -> int:
    """Any whole number of days: the presets are shortcuts, not the domain."""
    return _retention_whole(
        form,
        "retention_period_days",
        1,
        RETENTION_PERIOD_MAX,
        f"Period must be a whole number of days, 1 to {RETENTION_PERIOD_MAX}.",
    )


def retention_n_periods(form: dict[str, Any]) -> int:
    return _retention_whole(
        form,
        "retention_n_periods",
        1,
        RETENTION_N_PERIODS_MAX,
        f"Show periods must be 1 to {RETENTION_N_PERIODS_MAX}.",
    )


def retention_grouping(form: dict[str, Any]) -> str:
    raw = str(form.get("retention_cohort_bucket") or "auto").strip().lower()
    if raw == "auto":
        return _RETENTION_AUTO_GROUPING.get(retention_period_days(form), "week")
    if raw not in RETENTION_GROUPINGS:
        raise ValueError("Group cohorts by must be Day, Week or Month.")
    return raw


def _retention_card_dict(form: dict[str, Any], key: str) -> dict[str, Any]:
    raw = form.get(key)
    return raw if isinstance(raw, dict) else dict(DEFAULTS[key])


def card_mode(card: dict[str, Any]) -> str:
    """A Funnel step's or Retention card's mode; with none stored, any SQL text makes it a condition."""
    sql = str(card.get("sql") or "")
    return str(card.get("mode") or ("sql" if sql.strip() else "event")).strip().lower()


def _retention_card_mode(card: dict[str, Any]) -> str:
    mode = card_mode(card)
    if mode not in ("event", "any", "sql"):
        raise ValueError("A card is an event, every row, or a SQL condition")
    return mode


def _retention_card(
    card: dict[str, Any], label: str, empty: str, sf: dict[str, Any]
) -> str | None:
    """One card as a predicate; None is every row. Caller SQL is
    interpolated as typed, behind the same guard as a Funnel step."""
    mode = _retention_card_mode(card)
    filters = card.get("filters") if isinstance(card.get("filters"), list) else []
    if mode == "sql":
        try:
            pred = _single_expr(str(card.get("sql") or ""), label)
        except ValueError:
            raise ValueError(ONE_CONDITION.format(label=f"\u201c{label}\u201d")) from None
        if not pred:
            raise ValueError(empty)
        return pred
    if mode == "any":
        return _and_filters(filters, sf) or None
    event_column = str(sf.get("event_column") or "").strip()
    event = str(card.get("event") or "").strip()
    if not event:
        raise ValueError(empty)
    if not event_column:
        raise ValueError(
            f"{label}: this table has no event names, so pick any event "
            "or write a SQL condition."
        )
    pred, _ = _card_predicate({"event": event, "filters": filters}, event_column, sf)
    return pred


def _refuse_taken_name(retained: str, card: dict[str, Any], sf: dict[str, Any], mode: str) -> None:
    """Say it in words before the warehouse refuses a name that is both the
    table's column and one of Retention's own."""
    used = derived_names_used(retained)
    if not used:
        return
    listed = sf["columns"] if mode == "table" else _setup_columns(sf)
    columns = {str(c.get("name") or "") for c in listed if isinstance(c, dict)}
    if form_kind(sf) == "snowflake":
        # The list holds stored names, and there a lower-case one is another name.
        taken = {name for name in used if sf_ident_key(name) in columns}
    else:
        taken = {name for name in used if name in {c.lower() for c in columns}}
    text = _NAME_TAKEN_SQL
    if _retention_card_mode(card) != "sql":
        text = _NAME_TAKEN_FILTER
        # A picked column is always the table's, but its bare name would be read as ours.
        picked = {str(f.get("column") or "").strip().lower() for f in card.get("filters") or []}
        taken |= picked.intersection(used)
    for name in used:
        if name in taken:
            where = "under Another table" if mode == "table" else "in Setup"
            raise ValueError(
                (text + _NAME_TAKEN_FIX).format(name=name, meaning=_DERIVED_MEANING[name], where=where)
            )


def _retention_entry_column(
    form: dict[str, Any], sf: dict[str, Any], event_time: str
) -> str:
    src = retention_source(form)
    raw = (
        src.get("entry_time")
        if src["mode"] == "table"
        else _retention_card_dict(form, "retention_start").get("entry_time")
    )
    name = str(raw or "").strip()
    if not name:
        return event_time
    name = _ident_column(name, "The start date")
    # One time kind reads both columns, so an epoch cannot pair with a date.
    entry_type, time_type = _column_type(sf, name), _column_type(sf, event_time)
    if entry_type and time_type and (
        _is_unix_type(sf, entry_type) != _is_unix_type(sf, time_type)
    ):
        raise ValueError(
            "The start date column and the timestamp must both be Unix epoch numbers, or neither."
        )
    return name


def _cohort_where(rf: dict[str, Any], kind: str) -> str:
    """The range on ``cohort_ts``, each entity's first entry ever, in
    reporting-zone days."""
    start, end = _window_recipes(rf)
    if start[0] != "date" or (end is not None and end[0] != "date"):
        raise ValueError(
            "\u201cStarted in\u201d must be a range of days, weeks or months, not hours."
        )
    day = f"CAST({_ps('cohort_ts', 'day', rf, 0, kind)} AS DATE)"
    clauses = [f"{day} >= {start[1]}"]
    if end is not None:
        clauses.append(f"{day} < {end[1]}")
    return " AND ".join(clauses)


def retention_spec_from_form(form: dict[str, Any]) -> RetentionSpec:
    """The Retention screen as a ``RetentionSpec``: its source, the two
    cards, any whole number of days per period, and the range on each
    entity's first entry ever."""
    src = retention_source(form)
    sf = retention_source_form(form)
    if src["mode"] == "table" and not str(sf.get("table") or "").strip():
        raise ValueError("Pick a table under Another table, or use Setup's table.")
    entity = str(sf.get("entity") or "").strip()
    if not entity:
        raise ValueError("entity is required (no default column)")
    entity = _ident_column(entity, "entity")
    event_time = _ident_column(str(sf.get("event_time") or ""), "event_time")
    entry_column = _retention_entry_column(form, sf, event_time)
    entry_where = _retention_card(
        _retention_card_dict(form, "retention_start"),
        RETENTION_ENTERED,
        f"Pick what starts {retention_entity_one(form)}.",
        sf,
    )
    ret_card = _retention_card_dict(form, "retention_return")
    retained = _retention_card(
        ret_card,
        RETENTION_RETAINED_SQL if _retention_card_mode(ret_card) == "sql" else RETENTION_RETAINED,
        f"Pick what brings {retention_entity_one(form)} back.",
        sf,
    )
    _refuse_taken_name(retained or "", ret_card, sf, src["mode"])
    rf = _report_range_form(sf, "retention_range")
    kind = _instant_kind(_event_time_kind(sf))
    grouping = retention_grouping(form)
    return RetentionSpec(
        table=qualified_table(sf),
        entity=entity,
        entity_time=_event_time_lhs(entry_column, sf),
        event_time=_event_time_lhs(event_time, sf),
        period_days=retention_period_days(form),
        n_periods=retention_n_periods(form),
        retained=retained or "TRUE",
        cohort_bucket=f"CAST({_ps('cohort_ts', grouping, rf, 0, kind)} AS DATE)",
        entry_where=entry_where,
        cohort_where=_cohort_where(rf, kind),
        on_or_after=_bool(form, "retention_on_or_after"),
    )


def retention_sql_from_form(form: dict[str, Any]) -> str:
    """Retention SQL for the mapped warehouse. The row fuse keeps the most
    recent cohorts."""
    dialect = form_kind(form)
    sql = splice_placeholders(
        retention_sql(retention_spec_from_form(form), dialect), dialect
    )
    inner = _indent_sql(sql.rstrip(), 4)
    return (
        f"SELECT * FROM (\n"
        f"  SELECT * FROM (\n{inner}\n  ) AS _fc_inner\n"
        f"  ORDER BY cohort DESC, period_index\n"
        f"  LIMIT {query_row_limit(form)} {ROW_CAP_NOTE}\n"
        f") AS _fc_recent\n"
        f"ORDER BY cohort, period_index"
    )


def retention_range_days(
    form: dict[str, Any], now: datetime | None = None
) -> dict[str, str | None]:
    """The cohort range's first and last day as ISO dates; ``range_last`` is
    None when the range runs to now."""
    first, last = window_days(_report_range_form(form, "retention_range"), now)
    return {
        "range_first": first.isoformat(),
        "range_last": None if last is None else last.isoformat(),
    }


def _retention_instant(value: Any, tz: Any) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        moment = value
    elif isinstance(value, date):
        moment = datetime(value.year, value.month, value.day)
    else:
        try:
            moment = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
        except ValueError:
            return None
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=tz)


def retention_rows(
    rows: list[dict[str, Any]], form: dict[str, Any], now: datetime | None = None
) -> dict[str, Any]:
    """Each cell's state against ``now``, and the Average row.

    A period has not started for anyone in a cohort while even its earliest
    entry is younger than the period's start, and is complete once its latest
    entry is older than the period's end. A not-started cell has no rate
    (blank, never 0%). The Average weights by cohort size over complete cells.
    """
    sf = retention_source_form(form)
    period = timedelta(days=retention_period_days(form))
    if _event_time_kind(sf) == "reporting":
        from zoneinfo import ZoneInfo

        tz: Any = ZoneInfo(_reporting_timezone(sf))
    else:
        tz = timezone.utc
    if now is None:
        now = datetime.now(timezone.utc)
    cells: list[dict[str, Any]] = []
    for row in rows:
        n = int(row.get("period_index") or 0)
        size = int(row.get("cohort_size") or 0)
        first = _retention_instant(row.get("cohort_first_at"), tz)
        last = _retention_instant(row.get("cohort_last_at"), tz)
        if first is None or first + n * period > now:
            state = "not_started"
        elif last is None or last + (n + 1) * period > now:
            state = "in_progress"
        else:
            state = "complete"
        started = state != "not_started"
        pct = row.get("retention_pct")
        cohort = row.get("cohort")
        cells.append(
            {
                "cohort": (
                    cohort.isoformat()
                    if isinstance(cohort, date)
                    else str(cohort or "")[:10]
                ),
                "period_index": n,
                "cohort_size": size,
                "retained_entities": (
                    int(row.get("retained_entities") or 0) if started else None
                ),
                "retention_pct": float(pct) if started and pct is not None else None,
                "state": state,
            }
        )
    cells.sort(key=lambda c: (c["cohort"], c["period_index"]))
    sizes: dict[str, int] = {}
    totals: dict[int, list[int]] = {}
    for cell in cells:
        sizes.setdefault(cell["cohort"], cell["cohort_size"])
        acc = totals.setdefault(cell["period_index"], [0, 0])
        if cell["state"] == "complete":
            acc[0] += cell["retained_entities"] or 0
            acc[1] += cell["cohort_size"]
    average = [
        {
            "period_index": n,
            "cohort_size": size,
            "retention_pct": round(100.0 * kept / size, 2) if size else None,
        }
        for n, (kept, size) in sorted(totals.items())
    ]
    return {"rows": cells, "average": average, "entities": sum(sizes.values())}


_MONTH_ABBR = (
    "Jan", "Feb", "Mar", "Apr", "May", "Jun",
    "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
)


def _caption_day(d: date, today: date) -> str:
    text = f"{d.day} {_MONTH_ABBR[d.month - 1]}"
    return text if d.year == today.year else f"{text} {d.year}"


Segment = dict[str, str]


def _segments(*parts: str | tuple[str, str]) -> list[Segment]:
    """Caption text as ``{"text": …}`` and ``{"sql": …}`` segments. Caller SQL
    travels as its own segment, so nothing inside it (a back-quoted BigQuery
    name, say) can be read as our marking."""
    out: list[Segment] = []
    for part in parts:
        if isinstance(part, tuple):
            out.append({"sql": part[1]})
        elif out and "text" in out[-1]:
            out[-1]["text"] += part
        elif part:
            out.append({"text": part})
    return out


def retention_caption(
    form: dict[str, Any],
    days: dict[str, str | None],
    cells: list[dict[str, Any]],
    today: date,
) -> dict[str, list[Segment]]:
    """The sentence under the chart, and the empty state's, from the days the
    query was bounded by, as segments (``_segments``). ``today`` is the run's
    one clock reading."""
    sf = retention_source_form(form)
    who = retention_entities(form)
    # An id column is one name: "Every account_id that ... was", never re-cased.
    labelled = _retention_labelled(form)
    head = who if labelled else f"Every {who}"
    none = retention_entities_word(form)
    first = date.fromisoformat(str(days["range_first"]))
    last = date.fromisoformat(str(days["range_last"])) if days.get("range_last") else today
    if first == last:
        when = f"on {_caption_day(first, today)}"
    else:
        when = f"between {_caption_day(first, today)} and {_caption_day(last, today)}"
    start = _retention_card_dict(form, "retention_start")
    ret = _retention_card_dict(form, "retention_return")

    def filtered(card: dict[str, Any]) -> str:
        return " (filtered)" if card.get("filters") else ""

    event_time = str(sf.get("event_time") or "")
    smode = _retention_card_mode(start)
    verb: list[str | tuple[str, str]]
    if smode == "event":
        verb = [f"first did {start.get('event')}{filtered(start)}"]
    elif smode == "sql":
        verb = ["first matched ", ("sql", str(start.get("sql") or "").strip())]
    elif _retention_entry_column(form, sf, event_time) != event_time:
        verb = ["started" + filtered(start)]
    else:
        verb = [("were" if labelled else "was") + " first seen" + filtered(start)]
    grouping = retention_grouping(form)
    grouped = (
        f"week starting {_week_start(form).capitalize()}" if grouping == "week" else grouping
    )
    on_or_after = _bool(form, "retention_on_or_after")
    span = f"that {retention_period_days(form)}-day period"
    if on_or_after:
        span += " or a later one"
    rmode = _retention_card_mode(ret)
    rule: list[str | tuple[str, str]]
    if rmode == "sql":
        rule = [("sql", str(ret.get("sql") or "").strip()), f" holds for it in {span}"]
    elif rmode == "any":
        anything = "did any event" if str(sf.get("event_column") or "").strip() else "appears in the table"
        rule = [f"it {anything}{filtered(ret)} during {span}"]
    else:
        rule = [f"it did {ret.get('event')}{filtered(ret)} during {span}"]
    tail: list[str] = []
    states = {c["state"] for c in cells}
    if "in_progress" in states:
        hatched = " Hatched cells* are still in progress and left out of the Average"
        tail.append(hatched + ("; blank cells have not started." if "not_started" in states else "."))
    elif "not_started" in states:
        tail.append(" Blank cells have not started.")
    if on_or_after:
        # A return in a later period lifts every earlier one, finished or not.
        tail.append(" Because later returns count too, a finished period can still rise.")
    return {
        "caption": _segments(
            f"{head} that ", *verb, f" {when}, grouped by {grouped}. ",
            retention_entity_one(form)[:1].upper() + retention_entity_one(form)[1:],
            " counts in a period if " if rmode == "sql" else " comes back in a period if ",
            *rule, " after it started (24-hour days).", *tail,
        ),
        "empty": _segments(f"No {none} ", *verb, f" {when}."),
    }


def job_bytes_cap(form: dict[str, Any]) -> int | None:
    """Factcat job cap in bytes. None is unlimited. Not a GCP default.

    Override takes no number: the caller has already been shown the estimate
    they are approving, so ticking it runs uncapped for that request.
    """
    if form.get("override_cap") in (True, "true", "on", "1", 1):
        return None
    raw = form.get("bytes_cap_gb")
    if raw in (None, ""):
        return DEFAULT_MAXIMUM_BYTES_BILLED
    try:
        gb = float(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError("bytes cap must be a number of GB") from exc
    if gb <= 0:
        return None
    return int(gb * (1024**3))


def catalog_lookback_days(form: dict[str, Any]) -> int | None:
    """Days of event_time for catalog DISTINCT. None is all-time."""
    raw = form.get("catalog_lookback_days", CATALOG_LOOKBACK_DAYS)
    if raw in (None, ""):
        return CATALOG_LOOKBACK_DAYS
    try:
        n = int(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError("catalog lookback must be a number of days") from exc
    if n < 0:
        raise ValueError("catalog lookback must be >= 0")
    if n == 0:
        return None
    return n


def write_relation(form: dict[str, Any], name: str) -> str | None:
    """Qualified ident of a Factcat-managed relation ``name`` in the write
    destination, or None when write-back is off.

    Destination is caller-supplied (project + dataset, or database + schema).
    Do not fall back to the billing project or the events table's dataset.
    """
    kind = form_kind(form)
    if kind == "snowflake":
        database = (form.get("write_database") or "").strip()
        schema = (form.get("write_schema") or "").strip()
        if not database or not schema:
            return None
        return _ident_table(f"{database}.{schema}.{name}", "write_schema")
    project = (form.get("write_project") or "").strip()
    dataset = (form.get("write_dataset") or "").strip()
    if not project or not dataset:
        return None
    if "." in dataset:
        raise ValueError("write dataset must be a dataset id, not project.dataset")
    return _ident_table(f"{project}.{dataset}.{name}", "write_dataset")


def write_cache_table(form: dict[str, Any]) -> str | None:
    """Qualified ``fc_event_names`` ident, or None when write-back is off."""
    return write_relation(form, EVENT_NAME_CACHE_TABLE)


def qualified_table(form: dict[str, Any]) -> str:
    """The mapped events table, validated; on BigQuery a bare
    ``dataset.table`` gains the data project, because a materialized view
    in the write project must name the source project explicitly (a bare
    name resolves against the job project only for plain queries)."""
    raw = str(form.get("table") or "").strip()
    table = _ident_table(raw, "table")
    if form_kind(form) != "bigquery" or len(raw.split(".")) != 2:
        return table
    project = str(form.get("data_project") or form.get("project") or "").strip()
    if not project:
        return table
    return _ident_table(f"{project}.{raw}", "table")


def _emit_relation(ident: str, dialect: str) -> str:
    sql = splice_placeholders(transpile(f"SELECT 1 FROM {ident}", dialect), dialect)
    match = re.search(r"(?i)\bFROM\s+", sql)
    if not match:
        raise RuntimeError("could not emit relation name")
    return sql[match.end() :].strip()


def event_name_cache_rebuild_sql(form: dict[str, Any], *, materialized: bool) -> str:
    """CREATE OR REPLACE the event-name cache (view or table)."""
    dest = write_cache_table(form)
    if dest is None:
        raise ValueError("write destination is required")
    table = qualified_table(form)
    event_column = _ident_column(str(form.get("event_column") or ""), "event_column")
    dialect = form_kind(form)
    # v2 is a census, not a name list: rows, first and last seen per name
    # and month. The picker still reads DISTINCT names; the month grain is
    # what lets a freshness check localise a backfill. Aggregates stay in
    # BigQuery's incremental materialized-view set; if a kind refuses the
    # shape, create_then_read degrades to a table as before.
    time_col = _ident_column(str(form.get("event_time") or ""), "event_time")
    instant = _event_time_lhs(time_col, form)
    select = splice_placeholders(
        transpile(
            f"SELECT {event_column} AS fc_value, "
            f"CAST(DATE_TRUNC('month', CAST({instant} AS DATE)) AS DATE) AS fc_month, "
            f"COUNT(*) AS fc_rows, MIN({instant}) AS fc_first, MAX({instant}) AS fc_last "
            f"FROM {table} WHERE {event_column} IS NOT NULL GROUP BY 1, 2",
            dialect,
        ),
        dialect,
    )
    return create_or_replace_relation(
        _emit_relation(dest, dialect),
        select,
        dialect,
        materialized=materialized,
        comment=event_name_cache_comment(form),
        refresh_minutes=EVENT_NAME_CACHE_REFRESH_MINUTES,
    )


def event_name_cache_census_sql(form: dict[str, Any]) -> str:
    """Name-grain rollup of the census: rows, first and last seen."""
    dest = write_cache_table(form)
    if dest is None:
        raise ValueError("write destination is required")
    dialect = form_kind(form)
    sql = (
        f"SELECT fc_value, SUM(fc_rows) AS fc_rows, MIN(fc_first) AS fc_first, "
        f"MAX(fc_last) AS fc_last FROM {dest} WHERE fc_value IS NOT NULL GROUP BY 1"
    )
    return splice_placeholders(transpile(sql, dialect), dialect)


def event_name_cache_read_sql(form: dict[str, Any]) -> str:
    dest = write_cache_table(form)
    if dest is None:
        raise ValueError("write destination is required")
    dialect = form_kind(form)
    sql = (
        f"SELECT DISTINCT fc_value FROM {dest} "
        f"WHERE fc_value IS NOT NULL "
        f"ORDER BY 1 "
        f"LIMIT {EVENT_VALUE_LIMIT}"
    )
    return splice_placeholders(transpile(sql, dialect), dialect)


def event_name_cache_fingerprint(form: dict[str, Any]) -> dict[str, Any]:
    return {
        "v": EVENT_NAME_CACHE_VERSION,
        "table": str(form.get("table") or "").strip(),
        "event_column": str(form.get("event_column") or "").strip(),
        "event_time": str(form.get("event_time") or "").strip(),
    }


def event_name_cache_comment(form: dict[str, Any]) -> str:
    return json.dumps(
        event_name_cache_fingerprint(form), separators=(",", ":"), sort_keys=True
    )


def stored_event_name_cache(form: dict[str, Any]) -> dict[str, Any]:
    raw = form.get("event_name_cache")
    if isinstance(raw, str) and raw.strip():
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError:
            return {}
    if not isinstance(raw, dict):
        return {}
    return raw


def event_name_cache_matches(
    stored: dict[str, Any], wanted: dict[str, Any]
) -> bool:
    if not stored:
        return False
    try:
        version = int(stored.get("v") or 0)
    except (TypeError, ValueError):
        version = 0
    return (
        version == int(wanted["v"])
        and str(stored.get("table") or "") == wanted["table"]
        and str(stored.get("event_column") or "") == wanted["event_column"]
        and str(stored.get("event_time") or "") == wanted["event_time"]
    )


def catalog_event_values(
    form: dict[str, Any], run: Any
) -> tuple[QueryResult, str | None, dict[str, Any] | None]:
    """Load catalog names: dest cache, or lookback DISTINCT.

    ``run(sql)`` is ``Adapter.run``. Returns ``(result, cache_kind, meta)``.
    ``cache_kind`` is ``cached`` / ``materialized_view`` / ``table``, or
    None when the lookback DISTINCT path ran. ``meta`` is the fingerprint
    plus ``kind`` to persist, or None when dest is unused.
    """
    dest = write_cache_table(form)
    if dest is None:
        return run(event_values_sql(form)), None, None

    wanted = event_name_cache_fingerprint(form)
    stored = stored_event_name_cache(form)
    match = event_name_cache_matches(stored, wanted)
    kind = str(stored.get("kind") or "")
    rebuild = form.get("rebuild") in (True, "true", "on", "1", 1)

    def create_then_read(*, prefer_table: bool) -> tuple[QueryResult, str]:
        order: tuple[tuple[bool, str], ...]
        if prefer_table:
            order = ((False, "table"),)
        else:
            order = ((True, "materialized_view"), (False, "table"))
        last: AdapterError | None = None
        for materialized, name in order:
            try:
                run(
                    event_name_cache_rebuild_sql(form, materialized=materialized)
                )
                return run(event_name_cache_read_sql(form)), name
            except AdapterError as exc:
                last = exc
        raise last or AdapterError("could not create event-name cache")

    def lookback() -> tuple[QueryResult, str | None, dict[str, Any] | None]:
        return run(event_values_sql(form)), None, None

    if rebuild and kind == "table":
        try:
            result, name = create_then_read(prefer_table=True)
        except AdapterError:
            return lookback()
        return result, name, {**wanted, "kind": name}

    selected: QueryResult | None = None
    try:
        selected = run(event_name_cache_read_sql(form))
    except AdapterError as exc:
        if not is_missing_relation(exc):
            raise

    if selected is not None and match:
        meta = {**wanted, "kind": kind or "materialized_view"}
        return selected, "cached", meta

    try:
        result, name = create_then_read(prefer_table=False)
    except AdapterError:
        return lookback()
    return result, name, {**wanted, "kind": name}


def event_values_sql(form: dict[str, Any]) -> str:
    """DISTINCT event names. Catalog mode filters event_time so a
    partitioned table can prune. Lookback comes from Setup (0 = all-time).
    """
    table = _ident_table(str(form.get("table") or ""), "table")
    event_column = _ident_column(str(form.get("event_column") or ""), "event_column")
    event_time = _ident_column(str(form.get("event_time") or ""), "event_time")
    catalog = form.get("catalog") in (True, "true", "on", "1", 1)
    parts = [f"{event_column} IS NOT NULL"]
    if catalog:
        days = catalog_lookback_days(form)
        if days is not None:
            parts.append(
                f"{_window_time_lhs(event_time, form)} >= "
                f"{_as_event_time(_ps('current_date', 'day', form, -days), form)}"
            )
    else:
        parts.extend(_time_clauses(form, event_time))
    where = " AND ".join(parts)
    sql = (
        f"SELECT DISTINCT {event_column} AS fc_value "
        f"FROM {table} "
        f"WHERE {where} "
        f"ORDER BY 1 "
        f"LIMIT {EVENT_VALUE_LIMIT}"
    )
    dialect = form_kind(form)
    return splice_placeholders(transpile(sql, dialect), dialect)


def connection_from_form(
    form: dict[str, Any], *, apply_scan_cap: bool = True
) -> dict[str, Any]:
    kind = form_kind(form)
    if kind == "snowflake":
        out: dict[str, Any] = {
            "account": (form.get("account") or "").strip(),
            "user": (form.get("user") or "").strip(),
            "warehouse": (form.get("warehouse") or "").strip(),
            "database": (form.get("database") or "").strip(),
            "schema": (form.get("schema") or "").strip(),
            "private_key_path": (form.get("private_key_path") or "").strip(),
            "authenticator": (form.get("snowflake_auth") or "key_pair").strip()
            or "key_pair",
        }
        role = (form.get("role") or "").strip()
        if role:
            out["role"] = role
        passphrase = passphrase_from_env()
        if passphrase:
            out["private_key_passphrase"] = passphrase
        return out
    project = (form.get("project") or "").strip()
    location = (form.get("location") or "").strip()
    if not project:
        raise ValueError("project is required")
    if not location:
        raise ValueError("location is required")
    out = {
        "project": project,
        "location": location,
    }
    if apply_scan_cap and CAP_SCAN_CAP in capabilities(kind):
        out["maximum_bytes_billed"] = job_bytes_cap(form)
    credentials = (form.get("credentials") or "").strip()
    if credentials:
        out["credentials"] = credentials
    return out
