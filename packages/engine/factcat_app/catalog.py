"""Warehouse metadata for the mapping wizard. Not SQL generation."""

from __future__ import annotations

from typing import Any

from factcat.warehouses import ADAPTERS, AdapterError
from factcat_app.config import warehouse_kind
from factcat.warehouses.bigquery import (
    adc_quota_project,
    gcloud_config_project,
    list_columns,
    list_datasets,
    list_tables,
)
from factcat.warehouses.snowflake import (
    DISTINCT_OF_TYPES as SF_DISTINCT_OF_TYPES,
    ENTITY_TYPES as SF_ENTITY_TYPES,
    EVENT_NAME_TYPES as SF_EVENT_NAME_TYPES,
    INSTANT_TIME_TYPES as SF_INSTANT_TIME_TYPES,
    JSON_TYPES as SF_JSON_TYPES,
    PROPERTY_OF_TYPES as SF_PROPERTY_OF_TYPES,
    TIME_TYPES as SF_TIME_TYPES,
    UNIX_TIME_TYPES as SF_UNIX_TIME_TYPES,
    WALLCLOCK_TIME_TYPES as SF_WALLCLOCK_TIME_TYPES,
    list_columns as sf_list_columns,
    list_databases,
    list_roles as sf_list_roles,
    list_schemas as sf_list_schemas,
    list_tables as sf_list_tables,
    is_offered_name as sf_is_offered_name,
    list_warehouses as sf_list_warehouses,
    passphrase_from_env,
)

# BigQuery SchemaField.field_type names. Entity is an id for COUNT DISTINCT —
# strings and exact numerics, not floats, bools, or timestamps.
ENTITY_TYPES = frozenset(
    {"STRING", "INT64", "INTEGER", "NUMERIC", "BIGNUMERIC"}
)
# Instants, not calendar DATE — product analytics is event-time.
TIME_TYPES = frozenset({"TIMESTAMP", "DATETIME"})
# Integer Unix epoch (seconds / ms / µs). Instant, not civil DATETIME.
UNIX_TIME_TYPES = frozenset({"INT64", "INTEGER", "INT", "BIGINT"})
# Compared as a SQL string literal in the form (event_column = 'paid').
EVENT_NAME_TYPES = frozenset({"STRING"})
# Sum / Average / Median of a column. FLOAT is fine here; not for entity ids.
PROPERTY_OF_TYPES = frozenset(
    {"INT64", "INTEGER", "NUMERIC", "BIGNUMERIC", "FLOAT64", "FLOAT"}
)
# Distinct … per entity: numeric or STRING.
DISTINCT_OF_TYPES = PROPERTY_OF_TYPES | {"STRING"}
# JSON columns: Events asks for a key and emits JSON_VALUE. Not a property store.
JSON_TYPES = frozenset({"JSON"})


def form_kind(form: dict[str, Any]) -> str:
    return warehouse_kind(form)


# Setup catalog chain. One list per connect(kind=). The page enables a
# field when every ``needs`` token is met, then loads ``endpoint``
# immediately (dataset → tables → columns, and the Snowflake chain).
# Native <select> closes if options arrive while the menu is open, so
# the list must exist before the first click. Later steps clear on
# change. Identity/auth widgets stay on the concrete adapter (project
# vs account); do not copy those here.
#
# needs: extra | signed_in | project | <field id>
# fill: column picks that share one /api/columns response
_GRAIN_FILL = (
    {"id": "entity", "filter": "entity"},
    {"id": "event_time", "filter": "event_time"},
    {"id": "event_column", "filter": "event_column"},
)
_COLUMNS_STEP = {
    "id": "_columns",
    "endpoint": "columns",
    "needs": ["table_name"],
    "fill": list(_GRAIN_FILL),
}
CATALOG_STEPS: dict[str, tuple[dict[str, Any], ...]] = {
    "bigquery": (
        {
            "id": "dataset",
            "endpoint": "datasets",
            "values": "datasets",
            "item": "id",
            "needs": ["extra", "project"],
            "table_part": "Dataset",
        },
        {
            "id": "table_name",
            "endpoint": "tables",
            "values": "tables",
            "needs": ["dataset"],
            "table_part": "Table",
        },
        dict(_COLUMNS_STEP),
        {
            "id": "write_dataset",
            "endpoint": "datasets",
            "values": "datasets",
            "item": "id",
            "needs": ["extra", "write_project"],
            "optional": True,
        },
    ),
    "snowflake": (
        {
            "id": "role",
            "endpoint": "roles",
            "values": "roles",
            "identifiers": True,
            "needs": ["extra", "signed_in"],
            "optional": True,
        },
        {
            "id": "warehouse",
            "endpoint": "warehouses",
            "values": "warehouses",
            "identifiers": True,
            "default_key": "default",
            "needs": ["extra", "signed_in"],
        },
        {
            "id": "database",
            "endpoint": "datasets",
            "values": "datasets",
            "item": "id",
            "needs": ["warehouse"],
            "table_part": "Database",
        },
        {
            "id": "schema",
            "endpoint": "schemas",
            "values": "schemas",
            "needs": ["database"],
            "table_part": "Schema",
        },
        {
            "id": "table_name",
            "endpoint": "tables",
            "values": "tables",
            "needs": ["schema"],
            "table_part": "Table",
        },
        dict(_COLUMNS_STEP),
        {
            "id": "write_database",
            "endpoint": "datasets",
            "values": "datasets",
            "item": "id",
            "needs": ["warehouse"],
            "optional": True,
        },
        {
            "id": "write_schema",
            "endpoint": "schemas",
            "values": "schemas",
            "needs": ["write_database"],
            "optional": True,
        },
    ),
}


