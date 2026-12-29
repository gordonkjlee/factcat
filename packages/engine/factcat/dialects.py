"""Per-dialect SQL that cannot be transpiled.

sqlglot handles almost everything: date arithmetic, casting, string functions,
window functions. These constructs do not survive cleanly:

1. **Generating a series of integers** (the retention period grid).
   DuckDB ``UNNEST(GENERATE_SERIES)``; Redshift has no reachable generator.
2. **Median and approx NDV.** sqlglot emits aggregate ``MEDIAN(x)`` (invalid
   on BigQuery) and will not turn ``COUNT DISTINCT`` into
   ``APPROX_COUNT_DISTINCT``. Exact BigQuery median is
   ``PERCENTILE_CONT(x, 0.5) OVER (PARTITION BY ...)``. Approx is
   ``APPROX_QUANTILES``. Runners execute SQL; they do not translate it.
3. **Week-start DATE_TRUNC.** DuckDB ``date_trunc('week', x)`` is Monday;
   sqlglot emits BigQuery ``TIMESTAMP_TRUNC(x, WEEK)``, which is Sunday.
   ``WEEK(MONDAY)`` / ``WEEK(SUNDAY)`` must be spliced.
4. **Top-N category labels.** ``APPROX_TOP_COUNT`` / ``APPROX_TOP_K`` /
   ``approx_top_k`` do not transpile from DuckDB ``GROUP BY … LIMIT``. Exact
   pick is ordinary SQL.
5. **Reporting-timezone calendar.** BigQuery ``DATE(ts, tz)`` and
   ``CURRENT_DATE(tz)`` have no DuckDB equivalent sqlglot will emit.
   Snowflake is ``CONVERT_TIMEZONE`` plus an explicit week start (not
   session ``WEEK_START``). Week start is applied after that conversion.
6. **UTC instant from TIMESTAMP or DATETIME.** sqlglot rewrites
   ``CAST(col AS TIMESTAMP) >= TIMESTAMP(...)`` to ``CAST AS DATETIME``,
   which BigQuery then rejects. ``factcat_as_instant`` is spliced after
   transpile for SELECT ``fc_event_ts``; on Snowflake it is a TIMESTAMP_TZ
   at UTC, since its TIMESTAMP is NTZ. Window filters isolate the
   column and convert the bound (DATETIME / TIMESTAMP_NTZ for wall-clock
   UTC) so partition pruning can fire.
7. **Catalog cache DDL.** ``CREATE MATERIALIZED VIEW`` / ``CREATE TABLE``
   as a wrapper around a GROUP BY select. Not transpile.
8. **Hour trunc / hour-of-day / weekday index in a reporting timezone.**
   sqlglot will not emit BigQuery ``DATETIME(ts, tz)`` plus
   ``DATETIME_TRUNC(..., HOUR)``, nor Monday=0
   ``MOD(EXTRACT(DAYOFWEEK) + 5, 7)``. Same splice as calendar dates.
9. **Elapsed time across DATE and TIMESTAMP.** BigQuery refuses a sub-day
   ``DATE_DIFF`` on DATE, and no portable cast fixes it: a zoned cast moves a
   DATE by the session zone's offset, a naive one drops a zoned instant's.
   Only the operands are per dialect; the difference itself is transpiled,
   in milliseconds (Trino and Presto refuse microseconds). Postgres is the
   exception: sqlglot's difference casts both operands to a naive TIMESTAMP,
   which reads a TIMESTAMPTZ as wall clock in the session zone, so the
   difference there is taken between two epochs. Snowflake's ``DATEDIFF``
   would meet a DATE or a wall-clock ``entity_time`` and a zoned timestamp
   in the session's zone, so each operand there goes through an epoch and a
   DATE or wall clock is read as UTC, as on BigQuery.
10. **ISO week of year.** DuckDB has no ``ISOWEEK`` specifier; its ISO week is
   ``EXTRACT(WEEK)``, which sqlglot passes to BigQuery as the Sunday-based
   ``WEEK``, and ``weekofyear`` becomes a BigQuery function that does not exist.
11. **A name two columns share.** Most engines refuse a reference to it. DuckDB
   and ClickHouse read one of the two without an error, so there the refusal is
   part of the query. sqlglot does not model how an engine resolves a name.

Everything else is one emitter.
"""

from __future__ import annotations

import re
from collections.abc import Callable

from sqlglot import exp

SUPPORTED: tuple[str, ...] = (
    "duckdb",
    "postgres",
    "bigquery",
    "snowflake",
    "databricks",
    "spark",
    "trino",
    "presto",
    "clickhouse",
    "redshift",
)


def _union_all_grid(n: int) -> str:
    """The universal fallback: an explicit union of integers.

    Verbose, but valid in every SQL dialect ever written. Used for Redshift,
    which has no row generator reachable without a system table.
    """
    return " UNION ALL ".join(f"SELECT {i} AS period_index" for i in range(n + 1))


def count_distinct(expr: str, dialect: str, *, exact: bool) -> str:
    """NDV of ``expr``. Approx is HyperLogLog-style; Postgres has none and
    falls back to ``COUNT DISTINCT``.
    """
    if exact:
        return f"COUNT(DISTINCT {expr})"
    if dialect == "bigquery":
        return f"APPROX_COUNT_DISTINCT({expr})"
    if dialect == "snowflake":
        return f"APPROX_COUNT_DISTINCT({expr})"
    if dialect == "duckdb":
        return f"approx_count_distinct({expr})"
    if dialect in ("databricks", "spark"):
        return f"approx_count_distinct({expr})"
    if dialect in ("trino", "presto"):
        return f"approx_distinct({expr})"
    if dialect == "clickhouse":
        return f"uniq({expr})"
    if dialect == "redshift":
        return f"APPROXIMATE COUNT(DISTINCT {expr})"
    return f"COUNT(DISTINCT {expr})"


