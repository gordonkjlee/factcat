# factcat

[![CI](https://github.com/gordonkjlee/factcat/actions/workflows/ci.yml/badge.svg)](https://github.com/gordonkjlee/factcat/actions/workflows/ci.yml) [![PyPI](https://img.shields.io/pypi/v/factcat)](https://pypi.org/project/factcat/) [![Licence: MIT](https://img.shields.io/badge/licence-MIT-blue)](https://github.com/gordonkjlee/factcat/blob/main/LICENSE)

<img src="https://raw.githubusercontent.com/gordonkjlee/factcat/main/packages/engine/factcat_app/static/waiting.jpg" width="200" alt="Factcat">

An open-source alternative to Amplitude and Mixpanel that runs in your own data
warehouse. Factcat generates SQL and runs it in your BigQuery (or Snowflake,
experimental) — no SDK, no ingestion, nothing hosted.

**Point it at an events table you already have** — one row per event, properties
as real columns. Python 3.10+ and credentials for your warehouse.

```bash
pip install "factcat[bigquery]"
cd /path/to/your/warehouse   # your mapping is saved here
factcat
```

<img src="https://raw.githubusercontent.com/gordonkjlee/factcat/main/brand/screenshots/events.png" alt="Factcat's Events screen: weekly active workspaces broken down by plan, three lines over twelve weeks, with the series and break-down controls on the left">

<img src="https://raw.githubusercontent.com/gordonkjlee/factcat/main/brand/screenshots/funnel.png" width="49%" alt="Factcat's Funnel screen: workspace created, then trial started, then first invoice paid within 14 days"> <img src="https://raw.githubusercontent.com/gordonkjlee/factcat/main/brand/screenshots/retention.png" width="49%" alt="Factcat's Retention screen: monthly cohorts of new workspaces and the share still viewing reports in each 30-day period">

That gives you a `factcat` command. Open http://127.0.0.1:8000. Setup asks which
table, which column identifies the thing you are counting, and which column is
the event timestamp. Then you have a chart. Under the chart, Event volume shows
rows per charted event per period, so a missing or partial load is visible next
to the numbers. Compare lays the same chart over an earlier period (the
previous period, or a year earlier) in the same query. The change is
(now − before) ÷ before, measured against the size of the earlier value; it
reads "no base" when the earlier value is 0 or missing, and a partial period is
not given a percentage. An hour is compared with the same hour on the clock; it
reads "clocks changed" where a clock change left nothing like it to compare with. Save keeps the chart under a name (the form and its chart
settings, never its results) and Reports lists what you have saved. Opening a
report runs nothing. Saved reports live in `.factcat.reports.json` beside your
mapping, not in your warehouse; Events, Funnel and Retention can all be saved.

Product analytics tools start from modelling decisions made for you: `entity = a user`,
`period = a day, a week or a month`, `retained = did an event`. Real definitions
often do not fit, so Factcat makes all three yours. Here a subscription is billed every
30 days and has 5 days of grace to pay:

```python
from factcat import RetentionSpec, retention_sql

spec = RetentionSpec(
    table="analytics.fct_subscription_payments",
    entity="subscription_id",   # not the user
    entity_time="sub_start",
    event_time="paid_at",
    period_days=30,             # how often the bill falls due
    n_periods=12,
    retained="status = 'collected' AND within_period_offset <= 5",  # 5 days of dunning
)

print(retention_sql(spec, dialect="snowflake"))
```

`retained` is arbitrary SQL over any column in your table, plus the derived columns
`offset_days`, `period_index` and `within_period_offset`.

If your table already has a column with one of these names, everything works as long as
`retained` does not use that name. If it does, the query is refused as ambiguous. To use
your own column in `retained`, give it another name in `table`, for example
`(SELECT *, period_index AS billing_period FROM payments) AS p`, and write
`billing_period`. To use ours, `table` must not carry your column under the old name.

The grace belongs in `retained`, not in `period_days`, because it does not move the next
bill: with 35-day periods the day-60 payment lands on day 25 of period 1 and does not
count. `period_days` is any whole number of days: if the bill fell every 35 days, it would
be 35. Periods are elapsed 24-hour days from each entity's first entry ever; `entry_where`
picks the start event, `cohort_where` the cohorts reported, and `on_or_after=True` counts
a later return in every earlier period.

**Status.** Factcat is 0.x. The SQL-generation API — `RetentionSpec`, `FunnelSpec`,
`EventsSpec` and the `*_sql` functions — is the surface that stays stable. A minor
release may change those dataclasses or the shape of `.factcat.json`, and says so at
the top of its release notes; a patch release never does. Pin with `factcat~=0.5.0`.

**Warehouses.** `pip install factcat` is SQL generation plus the local app (Events,
Funnel and Retention screens) and includes no warehouse SDK; `factcat[bigquery]` and `factcat[snowflake]` add the
official driver, `factcat[all]` adds every shipped one. BigQuery ships today;
**Snowflake is experimental** — its SQL is generated and compiled in CI against
Snowflake's grammar, and a live test tier runs it against a real Snowflake account
before a release, but it has had far less use than BigQuery, so treat a first run as
a test. SQL generation alone also targets DuckDB, Postgres, Databricks,
Spark, Trino, Presto, ClickHouse and Redshift. Report time zones are honoured on BigQuery and Snowflake. DuckDB ignores the report's time zone. On the other dialects, charts are correct when the report and the warehouse session are in UTC and event times are stored without a time zone, in UTC. With that setup, a timestamp with a time zone or a Unix epoch column cannot yet be charted by day or longer. In any other setup, a chart may raise an error or count by the session's time zone.

**Managed tables.** Factcat may create `fc_` tables in a write dataset you choose,
to make repeated breakdowns cheap; they hold entity ids and column values copied
from your events table, and they live in your warehouse. See the setup guide.

Long documentation: https://factcat.dev · Releases:
https://github.com/gordonkjlee/factcat/releases · Bugs and feedback:
https://github.com/gordonkjlee/factcat/issues
