"""Snowflake execute adapter.

Pushes SQL into the caller's Snowflake account. Account, role, warehouse,
and key-pair auth live on this class, not on ``Adapter``. Official
``snowflake-connector-python`` client. Extra: ``pip install factcat[snowflake]``.
"""

from __future__ import annotations

import importlib
import os
import re
from dataclasses import dataclass
from typing import Any, ClassVar

from . import AdapterError, DryRunNotSupported, QueryResult

DEFAULT_TIMEOUT = 600.0
_EXTRA = "pip install factcat[snowflake]"
PASSPHRASE_ENV = "SNOWFLAKE_PRIVATE_KEY_PASSPHRASE"

# information_schema / DESCRIBE type names. NUMBER(38,0) is normalised
# to NUMBER before membership. VARIANT is not STRING.
ENTITY_TYPES = frozenset(
    {
        "VARCHAR",
        "STRING",
        "TEXT",
        "CHAR",
        "CHARACTER",
        "NUMBER",
        "DECIMAL",
        "NUMERIC",
        "INT",
        "INTEGER",
        "BIGINT",
        "SMALLINT",
        "TINYINT",
        "BYTEINT",
    }
)
# Instants: UTC storage (LTZ) or UTC + offset (TZ). Session TIMEZONE is not
# display only: any cast between a wall clock and an instant reads it, so
# generated SQL must not. TIMESTAMP_NTZ / DATETIME are wall-clock with no zone.
INSTANT_TIME_TYPES = frozenset({"TIMESTAMP_TZ", "TIMESTAMP_LTZ"})
WALLCLOCK_TIME_TYPES = frozenset({"TIMESTAMP_NTZ", "TIMESTAMP", "DATETIME"})
TIME_TYPES = INSTANT_TIME_TYPES | WALLCLOCK_TIME_TYPES
UNIX_TIME_TYPES = frozenset(
    {
        "NUMBER",
        "INT",
        "INTEGER",
        "BIGINT",
        "SMALLINT",
        "TINYINT",
        "BYTEINT",
    }
)
EVENT_NAME_TYPES = frozenset({"VARCHAR", "STRING", "TEXT", "CHAR", "CHARACTER"})
PROPERTY_OF_TYPES = frozenset(
    {
        "NUMBER",
        "DECIMAL",
        "NUMERIC",
        "INT",
        "INTEGER",
        "BIGINT",
        "SMALLINT",
        "TINYINT",
        "BYTEINT",
        "FLOAT",
        "FLOAT4",
        "FLOAT8",
        "DOUBLE",
        "DOUBLE PRECISION",
        "REAL",
    }
)
DISTINCT_OF_TYPES = PROPERTY_OF_TYPES | EVENT_NAME_TYPES
JSON_TYPES = frozenset({"VARIANT", "OBJECT"})


def _load_snowflake() -> Any:
    try:
        return importlib.import_module("snowflake.connector")
    except ImportError as exc:
        raise ImportError(
            "Snowflake execute adapter requires snowflake-connector-python. "
            f"Install it with: {_EXTRA}"
        ) from exc


def _require_sql(sql: str) -> str:
    if not isinstance(sql, str) or not sql.strip():
        raise ValueError("sql must be a non-empty string")
    return sql


def _require_ident(value: str, label: str) -> str:
    text = (value or "").strip()
    if not text:
        raise ValueError(f"{label} is required")
    return text


def _quote_ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


_BARE_IDENT = re.compile(r"[A-Z_][A-Z0-9_$]*")


def _offer_ident(name: str) -> str:
    """A stored name as an identifier that resolves back to it: Snowflake
    upper-cases a bare one, so anything else is offered quoted."""
    return name if _BARE_IDENT.fullmatch(name) else _quote_ident(name)


def is_offered_name(name: str) -> bool:
    """Whether ``name`` is spelled as a picker list offers it; a bare
    lower-case name, which resolves to another object, is not."""
    return name == _offer_ident(_ident_key(name))


def _name_order(name: str) -> tuple[str, str]:
    """Names that differ only in case are two objects; the name breaks the tie."""
    return (name.lower(), name)