def median_select_from_base(
    dialect: str,
    *,
    exact: bool,
    extra_group: tuple[str, ...] = (),
    relation: str = "base",
) -> str:
    """``SELECT bucket, [extra…,] value`` from ``relation`` (``fc_bucket``, ``fc_of``).

    Exact BigQuery: ``PERCENTILE_CONT(fc_of, 0.5)`` window. Approx BigQuery:
    ``APPROX_QUANTILES``. Elsewhere exact is ``median``; approx is
    ``approx_quantile`` where it exists, else exact.
    """
    extras = ", ".join(extra_group)
    extra_select = f", {extras}" if extras else ""
    extra_part = f", {extras}" if extras else ""
    n_group = 1 + len(extra_group)
    group_by = ", ".join(str(i) for i in range(1, n_group + 1))
    if dialect == "bigquery":
        inner_keys = "fc_bucket" + extra_select
        if exact:
            return f"""SELECT
        {bucket_out()}{extra_select},
        MIN(fc_p) AS value
    FROM (
        SELECT
            {inner_keys},
            PERCENTILE_CONT(fc_of, 0.5 IGNORE NULLS) OVER (
                PARTITION BY fc_bucket{extra_part}
            ) AS fc_p
        FROM {relation}
    )
    GROUP BY {group_by}
    ORDER BY {group_by}"""
        return f"""SELECT
        {bucket_out()}{extra_select},
        APPROX_QUANTILES(fc_of, 100)[OFFSET(50)] AS value
    FROM {relation}
    GROUP BY {group_by}
    ORDER BY {group_by}"""
    if exact or dialect == "postgres":
        agg = "median(fc_of)"
    elif dialect == "duckdb":
        agg = "approx_quantile(fc_of, 0.5)"
    elif dialect == "snowflake":
        agg = "approx_percentile(fc_of, 0.5)"
    elif dialect in ("databricks", "spark"):
        agg = "approx_percentile(fc_of, 0.5)"
    elif dialect in ("trino", "presto"):
        agg = "approx_percentile(fc_of, 0.5)"
    else:
        agg = "median(fc_of)"
    return f"""SELECT
        {bucket_out()}{extra_select},
        {agg} AS value
    FROM {relation}
    GROUP BY {group_by}
    ORDER BY {group_by}"""


def top_labels_select(
    source: str,
    cols: tuple[str, ...],
    n: int,
    *,
    dialect: str,
    exact: bool,
    rank_sql: str,
) -> str:
    """SQL that returns the top ``n`` category keys from ``source``.

    Exact pick is ``GROUP BY cols ORDER BY rank LIMIT n``. ``exact=False`` and a
    single column use the dialect's frequent-item sketch when it has one
    (count rank; BigQuery also ``APPROX_TOP_SUM`` when ranking by ``SUM(fc_of)``).
    NULL is excluded from the sketch so it does not consume a top-N slot; the
    fold still keeps SQL NULL as its own series and never maps it to ``(other)``.
    Multi-column keys stay on the exact pick.
    """
    if n < 1:
        raise ValueError("n must be >= 1")
    col_csv = ", ".join(cols)
    n_cols = len(cols)
    group_by = ", ".join(str(i) for i in range(1, n_cols + 1))
    exact_sql = (
        f"SELECT {col_csv} FROM {source} "
        f"GROUP BY {group_by} "
        f"ORDER BY {rank_sql} DESC, {col_csv} "
        f"LIMIT {n}"
    )
    if exact or len(cols) != 1:
        return exact_sql
    col = cols[0]
    filtered = f"{source} WHERE {col} IS NOT NULL"
    if dialect == "bigquery":
        if rank_sql == "COUNT(*)":
            fn = f"APPROX_TOP_COUNT({col}, {n})"
        elif rank_sql == "SUM(fc_of)":
            fn = f"APPROX_TOP_SUM({col}, fc_of, {n})"
        else:
            return exact_sql
        return (
            f"SELECT rec.value AS {col} "
            f"FROM (SELECT {fn} AS fc_tops FROM {filtered}) t, "
            f"UNNEST(t.fc_tops) rec"
        )
    if rank_sql != "COUNT(*)":
        return exact_sql
    if dialect == "snowflake":
        return (
            f"SELECT f.value[0] AS {col} "
            f"FROM (SELECT APPROX_TOP_K({col}, {n}) AS fc_tops FROM {filtered}) t, "
            f"LATERAL FLATTEN(input => t.fc_tops) f"
        )
    if dialect == "duckdb":
        return (
            f"SELECT UNNEST(approx_top_k({col}, {n})) AS {col} FROM {filtered}"
        )
    if dialect in ("databricks", "spark"):
        return (
            f"SELECT rec.item AS {col} "
            f"FROM (SELECT explode(fc_tops) AS rec FROM "
            f"(SELECT approx_top_k({col}, {n}) AS fc_tops FROM {filtered}) _fc_tops"
            f") _fc_expl"
        )
    if dialect == "clickhouse":
        # An alias equal to the column is read inside WHERE too, which puts the
        # aggregate there, so the column's own name is given one level out.
        return (
            f"SELECT fc_top AS {col} FROM "
            f"(SELECT arrayJoin(topK({n})({col})) AS fc_top FROM {filtered}) _fc_tops"
        )
    return exact_sql


def period_grid(n_periods: int, dialect: str) -> str:
    """SQL returning one row per period index, 0..n_periods inclusive.

    The result must expose a single column named ``period_index``.
    """
    if n_periods < 0:
        raise ValueError("n_periods must be >= 0")
    n = n_periods

    if dialect == "duckdb":
        return f"SELECT UNNEST(GENERATE_SERIES(0, {n})) AS period_index"
    if dialect == "postgres":
        return f"SELECT GENERATE_SERIES(0, {n}) AS period_index"
    if dialect == "bigquery":
        return f"SELECT period_index FROM UNNEST(GENERATE_ARRAY(0, {n})) AS period_index"
    if dialect == "snowflake":
        return (
            "SELECT SEQ4() AS period_index "
            f"FROM TABLE(GENERATOR(ROWCOUNT => {n + 1}))"
        )
    if dialect in ("databricks", "spark"):
        return f"SELECT EXPLODE(SEQUENCE(0, {n})) AS period_index"
    if dialect in ("trino", "presto"):
        return f"SELECT period_index FROM UNNEST(SEQUENCE(0, {n})) AS t(period_index)"
    if dialect == "clickhouse":
        return f"SELECT arrayJoin(range(0, {n + 1})) AS period_index"

    # Redshift and anything unrecognised. Correct everywhere, ugly above ~200.
    return _union_all_grid(n)


