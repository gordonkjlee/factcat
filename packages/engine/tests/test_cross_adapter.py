"""Shipped adapters, not the one you happen to be looking at.

SQL generation already walks ``SUPPORTED`` in ``test_dialects.py``. This file
walks ``ADAPTERS`` for the app compile path and chrome registry. Mocked
clients only — no live warehouse in CI.
"""

from __future__ import annotations

import re

import pytest
import sqlglot

from fastapi.testclient import TestClient

from factcat.dialects import SUPPORTED
from factcat.warehouses import (
    ADAPTERS,
    CAP_DRY_RUN,
    CAP_SCAN_CAP,
    capabilities,
    extra_installed,
    extra_requirement,
)
from factcat.warehouses.bigquery import DEFAULT_MAXIMUM_BYTES_BILLED
from factcat_app.catalog import catalog_steps, catalog_steps_by_kind, type_sets
from factcat_app.config import save as save_config
from factcat_app.main import SETUP_DOCS
from factcat_app.main import app as main_app
from factcat_app.query import (
    connection_from_form,
    event_name_cache_rebuild_sql,
    event_values_sql,
    events_sql_from_form,
    funnel_sql_from_form,
    retention_sql_from_form,
    volume_sql_from_form,
)


def _form(kind: str, **extra):
    base = {
        "kind": kind,
        "table": "analytics.events",
        "entity": "subscription_id",
        "event_time": "occurred_at",
        "measure": "uniques",
        "grain": "day",
        "lookback_days": 30,
        "exact": False,
        "event_column": "event_name",
        "event_value": "paid",
        "reporting_timezone": "Europe/Berlin",
    }
    if kind == "snowflake":
        base["table"] = "ANALYTICS.MARTS.EVENTS"
    base.update(extra)
    return base


@pytest.mark.parametrize("kind", list(ADAPTERS))
def test_events_sql_from_form_emits_without_warnings(kind, sqlglot_warnings):
    events_sql_from_form(_form(kind))
    events_sql_from_form(_form(kind, grain="week", range_mode="last", range_n=8, range_unit="week"))
    events_sql_from_form(_form(kind, grain="hour", range_mode="last", range_n=24, range_unit="hour"))
    events_sql_from_form(_form(kind, grain="day_of_week"))
    events_sql_from_form(_form(kind, grain="hour_of_day"))
    events_sql_from_form(_form(kind, breakdown_column="country"))
    events_sql_from_form(
        _form(
            kind,
            breakdowns=[
                {"breakdown_column": "country"},
                {"breakdown_column": "browser"},
            ],
        )
    )
    assert sqlglot_warnings.messages == [], (
        f"sqlglot warned for {kind}: {sqlglot_warnings.messages}"
    )


@pytest.mark.parametrize("kind", list(ADAPTERS))
@pytest.mark.parametrize("grain", ["day", "hour", "day_of_week"])
@pytest.mark.parametrize(
    "extra",
    [
        {"breakdown_column": "country"},
        {"breakdowns": [{"breakdown_column": "country"}, {"breakdown_column": "browser"}]},
        {"measure": "sum", "of_column": "revenue", "breakdown_column": "country"},
        {
            "breakdown_by_series": True,
            "series": [
                {"event": "started", "breakdown_column": "country"},
                {"event": "completed"},
            ],
        },
    ],
    ids=["one_group", "two_groups", "ranked_by_sum", "per_series"],
)
def test_overlay_series_compile(kind, grain, extra, sqlglot_warnings):
    """Two event series with a group-by compile per shipped adapter, with the
    shared pick referenced from inside every arm and no placeholder left."""
    form = {"series": [{"event": "started"}, {"event": "completed"}], **extra}
    sql = events_sql_from_form(_form(kind, grain=grain, **form))
    assert "FACTCAT_" not in sql.upper()
    assert "FC_TOP_PLACEHOLDER" not in sql.upper()
    if not form.get("breakdown_by_series"):
        assert sql.count("SELECT * FROM fc_shared_top") == 2
    assert sqlglot_warnings.messages == [], (
        f"sqlglot warned for {kind}: {sqlglot_warnings.messages}"
    )


COMPARE_VARIANTS = {
    "previous_days": {"compare": "previous"},
    "year_earlier_weeks": {
        "grain": "week", "range_mode": "last", "range_n": 8, "range_unit": "week",
        "compare": "offset", "compare_n": 52, "compare_unit": "week",
    },
    "year_earlier_months": {
        "grain": "month", "range_mode": "this", "range_unit": "year",
        "compare": "offset", "compare_n": 1, "compare_unit": "year",
    },
    "custom_dates": {
        "range_mode": "custom", "custom_kind": "absolute",
        "start_date": "2026-03-01", "end_date": "2026-03-10", "compare": "previous",
    },
    "hours": {
        "grain": "hour", "range_mode": "last", "range_n": 24, "range_unit": "hour",
        "compare": "previous",
    },
    "hours_year_earlier": {
        "grain": "hour", "range_mode": "last", "range_n": 24, "range_unit": "hour",
        "compare": "offset", "compare_n": 52, "compare_unit": "week",
    },
    "weekday": {"grain": "day_of_week", "compare": "previous"},
    "hour_of_day": {"grain": "hour_of_day", "compare": "previous"},
    "one_card_group": {
        "series": [{"event": "started"}], "breakdown_column": "country", "compare": "previous",
    },
    "group_ranked_by_sum": {
        "measure": "sum", "of_column": "revenue", "breakdown_column": "country",
        "compare": "previous",
    },
    "overlay": {
        "series": [{"event": "started"}, {"event": "completed"}], "compare": "previous",
    },
    "overlay_shared_group": {
        "series": [{"event": "started"}, {"event": "completed"}],
        "breakdowns": [{"breakdown_column": "country"}, {"breakdown_column": "browser"}],
        "compare": "previous",
    },
    "overlay_per_card_group": {
        "breakdown_by_series": True,
        "series": [{"event": "started", "breakdown_column": "country"}, {"event": "completed"}],
        "compare": "previous",
    },
    "range_end_value": {
        "breakdowns": [{"breakdown_column": "plan", "value_at": "range_end", "missing": "fill"}],
        "compare": "previous",
    },
    "active_weeks": {
        "measure": "active", "window_days": 7, "grain": "week", "range_mode": "last",
        "range_n": 6, "range_unit": "week", "compare": "previous",
    },
    "active_overlay_group": {
        "breakdown_column": "country", "grain": "month", "range_mode": "last",
        "range_n": 3, "range_unit": "month", "compare": "previous",
        "series": [
            {"event": "started", "measure": "active", "window_days": 30},
            {"event": "completed", "measure": "total"},
        ],
    },
}