def _sql_like(name: str) -> str:
    escaped = (
        name.replace("\\", "\\\\")
        .replace("'", "''")
        .replace("%", "\\%")
        .replace("_", "\\_")
    )
    return f"'{escaped}'"


def _row_get(row: Any, *keys: str) -> Any:
    if isinstance(row, dict):
        lower = {str(k).lower(): v for k, v in row.items()}
        for key in keys:
            if key.lower() in lower:
                return lower[key.lower()]
        return None
    return None


def _normalise_type(field_type: str) -> str:
    raw = (field_type or "").strip().upper()
    if "(" in raw:
        raw = raw.split("(", 1)[0].strip()
    return raw


def _object_kind(raw: object) -> str:
    text = str(raw or "TABLE").strip().upper().replace(" ", "_")
    if text in {"VIEW"}:
        return "view"
    if text in {"MATERIALIZED_VIEW", "MATERIALIZED VIEW"}:
        return "materialized_view"
    return "table"


def _cluster_fields(cluster_by: object) -> list[str]:
    raw = str(cluster_by or "").strip()
    if not raw:
        return []
    upper = raw.upper()
    if upper.startswith("LINEAR(") and raw.endswith(")"):
        raw = raw[7:-1]
    fields: list[str] = []
    depth = 0
    buf: list[str] = []
    for ch in raw:
        if ch == "(":
            depth += 1
            buf.append(ch)
        elif ch == ")":
            depth -= 1
            buf.append(ch)
        elif ch == "," and depth == 0:
            piece = "".join(buf).strip()
            if piece:
                fields.append(piece)
            buf = []
        else:
            buf.append(ch)
    piece = "".join(buf).strip()
    if piece:
        fields.append(piece)
    return fields


def _sf_relation(
    *,
    name: str,
    kind: str,
    cluster_by: object = None,
    automatic_clustering: object = None,
) -> dict[str, Any]:
    # ON or OFF when SHOW TABLES reports it; None when unread (SHOW OBJECTS has no such column).
    auto = str(automatic_clustering or "").strip().upper()
    return {
        "name": name,
        "kind": kind,
        "partition": None,
        "clustering": _cluster_fields(cluster_by),
        "require_partition_filter": False,
        "automatic_clustering": {"ON": True, "OFF": False}.get(auto),
    }


def passphrase_from_env() -> str | None:
    raw = os.environ.get(PASSPHRASE_ENV, "").strip()
    return raw or None


def _connect_kwargs(
    *,
    account: str,
    user: str,
    warehouse: str | None,
    database: str | None,
    schema: str | None,
    private_key_path: str,
    role: str | None,
    private_key: object | None,
    private_key_passphrase: str | None,
    timeout: float,
    authenticator: str = "key_pair",
) -> dict[str, Any]:
    method = (authenticator or "key_pair").strip().lower()
    kwargs: dict[str, Any] = {
        "account": account,
        "user": user,
        "login_timeout": int(timeout),
        "network_timeout": int(timeout),
        # A client-side give-up does not stop Snowflake billing the
        # warehouse; the session parameter cancels the statement itself.
        "session_parameters": {"STATEMENT_TIMEOUT_IN_SECONDS": int(timeout)},
    }
    if warehouse:
        kwargs["warehouse"] = warehouse
    if database:
        kwargs["database"] = database
    if schema:
        kwargs["schema"] = schema
    if role:
        kwargs["role"] = role
    if method == "externalbrowser":
        kwargs["authenticator"] = "externalbrowser"
        kwargs["client_store_temporary_credential"] = True
        return kwargs
    kwargs["authenticator"] = "SNOWFLAKE_JWT"
    passphrase = private_key_passphrase if private_key_passphrase is not None else passphrase_from_env()
    if private_key is not None:
        kwargs["private_key"] = private_key
    else:
        path = _require_ident(private_key_path, "private_key_path")
        if not os.path.isfile(path):
            raise AdapterError(f"private key file not found: {path}")
        kwargs["private_key_file"] = path
        if passphrase:
            kwargs["private_key_file_pwd"] = passphrase
    return kwargs