def refuse_taken_names(relation: str, names: tuple[str, ...], dialect: str) -> str:
    """``relation`` as a FROM item that makes the query fail if it already has a
    column called one of ``names``, in DuckDB dialect for the transpiler.
    Unchanged where the engine refuses such a name by itself."""
    guard = {"duckdb": _duckdb_name_guard, "clickhouse": _clickhouse_name_guard}.get(dialect)
    if not names or guard is None:
        return relation
    value, checks = guard(names)
    ours = ", ".join(f"{value} AS {name}" for name in names)
    return (
        f"(SELECT fc_rel.* FROM {relation} AS fc_rel "
        f"CROSS JOIN (SELECT {ours}) AS fc_names WHERE {' AND '.join(checks)})"
    )


def _duckdb_name_guard(names: tuple[str, ...]) -> tuple[str, list[str]]:
    """The bare name is ambiguous, which DuckDB refuses, only if both sides have it."""
    return "1", [f"{name} IS NOT NULL" for name in names]


def _clickhouse_name_guard(names: tuple[str, ...]) -> tuple[str, list[str]]:
    """ClickHouse reads the left side's column. A table cannot store an Interval,
    so any other type means the name is the relation's own."""
    return "toIntervalQuarter(1)", [
        f"throwIf(toTypeName({name}) <> 'IntervalQuarter', "
        f"'{name} is ambiguous: the table has its own column with that name') = 0"
        for name in names
    ]


UNIX_KINDS = frozenset({"unix_s", "unix_ms", "unix_us"})
TIME_KINDS = frozenset({"utc", "reporting", "instant"}) | UNIX_KINDS
_TZ_NAME = re.compile(r"^[A-Za-z0-9_+\-/]+$")


def _parse_time_kind(kind: str) -> str:
    """utc / reporting / instant / unix_* , or an IANA wall-clock storage zone."""
    raw = (kind or "utc").strip()
    lowered = raw.lower()
    if lowered in TIME_KINDS:
        return lowered
    if _TZ_NAME.fullmatch(raw) and "/" in raw:
        return raw
    raise ValueError(
        "time_kind must be utc, reporting, instant, unix_s, unix_ms, unix_us, "
        "or an IANA zone"
    )


def _is_iana_kind(kind: str) -> bool:
    return kind not in TIME_KINDS and "/" in (kind or "")


def from_unix(expr: str, dialect: str, kind: str) -> str:
    """Integer epoch → timestamp instant (UTC)."""
    kind = kind.lower()
    if kind == "unix_s":
        if dialect == "bigquery":
            return f"TIMESTAMP_SECONDS({expr})"
        if dialect == "snowflake":
            return f"TO_TIMESTAMP_TZ({expr})"
        return f"to_timestamp({expr})"
    if kind == "unix_ms":
        if dialect == "bigquery":
            return f"TIMESTAMP_MILLIS({expr})"
        if dialect == "snowflake":
            return f"TO_TIMESTAMP_TZ({expr}, 3)"
        return f"to_timestamp(({expr}) / 1000.0)"
    if kind == "unix_us":
        if dialect == "bigquery":
            return f"TIMESTAMP_MICROS({expr})"
        if dialect == "snowflake":
            return f"TO_TIMESTAMP_TZ({expr}, 6)"
        return f"to_timestamp(({expr}) / 1000000.0)"
    raise ValueError("time_kind must be unix_s, unix_ms, or unix_us")