@pytest.mark.parametrize("kind", list(ADAPTERS))
@pytest.mark.parametrize("variant", sorted(COMPARE_VARIANTS))
def test_compare_shapes_compile(kind, variant, sqlglot_warnings):
    """A comparison per shipped adapter: both windows in one statement, each
    under its own row limit, every pick named once at the top and read from
    inside the arms of both windows, and no placeholder left."""
    extra = COMPARE_VARIANTS[variant]
    form = _form(kind, **extra)
    sql = events_sql_from_form(form)
    cards = max(1, len(extra.get("series") or []))
    assert sql.count(" AS fc_cmp") == 2 * cards
    assert sql.count(" AS _fc_inner") == 2
    assert sql.count(") AS _fc_windows") == 1
    # The Active period grid is a relation of that name, not a placeholder call.
    assert not re.search(r"factcat_\w+\s*\(", sql, re.IGNORECASE)
    assert "FC_TOP_PLACEHOLDER" not in sql.upper()
    picks = re.findall(r"^(?:WITH |)(fc_shared_top|fc_pick_\d+) AS \($", sql, re.MULTILINE)
    for name in picks:
        assert sql.count(f"SELECT * FROM {name}") % 2 == 0
        assert sql.count(f"SELECT * FROM {name}") >= 2
    grouped = any(k in str(extra) for k in ("breakdown_column", "breakdowns"))
    assert bool(picks) == grouped
    # The chart's own arms are the statement without a comparison, untouched.
    plain = {k: v for k, v in form.items() if not k.startswith("compare")}
    assert "fc_cmp" not in events_sql_from_form(plain)
    assert sqlglot_warnings.messages == [], (
        f"sqlglot warned for {kind}: {sqlglot_warnings.messages}"
    )


@pytest.mark.parametrize("kind", list(ADAPTERS))
def test_compare_runs_on_every_kind(kind, monkeypatch, tmp_path):
    """One job on each kind, split and paired the same way; the dated menu
    needs no warehouse and no capability."""
    from unittest.mock import MagicMock

    from factcat.warehouses import QueryResult

    monkeypatch.setenv("FACTCAT_CONFIG", str(tmp_path / f"{kind}.json"))
    warehouse = MagicMock()
    warehouse.run.return_value = QueryResult(rows=[
        {"bucket": "2026-03-01", "value": 2, "fc_cmp": 0},
        {"bucket": "2026-02-28", "value": 5, "fc_cmp": 1},
    ])
    monkeypatch.setattr("factcat_app.main.connect", lambda k, **kw: warehouse)
    form = _form(
        kind, range_mode="custom", custom_kind="absolute", start_date="2026-03-01",
        end_date="2026-03-01", compare="previous",
        project="p", location="EU", credentials="/tmp/sa.json",
        account="acct", user="u", warehouse="WH", database="ANALYTICS", schema="MARTS",
        private_key_path="/tmp/key.p8",
    )
    client = TestClient(main_app)
    body = client.post("/api/run", json=form).json()
    assert body["ok"] is True, body
    assert warehouse.run.call_count == 1
    assert [(r["bucket"], r["value"], r["fc_prev"], r["fc_prev_bucket"]) for r in body["rows"]] == [
        ("2026-03-01", 2, 5, "2026-02-28")
    ]
    assert body["compare"]["sentence"].startswith("Compared with 28 Feb")
    assert body["compare"]["sentence"].endswith(", the day before.")
    options = client.post("/api/compare_options", json=form).json()
    assert [o["value"] for o in options["options"]] == ["", "previous", "year"]
    est = client.post("/api/estimate", json=form).json()
    assert est.get("supported", True) is (CAP_DRY_RUN in capabilities(kind))


@pytest.mark.parametrize("kind", list(ADAPTERS))
@pytest.mark.parametrize("grain", ["day", "week", "month"])
@pytest.mark.parametrize(
    "extra",
    [
        {"measure": "active", "window_days": 7},
        {"measure": "active", "window_days": 30, "breakdown_column": "country"},
        {
            "breakdown_column": "country",
            "series": [
                {"event": "started", "measure": "active", "window_days": 1},
                {"event": "started", "measure": "active", "window_days": 30},
                {"event": "completed", "measure": "total"},
            ],
        },
    ],
    ids=["weekly", "monthly_by_group", "overlay_shared_group"],
)
def test_active_users_compile(kind, grain, extra, sqlglot_warnings):
    """Active users through the app per shipped adapter: the lookback shift,
    the day bucket, the report-day bounds and the fc_roll arms."""
    sql = events_sql_from_form(
        _form(kind, grain=grain, range_mode="last", range_unit=grain, range_n=3, **extra)
    )
    assert "FACTCAT_DATE_SHIFT" not in sql.upper()
    if "series" in extra:
        assert "FC_ROLL" in sql.upper()
    assert sqlglot_warnings.messages == [], (
        f"sqlglot warned for {kind}: {sqlglot_warnings.messages}"
    )


def _result_columns(sql: str, kind: str) -> list[list[str]]:
    """Each select's own output names, folded as a case-insensitive warehouse folds them."""
    return [
        [name.lower() for name in select.named_selects if name != "*"]
        for select in sqlglot.parse_one(sql, read=kind).find_all(sqlglot.exp.Select)
    ]


