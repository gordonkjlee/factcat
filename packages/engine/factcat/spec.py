"""Analysis definitions.

The entity, the period and what counts as retained are parameters here, not
presets. That is the whole point of the library, so the dataclasses are the design
document as much as the code is.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

On = Literal["events", "property"]
Measure = Literal[
    "total", "uniques", "average", "active", "sum", "median", "distinct"
]
BreakdownAt = Literal["rows", "first", "last", "carried"]
BREAKDOWN_AT: tuple[BreakdownAt, ...] = ("rows", "first", "last", "carried")
OTHER_LABEL = "(other)"

# UI labels live in the README. Two families so "Average" is not two APIs.
EVENT_MEASURES: tuple[Measure, ...] = ("total", "uniques", "average", "active")
PROPERTY_MEASURES: tuple[Measure, ...] = ("sum", "average", "median", "distinct")
ONS: tuple[On, ...] = ("events", "property")
MAX_WINDOW_DAYS = 365


@dataclass(frozen=True)
class Breakdown:
    """One breakdown column: a caller SQL expression plus its value semantics.

    The expression is one general form; this config is the other. A scalar
    expression's scope is the ``where``-filtered relation, so no expression
    written into the slot can reach unfiltered history — the config names the
    relation scope, a bound no expression can set for itself.

    Attributes:
        expr:      caller SQL expression over source columns. Interpolated,
                   never rewritten.
        at:        value semantics for this column.
                   ``rows``    — the expression on the metric row (filtered table).
                   ``first``   — first non-null by ``event_time`` per entity,
                                 unfiltered table.
                   ``last``    — latest non-null by ``event_time`` per entity,
                                 unfiltered table.
                   ``carried`` — for each metric row, the last non-null value of
                                 the expression at or before that row's
                                 ``event_time``, over the entity's unfiltered
                                 history (a value recorded before the chart
                                 window still resolves). A row never borrows a
                                 future value.
        fill_from: caller SQL boolean narrowing which unfiltered rows may
                   supply a value (e.g. ``"event_name = 'subscription_started'"``).
                   Any mode except ``rows``.
        since:     caller SQL timestamp expression; values recorded at or after
                   it count (``event_time >= since``). ``first`` / ``last`` only.
        until:     caller SQL timestamp expression; values recorded at or before
                   it count (``event_time <= until``). ``first`` / ``last`` only.
                   "State as of the window start" is ``at="last",
                   until=<window-start SQL>``.
        before:    caller SQL timestamp expression; values recorded strictly
                   before it count (``event_time < before``). ``first`` /
                   ``last`` only. The bound for an EXCLUSIVE boundary — "state
                   at the window end" is ``at="last", before=<exclusive-end
                   SQL>``, so a value recorded at exactly that instant (a
                   midnight snapshot job) stays outside the window it closes.
        backfill:  only with ``at="last"`` and an upper bound (``until`` or
                   ``before``): entities with no value by the bound fall back
                   to their first recorded value ever. It never overrides a
                   real as-of value.
        own_value_first: ``carried`` only. The metric row's own non-null
                   value wins even when ``fill_from`` excludes that row —
                   the narrowed stream then only fills rows with no value
                   of their own. Off (default), ``fill_from`` names the
                   single source of truth: a speculative value on the
                   charted row itself is ignored too. With no ``fill_from``
                   the two agree (the row is in the stream and a value
                   recorded at its own instant wins).
        values_table: caller SQL naming a relation that already holds this
                   column's recorded values: three columns, ``fc_entity``,
                   ``fc_t`` (same type as ``event_time``) and ``fc_value``
                   (same type as ``expr``), one row per recorded value; rows
                   with a NULL entity, instant or value are ignored. Any mode
                   except ``rows``. When set, the
                   unfiltered-table scan for this column reads this relation
                   instead — a small derived index, or your own model — so a
                   full-history scan is not paid on every run. Narrow it
                   yourself: ``fill_from`` applies to live rows only, never
                   to the relation. Anything ``EventsSpec.table`` accepts
                   works here.
        values_watermark: caller SQL timestamp. ``values_table`` is complete
                   through this instant (every value recorded at or before
                   it is in the relation), and the live table is read only
                   after it (``> watermark``), so a lagging relation still
                   yields exact results. None means the relation is complete
                   and no live rows are read. The comparison is against
                   ``EventsSpec.event_time_column`` when set, else
                   ``event_time``: write the literal in that column's type.

    Same-instant rules, shared by every non-``rows`` mode: a value recorded
    at exactly the row's (or bound's) instant is seen; duplicate values at
    one instant resolve to the greatest expression value.
    """

    expr: str
    at: BreakdownAt = "rows"
    fill_from: str | None = None
    since: str | None = None
    until: str | None = None
    before: str | None = None
    backfill: bool = False
    own_value_first: bool = False
    values_table: str | None = None
    values_watermark: str | None = None

    def __post_init__(self) -> None:
        if not self.expr or not self.expr.strip():
            raise ValueError("Breakdown.expr must be a SQL expression")
        if self.at not in BREAKDOWN_AT:
            raise ValueError(
                "Breakdown.at must be 'rows', 'first', 'last', or 'carried'"
            )
        for name in (
            "fill_from",
            "since",
            "until",
            "before",
            "values_table",
            "values_watermark",
        ):
            value = getattr(self, name)
            if value is not None and not value.strip():
                raise ValueError(f"Breakdown.{name} must be SQL if set")
        if self.at == "rows":
            if self.fill_from is not None:
                raise ValueError("fill_from does not apply to at='rows'")
            if self.values_table is not None:
                raise ValueError("values_table does not apply to at='rows'")
        if self.values_watermark is not None and self.values_table is None:
            raise ValueError("values_watermark requires values_table")
        if self.at not in ("first", "last"):
            if (
                self.since is not None
                or self.until is not None
                or self.before is not None
            ):
                raise ValueError(
                    "since/until/before apply only to at='first' or 'last'"
                )
        if self.backfill and not (
            self.at == "last"
            and (self.until is not None or self.before is not None)
        ):
            raise ValueError(
                "backfill requires at='last' with until or before set"
            )
        if self.own_value_first and self.at != "carried":
            raise ValueError("own_value_first applies only to at='carried'")


@dataclass(frozen=True)
class RetentionSpec:
    """A retention definition.

    Attributes:
        table:         source relation. Typically a dbt mart, not a raw event stream.
        entity:        the grain retention is measured at. **Not** assumed to be the
                       user: a subscription, a household, a device, a seat or an
                       account are all valid, and they give different answers on the
                       same data.
        entity_time:   expression giving the entity's cohort entry instant. Each
                       entity enters once, at its earliest ``entity_time`` over every
                       row that passes ``where`` and ``entry_where``. A row with no
                       entity or no entry instant never enters.
        event_time:    expression giving the instant of an observation.
        period_days:   period length in elapsed days (24-hour spans) from each
                       entity's own entry. Arbitrary. For a bill every 30 days with
                       5 days of grace it is 30, not 35: the grace does not move the
                       next bill, so it belongs in ``retained``.
        n_periods:     the last period reported; periods ``0..n_periods`` are emitted.
        retained:      arbitrary SQL boolean deciding whether a row counts as retention
                       for its period. May reference any source column plus the derived
                       columns below. Period 0 is decided by it too.
        cohort_bucket: expression bucketing entities into cohorts. May reference
                       ``cohort_ts``, the entity's entry instant.
        where:         optional filter applied to the source relation, so to entries
                       and returns alike.
        entry_where:   optional SQL boolean choosing which rows may be an entity's
                       entry (a start event, typically). Returns still see every row
                       that passes ``where``. An entity with no such row is in no
                       cohort.
        cohort_where:  optional SQL boolean over ``cohort_ts`` choosing which cohorts
                       are reported (a date range, typically). It applies after each
                       entity's first entry ever is found, so an entity that first
                       entered before the range is left out rather than entering
                       again at a later qualifying row.
        on_or_after:   False (default) counts an entity in period N only if it is
                       retained in N. True counts it in N if it is retained in N or
                       any later period, shown or not.

    Derived columns available to ``retained``:
        ``offset_days``
            elapsed days (24-hour spans) since cohort entry, floored. On DATE
            columns this is the difference in days.
        ``period_index``
            which period the observation falls in, counting from zero.
        ``within_period_offset``
            elapsed days since this period opened. A 5-day dunning window is
            ``within_period_offset <= 5``.

    If your table already has a column with one of these names, everything works
    as long as ``retained`` does not use that name. If it does, the query is
    refused as ambiguous. To use your own column in ``retained``, give it another
    name in ``table``, for example
    ``(SELECT *, period_index AS billing_period FROM payments) AS p``, and write
    ``billing_period``. To use ours, ``table`` must not carry your column under
    the old name.

    Output columns, in order: ``cohort``, ``period_index``, ``cohort_size``,
    ``retained_entities``, ``retention_pct``, ``cohort_first_at`` and
    ``cohort_last_at`` (the earliest and latest entry in the cohort, so a caller
    can tell which periods every member has finished).

    A DATE or a wall-clock ``entity_time`` against a zoned ``event_time`` is
    read as UTC (a DATE as midnight UTC) on BigQuery, on Snowflake and in
    generated Postgres SQL.
    """

    table: str
    entity: str
    entity_time: str
    event_time: str
    period_days: int
    n_periods: int
    retained: str
    cohort_bucket: str = "date_trunc('month', cohort_ts)"
    where: str | None = None
    entry_where: str | None = None
    cohort_where: str | None = None
    on_or_after: bool = False

    def __post_init__(self) -> None:
        if self.period_days < 1:
            raise ValueError("period_days must be >= 1")
        if self.n_periods < 1:
            raise ValueError("n_periods must be >= 1")
        if not self.retained.strip():
            raise ValueError("retained must be a SQL boolean expression")
        for name in ("entry_where", "cohort_where"):
            value = getattr(self, name)
            if value is not None and not value.strip():
                raise ValueError(f"{name} must be a SQL boolean expression if set")


@dataclass(frozen=True)
class FunnelSpec:
    """An ordered funnel definition.

    Steps are matched in order and each step must occur at or after the previous
    one, taking the **earliest** qualifying event at every stage. As with
    retention, the entity is yours to choose - a funnel over subscriptions and a
    funnel over users are different questions about the same table.

    Attributes:
        table:         source relation.
        entity:        the grain the funnel is counted at.
        event_time:    expression giving the instant of an observation.
        steps:         ordered SQL boolean expressions, one per step. At least two.
        step_labels:   optional display labels, defaulting to ``step_0``, ``step_1``...
        within_days:   optional completion window in elapsed days (24-hour spans),
                       measured from the first step's event. None means unbounded.
                       On a DATE ``event_time`` the window is whole days.
        where:         optional filter applied to the source relation, so to every step.
        entry_where:   optional SQL boolean applied to step 1 only: it picks who enters
                       (a date range, typically) while later steps may land after it,
                       bounded by ``within_days``. Each entity enters once, at its
                       earliest step-1 event that passes it.
    """

    table: str
    entity: str
    event_time: str
    steps: tuple[str, ...]
    step_labels: tuple[str, ...] | None = None
    within_days: int | None = None
    where: str | None = None
    entry_where: str | None = None

    def __post_init__(self) -> None:
        if len(self.steps) < 2:
            raise ValueError("a funnel needs at least two steps")
        if self.step_labels is not None and len(self.step_labels) != len(self.steps):
            raise ValueError("step_labels must match steps in length")
        if self.within_days is not None and self.within_days < 0:
            raise ValueError("within_days must be >= 0")

    def labels(self) -> tuple[str, ...]:
        if self.step_labels is not None:
            return self.step_labels
        return tuple(f"step_{i}" for i in range(len(self.steps)))


@dataclass(frozen=True)
class EventsSpec:
    """A time-series of event counts or of a property.

    Two families, because "Average" is two different questions:

    * ``on="events"`` — Total (``COUNT(*)``), Uniques (``COUNT DISTINCT``
      of ``entity``), Average (Total / Uniques: events per unique entity),
      Active (``COUNT DISTINCT`` of ``entity`` over the trailing
      ``window_days`` days ending on each reported day; see below).
    * ``on="property"`` — Sum / Average / Median of ``of``, or Distinct:
      mean number of distinct ``of`` values per entity.

    Uniques is never a column called ``user_id``. Min/max of a property are
    not measures here.

    The x-axis is ``bucket``, a SQL expression. Day/week/month/hour (and
    cyclic weekday / hour-of-day) UI sugar fills ``date_trunc`` or an
    extract. There is no ``period: day|week|month`` field.

    Attributes:
        table:      source relation.
        entity:     grain for Uniques and for distinct-per-entity. Caller-supplied.
        event_time: observation instant; also used in the default day bucket.
        event_time_column: the stored column behind ``event_time`` when that
                    is an expression (a cast, a zone shift). Incremental
                    bounds (``Breakdown.values_watermark``) compare this
                    column directly so a partitioned warehouse prunes; a
                    function wrapped around the column would defeat that.
                    None compares ``event_time`` itself.
        measure:    see ``EVENT_MEASURES`` / ``PROPERTY_MEASURES``.
        on:         ``events`` (default) or ``property``.
        of:         SQL expression. Required for ``on="property"``; forbidden
                    for ``on="events"``.
        bucket:     SQL time-axis expression. Default ``date_trunc('day', {event_time})``.
        where:      optional filter on the source relation.
        exact:      False (default) uses approx NDV / approx median / approx
                    top-N labels where the dialect has them. True is
                    COUNT DISTINCT / PERCENTILE_CONT / GROUP BY LIMIT.
                    One chart toggle sets this. Total / Sum / property Average
                    stay exact; the time axis is always exact GROUP BY bucket.
        breakdowns: caller SQL expressions to split the series — plain strings,
                    or ``Breakdown`` entries carrying per-column value semantics
                    (``at``, ``fill_from``, ``since``/``until`` bounds,
                    ``backfill``). Empty is today's one-line chart. Expressions
                    are interpolated, never rewritten.
        breakdown_at: default ``at`` for plain-string entries. ``rows`` (value
                    on the metric row), ``first`` / ``last`` (one non-null value
                    per entity from the unfiltered table, ordered by
                    ``event_time``), ``carried`` (last non-null at or before the
                    row's instant, unfiltered history). Ignored when
                    ``breakdowns`` is empty.
        breakdown_labels: public column names. Default ``breakdown_0``, …
        top_n:      fold the category axis to this many values plus ``(other)``.
                    Default 8. Ignored when ``breakdowns`` is empty.
        include_other: True (default) emits an ``(other)`` series for the tail.
                    False drops the tail. Ignored when ``breakdowns`` is empty.
        window_days: trailing window in days for ``measure="active"``; any
                    integer from 1 to 365. Must stay 1 for every other measure.
                    For ``active`` the ``bucket`` must be a day or finer (the
                    default is right): each bucket is cast to a DATE and
                    shifted by whole days, so a week or month bucket gives a
                    wrong count, not an error. The output ``bucket`` is a DATE,
                    where other measures return a timestamp. A weekly or
                    monthly figure as of some day is the caller's pick from
                    the daily series.
        report_from: SQL DATE expression; for ``active`` only the days on or
                    after it are reported. Optional. ``where`` must still
                    reach ``window_days - 1`` days before it: a narrower scan
                    raises nothing, and the first reported days count only
                    the part of their window that was read.
        report_until: SQL DATE expression; for ``active`` only the days
                    before it (exclusive) are reported. Optional. Without
                    it the series runs ``window_days - 1`` days past the last
                    row, while the window empties; pass tomorrow's date to
                    stop at today.
    """

    table: str
    entity: str
    event_time: str
    measure: Measure
    on: On = "events"
    of: str | None = None
    bucket: str | None = None
    where: str | None = None
    exact: bool = False
    breakdowns: tuple[str | Breakdown, ...] = ()
    breakdown_at: BreakdownAt = "rows"
    breakdown_labels: tuple[str, ...] | None = None
    top_n: int = 8
    include_other: bool = True
    event_time_column: str | None = None
    window_days: int = 1
    report_from: str | None = None
    report_until: str | None = None

    def __post_init__(self) -> None:
        if self.on not in ONS:
            raise ValueError("on must be 'events' or 'property'")
        allowed = EVENT_MEASURES if self.on == "events" else PROPERTY_MEASURES
        if self.measure not in allowed:
            raise ValueError(f"on={self.on!r} allows measures {allowed}")
        of_set = self.of is not None and bool(self.of.strip())
        if self.on == "property":
            if not of_set:
                raise ValueError("property measures require of= a SQL expression")
        elif of_set:
            raise ValueError("event measures do not take of=")
        if not self.entity.strip():
            raise ValueError("entity is required")
        if not self.event_time.strip():
            raise ValueError("event_time is required")
        if self.event_time_column is not None and not self.event_time_column.strip():
            raise ValueError("event_time_column must be a column name if set")
        if self.bucket is not None and not self.bucket.strip():
            raise ValueError("bucket must be a SQL expression if set")
        if self.breakdown_at not in BREAKDOWN_AT:
            raise ValueError(
                "breakdown_at must be 'rows', 'first', 'last', or 'carried'"
            )
        if self.breakdown_labels is not None and len(self.breakdown_labels) != len(
            self.breakdowns
        ):
            raise ValueError("breakdown_labels must match breakdowns in length")
        if self.top_n < 1:
            raise ValueError("top_n must be >= 1")
        if type(self.window_days) is not int or not 1 <= self.window_days <= MAX_WINDOW_DAYS:
            raise ValueError(f"window_days must be an integer from 1 to {MAX_WINDOW_DAYS}")
        if self.measure != "active":
            if self.window_days != 1:
                raise ValueError("window_days applies only to measure='active'")
            if self.report_from is not None or self.report_until is not None:
                raise ValueError("report_from / report_until apply only to measure='active'")
        for name in ("report_from", "report_until"):
            value = getattr(self, name)
            if value is not None and not value.strip():
                raise ValueError(f"{name} must be a SQL date expression if set")
        for entry in self.breakdowns:
            if isinstance(entry, Breakdown):
                continue  # Breakdown validates itself
            if not entry or not str(entry).strip():
                raise ValueError("breakdowns must be SQL expressions")

    def bucket_sql(self) -> str:
        if self.bucket is not None:
            return self.bucket
        return f"date_trunc('day', {self.event_time})"

    def bd_labels(self) -> tuple[str, ...]:
        if self.breakdown_labels is not None:
            return self.breakdown_labels
        return tuple(f"breakdown_{i}" for i in range(len(self.breakdowns)))

    def resolved_breakdowns(self) -> tuple[Breakdown, ...]:
        """Every breakdown as a ``Breakdown``; plain strings inherit
        ``breakdown_at``."""
        return tuple(
            entry
            if isinstance(entry, Breakdown)
            else Breakdown(expr=entry, at=self.breakdown_at)
            for entry in self.breakdowns
        )