def period_start_shifted(
    expr: str,
    unit: str,
    week_start: str,
    n: int,
    dialect: str,
    timezone: str = "UTC",
    time_kind: str = "utc",
) -> str:
    """Trunc ``expr`` to ``unit`` then shift ``n`` periods (negative = back).

    Week start is explicit so BigQuery does not inherit Sunday ``WEEK``.
    ``timezone`` is IANA. ``time_kind`` is ``instant`` (TIMESTAMP_TZ /
    TIMESTAMP_LTZ / BigQuery TIMESTAMP), ``utc`` (TIMESTAMP_NTZ / DATETIME
    whose wall-clock numbers are UTC), or ``reporting`` (NTZ / DATETIME
    already in that zone).
    """
    unit = unit.lower()
    week_start = week_start.lower()
    tz = (timezone or "UTC").strip() or "UTC"
    if not re.fullmatch(r"[A-Za-z0-9_+\-/]+", tz):
        raise ValueError("timezone must be an IANA name")
    kind = _parse_time_kind(time_kind)
    if unit not in {"day", "week", "month", "quarter", "year"}:
        raise ValueError("unit must be day, week, month, quarter, or year")
    if week_start not in {"monday", "sunday"}:
        raise ValueError("week_start must be monday or sunday")
    if type(n) is not int:
        raise TypeError("n must be int")
    bq_week = "MONDAY" if week_start == "monday" else "SUNDAY"
    if dialect == "bigquery":
        if expr.lower() == "current_date":
            date_expr = f"CURRENT_DATE('{tz}')"
        elif kind in UNIX_KINDS:
            date_expr = f"DATE({from_unix(expr, dialect, kind)}, '{tz}')"
        elif kind == "reporting":
            date_expr = f"CAST({expr} AS DATE)"
        elif _is_iana_kind(kind):
            date_expr = f"DATE(TIMESTAMP({expr}, '{kind}'), '{tz}')"
        else:
            # TIMESTAMP and DATETIME-stored-as-UTC both CAST to an instant.
            date_expr = f"DATE(CAST({expr} AS TIMESTAMP), '{tz}')"
        if unit == "day":
            trunc = date_expr
        elif unit == "week":
            trunc = f"DATE_TRUNC({date_expr}, WEEK({bq_week}))"
        else:
            trunc = f"DATE_TRUNC({date_expr}, {unit.upper()})"
        if n == 0:
            return trunc
        op = "DATE_ADD" if n > 0 else "DATE_SUB"
        return f"{op}({trunc}, INTERVAL {abs(n)} {unit.upper()})"
    if dialect == "duckdb":
        if kind in UNIX_KINDS:
            expr = from_unix(expr, dialect, kind)
        if unit == "day":
            trunc = f"CAST({expr} AS DATE)"
        elif unit == "week" and week_start == "sunday":
            trunc = f"(CAST(date_trunc('week', CAST({expr} AS DATE) + 1) AS DATE) - 1)"
        elif unit == "week":
            trunc = f"CAST(date_trunc('week', {expr}) AS DATE)"
        else:
            trunc = f"CAST(date_trunc('{unit}', {expr}) AS DATE)"
        if n == 0:
            return trunc
        if unit == "day":
            return f"({trunc} + {n})"
        if unit == "week":
            return f"({trunc} + {n * 7})"
        return _shift_by_interval(trunc, n, unit, dialect)
    if dialect == "snowflake":
        if expr.lower() == "current_date":
            date_expr = f"CAST(CONVERT_TIMEZONE('{tz}', CURRENT_TIMESTAMP()) AS DATE)"
        elif kind in UNIX_KINDS:
            date_expr = (
                f"CAST(CONVERT_TIMEZONE('{tz}', {from_unix(expr, dialect, kind)}) AS DATE)"
            )
        elif kind == "reporting":
            # TIMESTAMP_NTZ / DATETIME already civil in ``tz``.
            date_expr = f"CAST({expr} AS DATE)"
        elif kind == "instant":
            # TIMESTAMP_TZ (offset on the value) / TIMESTAMP_LTZ (UTC storage).
            date_expr = f"CAST(CONVERT_TIMEZONE('{tz}', {expr}) AS DATE)"
        elif _is_iana_kind(kind):
            date_expr = (
                f"CAST(CONVERT_TIMEZONE('{kind}', '{tz}', {expr}) AS DATE)"
            )
        else:
            # TIMESTAMP_NTZ wall-clock stored as UTC numbers.
            date_expr = (
                f"CAST(CONVERT_TIMEZONE('UTC', '{tz}', {expr}) AS DATE)"
            )
        if unit == "day":
            trunc = date_expr
        elif unit == "week" and week_start == "sunday":
            trunc = (
                f"DATEADD('day', -MOD(DAYOFWEEKISO({date_expr}), 7), {date_expr})"
            )
        elif unit == "week":
            trunc = f"DATEADD('day', 1 - DAYOFWEEKISO({date_expr}), {date_expr})"
        else:
            trunc = f"CAST(DATE_TRUNC('{unit}', {date_expr}) AS DATE)"
        if n == 0:
            return trunc
        if unit == "week":
            return f"DATEADD('day', {n * 7}, {trunc})"
        return f"DATEADD('{unit}', {n}, {trunc})"
    if dialect not in SUPPORTED:
        raise ValueError(f"unsupported dialect {dialect!r}")
    # No zone conversion is written for the remaining dialects, so only a
    # value whose wall clock is already the reporting day can be truncated;
    # anything else would land on the session zone's boundaries.
    if kind == "reporting":
        civil = expr.lower() != "current_date" or tz == "UTC"
    else:
        civil = kind == "utc" and tz == "UTC"
    if not civil:
        raise ValueError(
            f"{dialect} cannot yet bucket by period in time zone {tz!r} "
            f"for time kind {kind!r}"
        )
    if unit == "day":
        trunc = f"CAST({expr} AS DATE)"
    elif unit == "week" and week_start == "sunday":
        # date_trunc's week is the ISO (Monday) week: a Sunday opens the next one.
        monday = f"CAST(date_trunc('week', {date_shift(expr, '1', dialect)}) AS DATE)"
        trunc = date_shift(monday, "-1", dialect)
    else:
        trunc = f"CAST(date_trunc('{unit}', {expr}) AS DATE)"
    if n == 0:
        return trunc
    return _shift_by_interval(trunc, n, unit, dialect)


def _shift_by_interval(trunc: str, n: int, unit: str, dialect: str) -> str:
    # The sign is the operator (DuckDB cannot parse ``INTERVAL -1 month``) and
    # sqlglot spells the literal. Cast back: DATE plus an interval is a timestamp.
    count = abs(n)
    if unit == "quarter":
        # Trino and Spark have no QUARTER interval, and sqlglot passes one through.
        count, unit = count * 3, "month"
    literal = exp.Interval(
        this=exp.Literal.string(str(count)), unit=exp.var(unit.upper())
    ).sql(dialect=dialect)
    return f"CAST({trunc} {'+' if n > 0 else '-'} {literal} AS DATE)"


_AS_INSTANT_RE = re.compile(
    r"factcat_as_instant\(\s*([A-Za-z_][A-Za-z0-9_.]*)"
    r"(?:\s*,\s*'([^']+)')?\s*\)",
    re.IGNORECASE,
)


def as_instant(expr: str, dialect: str, time_kind: str = "") -> str:
    """TIMESTAMP instant. DATETIME values are treated as UTC. Unix integers
    become TIMESTAMP_SECONDS / TO_TIMESTAMP_TZ / … IANA kind is wall-clock
    in that zone. Downstream, the result is time kind ``instant``."""
    raw = (time_kind or "").strip()
    kind = raw.lower() if raw.lower() in TIME_KINDS else raw
    if dialect == "snowflake":
        return _snowflake_instant(expr, kind)
    if kind in UNIX_KINDS:
        return from_unix(expr, dialect, kind)
    if _is_iana_kind(kind):
        if dialect == "bigquery":
            return f"TIMESTAMP({expr}, '{kind}')"
        return f"CAST({expr} AS TIMESTAMP)"
    return f"CAST({expr} AS TIMESTAMP)"


def _snowflake_instant(expr: str, kind: str) -> str:
    # Snowflake's TIMESTAMP is NTZ: a cast drops a TIMESTAMP_TZ's offset, and
    # every later conversion would read the wall clock in the session's zone.
    # A TIMESTAMP_TZ at UTC is an instant in every session; a wall clock
    # reaches it through an epoch, which has no zone to read.
    if kind == "instant":
        inst = expr
    elif kind in UNIX_KINDS:
        inst = from_unix(expr, "snowflake", kind)
    else:
        utc = (
            f"CONVERT_TIMEZONE('{kind}', 'UTC', {expr})"
            if _is_iana_kind(kind)
            else f"CAST({expr} AS TIMESTAMP_NTZ)"
        )
        inst = f"TO_TIMESTAMP_TZ(DATE_PART(EPOCH_NANOSECOND, {utc}), 9)"
    return f"CONVERT_TIMEZONE('UTC', {inst})"