@pytest.mark.parametrize("compare", ["", "previous"])
@pytest.mark.parametrize("name", ["fc_roll", "FC_ROLL"])
@pytest.mark.parametrize("kind", SUPPORTED)
def test_a_group_column_called_like_the_active_flag_is_not_duplicated(
    monkeypatch, kind, name, compare, sqlglot_warnings
):
    """Two result columns of one name: BigQuery renames the caller's, and a
    Snowflake row read by name keeps only one. Every dialect is walked, so
    every shipped adapter is too."""
    monkeypatch.setattr("factcat_app.query.WAREHOUSE_KINDS", SUPPORTED)
    assert set(ADAPTERS) <= set(SUPPORTED)
    sql = events_sql_from_form(
        _form(
            kind, breakdown_column=name, compare=compare, range_mode="last", range_n=7,
            range_unit="day",
            # The one zone and time kind every dialect buckets in.
            reporting_timezone="UTC", event_time_tz="reporting",
            series=[
                {"event": "started", "measure": "active", "window_days": 7},
                {"event": "completed", "measure": "total"},
            ],
        )
    )
    selects = _result_columns(sql, kind)
    assert any({"fc_roll", "fc_roll_"} <= set(names) for names in selects)
    for names in selects:
        assert len(names) == len(set(names)), names
    assert sqlglot_warnings.messages == [], sqlglot_warnings.messages


@pytest.mark.parametrize("kind", list(ADAPTERS))
def test_breakdown_value_semantics_compile(kind, sqlglot_warnings):
    """Value at × If missing × Fill from compiles per shipped adapter:
    carried stream, range anchor, and no placeholder residue."""
    sql = events_sql_from_form(
        _form(
            kind,
            range_mode="custom",
            custom_kind="absolute",
            start_date="2026-01-01",
            end_date="2026-01-31",
            breakdowns=[
                {
                    "breakdown_column": "country",
                    "value_at": "event",
                    "if_missing": "fill",
                    "fill_from_event": "signup",
                },
                {"breakdown_column": "browser", "value_at": "range_start"},
                {
                    "breakdown_column": "plan",
                    "value_at": "range_end",
                    "if_missing": "fill",
                },
            ],
        )
    )
    assert "fc_values" in sql
    assert "FACTCAT_" not in sql.upper()
    assert "IGNORE NULLS" not in sql.upper()
    assert sqlglot_warnings.messages == [], (
        f"sqlglot warned for {kind}: {sqlglot_warnings.messages}"
    )


@pytest.mark.parametrize("kind", list(ADAPTERS))
def test_hour_grains_leave_no_placeholders(kind):
    for grain, extra in (
        ("hour", {"range_mode": "last", "range_n": 24, "range_unit": "hour"}),
        ("day_of_week", {}),
        ("hour_of_day", {}),
    ):
        sql = events_sql_from_form(_form(kind, grain=grain, **extra))
        assert "FACTCAT_" not in sql.upper(), sql


@pytest.mark.parametrize("kind", list(ADAPTERS))
def test_event_values_sql_emits_without_warnings(kind, sqlglot_warnings):
    event_values_sql(_form(kind, catalog=True))
    assert sqlglot_warnings.messages == [], (
        f"sqlglot warned for {kind}: {sqlglot_warnings.messages}"
    )


@pytest.mark.parametrize("kind", list(ADAPTERS))
def test_event_values_window_does_not_cast_time_column(kind):
    sql = event_values_sql(_form(kind, catalog=True)).upper().replace(" ", "")
    assert "CAST(OCCURRED_AT" not in sql
    assert "OCCURRED_AT>=" in sql
    assert "FACTCAT_" not in sql
    events = events_sql_from_form(_form(kind)).upper().replace(" ", "")
    assert "CAST(OCCURRED_AT ASTIMESTAMP)>=" not in events
    assert "CAST(OCCURRED_AT ASDATETIME)>=" not in events
    assert "OCCURRED_AT>=" in events
    assert "FACTCAT_" not in events
    if kind == "snowflake":
        assert "TIMESTAMP_NTZ" in sql or "CONVERT_TIMEZONE" in sql
        assert "TIMESTAMP_NTZ" in events or "CONVERT_TIMEZONE" in events
    if kind == "bigquery":
        assert "DATETIME(TIMESTAMP(" in sql.replace("`", "")


@pytest.mark.parametrize("kind", list(ADAPTERS))
def test_event_name_cache_rebuild_walks_adapters(kind, sqlglot_warnings):
    extra = {"event_column": "event_name"}
    if kind == "snowflake":
        extra.update(write_database="ANALYTICS", write_schema="MARTS")
    else:
        extra.update(write_project="dest-proj", write_dataset="analytics")
    sql = event_name_cache_rebuild_sql(_form(kind, **extra), materialized=True)
    assert "CREATE OR REPLACE MATERIALIZED VIEW" in sql.upper()
    assert "GROUP BY" in sql.upper()
    assert sqlglot_warnings.messages == [], (
        f"sqlglot warned for {kind}: {sqlglot_warnings.messages}"
    )


@pytest.mark.parametrize("kind", list(ADAPTERS))
def test_capabilities_declared(kind):
    caps = capabilities(kind)
    assert isinstance(caps, frozenset)


@pytest.mark.parametrize("kind", list(ADAPTERS))
def test_scan_cap_rides_the_capability_not_the_kind(kind):
    """A kind without CAP_SCAN_CAP is never handed a cap it cannot honour."""
    conn = connection_from_form(_form(kind, project="p", location="EU"))
    if CAP_SCAN_CAP in capabilities(kind):
        assert conn["maximum_bytes_billed"] == DEFAULT_MAXIMUM_BYTES_BILLED
        assert connection_from_form(
            _form(kind, project="p", location="EU", override_cap=True)
        )["maximum_bytes_billed"] is None
    else:
        assert "maximum_bytes_billed" not in conn