def _open_connection(**kwargs: Any) -> Any:
    connector = _load_snowflake()
    try:
        return connector.connect(**kwargs)
    except AdapterError:
        raise
    except Exception as exc:
        raise AdapterError(str(exc) or "Snowflake connection failed") from exc


@dataclass(frozen=True)
class SnowflakeAdapter:
    """Run SQL in the caller's Snowflake account.

    Sign-in is a key-pair file (JWT) or browser SSO (``externalbrowser``).
    SSO tokens are cached by the connector (``client_store_temporary_credential``)
    in the OS keyring, not in ``.factcat.json``. Encrypted key passphrase is
    ``private_key_passphrase`` or ``SNOWFLAKE_PRIVATE_KEY_PASSPHRASE``.
    """

    account: str
    user: str
    warehouse: str
    database: str
    schema: str
    private_key_path: str = ""
    role: str | None = None
    private_key: object | None = None
    private_key_passphrase: str | None = None
    authenticator: str = "key_pair"
    timeout: float = DEFAULT_TIMEOUT
    dialect: ClassVar[str] = "snowflake"
    capabilities: ClassVar[frozenset[str]] = frozenset()

    @classmethod
    def driver_available(cls) -> bool:
        try:
            _load_snowflake()
        except ImportError:
            return False
        return True

    def __post_init__(self) -> None:
        _require_ident(self.account, "account")
        _require_ident(self.user, "user")
        _require_ident(self.warehouse, "warehouse")
        _require_ident(self.database, "database")
        _require_ident(self.schema, "schema")
        if self.timeout <= 0:
            raise ValueError("timeout must be positive")
        method = (self.authenticator or "key_pair").strip().lower()
        if method not in {"key_pair", "externalbrowser"}:
            raise ValueError("authenticator must be key_pair or externalbrowser")
        if method == "key_pair" and self.private_key is None:
            _require_ident(self.private_key_path, "private_key_path")

    def run(self, sql: str, *, dry_run: bool = False) -> QueryResult:
        sql = _require_sql(sql)
        if dry_run:
            raise DryRunNotSupported(
                "Snowflake cannot estimate cost without executing"
            )
        ctx = None
        cur = None
        try:
            ctx = _open_connection(**self._connect_kwargs())
            cur = ctx.cursor()
            cur.execute(sql)
            # Snowflake reports unquoted identifiers upper-cased, and every
            # identifier this project generates is unquoted. Lower them so a
            # result row is shaped the same on every adapter.
            columns = [str(col[0]).lower() for col in (cur.description or [])]
            raw_rows = cur.fetchall() or []
            rows = [dict(zip(columns, row)) for row in raw_rows]
            job_id = getattr(cur, "sfqid", None)
        except (AdapterError, ImportError, DryRunNotSupported):
            raise
        except Exception as exc:
            raise AdapterError(str(exc) or "Snowflake query failed") from exc
        finally:
            if cur is not None:
                cur.close()
            if ctx is not None:
                ctx.close()
        return QueryResult(rows=rows, job_id=job_id)

    def _connect_kwargs(self) -> dict[str, Any]:
        return _connect_kwargs(
            account=self.account,
            user=self.user,
            warehouse=self.warehouse,
            database=self.database,
            schema=self.schema,
            private_key_path=self.private_key_path,
            role=self.role,
            private_key=self.private_key,
            private_key_passphrase=self.private_key_passphrase,
            timeout=self.timeout,
            authenticator=self.authenticator,
        )


def _catalog_connect(
    *,
    account: str,
    user: str,
    warehouse: str = "",
    private_key_path: str = "",
    database: str | None = None,
    schema: str | None = None,
    role: str | None = None,
    private_key_passphrase: str | None = None,
    authenticator: str = "key_pair",
) -> Any:
    """Open a session for SHOW / DESCRIBE. Compute warehouse is optional."""
    return _open_connection(
        **_connect_kwargs(
            account=_require_ident(account, "account"),
            user=_require_ident(user, "user"),
            warehouse=(warehouse or "").strip() or None,
            database=(database or "").strip() or None,
            schema=(schema or "").strip() or None,
            private_key_path=private_key_path,
            role=(role or "").strip() or None,
            private_key=None,
            private_key_passphrase=private_key_passphrase,
            timeout=DEFAULT_TIMEOUT,
            authenticator=authenticator,
        )
    )