def instant_revision(dialect: str) -> str | None:
    """Names the value ``as_instant`` gives where that has changed since a
    managed table could store it, so a table built from the old one is
    rebuilt. None leaves a dialect's tables as they are."""
    return "timestamp_tz" if dialect == "snowflake" else None


def supports_json_value(dialect: str) -> bool:
    """JSON key extract (``JSON_VALUE``) is BigQuery SQL sugar in v1."""
    return dialect == "bigquery"


def json_value_sql(
    column: str, path: str, dialect: str, *, numeric: bool = False
) -> str:
    if not supports_json_value(dialect):
        raise ValueError("JSON key extract is not available for this warehouse")
    expr = f"JSON_VALUE({column}, '{path}')"
    if numeric:
        return f"SAFE_CAST({expr} AS FLOAT64)"
    return expr


def as_text(expr: str, dialect: str) -> str:
    """Cast ``expr`` to a string for CONCAT overlay labels.

    Overlay SQL is assembled after transpile, so this must be native.
    """
    if dialect == "bigquery":
        return f"CAST({expr} AS STRING)"
    if dialect == "clickhouse":
        return f"toString({expr})"
    return f"CAST({expr} AS VARCHAR)"


def timestamp_at_date(
    date_sql: str, dialect: str, timezone: str, time_kind: str
) -> str:
    """``date_sql`` (a DATE, or a wall-clock TIMESTAMP) read in ``timezone``,
    as a value comparable to event_time."""
    tz = (timezone or "UTC").strip() or "UTC"
    if not re.fullmatch(r"[A-Za-z0-9_+\-/]+", tz):
        raise ValueError("timezone must be an IANA name")
    kind = _parse_time_kind(time_kind)
    if kind == "reporting":
        if dialect == "snowflake":
            return f"CAST({date_sql} AS TIMESTAMP_NTZ)"
        return f"CAST({date_sql} AS DATETIME)"
    if _is_iana_kind(kind):
        if dialect == "snowflake":
            return (
                f"CONVERT_TIMEZONE('{tz}', '{kind}', "
                f"CAST({date_sql} AS TIMESTAMP_NTZ))"
            )
        return f"DATETIME(TIMESTAMP({date_sql}, '{tz}'), '{kind}')"
    if kind == "utc":
        # Wall-clock UTC (DATETIME / TIMESTAMP_NTZ). Bound in that type so
        # WHERE can isolate the column. CAST on the column defeats BigQuery
        # partition pruning and Snowflake micro-partition pruning.
        if dialect == "snowflake":
            return (
                f"CONVERT_TIMEZONE('{tz}', 'UTC', CAST({date_sql} AS TIMESTAMP_NTZ))"
            )
        return f"DATETIME(TIMESTAMP({date_sql}, '{tz}'))"
    if dialect == "snowflake":
        # A cast to TIMESTAMP_TZ reads the wall clock in the session's zone; an
        # epoch has no zone, so the bound is the same instant in every session.
        return (
            "TO_TIMESTAMP_TZ(DATE_PART(EPOCH_NANOSECOND, "
            f"CONVERT_TIMEZONE('{tz}', 'UTC', CAST({date_sql} AS TIMESTAMP_NTZ))), 9)"
        )
    return f"TIMESTAMP({date_sql}, '{tz}')"


def _comment_literal(comment: str | None) -> str | None:
    """A note as the body of a single-quoted SQL literal, escaped so the
    warehouse hands back exactly the bytes we wrote.

    Both shipped kinds process backslash escapes inside a single-quoted
    string, so escaping the quote alone is not enough. A registry document
    is JSON; JSON writes an embedded quote as backslash-quote; the warehouse
    then eats that backslash and stores a bare quote, the document stops
    parsing, the registry reads back empty, and every run rebuilds an index
    that is already there. Escape the backslash first, then the quote, both
    in backslash form - documented on BigQuery and on Snowflake, where
    doubling the quote is not a valid escape inside a GoogleSQL literal.
    """
    note = (comment or "").strip()
    if not note:
        return None
    backslash = "\\"
    return note.replace(backslash, backslash * 2).replace("'", backslash + "'")


def create_or_replace_relation(
    dest: str,
    select_sql: str,
    dialect: str,
    *,
    materialized: bool,
    comment: str | None = None,
    refresh_minutes: int | None = None,
) -> str:
    """CREATE OR REPLACE a cache relation whose body is ``select_sql``.

    BigQuery and Snowflake share the CREATE spelling. ``materialized`` is a
    materialized view the warehouse can refresh; otherwise a table.
    ``comment`` is the cache fingerprint (JSON), stored as a BigQuery
    description or a Snowflake COMMENT. ``refresh_minutes`` pins a
    BigQuery materialized view's auto-refresh cadence: the warehouse
    default is 30 minutes, and every refresh of a view over a
    replace-daily base is a full recompute — a census read a few times a
    day must not be recomputed 48 times a day. Snowflake materialized
    views refresh on their own schedule; there is no cadence to pin.
    """
    kind = "MATERIALIZED VIEW" if materialized else "TABLE"
    head = f"CREATE OR REPLACE {kind} {dest}"
    safe = _comment_literal(comment)
    if dialect == "snowflake":
        if safe:
            head += f" COMMENT = '{safe}'"
    else:
        options: list[str] = []
        if safe:
            options.append(f"description='{safe}'")
        if materialized and refresh_minutes is not None:
            options.append("enable_refresh=true")
            options.append(f"refresh_interval_minutes={int(refresh_minutes)}")
        if options:
            head += " OPTIONS(" + ", ".join(options) + ")"
    return f"{head} AS {select_sql}"