def test_scan_cap_gate_is_the_capability_not_the_kind_branch(monkeypatch):
    """The gate must hold for a kind that reaches the non-Snowflake path.

    Snowflake is kept capless by an earlier ``kind ==`` return, so it cannot
    exercise this branch. Drop the flag on a kind that does reach it, which is
    the shape any third adapter without a scan cap would have.
    """
    monkeypatch.setattr(
        "factcat_app.query.capabilities",
        lambda kind: capabilities(kind) - {CAP_SCAN_CAP},
    )
    conn = connection_from_form(_form("bigquery", project="p", location="EU"))
    assert "maximum_bytes_billed" not in conn


@pytest.mark.parametrize("kind", list(ADAPTERS))
def test_estimate_gated_on_dry_run_capability(kind, monkeypatch, tmp_path):
    """A kind that cannot estimate says so instead of opening a connection."""
    monkeypatch.setenv("FACTCAT_CONFIG", str(tmp_path / f"{kind}.json"))

    def _boom(*a, **kw):
        raise AssertionError(f"{kind} must not connect to estimate")

    if CAP_DRY_RUN not in capabilities(kind):
        monkeypatch.setattr("factcat_app.main.connect", _boom)
        res = TestClient(main_app).post(
            "/api/estimate", json=_form(kind, project="p", location="EU")
        )
        assert res.json()["supported"] is False


FUNNEL_VARIANTS = {
    "events_and_chips": {
        "funnel_steps": [
            {"event": "started"},
            {
                "event": "completed",
                "filters": [{"column": "country", "type": "STRING", "op": "is_any_of", "value": "DE, FR"}],
            },
            {"event": "paid"},
        ],
    },
    "sql_step": {
        "funnel_steps": [{"event": "started"}, {"mode": "sql", "sql": "amount > 0"}],
    },
    "no_limit": {"funnel_no_limit": True},
    "custom_range": {
        "funnel_range": {
            "range_mode": "custom",
            "custom_kind": "absolute",
            "start_date": "2026-11-01",
            "end_date": "2026-11-30",
        },
    },
    "this_week": {"funnel_range": {"range_mode": "this", "range_unit": "week"}},
    "previous_month": {"funnel_range": {"range_mode": "previous", "range_unit": "month"}},
    "relative_range": {
        "funnel_range": {"range_mode": "custom", "custom_kind": "relative", "range_unit": "day",
                   "rel_start_n": 30, "rel_end_n": 1},
    },
    "exclude_today": {
        "funnel_range": {"range_mode": "last", "range_n": 7, "range_unit": "day", "include_current": False},
    },
    "zoned_datetime": {"event_time_tz": "Europe/Berlin"},
    "epoch_seconds": {"event_time_epoch": "seconds"},
    "epoch_millis": {"event_time_epoch": "milliseconds"},
}


@pytest.mark.parametrize("kind", list(ADAPTERS))
@pytest.mark.parametrize("variant", sorted(FUNNEL_VARIANTS))
def test_funnel_sql_from_form_compiles(kind, variant, sqlglot_warnings):
    """The Funnel screen's SQL per shipped adapter: steps, window, the range on
    step 1, and no app placeholder left for the warehouse to choke on."""
    funnel = {
        "funnel_steps": [{"event": "started"}, {"event": "completed"}],
        "funnel_window_days": 7,
        **FUNNEL_VARIANTS[variant],
    }
    form = _form(kind, **funnel)
    sql = funnel_sql_from_form(form)
    assert "FACTCAT_" not in sql.upper()
    assert "step_1" in sql
    assert "-- safety cap, not meant to be hit" in sql
    assert sqlglot_warnings.messages == [], (
        f"sqlglot warned for {kind}: {sqlglot_warnings.messages}"
    )


@pytest.mark.parametrize("kind", list(ADAPTERS))
def test_funnel_estimate_gated_on_dry_run_capability(kind, monkeypatch, tmp_path):
    """Funnel's estimate follows the capability, as Events' does."""
    def _boom(*a, **kw):
        raise AssertionError(f"{kind} must not connect to estimate")

    if CAP_DRY_RUN in capabilities(kind):
        return
    monkeypatch.setattr("factcat_app.main.connect", _boom)
    res = TestClient(main_app).post(
        "/api/funnel/estimate",
        json=_form(
            kind,
            project="p",
            location="EU",
            funnel_steps=[{"event": "started"}, {"event": "completed"}],
        ),
    )
    assert res.json()["supported"] is False


@pytest.mark.parametrize("kind", list(ADAPTERS))
def test_funnel_run_executes_on_every_kind(kind, monkeypatch, tmp_path):
    from unittest.mock import MagicMock

    from factcat.warehouses import QueryResult

    warehouse = MagicMock()
    warehouse.run.return_value = QueryResult(
        rows=[
            {"step_index": 0, "step_label": "started", "entities": 4, "pct_of_first": 100.0},
            {"step_index": 1, "step_label": "completed", "entities": 1, "pct_of_first": 25.0},
        ]
    )
    seen = {}

    def fake_connect(k, **kw):
        seen["kind"] = k
        seen.update(kw)
        return warehouse

    monkeypatch.setattr("factcat_app.main.connect", fake_connect)
    body = TestClient(main_app).post(
        "/api/funnel/run",
        json=_form(
            kind,
            project="p",
            location="EU",
            funnel_steps=[{"event": "started"}, {"event": "completed"}],
        ),
    ).json()
    assert body["ok"] is True, body
    assert seen["kind"] == kind
    assert ("maximum_bytes_billed" in seen) == (CAP_SCAN_CAP in capabilities(kind))
    assert body["rows"][1]["pct_of_previous"] == 25.0