def catalog_steps(kind: str) -> tuple[dict[str, Any], ...]:
    steps = CATALOG_STEPS.get(kind)
    if steps is None:
        raise LookupError(f"no catalog steps for {kind!r}")
    return steps


def fresh_catalog_lists(lists: dict[str, Any]) -> dict[str, Any]:
    """Cached picker lists the page may paint without asking again. An
    identifier list holding a name the picker would now spell differently is
    left out, so the page fetches it."""
    flagged = {
        step["id"]
        for steps in CATALOG_STEPS.values()
        for step in steps
        if step.get("identifiers")
    }
    out: dict[str, Any] = {}
    for step_id, entry in (lists or {}).items():
        items = entry.get("items") if isinstance(entry, dict) else None
        if step_id in flagged and any(
            not sf_is_offered_name(str(item)) for item in items or []
        ):
            continue
        out[step_id] = entry
    return out


def table_steps(kind: str) -> dict[str, Any]:
    """The steps that name a table, in order, with the columns step after
    them: what a report needs to pick a table of its own on any kind.
    ``table_part`` is the field's label; the table is their values joined
    by dots."""
    steps = catalog_steps(kind)
    return {
        "parts": [dict(step) for step in steps if step.get("table_part")],
        "columns": dict(next(step for step in steps if step["id"] == "_columns")),
    }


def catalog_steps_by_kind() -> dict[str, list[dict[str, Any]]]:
    return {kind: list(catalog_steps(kind)) for kind in ADAPTERS}


def type_sets(kind: str) -> dict[str, frozenset[str]]:
    if kind == "snowflake":
        return {
            "entity": SF_ENTITY_TYPES,
            "event_time": SF_TIME_TYPES | SF_UNIX_TIME_TYPES,
            "event_time_instant": SF_INSTANT_TIME_TYPES,
            "event_time_wallclock": SF_WALLCLOCK_TIME_TYPES,
            "event_time_unix": SF_UNIX_TIME_TYPES,
            "event_column": SF_EVENT_NAME_TYPES,
            "of": SF_PROPERTY_OF_TYPES | SF_JSON_TYPES,
            "of_distinct": SF_DISTINCT_OF_TYPES | SF_JSON_TYPES,
            "json": SF_JSON_TYPES,
        }
    return {
        "entity": ENTITY_TYPES,
        "event_time": TIME_TYPES | UNIX_TIME_TYPES,
        "event_time_instant": frozenset({"TIMESTAMP"}),
        "event_time_wallclock": frozenset({"DATETIME"}),
        "event_time_unix": UNIX_TIME_TYPES,
        "event_column": EVENT_NAME_TYPES,
        "of": PROPERTY_OF_TYPES | JSON_TYPES,
        "of_distinct": DISTINCT_OF_TYPES | JSON_TYPES,
        "json": JSON_TYPES,
    }


def _normalise_type(field_type: str) -> str:
    raw = (field_type or "").strip().upper()
    if "(" in raw:
        raw = raw.split("(", 1)[0].strip()
    return raw


def column_fits(field_type: str, role: str, *, kind: str = "bigquery") -> bool:
    allowed = type_sets(kind)[
        {
            "entity": "entity",
            "event_time": "event_time",
            "event_column": "event_column",
            "of": "of",
            "of_distinct": "of_distinct",
        }[role]
    ]
    return _normalise_type(field_type) in allowed


def _creds(form: dict[str, Any]) -> str | None:
    raw = (form.get("credentials") or "").strip()
    return raw or None