def create_table_as(
    dest: str,
    select_sql: str,
    dialect: str,
    *,
    partition_day: str | None = None,
    partition_is_date: bool = False,
    cluster: tuple[str, ...] = (),
    comment: str | None = None,
) -> str:
    """CREATE TABLE IF NOT EXISTS ``dest`` shaped by ``select_sql``.

    The caller states layout INTENT (day-partition on ``partition_day``,
    cluster on ``cluster``); the spelling per warehouse lives here.
    BigQuery: ``PARTITION BY DATE(col)`` (or the bare column when it is
    already a DATE) and ``CLUSTER BY a, b``. Snowflake: no layout clause at
    all — micro-partitions already prune, and a ``CLUSTER BY`` key would
    switch on Automatic Clustering, a standing serverless credit charge the
    caller never asked for. Every other dialect gets the plain form.
    sqlglot has no cross-dialect model for table partitioning options,
    which is the bar this file sets for a hand-written construct.
    """
    head = f"CREATE TABLE IF NOT EXISTS {dest}"
    safe = _comment_literal(comment)
    if dialect == "bigquery":
        if partition_day:
            expr = partition_day if partition_is_date else f"DATE({partition_day})"
            head += f" PARTITION BY {expr}"
        if cluster:
            head += " CLUSTER BY " + ", ".join(cluster)
        if safe:
            head += f" OPTIONS(description='{safe}')"
    elif dialect == "snowflake":
        if safe:
            head += f" COMMENT = '{safe}'"
    return f"{head} AS {select_sql}"


def set_relation_comment(dest: str, comment: str, dialect: str) -> str:
    """Replace a table's description / comment. A metadata statement on
    both shipped kinds: no rows scanned, no data touched."""
    safe = _comment_literal(comment) or ""
    if dialect == "bigquery":
        return f"ALTER TABLE {dest} SET OPTIONS(description='{safe}')"
    return f"COMMENT ON TABLE {dest} IS '{safe}'"


def _civil_datetime(expr: str, dialect: str, timezone: str, time_kind: str) -> str:
    """Wall-clock datetime in ``timezone`` for EXTRACT / hour trunc."""
    tz = (timezone or "UTC").strip() or "UTC"
    if not re.fullmatch(r"[A-Za-z0-9_+\-/]+", tz):
        raise ValueError("timezone must be an IANA name")
    kind = _parse_time_kind(time_kind)
    if kind in UNIX_KINDS:
        inst = from_unix(expr, dialect, kind)
        if dialect == "bigquery":
            return f"DATETIME({inst}, '{tz}')"
        if dialect == "snowflake":
            return f"CAST(CONVERT_TIMEZONE('{tz}', {inst}) AS TIMESTAMP_NTZ)"
        return inst
    if dialect == "bigquery":
        if kind == "reporting":
            return f"CAST({expr} AS DATETIME)"
        if _is_iana_kind(kind):
            return f"DATETIME(TIMESTAMP({expr}, '{kind}'), '{tz}')"
        return f"DATETIME(CAST({expr} AS TIMESTAMP), '{tz}')"
    if dialect == "snowflake":
        if kind == "reporting":
            return f"CAST({expr} AS TIMESTAMP_NTZ)"
        if kind == "instant":
            # NTZ like every other kind, so an hour bucket has one type.
            return f"CAST(CONVERT_TIMEZONE('{tz}', {expr}) AS TIMESTAMP_NTZ)"
        if _is_iana_kind(kind):
            return f"CONVERT_TIMEZONE('{kind}', '{tz}', {expr})"
        return f"CONVERT_TIMEZONE('UTC', '{tz}', {expr})"
    return f"CAST({expr} AS TIMESTAMP)"


def hour_trunc(expr: str, dialect: str, timezone: str, time_kind: str) -> str:
    """Truncate to the hour in the reporting timezone. Not DATE."""
    civil = _civil_datetime(expr, dialect, timezone, time_kind)
    if dialect == "bigquery":
        return f"DATETIME_TRUNC({civil}, HOUR)"
    if dialect == "snowflake":
        return f"DATE_TRUNC('HOUR', {civil})"
    return f"date_trunc('hour', {civil})"


def hour_of_day(expr: str, dialect: str, timezone: str, time_kind: str) -> str:
    """0–23 in the reporting timezone."""
    civil = _civil_datetime(expr, dialect, timezone, time_kind)
    if dialect == "snowflake":
        return f"HOUR({civil})"
    return f"EXTRACT(HOUR FROM {civil})"


def weekday_index(expr: str, dialect: str, timezone: str, time_kind: str) -> str:
    """Monday=0 … Sunday=6 in the reporting timezone."""
    civil = _civil_datetime(expr, dialect, timezone, time_kind)
    if dialect == "bigquery":
        return f"MOD(EXTRACT(DAYOFWEEK FROM {civil}) + 5, 7)"
    if dialect == "snowflake":
        return f"(DAYOFWEEKISO(CAST({civil} AS DATE)) - 1)"
    return f"(CAST(EXTRACT(ISODOW FROM {civil}) AS INTEGER) - 1)"


def iso_week(expr: str, dialect: str) -> str:
    """ISO 8601 week number (1–53) of the DATE ``expr``."""
    if dialect not in SUPPORTED:
        raise ValueError(f"unsupported dialect {dialect!r}")
    if dialect == "bigquery":
        return f"EXTRACT(ISOWEEK FROM {expr})"
    if dialect == "snowflake":
        return f"WEEKISO({expr})"
    if dialect == "clickhouse":
        return f"toISOWeek({expr})"
    # Every other supported dialect's WEEK is the ISO week.
    return f"EXTRACT(WEEK FROM {expr})"