def _flag_yes(value: Any) -> bool:
    return str(value or "").strip().upper() in {"Y", "YES", "TRUE", "1"}


def _fetch_maps(cur: Any) -> list[dict[str, Any]]:
    columns = [col[0] for col in (cur.description or [])]
    return [dict(zip(columns, row)) for row in (cur.fetchall() or [])]


def list_roles(
    *,
    account: str,
    user: str,
    private_key_path: str = "",
    private_key_passphrase: str | None = None,
    authenticator: str = "key_pair",
) -> list[str]:
    """Roles granted to ``user``. Metadata only; no compute warehouse.

    Connects as the user's default role. ``SHOW GRANTS TO USER`` is the
    roles they can assume, not every role visible in the account.
    """
    user = _require_ident(user, "user")
    ctx = None
    cur = None
    try:
        ctx = _catalog_connect(
            account=account,
            user=user,
            private_key_path=private_key_path,
            private_key_passphrase=private_key_passphrase,
            authenticator=authenticator,
        )
        cur = ctx.cursor()
        cur.execute(f"SHOW GRANTS TO USER {_quote_ident(user)}")
        names: set[str] = set()
        for row in _fetch_maps(cur):
            name = _row_get(row, "role", "name")
            if name:
                names.add(str(name))
    except (AdapterError, ImportError, ValueError):
        raise
    except Exception as exc:
        raise AdapterError(str(exc) or "could not list roles") from exc
    finally:
        if cur is not None:
            cur.close()
        if ctx is not None:
            ctx.close()
    return [_offer_ident(n) for n in sorted(names, key=_name_order)]


def list_warehouses(
    *,
    account: str,
    user: str,
    private_key_path: str = "",
    role: str | None = None,
    private_key_passphrase: str | None = None,
    authenticator: str = "key_pair",
) -> dict[str, Any]:
    """Compute warehouses the current role can see. No warehouse needed to list."""
    ctx = None
    cur = None
    try:
        ctx = _catalog_connect(
            account=account,
            user=user,
            role=role,
            private_key_path=private_key_path,
            private_key_passphrase=private_key_passphrase,
            authenticator=authenticator,
        )
        cur = ctx.cursor()
        cur.execute("SHOW WAREHOUSES")
        names: list[str] = []
        default: str | None = None
        for row in _fetch_maps(cur):
            name = _row_get(row, "name")
            if not name:
                continue
            text = str(name)
            names.append(text)
            if _flag_yes(_row_get(row, "is_default")):
                default = _offer_ident(text)
    except (AdapterError, ImportError, ValueError):
        raise
    except Exception as exc:
        raise AdapterError(str(exc) or "could not list warehouses") from exc
    finally:
        if cur is not None:
            cur.close()
        if ctx is not None:
            ctx.close()
    names = [_offer_ident(n) for n in sorted(names, key=_name_order)]
    return {"warehouses": names, "default": default}


def list_databases(
    *,
    account: str,
    user: str,
    warehouse: str = "",
    private_key_path: str,
    role: str | None = None,
    private_key_passphrase: str | None = None,
    authenticator: str = "key_pair",
) -> list[dict[str, str]]:
    """Database names. Uses SHOW DATABASES."""
    ctx = None
    cur = None
    try:
        ctx = _catalog_connect(
            account=account,
            user=user,
            warehouse=warehouse,
            private_key_path=private_key_path,
            role=role,
            private_key_passphrase=private_key_passphrase,
            authenticator=authenticator,
        )
        cur = ctx.cursor()
        cur.execute("SHOW DATABASES")
        names = []
        for row in _fetch_maps(cur):
            name = _row_get(row, "name", "database_name")
            if name:
                names.append(str(name))
    except (AdapterError, ImportError, ValueError):
        raise
    except Exception as exc:
        raise AdapterError(str(exc) or "could not list databases") from exc
    finally:
        if cur is not None:
            cur.close()
        if ctx is not None:
            ctx.close()
    return [{"id": name} for name in sorted(names, key=str.lower)]