def _other_table(kind: str, **extra):
    """Another table on the Retention screen: its own table, entity, times."""
    table = "BILLING.MARTS.PAYMENTS" if kind == "snowflake" else "billing.payments"
    src = {
        "mode": "table",
        "table": table,
        "entity": "subscription_id",
        "event_time": "paid_at",
        "entry_time": "sub_start",
        "event_time_tz": "instant",
        "columns": [
            {"name": "paid_at", "type": "TIMESTAMP"},
            {"name": "sub_start", "type": "DATE"},
        ],
        **extra,
    }
    return {
        "retention_source": src,
        "retention_start": {"mode": "any"},
        "retention_return": {"mode": "sql", "sql": "status = 'collected' AND within_period_offset <= 5"},
        "retention_period_days": 35,
    }


RETENTION_VARIANTS = {
    "events_and_chips": {
        "retention_start": {
            "mode": "event",
            "event": "signup",
            "filters": [{"column": "country", "type": "STRING", "op": "is_any_of", "value": "DE, FR"}],
        },
    },
    "any_event": {"retention_start": {"mode": "any"}, "retention_return": {"mode": "any"}},
    "sql_cards": {
        "retention_start": {"mode": "sql", "sql": "plan = 'pro'"},
        "retention_return": {"mode": "sql", "sql": "amount > 0 AND within_period_offset <= 5"},
    },
    "entry_column": {"retention_start": {"mode": "event", "event": "signup", "entry_time": "signed_up_at"}},
    "on_or_after": {"retention_on_or_after": True},
    "custom_period_monthly": {"retention_period_days": 35, "retention_cohort_bucket": "month"},
    "daily": {"retention_period_days": 1, "retention_n_periods": 60, "retention_cohort_bucket": "day"},
    "custom_range": {
        "retention_range": {
            "range_mode": "custom",
            "custom_kind": "absolute",
            "start_date": "2026-06-01",
            "end_date": "2026-11-30",
        },
    },
    "previous_month": {"retention_range": {"range_mode": "previous", "range_unit": "month"}},
    "relative_range": {
        "retention_range": {"range_mode": "custom", "custom_kind": "relative", "range_unit": "day",
                   "rel_start_n": 30, "rel_end_n": 1},
    },
    "exclude_today": {
        "retention_range": {"range_mode": "last", "range_n": 7, "range_unit": "day", "include_current": False},
    },
    "zoned_datetime": {"event_time_tz": "Europe/Berlin"},
    "epoch_seconds": {"event_time_epoch": "seconds"},
    "epoch_millis": {"event_time_epoch": "milliseconds"},
    "another_table": "other",
    "another_table_named_zone": "other_zone",
    "another_table_epoch": "other_epoch",
}


def _retention_variant(kind: str, variant: str) -> dict:
    spec = RETENTION_VARIANTS[variant]
    if spec == "other":
        return _other_table(kind)
    if spec == "other_zone":
        return _other_table(kind, event_time_tz="America/New_York", entry_time="")
    if spec == "other_epoch":
        return _other_table(
            kind,
            event_time="paid_ts",
            entry_time="",
            event_time_tz="utc",
            event_time_epoch="milliseconds",
            columns=[{"name": "paid_ts", "type": "INT64" if kind == "bigquery" else "NUMBER"}],
        )
    return spec


@pytest.mark.parametrize("kind", list(ADAPTERS))
@pytest.mark.parametrize("variant", sorted(RETENTION_VARIANTS))
def test_retention_sql_from_form_compiles(kind, variant, sqlglot_warnings):
    """The Retention screen's SQL per shipped adapter: cards, period, grouping,
    the range on cohort_ts, another table, a named zone and an epoch, with no
    app placeholder left for the warehouse to choke on."""
    retention = {
        "retention_start": {"mode": "event", "event": "signup"},
        "retention_return": {"mode": "event", "event": "session"},
        "retention_period_days": 7,
        "retention_n_periods": 8,
        **_retention_variant(kind, variant),
    }
    sql = retention_sql_from_form(_form(kind, project="p", location="EU", **retention))
    # The period grid is a relation named factcat_period_grid; a placeholder is a call.
    assert not re.search(r"(?i)factcat_\w+\s*\(", sql), sql
    assert "retained_periods" in sql and "cohort_ts" in sql
    assert "-- safety cap, not meant to be hit" in sql
    assert sqlglot_warnings.messages == [], (
        f"sqlglot warned for {kind}: {sqlglot_warnings.messages}"
    )


MEANS = {
    "offset_days": "how many days a row is after the start",
    "period_index": "which period a row falls in",
    "within_period_offset": "how many days into its period a row falls",
}
FIX = "Create a view of the table where that column has another name, then pick the view "


def _named_column_form(kind: str, source: str, column: str, **extra) -> dict:
    """Retention on a table whose saved list holds ``column``."""
    columns = [{"name": "amount", "type": "NUMERIC"}, {"name": column, "type": "NUMERIC"}]
    if source == "table":
        extra = {**_other_table(kind, columns=columns), **extra}
    return _form(kind, project="p", location="EU", **{
        "columns": columns if source == "setup" else [],
        "retention_start": {"mode": "any"},
        "retention_n_periods": 8,
        **extra,
    })


def _stored(kind: str, name: str) -> str:
    """How that warehouse lists a column its bare ``name`` resolves to."""
    return name.upper() if kind == "snowflake" else name


@pytest.mark.parametrize("kind", list(ADAPTERS))
@pytest.mark.parametrize(("source", "where"), [("setup", "in Setup."), ("table", "under Another table.")])
@pytest.mark.parametrize("name", list(MEANS))
def test_a_retention_name_the_table_also_has_is_refused_in_words(kind, source, where, name):
    """Mutation: skip the app's check -> red."""
    column = _stored(kind, name)
    for sql in (f"{name} <= 5", f"amount > 0 AND {name.upper()} <= 5"):
        with pytest.raises(ValueError) as err:
            retention_sql_from_form(_named_column_form(
                kind, source, column, retention_return={"mode": "sql", "sql": sql}))
        assert str(err.value) == (
            f"This table has its own column called `{name}`, and your condition under "
            f"\u201cCounts in a period when\u201d uses that name. Here `{name}` means {MEANS[name]}, "
            f"so Factcat cannot tell which of the two you mean. {FIX}{where}"
        )
    chip = {"column": column, "type": "NUMERIC", "op": "gt", "value": "1"}
    with pytest.raises(ValueError) as err:
        retention_sql_from_form(_named_column_form(
            kind, source, column, retention_return={"mode": "any", "filters": [chip]}))
    assert str(err.value) == (
        f"Your filter under \u201cComes back when\u201d uses this table's own column called `{name}`. "
        f"Retention already uses that name for {MEANS[name]}, so the filter cannot use it. {FIX}{where}"
    )