def hours_ago(
    n: int,
    dialect: str,
    timezone: str = "UTC",
    time_kind: str = "utc",
) -> str:
    """Now minus *n* hours, same type as event_time ``lhs``.

    Hours come off the instant, not the column's wall clock, so a clock change
    does not move the bound.
    """
    if type(n) is not int or n < 0:
        raise ValueError("hours_ago n must be a non-negative int")
    tz = (timezone or "UTC").strip() or "UTC"
    if not re.fullmatch(r"[A-Za-z0-9_+\-/]+", tz):
        raise ValueError("timezone must be an IANA name")
    kind = _parse_time_kind(time_kind)
    wall = tz if kind == "reporting" else kind if _is_iana_kind(kind) else None
    if dialect == "bigquery":
        at = f"TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL {n} HOUR)"
        return f"DATETIME({at}, '{wall}')" if wall else at
    if dialect == "snowflake":
        if wall:
            return (
                f"CAST(CONVERT_TIMEZONE('{wall}', DATEADD('hour', -{n}, "
                f"CURRENT_TIMESTAMP())) AS TIMESTAMP_NTZ)"
            )
        if kind == "instant" or kind in UNIX_KINDS:
            return (
                f"DATEADD('hour', -{n}, CONVERT_TIMEZONE('{tz}', "
                f"CURRENT_TIMESTAMP()))"
            )
        # NTZ like the column: Snowflake compares NTZ with TZ in the session's zone.
        return (
            f"DATEADD('hour', -{n}, CAST(CONVERT_TIMEZONE('UTC', "
            f"CURRENT_TIMESTAMP()) AS TIMESTAMP_NTZ))"
        )
    return f"(CURRENT_TIMESTAMP - INTERVAL {n} HOUR)"


def current_hour_start(
    dialect: str, timezone: str = "UTC", time_kind: str = "utc", n: int = 0
) -> str:
    """Start of the reporting hour *n* hours back, same type as event_time ``lhs``.

    Back first and cut second, on the instant: each hour is a whole reporting
    hour, whatever zone the column is stored in and across a clock change.
    """
    if type(n) is not int or n < 0:
        raise ValueError("current_hour_start n must be a non-negative int")
    tz = (timezone or "UTC").strip() or "UTC"
    if not re.fullmatch(r"[A-Za-z0-9_+\-/]+", tz):
        raise ValueError("timezone must be an IANA name")
    kind = _parse_time_kind(time_kind)
    # The zone whose wall clock the column holds, when it holds one.
    wall = tz if kind == "reporting" else kind if _is_iana_kind(kind) else None
    if dialect == "bigquery":
        at = f"TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL {n} HOUR)" if n else "CURRENT_TIMESTAMP()"
        start = f"TIMESTAMP_TRUNC({at}, HOUR, '{tz}')"
        return f"DATETIME({start}, '{wall}')" if wall else start
    if dialect == "snowflake":
        at = f"DATEADD('hour', -{n}, CURRENT_TIMESTAMP())" if n else "CURRENT_TIMESTAMP()"
        start = f"DATE_TRUNC('HOUR', CONVERT_TIMEZONE('{tz}', {at}))"
        if kind == "instant" or kind in UNIX_KINDS:
            return start
        if kind == "reporting":
            return f"CAST({start} AS TIMESTAMP_NTZ)"
        return f"CAST(CONVERT_TIMEZONE('{wall or 'UTC'}', {start}) AS TIMESTAMP_NTZ)"
    at = f"CURRENT_TIMESTAMP - INTERVAL {n} HOUR" if n else "CURRENT_TIMESTAMP"
    return f"date_trunc('hour', {at})"


def date_shift(expr: str, n: str, dialect: str) -> str:
    """``expr`` (a date or timestamp) moved by ``n`` whole days, as a DATE.

    ``n`` is any integer SQL expression (a literal, or the period grid's
    ``period_index``), so the shift can differ per row. Written per dialect
    because sqlglot transpiles no DuckDB spelling of a per-row day shift
    correctly everywhere (``test_sqlglot_cannot_emit_a_per_row_day_shift``).
    Building an ``exp.DateAdd`` node is no way out: this pipeline splices SQL
    text, and sqlglot's own DateAdd output is a timestamp, not a DATE, on
    Postgres, DuckDB and Redshift.
    """
    if dialect not in SUPPORTED:
        raise ValueError(f"unsupported dialect {dialect!r}")
    d = f"CAST({expr} AS DATE)"
    if dialect == "bigquery":
        return f"DATE_ADD({d}, INTERVAL ({n}) DAY)"
    if dialect == "snowflake":
        return f"DATEADD('day', {n}, {d})"
    if dialect in ("databricks", "spark"):
        return f"DATE_ADD({d}, {n})"
    if dialect in ("trino", "presto"):
        return f"DATE_ADD('day', {n}, {d})"
    if dialect == "clickhouse":
        return f"addDays({d}, {n})"
    if dialect == "redshift":
        return f"CAST(DATEADD(day, {n}, {d}) AS DATE)"
    # duckdb, postgres: DATE + integer is a DATE.
    return f"({d} + CAST({n} AS INTEGER))"


def bucket_out(expr: str = "fc_bucket") -> str:
    """Result time-axis column. Type follows the spec bucket (DATE, timestamp, or int)."""
    return f"{expr} AS bucket"


_PERIOD_RE = re.compile(
    r"factcat_period_start_shifted\(\s*"
    r"([A-Za-z_][A-Za-z0-9_.]*)\s*,\s*"
    r"'(day|week|month|quarter|year)'\s*,\s*"
    r"'(monday|sunday)'\s*,\s*"
    r"(-?\d+)"
    r"(?:\s*,\s*'([^']+)'(?:\s*,\s*'([^']+)')?)?"
    r"\s*\)",
    re.IGNORECASE,
)


ELAPSED_OPERAND = "factcat_elapsed_operand"


def elapsed_operand(expr: str, dialect: str) -> str:
    """One side of an elapsed-time difference. On BigQuery and Snowflake a
    DATE becomes midnight UTC and a wall clock is read as UTC; elsewhere
    nothing is added here."""
    if dialect == "bigquery":
        return f"CAST({expr} AS TIMESTAMP)"
    if dialect == "snowflake":
        # DATEDIFF meets a DATE and an instant in the session's zone; an epoch has
        # none. The DATEADD makes a DATE a timestamp, which the epoch part needs.
        return (
            "TO_TIMESTAMP_NTZ(DATE_PART(EPOCH_MILLISECOND, "
            f"DATEADD(MILLISECOND, 0, {expr})), 3)"
        )
    return expr