def list_schemas(
    *,
    account: str,
    user: str,
    warehouse: str = "",
    database: str,
    private_key_path: str,
    role: str | None = None,
    private_key_passphrase: str | None = None,
    authenticator: str = "key_pair",
) -> list[str]:
    """Schema names in ``database``."""
    database = _require_ident(database, "database")
    ctx = None
    cur = None
    try:
        ctx = _catalog_connect(
            account=account,
            user=user,
            warehouse=warehouse,
            database=database,
            private_key_path=private_key_path,
            role=role,
            private_key_passphrase=private_key_passphrase,
            authenticator=authenticator,
        )
        cur = ctx.cursor()
        cur.execute(f"SHOW SCHEMAS IN DATABASE {_quote_ident(database)}")
        names = []
        for row in _fetch_maps(cur):
            name = _row_get(row, "name", "schema_name")
            if name:
                names.append(str(name))
    except (AdapterError, ImportError, ValueError):
        raise
    except Exception as exc:
        raise AdapterError(str(exc) or "could not list schemas") from exc
    finally:
        if cur is not None:
            cur.close()
        if ctx is not None:
            ctx.close()
    return sorted(names, key=str.lower)


def list_tables(
    *,
    account: str,
    user: str,
    warehouse: str = "",
    database: str,
    schema: str,
    private_key_path: str,
    role: str | None = None,
    private_key_passphrase: str | None = None,
    authenticator: str = "key_pair",
) -> dict[str, Any]:
    """Tables in ``database.schema``."""
    database = _require_ident(database, "database")
    schema = _require_ident(schema, "schema")
    ctx = None
    cur = None
    try:
        ctx = _catalog_connect(
            account=account,
            user=user,
            warehouse=warehouse,
            database=database,
            schema=schema,
            private_key_path=private_key_path,
            role=role,
            private_key_passphrase=private_key_passphrase,
            authenticator=authenticator,
        )
        cur = ctx.cursor()
        cur.execute(
            f"SHOW OBJECTS IN SCHEMA {_quote_ident(database)}.{_quote_ident(schema)}"
        )
        tables = []
        for row in _fetch_maps(cur):
            name = _row_get(row, "name", "table_name")
            if not name:
                continue
            kind = _object_kind(_row_get(row, "kind", "table_type"))
            if kind not in {"table", "view", "materialized_view"}:
                continue
            tables.append({"id": str(name), "kind": kind})
        tables.sort(key=lambda row: str(row["id"]).lower())
    except (AdapterError, ImportError, ValueError):
        raise
    except Exception as exc:
        raise AdapterError(str(exc) or "could not list tables") from exc
    finally:
        if cur is not None:
            cur.close()
        if ctx is not None:
            ctx.close()
    return {"tables": tables}


def list_columns(
    *,
    account: str,
    user: str,
    warehouse: str = "",
    database: str,
    schema: str,
    table: str,
    private_key_path: str,
    role: str | None = None,
    private_key_passphrase: str | None = None,
    authenticator: str = "key_pair",
) -> dict[str, Any]:
    """Column names and types for ``database.schema.table``."""
    database = _require_ident(database, "database")
    schema = _require_ident(schema, "schema")
    table = _require_ident(table, "table")
    ctx = None
    cur = None
    try:
        ctx = _catalog_connect(
            account=account,
            user=user,
            warehouse=warehouse,
            database=database,
            schema=schema,
            private_key_path=private_key_path,
            role=role,
            private_key_passphrase=private_key_passphrase,
            authenticator=authenticator,
        )
        cur = ctx.cursor()
        cur.execute(
            f"DESCRIBE TABLE {_quote_ident(database)}"
            f".{_quote_ident(schema)}.{_quote_ident(table)}"
        )
        columns = []
        for row in _fetch_maps(cur):
            name = _row_get(row, "name", "column_name")
            raw_type = _row_get(row, "type", "data_type") or ""
            if not name:
                continue
            columns.append(
                {
                    "name": str(name),
                    "type": _normalise_type(str(raw_type)),
                }
            )
        relation = {
            "name": table,
            "kind": "table",
            "partition": None,
            "clustering": [],
            "require_partition_filter": False,
            "automatic_clustering": None,
        }
        # SHOW TABLES carries automatic_clustering; SHOW OBJECTS (views too) does not.
        for show in ("TABLES", "OBJECTS"):
            cur.execute(
                f"SHOW {show} LIKE {_sql_like(table)} IN SCHEMA "
                f"{_quote_ident(database)}.{_quote_ident(schema)}"
            )
            row = next(
                (
                    r
                    for r in _fetch_maps(cur)
                    if str(_row_get(r, "name", "table_name") or "") == table
                ),
                None,
            )
            if row is None:
                continue
            relation = _sf_relation(
                name=table,
                kind="table" if show == "TABLES" else _object_kind(
                    _row_get(row, "kind", "table_type")
                ),
                cluster_by=_row_get(row, "cluster_by", "clustering_key"),
                automatic_clustering=_row_get(
                    row, "automatic_clustering", "auto_clustering_on"
                ),
            )
            break
    except (AdapterError, ImportError, ValueError):
        raise
    except Exception as exc:
        raise AdapterError(str(exc) or "could not list columns") from exc
    finally:
        if cur is not None:
            cur.close()
        if ctx is not None:
            ctx.close()
    columns.sort(key=lambda c: str(c.get("name") or "").lower())
    return {"columns": columns, "relation": relation}