@pytest.mark.parametrize("kind", list(ADAPTERS))
def test_a_retention_name_is_looked_up_in_the_mapping_the_page_does_not_send(kind):
    """The page posts no column list for Setup's table, and another table's own
    list never falls back to Setup's. Mutation: read only the posted form -> red."""
    column = [{"name": _stored(kind, "period_index"), "type": "NUMERIC"}]
    save_config({"kind": kind, "columns": column})
    condition = {"retention_return": {"mode": "sql", "sql": "period_index <= 5"}}
    form = _named_column_form(kind, "setup", "", **condition)
    del form["columns"]
    with pytest.raises(ValueError, match="cannot tell which"):
        retention_sql_from_form(form)
    form = _named_column_form(kind, "table", "", **condition)
    form["retention_source"]["columns"] = []
    assert retention_sql_from_form(form)


@pytest.mark.parametrize("kind", list(ADAPTERS))
@pytest.mark.parametrize("source", ["setup", "table"])
def test_a_retention_name_is_free_unless_both_sides_use_it(kind, source):
    column = _stored(kind, "period_index")
    chip = {"column": column, "type": "NUMERIC", "op": "gt", "value": "1"}
    for extra in (
        {"retention_return": {"mode": "any"}},
        {"retention_return": {"mode": "sql", "sql": "amount > 0 AND within_period_offset <= 5"}},
        {"retention_return": {"mode": "sql", "sql": "status = 'period_index'"}},
        # The start step is read before Retention's own columns exist.
        {"retention_return": {"mode": "any"}, "retention_start": {"mode": "any", "filters": [chip]}},
    ):
        assert "fc_period" in retention_sql_from_form(_named_column_form(kind, source, column, **extra))
    # No saved list: the warehouse is the one to refuse.
    form = _named_column_form(kind, source, column,
                              retention_return={"mode": "sql", "sql": "period_index <= 5"})
    form["columns"] = []
    if source == "table":
        form["retention_source"]["columns"] = []
    assert "period_index <= 5" in retention_sql_from_form(form)


@pytest.mark.parametrize("kind", list(ADAPTERS))
def test_a_retention_name_is_compared_as_the_warehouse_compares_it(kind):
    """BigQuery ignores letter case. A Snowflake column stored as ``period_index``
    is not what a bare ``period_index`` reads there, so a condition means ours.
    A filter picked on it would read ours too, so that is refused."""
    condition = {"retention_return": {"mode": "sql", "sql": "period_index <= 5"}}
    chip = {"column": "period_index", "type": "NUMERIC", "op": "gt", "value": "1"}
    picked = {"retention_return": {"mode": "any", "filters": [chip]}}
    if kind == "snowflake":
        assert retention_sql_from_form(_named_column_form(kind, "setup", "period_index", **condition))
    else:
        for column in ("period_index", "Period_Index"):
            with pytest.raises(ValueError, match="cannot tell which"):
                retention_sql_from_form(_named_column_form(kind, "setup", column, **condition))
    with pytest.raises(ValueError, match="the filter cannot use it"):
        retention_sql_from_form(_named_column_form(kind, "setup", "period_index", **picked))


@pytest.mark.parametrize("kind", list(ADAPTERS))
def test_retention_estimate_gated_on_dry_run_capability(kind, monkeypatch):
    """Retention's estimate follows the capability, as Events' and Funnel's do."""
    def _boom(*a, **kw):
        raise AssertionError(f"{kind} must not connect to estimate")

    if CAP_DRY_RUN in capabilities(kind):
        return
    monkeypatch.setattr("factcat_app.main.connect", _boom)
    res = TestClient(main_app).post(
        "/api/retention/estimate",
        json=_form(kind, project="p", location="EU", retention_return={"mode": "any"}),
    )
    assert res.json()["supported"] is False


RUNS = {
    "/api/run": {"grain": "month"},
    "/api/funnel/run": {"funnel_steps": [{"event": "started"}, {"event": "completed"}]},
    "/api/retention/run": {"retention_n_periods": 1, "retention_return": {"mode": "any"}},
}


@pytest.mark.parametrize("kind", list(ADAPTERS))
@pytest.mark.parametrize("route", sorted(RUNS))
def test_a_run_from_a_page_that_keeps_its_own_form_writes_none_of_it(route, kind, monkeypatch):
    """It can land after a newer edit. Mutation: ``_page_keeps`` always False -> red; always True ->
    the caller with no page id is red."""
    from unittest.mock import MagicMock

    from factcat.warehouses import QueryResult
    from factcat_app.config import load, save

    warehouse = MagicMock()
    warehouse.run.return_value = QueryResult(rows=[])
    monkeypatch.setattr("factcat_app.main.connect", lambda k, **kw: warehouse)
    save({"kind": kind, "table": "newer.table", "grain": "week"})
    before = load()
    form = _form(kind, project="p", location="EU", **RUNS[route])
    client = TestClient(main_app)
    assert client.post(route, json={**form, "page_id": "a-page"}).json()["ok"] is True
    assert warehouse.run.called and load() == before
    assert client.post(route, json=form).json()["ok"] is True
    changed = next(iter(RUNS[route]))
    assert load()[changed] == RUNS[route][changed] != before[changed]