def elapsed_millis(start: str, end: str, dialect: str) -> str:
    """Milliseconds from ``start`` to ``end``, in DuckDB dialect for the
    transpiler. Off Postgres it holds ``ELAPSED_OPERAND`` calls to splice."""
    if dialect == "postgres":
        # An epoch keeps a TIMESTAMPTZ's instant and reads a DATE as midnight
        # UTC, whatever the session zone. The cast rounds to a whole millisecond.
        return (
            f"CAST((EXTRACT(EPOCH FROM {end}) - EXTRACT(EPOCH FROM {start})) "
            "* 1000 AS BIGINT)"
        )
    # Milliseconds, the finest unit every SUPPORTED dialect's date_diff takes
    # (Trino and Presto refuse microseconds).
    return (
        f"date_diff('millisecond', {ELAPSED_OPERAND}({start}), "
        f"{ELAPSED_OPERAND}({end}))"
    )


def splice_elapsed_operands(sql: str, dialect: str) -> str:
    """Replace every ``factcat_elapsed_operand(x)`` with its native spelling."""
    return _replace_func_calls(
        sql, ELAPSED_OPERAND, lambda inner: elapsed_operand(inner.strip(), dialect)
    )


def _replace_func_calls(
    sql: str, name: str, rewrite: Callable[[str], str]
) -> str:
    """Replace ``name(args)`` with balanced parentheses, innermost first.

    sqlglot Snowflake emits unquoted function names in uppercase, so the
    match is case-insensitive. ASCII names only; length is unchanged.
    """
    token = name + "("
    haystack = sql.lower()
    needle = token.lower()
    while True:
        start = haystack.find(needle)
        if start < 0:
            return sql
        depth = 1
        i = start + len(token)
        while i < len(sql) and depth:
            ch = sql[i]
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
            i += 1
        if depth:
            return sql
        inner = sql[start + len(token) : i - 1]
        sql = sql[:start] + rewrite(inner) + sql[i:]
        haystack = sql.lower()


def _split_top_args(inner: str) -> list[str]:
    parts: list[str] = []
    buf: list[str] = []
    depth = 0
    in_str = False
    quote = ""
    for ch in inner:
        if in_str:
            buf.append(ch)
            if ch == quote:
                in_str = False
            continue
        if ch in {'"', "'"}:
            in_str = True
            quote = ch
            buf.append(ch)
            continue
        if ch == "(":
            depth += 1
            buf.append(ch)
            continue
        if ch == ")":
            depth -= 1
            buf.append(ch)
            continue
        if ch == "," and depth == 0:
            parts.append("".join(buf).strip())
            buf = []
            continue
        buf.append(ch)
    if buf:
        parts.append("".join(buf).strip())
    return parts


def splice_placeholders(sql: str, dialect: str) -> str:
    """Replace app placeholders sqlglot cannot emit (week start, period shift)."""

    def repl(match: re.Match[str]) -> str:
        return period_start_shifted(
            match.group(1),
            match.group(2),
            match.group(3),
            int(match.group(4)),
            dialect,
            timezone=match.group(5) or "UTC",
            time_kind=match.group(6) or "utc",
        )

    sql = _AS_INSTANT_RE.sub(
        lambda m: as_instant(m.group(1), dialect, m.group(2) or ""), sql
    )
    sql = _PERIOD_RE.sub(repl, sql)

    def ts_at_date(inner: str) -> str:
        parts = _split_top_args(inner)
        if len(parts) != 3:
            raise ValueError("factcat_ts_at_date expects date, timezone, kind")
        tz = parts[1].strip().strip("'").strip('"')
        kind = parts[2].strip().strip("'").strip('"')
        return timestamp_at_date(parts[0], dialect, tz, kind)

    def _tz_kind_call(
        inner: str, name: str, fn: Callable[[str, str, str, str], str]
    ) -> str:
        parts = _split_top_args(inner)
        if len(parts) != 3:
            raise ValueError(f"{name} expects expr, timezone, kind")
        tz = parts[1].strip().strip("'").strip('"')
        kind = parts[2].strip().strip("'").strip('"')
        return fn(parts[0], dialect, tz, kind)

    def date_shift_call(inner: str) -> str:
        parts = _split_top_args(inner)
        if len(parts) != 2:
            raise ValueError("factcat_date_shift expects expr, days")
        return date_shift(parts[0].strip(), parts[1].strip(), dialect)

    sql = _replace_func_calls(sql, "factcat_date_shift", date_shift_call)
    sql = _replace_func_calls(sql, "factcat_ts_at_date", ts_at_date)
    sql = _replace_func_calls(
        sql,
        "factcat_hour_trunc",
        lambda inner: _tz_kind_call(inner, "factcat_hour_trunc", hour_trunc),
    )
    sql = _replace_func_calls(
        sql,
        "factcat_hour_of_day",
        lambda inner: _tz_kind_call(inner, "factcat_hour_of_day", hour_of_day),
    )
    sql = _replace_func_calls(
        sql,
        "factcat_dow",
        lambda inner: _tz_kind_call(inner, "factcat_dow", weekday_index),
    )
    sql = _replace_func_calls(
        sql, "factcat_iso_week", lambda inner: iso_week(inner.strip(), dialect)
    )

    def hours_ago_call(inner: str) -> str:
        parts = _split_top_args(inner)
        if not parts:
            raise ValueError("factcat_hours_ago expects an integer")
        try:
            n = int(parts[0].strip())
        except ValueError as exc:
            raise ValueError("factcat_hours_ago expects an integer") from exc
        if len(parts) == 1:
            return hours_ago(n, dialect)
        if len(parts) != 3:
            raise ValueError("factcat_hours_ago expects n, timezone, kind")
        tz = parts[1].strip().strip("'").strip('"')
        kind = parts[2].strip().strip("'").strip('"')
        return hours_ago(n, dialect, tz, kind)

    def current_hour_call(inner: str) -> str:
        parts = _split_top_args(inner)
        if len(parts) not in (2, 3):
            raise ValueError("factcat_current_hour_start expects timezone, kind and an optional n")
        try:
            n = int(parts[2].strip()) if len(parts) == 3 else 0
        except ValueError as exc:
            raise ValueError("factcat_current_hour_start expects an integer n") from exc
        tz = parts[0].strip().strip("'").strip('"')
        kind = parts[1].strip().strip("'").strip('"')
        return current_hour_start(dialect, tz, kind, n)

    sql = _replace_func_calls(sql, "factcat_hours_ago", hours_ago_call)
    return _replace_func_calls(
        sql, "factcat_current_hour_start", current_hour_call
    )