def sf_auth(form: dict[str, Any]) -> dict[str, Any]:
    """Snowflake connection keywords from a Setup form, for every catalogue and grant call."""
    out: dict[str, Any] = {
        "account": (form.get("account") or "").strip(),
        "user": (form.get("user") or "").strip(),
        "warehouse": (form.get("warehouse") or "").strip(),
        "private_key_path": (form.get("private_key_path") or "").strip(),
        "authenticator": (form.get("snowflake_auth") or form.get("authenticator") or "key_pair").strip()
        or "key_pair",
    }
    role = (form.get("role") or "").strip()
    if role:
        out["role"] = role
    passphrase = passphrase_from_env()
    if passphrase:
        out["private_key_passphrase"] = passphrase
    return out


def roles_from_form(form: dict[str, Any]) -> list[str]:
    if form_kind(form) != "snowflake":
        raise ValueError("roles are a Snowflake catalog step")
    auth = sf_auth(form)
    auth.pop("warehouse", None)
    auth.pop("role", None)
    return sf_list_roles(**auth)


def warehouses_from_form(form: dict[str, Any]) -> dict[str, Any]:
    if form_kind(form) != "snowflake":
        raise ValueError("compute warehouses are a Snowflake catalog step")
    auth = sf_auth(form)
    auth.pop("warehouse", None)
    return sf_list_warehouses(**auth)


def datasets_from_form(form: dict[str, Any]) -> list[dict[str, str]]:
    if form_kind(form) == "snowflake":
        return list_databases(**sf_auth(form))
    project = (
        form.get("data_project")
        or form.get("project")
        or form.get("write_project")
        or ""
    ).strip()
    if not project:
        raise ValueError("project is required")
    return list_datasets(project=project, credentials=_creds(form))


def schemas_from_form(form: dict[str, Any]) -> list[str]:
    if form_kind(form) != "snowflake":
        raise ValueError("schemas are a Snowflake catalog step")
    database = (form.get("database") or form.get("write_database") or "").strip()
    if not database:
        raise ValueError("database is required")
    return sf_list_schemas(database=database, **sf_auth(form))


def tables_from_form(form: dict[str, Any]) -> dict[str, Any]:
    if form_kind(form) == "snowflake":
        database = (form.get("database") or "").strip()
        schema = (form.get("schema") or "").strip()
        if not database:
            raise ValueError("database is required")
        if not schema:
            raise ValueError("schema is required")
        return sf_list_tables(database=database, schema=schema, **sf_auth(form))
    project = (form.get("data_project") or form.get("project") or "").strip()
    dataset = (form.get("dataset") or "").strip()
    if not project:
        raise ValueError("project is required")
    return list_tables(project=project, dataset=dataset, credentials=_creds(form))


def columns_from_form(form: dict[str, Any]) -> dict[str, Any]:
    if form_kind(form) == "snowflake":
        database = (form.get("database") or "").strip()
        schema = (form.get("schema") or "").strip()
        table = (form.get("table_name") or "").strip()
        payload = sf_list_columns(
            database=database,
            schema=schema,
            table=table,
            **sf_auth(form),
        )
    else:
        project = (form.get("data_project") or form.get("project") or "").strip()
        dataset = (form.get("dataset") or "").strip()
        table = (form.get("table_name") or "").strip()
        if not project:
            raise ValueError("project is required")
        payload = list_columns(
            project=project,
            dataset=dataset,
            table=table,
            credentials=_creds(form),
        )
    columns = list(payload.get("columns") or [])
    columns.sort(key=lambda c: str(c.get("name") or "").lower())
    payload["columns"] = columns
    return payload


def bootstrap_project() -> str:
    """Billing project for Setup: ADC, then gcloud CLI config.

    Snowflake does not call this (no GCP project). Dataset, table, and grain
    are not in warehouse auth — the mapping wizard still has to pick them.
    """
    return adc_quota_project() or gcloud_config_project()


__all__ = [
    "AdapterError",
    "DISTINCT_OF_TYPES",
    "JSON_TYPES",
    "ENTITY_TYPES",
    "EVENT_NAME_TYPES",
    "PROPERTY_OF_TYPES",
    "TIME_TYPES",
    "bootstrap_project",
    "catalog_steps",
    "catalog_steps_by_kind",
    "fresh_catalog_lists",
    "table_steps",
    "column_fits",
    "columns_from_form",
    "datasets_from_form",
    "form_kind",
    "roles_from_form",
    "schemas_from_form",
    "tables_from_form",
    "type_sets",
    "warehouses_from_form",
]