@pytest.mark.parametrize("kind", list(ADAPTERS))
@pytest.mark.parametrize("source", ["setup", "other"])
def test_retention_run_executes_on_every_kind(kind, source, monkeypatch):
    from datetime import datetime, timedelta, timezone
    from unittest.mock import MagicMock

    from factcat.warehouses import QueryResult

    first = datetime.now(timezone.utc) - timedelta(days=100)
    warehouse = MagicMock()
    warehouse.run.return_value = QueryResult(
        rows=[
            {"cohort": first.date(), "period_index": n, "cohort_size": 4, "retained_entities": k,
             "retention_pct": 25.0 * k, "cohort_first_at": first, "cohort_last_at": first}
            for n, k in enumerate((4, 2))
        ]
    )
    seen = {}

    def fake_connect(k, **kw):
        seen["kind"] = k
        seen.update(kw)
        return warehouse

    monkeypatch.setattr("factcat_app.main.connect", fake_connect)
    extra = _other_table(kind) if source == "other" else {"retention_return": {"mode": "any"}}
    body = TestClient(main_app).post(
        "/api/retention/run",
        json=_form(kind, project="p", location="EU", retention_n_periods=1, **extra),
    ).json()
    assert body["ok"] is True, body
    assert seen["kind"] == kind
    assert ("maximum_bytes_billed" in seen) == (CAP_SCAN_CAP in capabilities(kind))
    assert [a["retention_pct"] for a in body["average"]] == [100.0, 50.0]


@pytest.mark.parametrize("kind", list(ADAPTERS))
def test_extra_probe_declared(kind):
    assert extra_requirement(kind) == f"factcat[{kind}]"
    assert extra_installed(kind) in (True, False)


@pytest.mark.parametrize("kind", list(ADAPTERS))
def test_type_sets_declared(kind):
    sets = type_sets(kind)
    for role in (
        "entity",
        "event_time",
        "event_time_instant",
        "event_time_wallclock",
        "event_time_unix",
        "event_column",
        "of",
        "json",
    ):
        assert role in sets
        assert isinstance(sets[role], frozenset)


@pytest.mark.parametrize("kind", list(ADAPTERS))
def test_table_steps_name_a_table_on_every_kind(kind):
    """A report picking its own table reads the kind's catalog chain: the
    table-naming steps in order, each needing the one before, then columns."""
    from factcat_app.catalog import table_steps

    steps = table_steps(kind)
    parts = steps["parts"]
    assert parts and parts[-1]["id"] == "table_name"
    ids = [p["id"] for p in parts]
    for before, step in zip(ids, parts[1:]):
        assert before in step["needs"], (kind, step["id"])
    assert all(p["table_part"] and p["endpoint"] and p["values"] for p in parts)
    assert steps["columns"]["endpoint"] == "columns"
    assert steps["columns"]["needs"] == ["table_name"]


def test_catalog_steps_cover_every_adapter():
    assert set(catalog_steps_by_kind()) == set(ADAPTERS)
    for kind in ADAPTERS:
        steps = catalog_steps(kind)
        assert steps, f"{kind} has no catalog steps"
        ids = []
        for step in steps:
            assert "needs" in step
            assert "endpoint" in step
            ids.extend(
                [fill["id"] for fill in step["fill"]] if step.get("fill") else [step["id"]]
            )
        assert "table_name" in ids, f"{kind} catalog must pick a table"
        if kind == "bigquery":
            assert "write_dataset" in ids
            write_ds = next(s for s in steps if s["id"] == "write_dataset")
            assert "write_project" in write_ds["needs"]
        if kind == "snowflake":
            assert "write_database" in ids
            assert "write_schema" in ids


def test_setup_docs_cover_every_adapter():
    assert set(SETUP_DOCS) == set(ADAPTERS)
    for kind, path in SETUP_DOCS.items():
        assert path.is_file(), f"missing Setup guide for {kind}: {path}"
        text = path.read_text(encoding="utf-8")
        assert f"pip install factcat[{kind}]" not in text, (
            f"Setup guide must not duplicate the extra banner: {path}"
        )


@pytest.mark.parametrize("kind", list(ADAPTERS))
def test_values_table_compiles_through_the_form_on_every_adapter(kind, sqlglot_warnings):
    """An attached column index reaches the emitter through the
    form path on both kinds — the case PR 1's review flagged as owed."""
    from datetime import datetime, timezone

    from factcat_app import managed

    extra = {
        "event_column": "event_name",
        "breakdowns": [
            {"breakdown_column": "plan", "value_at": "event", "if_missing": "fill",
             "fill_from_event": "__charted__"}
        ],
        "event_values": ["login"],
    }
    if kind == "snowflake":
        extra.update(write_database="ANALYTICS", write_schema="FC")
    else:
        extra.update(write_project="dest-proj", write_dataset="analytics_fc")
    form = _form(kind, **extra)
    now = datetime(2026, 9, 2, tzinfo=timezone.utc)
    form["managed_tables"] = {
        "v": 1, "fp": managed.config_fingerprint(form),
        "columns": {"plan": {"expr": "plan", "label": "plan", "built_at": now.isoformat(),
                             "refreshed_at": now.isoformat(), "last_used_at": now.isoformat(),
                             "bookmark": now.isoformat(), "use_count": 1, "pinned": False, "overrides": {}}},
    }
    plan = managed.build_plan(form, None, now=now)
    assert [c.action for c in plan.columns] == ["attach"]
    sql = events_sql_from_form(form, managed=plan)
    assert "fc_column_index" in sql and "fc_values" in sql
    assert "'login'" in sql  # the charted narrowing is baked into the relation
    assert sqlglot_warnings.messages == [], sqlglot_warnings.messages
    # With a comparison the index is read by each window and by the named pick.
    both = events_sql_from_form({**form, "compare": "previous"}, managed=plan)
    assert both.count("fc_column_index") == 3 * sql.count("fc_column_index")
    assert both.count(" AS fc_cmp") == 2
    assert sqlglot_warnings.messages == [], sqlglot_warnings.messages
    # the index's own statements compile on this kind too
    for stmt in (
        managed.ensure_table_sql(form),
        managed.backfill_sql(form, "plan", "plan"),
        managed.recovered_columns_sql(form),
    ):
        assert "fc_column_index" in stmt
    assert sqlglot_warnings.messages == []