def table_stats(
    *,
    account: str,
    user: str,
    warehouse: str = "",
    database: str,
    schema: str,
    table: str,
    private_key_path: str,
    role: str | None = None,
    private_key_passphrase: str | None = None,
    authenticator: str = "key_pair",
) -> dict[str, Any]:
    """Size, row count and comment of one table via ``SHOW TABLES`` — no
    running warehouse needed. Raises ``AdapterError('... does not exist')``
    when absent so ``is_missing_relation`` recognises it."""
    database = _require_ident(database, "database")
    schema = _require_ident(schema, "schema")
    table = _require_ident(table, "table")
    ctx = None
    cur = None
    try:
        ctx = _catalog_connect(
            account=account,
            user=user,
            warehouse=warehouse,
            database=database,
            schema=schema,
            private_key_path=private_key_path,
            role=role,
            private_key_passphrase=private_key_passphrase,
            authenticator=authenticator,
        )
        cur = ctx.cursor()
        cur.execute(
            f"SHOW TABLES LIKE {_sql_like(table)} IN SCHEMA "
            f"{_quote_ident(database)}.{_quote_ident(schema)}"
        )
        rows = [
            row
            for row in _fetch_maps(cur)
            if str(_row_get(row, "name", "table_name") or "").upper() == table.upper()
        ]
    except (AdapterError, ImportError, ValueError):
        raise
    except Exception as exc:
        raise AdapterError(str(exc) or "could not describe table") from exc
    finally:
        if cur is not None:
            cur.close()
        if ctx is not None:
            ctx.close()
    if not rows:
        raise AdapterError(f"Table {database}.{schema}.{table} does not exist")
    row = rows[0]

    def _num(value: Any) -> int | None:
        try:
            return int(value) if value is not None else None
        except (TypeError, ValueError):
            return None

    return {
        "name": table,
        "kind": _object_kind(_row_get(row, "kind", "table_type")),
        "bytes": _num(_row_get(row, "bytes")),
        "rows": _num(_row_get(row, "rows")),
        "description": str(_row_get(row, "comment") or ""),
    }


def _schema_privileges_from_grants(
    rows: list[dict[str, Any]] | tuple, *, role: str
) -> set[str]:
    """Privileges granted to ``role`` or PUBLIC — not every grantee on the schema.

    ``role`` is the stored name: roles that differ only in case are two roles.
    """
    want = (role or "").strip()
    allowed = {want, "PUBLIC"} if want else {"PUBLIC"}
    privileges: set[str] = set()
    for row in rows or []:
        grantee = str(_row_get(row, "grantee_name", "grantee") or "")
        if grantee and grantee not in allowed:
            continue
        priv = str(_row_get(row, "privilege", "privilege_type") or "").upper()
        if priv:
            privileges.add(priv)
    return privileges


class WarehouseNotUsable(AdapterError):
    """The session opened, but not on the chosen warehouse."""


