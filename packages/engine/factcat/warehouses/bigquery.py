"""BigQuery execute adapter.

Pushes SQL into the caller's BigQuery project. Auth, project, location, and
the scan cap live on this class, not on ``Adapter``. Official
``google-cloud-bigquery`` client; not the ``bq`` CLI. Extra:
``pip install factcat[bigquery]``.
"""

from __future__ import annotations

import importlib
import os
import re
import subprocess
from dataclasses import dataclass
from typing import Any, ClassVar

from . import (
    CAP_BYTES_PROCESSED,
    CAP_DRY_RUN,
    CAP_SCAN_CAP,
    AdapterError,
    BytesCapError,
    QueryResult,
)

DEFAULT_MAXIMUM_BYTES_BILLED = 10 * 1024**3  # 10 GiB
DEFAULT_TIMEOUT = 600.0

_EXTRA = "pip install factcat[bigquery]"


def adc_quota_project() -> str:
    """Billing/quota project from ADC, or empty if ADC is missing."""
    env = os.environ.get("GOOGLE_CLOUD_PROJECT", "").strip()
    try:
        google_auth = importlib.import_module("google.auth")
        creds, project = google_auth.default()
    except Exception:
        return env
    quota = getattr(creds, "quota_project_id", None)
    return (quota or project or env or "").strip()


def _cli_project_value(stdout: str) -> str:
    lines = [ln.strip() for ln in (stdout or "").splitlines() if ln.strip()]
    for line in reversed(lines):
        lowered = line.lower()
        if lowered in {"(unset)", "none"}:
            return ""
        if lowered.startswith("warning:") or lowered.startswith("your active"):
            continue
        return line
    return ""


