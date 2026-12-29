"""Retention SQL generation.

Product analytics tools start from three assumptions:

    entity   = user
    period   = a day, a week or a month
    retained = did an event

Real retention definitions often do not fit them. This module fixes none of them in
place, so a definition like

    "the subscription is retained in a 30-day billing period if payment is
     collected within 5 days of the period opening"

is expressed directly rather than approximated.

Internal join keys are prefixed ``fc_`` so that a caller whose source table
happens to contain a column called ``entity_id`` or ``cohort`` does not collide
with the generated SQL. The three derived columns a predicate may reference -
``offset_days``, ``period_index`` and ``within_period_offset`` - are deliberately
unprefixed, because they are the public API of the ``retained`` expression. Each is
added only when ``retained`` uses it, and nothing generated here reads one, so a
source column of the same name is in the way only when ``retained`` names it. That
query fails rather than choosing between the two.

Each entity enters once, at its first qualifying entry over all history. The
period clock is elapsed time from that entry: ``offset_days`` counts whole
24-hour spans, so neither a midnight nor a daylight-saving change moves a row
into another period.
"""

from __future__ import annotations

import sqlglot
from sqlglot.errors import TokenError
from sqlglot.tokens import TokenType

from ._emit import GRID_RELATION, elapsed_days, floor_div, transpile_with_grid
from .dialects import refuse_taken_names, splice_elapsed_operands
from .spec import RetentionSpec

DERIVED_NAMES = ("offset_days", "period_index", "within_period_offset")


def derived_names_used(retained: str) -> tuple[str, ...]:
    """The derived columns ``retained`` names, in any letter case. Text in quotes
    is not a use. SQL that cannot be split into words counts as using all three."""
    try:
        tokens = sqlglot.tokenize(retained, read="duckdb")
    except TokenError:
        return DERIVED_NAMES
    words = {t.text.lower() for t in tokens if t.token_type != TokenType.STRING}
    return tuple(name for name in DERIVED_NAMES if name in words)


def build_sql(spec: RetentionSpec, dialect: str = "duckdb") -> str:
    """Render ``spec`` as SQL for ``dialect``.

    The result has one row per (cohort, period_index) with the cohort size, the
    number of retained entities, the percentage, and the earliest and latest
    entry instants in the cohort.
    """
    where = f"WHERE {spec.where}" if spec.where else ""
    entry = f"AND ({spec.entry_where})" if spec.entry_where else ""
    # After MIN, so an entity whose first entry precedes the range stays out
    # rather than re-entering at a later qualifying row.
    reported = f"WHERE ({spec.cohort_where})" if spec.cohort_where else ""

    offset = elapsed_days("c.cohort_ts", "b.fc_event_ts", dialect)
    period_index = floor_div(offset, spec.period_days)
    within = f"{offset} - ({period_index}) * {spec.period_days}"
    derived = dict(zip(DERIVED_NAMES, (offset, period_index, within)))
    used = derived_names_used(spec.retained)
    public = "".join(f",\n            {derived[name]} AS {name}" for name in used)
    observed = refuse_taken_names("base", used, dialect)

    # The final select tests fc_hit, never an entity for NULL: ClickHouse fills
    # an unmatched LEFT JOIN row with 0 or empty text.
    if spec.on_or_after:
        # Unbounded by n_periods: a return after the last shown period still
        # counts in every period before it.
        retained_periods = f"""SELECT fc_entity, MAX(fc_period) AS fc_last_period, 1 AS fc_hit
        FROM observations
        WHERE fc_period >= 0
          AND ({spec.retained})
        GROUP BY 1"""
        retained_join = "r.fc_last_period >= g.period_index"
    else:
        retained_periods = f"""SELECT DISTINCT fc_entity, fc_period, 1 AS fc_hit
        FROM observations
        WHERE fc_period BETWEEN 0 AND {spec.n_periods}
          AND ({spec.retained})"""
        retained_join = "r.fc_period = g.period_index"

    # Caller SQL (`cohort_bucket`, `cohort_where`) reads the name `cohort_ts`. It
    # is given above the MIN because ClickHouse reads an alias in WHERE as well.
    # `cohorts` is DISTINCT because a `cohort_bucket` returning several rows can
    # name the same cohort twice, and the final counts are plain.
    sql = f"""
    WITH src AS (
        SELECT * FROM {spec.table} {where}
    ),
    base AS (
        SELECT
            src.*,
            {spec.entity}      AS fc_entity,
            {spec.entity_time} AS fc_entity_ts,
            {spec.event_time}  AS fc_event_ts
        FROM src
    ),
    entities AS (
        SELECT fc_entity, fc_first_ts AS cohort_ts
        FROM (
            SELECT
                fc_entity,
                MIN(fc_entity_ts) AS fc_first_ts
            FROM base
            WHERE fc_entity IS NOT NULL
              AND fc_entity_ts IS NOT NULL
              {entry}
            GROUP BY 1
        ) _fc_first
    ),
    cohorts AS (
        SELECT DISTINCT
            fc_entity,
            cohort_ts,
            {spec.cohort_bucket} AS fc_cohort
        FROM entities
        {reported}
    ),
    observations AS (
        SELECT
            b.*,
            c.fc_cohort,
            {period_index} AS fc_period{public}
        FROM {observed} b
        JOIN cohorts c ON b.fc_entity = c.fc_entity
    ),
    retained_periods AS (
        {retained_periods}
    ),
    grid AS (
        SELECT c.fc_cohort, c.fc_entity, c.cohort_ts AS fc_cohort_ts, p.period_index
        FROM cohorts c
        CROSS JOIN {GRID_RELATION} p
    )
    SELECT
        g.fc_cohort AS cohort,
        g.period_index,
        COUNT(g.fc_entity) AS cohort_size,
        COUNT(CASE WHEN r.fc_hit = 1 THEN g.fc_entity END) AS retained_entities,
        ROUND(
            100.0 * COUNT(CASE WHEN r.fc_hit = 1 THEN g.fc_entity END)
            / NULLIF(COUNT(g.fc_entity), 0),
            2
        ) AS retention_pct,
        MIN(g.fc_cohort_ts) AS cohort_first_at,
        MAX(g.fc_cohort_ts) AS cohort_last_at
    FROM grid g
    LEFT JOIN retained_periods r
           ON r.fc_entity = g.fc_entity
          AND {retained_join}
    GROUP BY 1, 2
    ORDER BY 1, 2
    """
    return splice_elapsed_operands(
        transpile_with_grid(sql, dialect, spec.n_periods), dialect
    )