_STATS_FORMS = {
    "bigquery": ({"kind": "bigquery", "write_project": "p", "write_dataset": "fc"}, {"project": "p", "dataset": "fc"}),
    "snowflake": (
        {"kind": "snowflake", "account": "xy1", "user": "ALEX", "role": "R", "warehouse": "WH",
         "snowflake_auth": "externalbrowser", "write_database": "DB", "write_schema": "FC"},
        {"account": "xy1", "user": "ALEX", "role": "R", "warehouse": "WH", "database": "DB", "schema": "FC"},
    ),
}


@pytest.mark.parametrize("kind", list(ADAPTERS))
def test_managed_table_stats_reach_each_adapter_with_its_login(kind, monkeypatch):
    """Setup's managed-tables list runs ``_stats`` on every kind; the app tests stub it whole."""
    import importlib

    from factcat_app import managed

    assert kind in _STATS_FORMS, f"add a managed-stats form for {kind}"
    form, expected = _STATS_FORMS[kind]
    seen: dict = {}
    module = importlib.import_module(f"factcat.warehouses.{kind}")
    monkeypatch.setattr(module, "table_stats", lambda **kw: seen.update(kw) or {"rows": 1})
    assert managed._stats(form, "fc_event_names") == {"rows": 1}
    assert seen["table"] == "fc_event_names"
    for key, value in expected.items():
        assert seen[key] == value, key


VOLUME_VARIANTS = {
    "day": {},
    "week": {"grain": "week"},
    "hour": {"grain": "hour"},
    "hour_of_day": {"grain": "hour_of_day"},
    "day_of_week": {"grain": "day_of_week"},
    "any_of": {"series": [{"kind": "any_of", "members": [{"event": "paid"}, {"event": "refunded"}]}]},
    "quote_in_a_name": {"series": [{"event": "it's paid"}]},
    "no_event_column": {"event_column": "", "event_value": ""},
    "zoned_datetime": {"event_time_tz": "Europe/Berlin"},
    "epoch_millis": {"event_time_epoch": "milliseconds"},
    "active_card": {"series": [{"event": "paid", "measure": "active", "window_days": 7}]},
}


@pytest.mark.parametrize("kind", list(ADAPTERS))
@pytest.mark.parametrize("variant", sorted(VOLUME_VARIANTS))
def test_volume_sql_from_form_compiles(kind, variant, sqlglot_warnings):
    """The event volume panel's SQL per shipped adapter, with no app
    placeholder left and an instant converted once, never twice."""
    sql = volume_sql_from_form(_form(kind, project="p", location="EU", **VOLUME_VARIANTS[variant]))
    assert not re.search(r"(?i)factcat_\w+\s*\(", sql), sql
    assert "-- safety cap, not meant to be hit" in sql
    for bad in ("TIMESTAMP(fc_event_ts,", "TIMESTAMP_MILLIS(fc_event_ts",
                "TO_TIMESTAMP_TZ(fc_event_ts"):
        assert bad not in sql, f"{kind}/{variant}: {bad} converts the instant twice"
    # Three arguments read Snowflake's operand as a wall clock; it is an instant.
    assert not re.search(r"CONVERT_TIMEZONE\('[^']*',\s*'[^']*',\s*fc_event_ts", sql), (
        f"{kind}/{variant}: reads the instant as a wall clock"
    )
    assert sqlglot_warnings.messages == [], (
        f"sqlglot warned for {kind}: {sqlglot_warnings.messages}"
    )


@pytest.mark.parametrize("kind", list(ADAPTERS))
def test_volume_runs_on_every_kind(kind, monkeypatch):
    from datetime import datetime, timezone
    from unittest.mock import MagicMock

    from factcat.warehouses import QueryResult

    today = datetime.now(timezone.utc).date().isoformat()
    warehouse = MagicMock()
    warehouse.run.return_value = QueryResult(rows=[{"bucket": today, "fc_event": "paid", "value": 4}])
    seen = {}

    def fake_connect(k, **kw):
        seen["kind"] = k
        return warehouse

    monkeypatch.setattr("factcat_app.main.connect", fake_connect)
    body = TestClient(main_app).post(
        "/api/volume", json=_form(kind, project="p", location="EU", series=[{"event": "paid"}])
    ).json()
    assert body["ok"] is True, body
    assert seen["kind"] == kind
    assert [r["rows"] for r in body["rows"] if r["bucket"] == today] == [4]


@pytest.mark.parametrize("kind", list(ADAPTERS))
def test_volume_estimate_rides_the_dry_run_capability(kind, monkeypatch, tmp_path):
    """An open pane prices its job only where a dry run exists; elsewhere the
    estimate still says it is unsupported and opens no connection."""
    monkeypatch.setenv("FACTCAT_CONFIG", str(tmp_path / f"{kind}.json"))
    if CAP_DRY_RUN in capabilities(kind):
        from unittest.mock import MagicMock

        from factcat.warehouses import QueryResult

        warehouse = MagicMock()
        warehouse.run.return_value = QueryResult(rows=[], bytes_processed=100)
        monkeypatch.setattr("factcat_app.main.connect", lambda k, **kw: warehouse)
        body = TestClient(main_app).post(
            "/api/estimate",
            json=_form(kind, project="p", location="EU", series=[{"event": "paid"}], volume_open=True),
        ).json()
        assert body["volume_bytes"] == 100 and body["bytes"] == 200, body
        return

    def _boom(*a, **kw):
        raise AssertionError(f"{kind} must not connect to estimate")

    monkeypatch.setattr("factcat_app.main.connect", _boom)
    res = TestClient(main_app).post(
        "/api/estimate", json=_form(kind, project="p", location="EU", volume_open=True)
    )
    assert res.json()["supported"] is False