def gcloud_config_project() -> str:
    """Active gcloud CLI project, or empty if gcloud is missing or unset.

    User ADC often has no ``quota_project_id``. ``gcloud config set project``
    is a separate store from application-default credentials. Identity chrome
    for Setup, not SQL generation, and not a live warehouse job.
    """
    env = os.environ.get("CLOUDSDK_CORE_PROJECT", "").strip()
    if env:
        return env
    kwargs: dict[str, Any] = {
        "capture_output": True,
        "text": True,
        "timeout": 5,
        "check": False,
    }
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        completed = subprocess.run(
            ["gcloud", "--quiet", "config", "get-value", "core/project"],
            **kwargs,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    if completed.returncode != 0:
        return ""
    return _cli_project_value(completed.stdout)


def _load_google() -> tuple[Any, Any]:
    try:
        bigquery = importlib.import_module("google.cloud.bigquery")
        service_account = importlib.import_module("google.oauth2.service_account")
    except ImportError as exc:
        raise ImportError(
            "BigQuery execute adapter requires google-cloud-bigquery. "
            f"Install it with: {_EXTRA}"
        ) from exc
    return bigquery, service_account


def _require_sql(sql: str) -> str:
    if not isinstance(sql, str) or not sql.strip():
        raise ValueError("sql must be a non-empty string")
    return sql


def _looks_like_bytes_cap(message: str) -> bool:
    lowered = message.lower()
    return (
        "bytes billed" in lowered
        or "maximumbytesbilled" in lowered
        or "bytesbilledlimitexceeded" in lowered
    )


# BigQuery states both figures when it rejects a job on the cap:
#   "Query exceeded limit for bytes billed: 10737418240. 39277559808 or higher
#    required.; reason: bytesBilledLimitExceeded"
# Sniffing that only to pick the error class and dropping the numbers leaves the
# app showing a raw 500 for a condition it fully understands.
_BYTES_CAP_LIMIT = re.compile(r"bytes billed:\s*(\d+)", re.IGNORECASE)
_BYTES_CAP_REQUIRED = re.compile(r"(\d+)\s+or higher required", re.IGNORECASE)


def _bytes_cap_figures(message: str) -> tuple[int | None, int | None]:
    """``(required, limit)`` from a cap rejection. Either may be None.

    ``required`` is BigQuery's *bytes billed* figure, not
    ``total_bytes_processed``: billing rounds up (10 MB minimum per table), so
    it can exceed the dry-run estimate for the same SQL. It is still the number
    to show someone deciding whether to override, which is why it rides
    ``BytesCapError.bytes_processed`` rather than a fourth field.
    """
    required = _BYTES_CAP_REQUIRED.search(message)
    limit = _BYTES_CAP_LIMIT.search(message)
    return (
        int(required.group(1)) if required else None,
        int(limit.group(1)) if limit else None,
    )


def _looks_like_adc(exc: BaseException, message: str) -> bool:
    if type(exc).__name__ == "DefaultCredentialsError":
        return True
    lowered = message.lower()
    return (
        "could not automatically determine credentials" in lowered
        or "application default credentials" in lowered
    )


def _wrap_google_error(
    exc: BaseException,
    *,
    maximum_bytes_billed: int | None,
    timeout: float,
) -> AdapterError:
    message = str(exc)
    if _looks_like_bytes_cap(message):
        required, limit = _bytes_cap_figures(message)
        return BytesCapError(
            message,
            bytes_processed=required,
            maximum_bytes_billed=limit if limit is not None else maximum_bytes_billed,
        )
    if _looks_like_adc(exc, message):
        return AdapterError(
            "BigQuery credentials not found. Run "
            "`gcloud auth application-default login` "
            "or pass a service-account JSON path as credentials.",
            no_login=True,
        )
    name = type(exc).__name__
    if name in {"TimeoutError", "FuturesTimeoutError"} or "timed out" in message.lower():
        return AdapterError(f"BigQuery job timed out after {timeout}s")
    return AdapterError(message, not_found=name == "NotFound" or "not found:" in message.lower())


@dataclass(frozen=True)
class BigQueryAdapter:
    """Run SQL in the caller's BigQuery project.

    ``project`` and ``location`` are required so we never guess ADC quota
    project or BigQuery's US default. ``credentials`` is ADC when omitted, a
    JSON key path when a string, or a google credentials object otherwise.
    ``maximum_bytes_billed=None`` is unlimited.
    """

    project: str
    location: str
    credentials: object | None = None
    maximum_bytes_billed: int | None = DEFAULT_MAXIMUM_BYTES_BILLED
    timeout: float = DEFAULT_TIMEOUT
    dialect: ClassVar[str] = "bigquery"
    capabilities: ClassVar[frozenset[str]] = frozenset(
        {CAP_DRY_RUN, CAP_BYTES_PROCESSED, CAP_SCAN_CAP}
    )

    @classmethod
    def driver_available(cls) -> bool:
        try:
            _load_google()
        except ImportError:
            return False
        return True

    def __post_init__(self) -> None:
        if not isinstance(self.project, str) or not self.project.strip():
            raise ValueError("project is required")
        if not isinstance(self.location, str) or not self.location.strip():
            raise ValueError("location is required")
        if self.timeout <= 0:
            raise ValueError("timeout must be positive")
        if self.maximum_bytes_billed is not None:
            if type(self.maximum_bytes_billed) is not int:
                raise TypeError("maximum_bytes_billed must be int or None")
            if self.maximum_bytes_billed < 0:
                raise ValueError("maximum_bytes_billed must be >= 0")

    def run(self, sql: str, *, dry_run: bool = False) -> QueryResult:
        sql = _require_sql(sql)
        bigquery, service_account = _load_google()
        job_config = bigquery.QueryJobConfig()
        if self.maximum_bytes_billed is not None:
            job_config.maximum_bytes_billed = self.maximum_bytes_billed
        job_config.job_timeout_ms = int(self.timeout * 1000)
        if dry_run:
            job_config.dry_run = True
            job_config.use_query_cache = False
        try:
            client = bigquery.Client(
                project=self.project,
                credentials=self._credentials(service_account),
            )
            job = client.query(
                sql,
                job_config=job_config,
                location=self.location,
                timeout=self.timeout,
            )
            processed = _optional_int(getattr(job, "total_bytes_processed", None))
            billed = _optional_int(getattr(job, "total_bytes_billed", None))
            job_id = getattr(job, "job_id", None)
            if dry_run:
                if (
                    self.maximum_bytes_billed is not None
                    and processed is not None
                    and processed > self.maximum_bytes_billed
                ):
                    raise BytesCapError(
                        f"query would process {processed} bytes, "
                        f"cap is {self.maximum_bytes_billed}",
                        bytes_processed=processed,
                        maximum_bytes_billed=self.maximum_bytes_billed,
                    )
                return QueryResult(
                    rows=[],
                    bytes_processed=processed,
                    bytes_billed=billed,
                    job_id=job_id,
                )
            result = job.result(timeout=self.timeout)
            rows = [dict(row) for row in result]
            processed = _optional_int(getattr(job, "total_bytes_processed", processed))
            billed = _optional_int(getattr(job, "total_bytes_billed", billed))
        except (AdapterError, ImportError):
            raise
        except Exception as exc:
            raise _wrap_google_error(
                exc,
                maximum_bytes_billed=self.maximum_bytes_billed,
                timeout=self.timeout,
            ) from exc
        return QueryResult(
            rows=rows,
            bytes_processed=processed,
            bytes_billed=billed,
            job_id=job_id,
        )

    def _credentials(self, service_account: Any) -> Any:
        return _resolve_credentials(self.credentials, service_account)


def _resolve_credentials(credentials: object | None, service_account: Any) -> Any:
    if credentials is None:
        return None
    if isinstance(credentials, str):
        try:
            return service_account.Credentials.from_service_account_file(credentials)
        except FileNotFoundError as exc:
            raise AdapterError(
                f"service-account JSON not found: {credentials}"
            ) from exc
        except Exception as exc:
            raise AdapterError(
                f"could not load service-account JSON at {credentials}"
            ) from exc
    return credentials


def _make_client(project: str, credentials: object | None = None) -> Any:
    project = (project or "").strip()
    if not project:
        raise ValueError("project is required")
    bigquery, service_account = _load_google()
    return bigquery.Client(
        project=project,
        credentials=_resolve_credentials(credentials, service_account),
    )


def list_datasets(
    *, project: str, credentials: object | None = None
) -> list[dict[str, str]]:
    """Dataset ids in ``project``. Metadata API — no query bytes."""
    try:
        client = _make_client(project, credentials)
        ids = [item.dataset_id for item in client.list_datasets()]
    except (ValueError, AdapterError, ImportError):
        raise
    except Exception as exc:
        raise _wrap_google_error(
            exc, maximum_bytes_billed=None, timeout=DEFAULT_TIMEOUT
        ) from exc
    return [{"id": name} for name in sorted(ids)]


def _object_kind(raw: object) -> str:
    text = str(raw or "TABLE").strip().upper().replace(" ", "_")
    if text == "VIEW":
        return "view"
    if text == "MATERIALIZED_VIEW":
        return "materialized_view"
    if text in {"EXTERNAL", "EXTERNAL_TABLE"}:
        return "external"
    return "table"


def relation_from_table(tbl: Any, *, name: str = "") -> dict[str, Any]:
    """Partition / clustering / kind from a ``get_table`` object."""
    kind = _object_kind(getattr(tbl, "table_type", None))
    partition = None
    tp = getattr(tbl, "time_partitioning", None)
    rp = getattr(tbl, "range_partitioning", None)
    if tp is not None:
        field = getattr(tp, "field", None) or None
        ptype = getattr(tp, "type_", None) or getattr(tp, "type", None)
        partition = {
            "field": field,
            "type": str(ptype or "DAY").upper(),
            "ingestion": not bool(field),
        }
    elif rp is not None:
        partition = {
            "field": getattr(rp, "field", None),
            "type": "RANGE",
            "ingestion": False,
        }
    clustering = [
        str(col) for col in (getattr(tbl, "clustering_fields", None) or []) if col
    ]
    ident = name or getattr(tbl, "table_id", None) or ""
    return {
        "name": ident,
        "kind": kind,
        "partition": partition,
        "clustering": clustering,
        "require_partition_filter": bool(
            getattr(tbl, "require_partition_filter", False)
        ),
    }


def list_tables(
    *, project: str, dataset: str, credentials: object | None = None
) -> dict[str, Any]:
    """Tables in ``project.dataset``, plus the dataset location."""
    dataset = (dataset or "").strip()
    if not dataset:
        raise ValueError("dataset is required")
    try:
        client = _make_client(project, credentials)
        ds = client.get_dataset(dataset)
        tables = []
        for item in client.list_tables(ds):
            ident = item.table_id
            tables.append(
                {"id": ident, "kind": _object_kind(getattr(item, "table_type", None))}
            )
        tables.sort(key=lambda row: str(row["id"]).lower())
        location = getattr(ds, "location", None) or ""
    except (ValueError, AdapterError, ImportError):
        raise
    except Exception as exc:
        raise _wrap_google_error(
            exc, maximum_bytes_billed=None, timeout=DEFAULT_TIMEOUT
        ) from exc
    return {"location": location, "tables": tables}


def list_columns(
    *,
    project: str,
    dataset: str,
    table: str,
    credentials: object | None = None,
) -> dict[str, Any]:
    """Column names and types for ``project.dataset.table``."""
    dataset = (dataset or "").strip()
    table = (table or "").strip()
    if not dataset:
        raise ValueError("dataset is required")
    if not table:
        raise ValueError("table is required")
    try:
        client = _make_client(project, credentials)
        tbl = client.get_table(f"{project}.{dataset}.{table}")
        columns = [
            {"name": field.name, "type": getattr(field, "field_type", "")}
            for field in (tbl.schema or [])
        ]
        location = getattr(tbl, "location", None) or ""
        relation = relation_from_table(tbl, name=table)
    except (ValueError, AdapterError, ImportError):
        raise
    except Exception as exc:
        raise _wrap_google_error(
            exc, maximum_bytes_billed=None, timeout=DEFAULT_TIMEOUT
        ) from exc
    return {"location": location, "columns": columns, "relation": relation}


def dry_run_scan(
    *,
    project: str,
    location: str,
    sql: str,
    credentials: object | None = None,
) -> dict[str, Any]:
    """Bytes a query would scan, plus referenced tables. No rows."""
    sql = _require_sql(sql)
    try:
        client = _make_client(project, credentials)
        bigquery, _service_account = _load_google()
        job_config = bigquery.QueryJobConfig()
        job_config.dry_run = True
        job_config.use_query_cache = False
        job = client.query(sql, job_config=job_config, location=location)
        refs = []
        for item in getattr(job, "referenced_tables", None) or []:
            proj = getattr(item, "project", None) or project
            ds = getattr(item, "dataset_id", None) or ""
            name = getattr(item, "table_id", None) or ""
            if ds and name:
                refs.append(f"{proj}.{ds}.{name}")
        processed = _optional_int(getattr(job, "total_bytes_processed", None))
    except (ValueError, AdapterError, ImportError):
        raise
    except Exception as exc:
        raise _wrap_google_error(
            exc, maximum_bytes_billed=None, timeout=DEFAULT_TIMEOUT
        ) from exc
    return {"bytes_processed": processed, "referenced_tables": refs}


def partition_avg_bytes(
    *,
    project: str,
    dataset: str,
    table: str,
    location: str,
    credentials: object | None = None,
    billing_project: str | None = None,
) -> int | None:
    """Average logical bytes per partition. Metadata query, not a catalog list.

    ``project`` qualifies the table (where the data lives); the job is billed
    to ``billing_project`` when given, else to ``project``. They differ when
    the data project grants read but no ``bigquery.jobs.create``.
    """
    dataset = (dataset or "").strip()
    table = (table or "").strip()
    if not dataset or not table:
        raise ValueError("dataset and table are required")
    if not re.fullmatch(r"[A-Za-z0-9_]+", dataset):
        raise ValueError("dataset must be an identifier")
    if not re.fullmatch(r"[A-Za-z0-9_]+", table):
        raise ValueError("table must be an identifier")
    sql = (
        f"SELECT AVG(total_logical_bytes) AS fc_avg "
        f"FROM `{project}.{dataset}.INFORMATION_SCHEMA.PARTITIONS` "
        f"WHERE table_name = '{table}'"
    )
    try:
        client = _make_client((billing_project or "").strip() or project, credentials)
        bigquery, _service_account = _load_google()
        job_config = bigquery.QueryJobConfig()
        job_config.use_query_cache = False
        job = client.query(sql, job_config=job_config, location=location)
        rows = list(job.result(timeout=DEFAULT_TIMEOUT) or [])
    except (ValueError, AdapterError, ImportError):
        raise
    except Exception as exc:
        raise _wrap_google_error(
            exc, maximum_bytes_billed=None, timeout=DEFAULT_TIMEOUT
        ) from exc
    if not rows:
        return None
    row = rows[0]
    if isinstance(row, dict):
        raw = row.get("fc_avg")
    else:
        raw = row[0] if len(row) else None
    if raw is None:
        return None
    return int(raw)


def test_dataset_iam(
    *,
    project: str,
    dataset: str,
    credentials: object | None = None,
    permissions: list[str] | None = None,
) -> list[str]:
    """Permissions this identity has on ``dataset``. Metadata API — no query job."""
    dataset = (dataset or "").strip()
    if not dataset:
        raise ValueError("dataset is required")
    wanted = permissions or [
        "bigquery.tables.create",
        "bigquery.tables.update",
        "bigquery.tables.get",
    ]
    try:
        client = _make_client(project, credentials)
        ds = client.get_dataset(dataset)
        path = getattr(ds, "path", None) or f"/projects/{project}/datasets/{dataset}"
        conn = getattr(client, "_connection", None)
        if conn is None:
            raise AdapterError("could not check dataset permissions")
        payload = conn.api_request(
            method="POST",
            path=f"{path}:testIamPermissions",
            data={"permissions": wanted},
        )
        granted = list(payload.get("permissions") or [])
    except (ValueError, AdapterError, ImportError):
        raise
    except Exception as exc:
        raise _wrap_google_error(
            exc, maximum_bytes_billed=None, timeout=DEFAULT_TIMEOUT
        ) from exc
    return granted


JOBS_CREATE = "bigquery.jobs.create"
_RESOURCE_MANAGER = "https://cloudresourcemanager.googleapis.com/v1/projects"


def test_project_iam(
    *,
    project: str,
    credentials: object | None = None,
    permissions: list[str] | None = None,
) -> list[str]:
    """Permissions this identity has on ``project``. IAM API, no query job.

    The project-scoped sibling of ``test_dataset_iam``: ``bigquery.jobs.create``
    is a project permission, so a dataset check cannot see it. Uses the
    client's own authorised session against Resource Manager's
    ``testIamPermissions``, which needs no permission of its own.
    """
    project = (project or "").strip()
    if not project:
        raise ValueError("project is required")
    wanted = permissions or [JOBS_CREATE]
    try:
        client = _make_client(project, credentials)
        # The client keeps its authorised session private; if a release drops it,
        # this raises and the caller falls back to a dry run.
        http = getattr(client, "_http", None)
        if http is None:
            raise AdapterError("could not check project permissions")
        resp = http.post(
            f"{_RESOURCE_MANAGER}/{project}:testIamPermissions",
            json={"permissions": wanted},
            timeout=DEFAULT_TIMEOUT,
        )
        status = getattr(resp, "status_code", 200)
        if status != 200:
            detail = ""
            try:
                detail = str((resp.json().get("error") or {}).get("message") or "")
            except Exception:
                detail = str(getattr(resp, "text", "") or "")[:200]
            raise AdapterError(
                f"could not check permissions on {project} (HTTP {status}): {detail}".rstrip(": ")
            )
        granted = list(resp.json().get("permissions") or [])
    except (ValueError, AdapterError, ImportError):
        raise
    except Exception as exc:
        raise _wrap_google_error(
            exc, maximum_bytes_billed=None, timeout=DEFAULT_TIMEOUT
        ) from exc
    return granted


def get_table_relation(
    *,
    project: str,
    dataset: str,
    table: str,
    credentials: object | None = None,
) -> dict[str, Any]:
    dataset = (dataset or "").strip()
    table = (table or "").strip()
    if not dataset or not table:
        raise ValueError("dataset and table are required")
    try:
        client = _make_client(project, credentials)
        tbl = client.get_table(f"{project}.{dataset}.{table}")
        return relation_from_table(tbl, name=table)
    except (ValueError, AdapterError, ImportError):
        raise
    except Exception as exc:
        raise _wrap_google_error(
            exc, maximum_bytes_billed=None, timeout=DEFAULT_TIMEOUT
        ) from exc


def table_stats(
    *,
    project: str,
    dataset: str,
    table: str,
    credentials: object | None = None,
) -> dict[str, Any]:
    """Size, row count and description of one table. Metadata API — no
    query job, no bytes billed. A missing table raises through
    ``_wrap_google_error`` so ``is_missing_relation`` recognises it."""
    dataset = (dataset or "").strip()
    table = (table or "").strip()
    if not dataset or not table:
        raise ValueError("dataset and table are required")
    try:
        client = _make_client(project, credentials)
        tbl = client.get_table(f"{project}.{dataset}.{table}")
    except (ValueError, AdapterError, ImportError):
        raise
    except Exception as exc:
        raise _wrap_google_error(
            exc, maximum_bytes_billed=None, timeout=DEFAULT_TIMEOUT
        ) from exc
    return {
        "name": table,
        "kind": _object_kind(getattr(tbl, "table_type", None)),
        "bytes": _optional_int(getattr(tbl, "num_bytes", None)),
        "rows": _optional_int(getattr(tbl, "num_rows", None)),
        "description": getattr(tbl, "description", None) or "",
    }


def _optional_int(value: Any) -> int | None:
    if value is None:
        return None
    return int(value)