def can_run_statement(
    *,
    account: str,
    user: str,
    warehouse: str = "",
    private_key_path: str = "",
    role: str | None = None,
    private_key_passphrase: str | None = None,
    authenticator: str = "key_pair",
) -> dict[str, str]:
    """Whether this role can run queries on this warehouse. Zero bytes.

    A role without USAGE still connects, with no warehouse bound, so the
    probe reads ``CURRENT_WAREHOUSE()`` back and refuses NULL or another one.
    """
    warehouse = (warehouse or "").strip()
    if not warehouse:
        raise ValueError("warehouse is required")
    ctx = None
    cur = None
    try:
        ctx = _catalog_connect(
            account=account,
            user=user,
            warehouse=warehouse,
            private_key_path=private_key_path,
            role=role,
            private_key_passphrase=private_key_passphrase,
            authenticator=authenticator,
        )
        cur = ctx.cursor()
        cur.execute("ALTER SESSION SET STATEMENT_TIMEOUT_IN_SECONDS = 1")
        cur.execute("SELECT CURRENT_ROLE() AS fc_role, CURRENT_WAREHOUSE() AS fc_wh")
        got = list(_fetch_maps(cur) or [])
    except (AdapterError, ImportError, ValueError):
        raise
    except Exception as exc:
        raise AdapterError(str(exc) or "could not run a statement") from exc
    finally:
        if cur is not None:
            cur.close()
        if ctx is not None:
            ctx.close()
    first = got[0] if got else {}
    current_role = str(_row_get(first, "fc_role", "CURRENT_ROLE()") or role or "")
    current_wh = str(_row_get(first, "fc_wh", "CURRENT_WAREHOUSE()") or "").strip()
    if current_wh != _ident_key(warehouse):
        raise WarehouseNotUsable(
            f"Role {current_role or 'the default role'} has no USAGE on warehouse "
            f"{warehouse}: the session opened with "
            f"{'no current warehouse' if not current_wh else 'warehouse ' + current_wh}."
        )
    return {"role": current_role, "warehouse": current_wh}


def _ident_key(name: str) -> str:
    """The name Snowflake resolves a pick to: quoted kept exact, unquoted upper-cased."""
    text = (name or "").strip()
    if len(text) >= 2 and text[0] == text[-1] == '"':
        return text[1:-1].replace('""', '"')
    return text.upper()


def schema_write_privileges(
    *,
    account: str,
    user: str,
    warehouse: str = "",
    database: str,
    schema: str,
    private_key_path: str,
    role: str | None = None,
    private_key_passphrase: str | None = None,
    authenticator: str = "key_pair",
) -> dict[str, bool]:
    """Whether this role can create tables / materialized views in the schema."""
    database = _require_ident(database, "database")
    schema = _require_ident(schema, "schema")
    ctx = None
    cur = None
    privileges: set[str] = set()
    try:
        ctx = _catalog_connect(
            account=account,
            user=user,
            warehouse=warehouse,
            database=database,
            schema=schema,
            private_key_path=private_key_path,
            role=role,
            private_key_passphrase=private_key_passphrase,
            authenticator=authenticator,
        )
        cur = ctx.cursor()
        session_role = _ident_key(role or "")
        if not session_role:
            cur.execute("SELECT CURRENT_ROLE() AS fc_role")
            got = list(_fetch_maps(cur) or [])
            if got:
                session_role = str(
                    _row_get(got[0], "fc_role", "CURRENT_ROLE()") or ""
                )
        cur.execute(
            f"SHOW GRANTS ON SCHEMA {_quote_ident(database)}.{_quote_ident(schema)}"
        )
        privileges = _schema_privileges_from_grants(
            _fetch_maps(cur), role=session_role
        )
    except (AdapterError, ImportError, ValueError):
        raise
    except Exception as exc:
        raise AdapterError(str(exc) or "could not list schema grants") from exc
    finally:
        if cur is not None:
            cur.close()
        if ctx is not None:
            ctx.close()
    owner = "OWNERSHIP" in privileges
    return {
        "create_table": owner or "CREATE TABLE" in privileges,
        "create_materialized_view": owner
        or "CREATE MATERIALIZED VIEW" in privileges,
    }
