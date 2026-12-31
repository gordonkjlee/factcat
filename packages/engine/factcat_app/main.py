"""FastAPI UI: the Events, Funnel and Retention reports on the caller's warehouse."""

from __future__ import annotations

import logging
import re
from contextlib import asynccontextmanager
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

import markdown
from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from factcat.dialects import supports_json_value
from factcat.warehouses import (
    is_missing_relation,
    ADAPTERS,
    CAP_DRY_RUN,
    AdapterError,
    BytesCapError,
    capabilities,
    connect,
    extra_installed,
    extras_status,
)

from .catalog import (
    bootstrap_project,
    catalog_steps_by_kind,
    fresh_catalog_lists,
    columns_from_form,
    datasets_from_form,
    roles_from_form,
    schemas_from_form,
    table_steps,
    tables_from_form,
    type_sets,
    warehouses_from_form,
)
from .layout import (
    RELATION_SHAPE,
    assemble_layout,
    job_access_from_form,
    job_access_key,
    write_access_from_form,
)
from .extras import extra_commands, install_command, run_install
from .config import (
    FUNNEL_KEYS,
    EVENTS_LAYOUT_KEYS,
    FUNNEL_LAYOUT_KEYS,
    LAYOUT_PREFIX,
    LAYOUT_SAVE_URL,
    RETENTION_LAYOUT_KEYS,
    RETENTION_KEYS,
    RETENTION_SCOPE,
    REPORT_KEYS,
    TITLE_KEYS,
    WriteRefused,
    config_path,
    entity_words,
    load,
    mapping_ready,
    merged_with,
    save,
    warehouse_kind,
    with_article,
)
from .build import BUILD_ID, build_info
from .filters import filter_ui
from .sql_display import apply_sql_keyword_case, sql_chrome, sql_plain
from . import managed as managed_mod
from . import prefs as prefs_mod
from . import reports as reports_mod
from . import saves
from .query import (
    ACTIVE_GRAIN_REASON,
    ACTIVE_GRAIN_SNAP_NOTE,
    COMPARE_NAMES,
    FUNNEL_COPY,
    REPORTING_TIMEZONES,
    RETENTION_COPY,
    active_caption,
    annotate_incomplete,
    catalog_event_values,
    catalog_lookback_days,
    chart_footnotes,
    chart_subtitle,
    collapse_active_rows,
    cut_periods,
    compare_mode,
    compare_options,
    compare_sentence,
    connection_from_form,
    event_values_sql,
    ensure_epoch,
    events_sql_from_form,
    fill_periods,
    _now_in_zone,
    form_kind,
    funnel_provisional,
    funnel_range_days,
    funnel_rows,
    funnel_sql_from_form,
    infer_epoch_from_form,
    job_bytes_cap,
    pair_compare,
    query_row_limit,
    retention_caption,
    retention_ensure_epoch,
    retention_entities,
    retention_entities_word,
    retention_grouping,
    retention_period_days,
    retention_range_days,
    retention_rows,
    retention_source_form,
    retention_sql_from_form,
    series_labels,
    series_names,
    split_compare_rows,
    stored_event_name_cache,
    top_n_cut,
    volume_cards,
    volume_note,
    volume_rows,
    volume_spec_from_form,
    volume_sql_from_form,
    volume_unusual,
    _bool,
    _week_start,
)

APP_DIR = Path(__file__).resolve().parent
logger = logging.getLogger("factcat")


def configure_logging() -> None:
    """One rotating file beside the loaded mapping; nothing on the console,
    which uvicorn owns. Idempotent so a second startup in one process (tests,
    reload) does not double every line."""
    path = config_path().with_name("factcat.log").resolve()
    for handler in logger.handlers:
        if isinstance(handler, RotatingFileHandler) and Path(handler.baseFilename).resolve() == path:
            return
    handler = RotatingFileHandler(
        path, maxBytes=1_000_000, backupCount=3, encoding="utf-8"
    )
    handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    )
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)


@asynccontextmanager
async def _lifespan(application: FastAPI):
    # The mapping path is read here, not at import: FACTCAT_CONFIG may be set
    # after the module loads, and the log belongs beside whichever file wins.
    configure_logging()
    yield


def _install_no_store(application: FastAPI) -> None:
    """HTML is rendered per request and must never be cached: a stale tab
    showing last week's template is the recurring local-app failure."""

    @application.middleware("http")
    async def no_store_html(request: Request, call_next):
        request.state.saves = saves.mark()
        request.state.ended = saves.ended()
        with saves.arriving(request.url.path):
            response = await call_next(request)
        if str(response.headers.get("content-type", "")).startswith("text/html"):
            response.headers["Cache-Control"] = "no-store"
        return response
STATIC_DIR = APP_DIR / "static"
DOCS_DIR = APP_DIR / "guides"
SETUP_DOCS = {kind: DOCS_DIR / f"setup-{kind}.md" for kind in ADAPTERS}
templates = Jinja2Templates(directory=str(APP_DIR / "templates"))
# Every page carries the build, and no route can forget it: Preferences did,
# so its staleness check silently never ran. A global, not a per-route key.
templates.env.globals["build_id"] = BUILD_ID
templates.env.filters["sql_chrome"] = sql_chrome
templates.env.filters["sql_plain"] = sql_plain


def setup_docs_html(kind: str = "bigquery") -> str:
    """Packaged markdown for the Setup guide pane. Not fetched from GitHub."""
    path = SETUP_DOCS.get(kind, SETUP_DOCS["bigquery"])
    text = path.read_text(encoding="utf-8")
    return markdown.markdown(text, extensions=["fenced_code", "nl2br", "tables"])

app = FastAPI(title="Factcat", lifespan=_lifespan)
_install_no_store(app)


def _write_fail(exc: BaseException, what: str = "write failed") -> JSONResponse:
    """A file the app keeps was not written: the log has the cause, the
    answer the sentence naming the file."""
    logger.error("%s: %s", what, exc, exc_info=exc)
    return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)


@app.exception_handler(WriteRefused)
async def _write_refused(request: Request, exc: WriteRefused) -> JSONResponse:
    # Every route that writes the mapping or the preferences answers alike.
    return _write_fail(exc)


@app.get("/favicon.ico")
def favicon() -> FileResponse:
    return FileResponse(STATIC_DIR / "logo.png", media_type="image/png")


def _page(request: Request, template: str, screen: str, cfg: dict) -> HTMLResponse:
    kind = warehouse_kind(cfg)
    types = type_sets(kind)
    user = prefs_mod.load()
    return templates.TemplateResponse(
        request,
        template,
        {
            "config": cfg,
            "prefs": user,
            "screen": screen,
            "entity_types": sorted(types["entity"]),
            "time_types": sorted(types["event_time"]),
            "event_name_types": sorted(types["event_column"]),
            "property_of_types": sorted(types["of"] - types["json"]),
            "distinct_of_types": sorted(types["of_distinct"] - types["json"]),
            "json_types": sorted(types["json"]),
            "capabilities": sorted(capabilities(kind)),
            "supports_json_value": supports_json_value(kind),
            "type_sets": {
                name: {role: sorted(vals) for role, vals in type_sets(name).items()}
                for name in ADAPTERS
            },
            "filter_ui": filter_ui(user),
            "active_copy": {
                "grain_reason": ACTIVE_GRAIN_REASON,
                "grain_snap": ACTIVE_GRAIN_SNAP_NOTE,
            },
            "compare_names": COMPARE_NAMES,
            "mapping_ready": mapping_ready(cfg),
            "reporting_timezones": REPORTING_TIMEZONES,
            "table_steps": table_steps(kind),
            "retention_scope": RETENTION_SCOPE,
            "report": reports_mod.state(screen, cfg, user=user),
            "title_key": TITLE_KEYS[screen],
            "layout_prefix": LAYOUT_PREFIX[screen],
            "layout_save_url": LAYOUT_SAVE_URL[screen],
            "late": saves.late(request.state.ended, screen),  # last: after all that reads the file
        },
    )


@app.get("/")
def index(request: Request):
    cfg = load()
    if not mapping_ready(cfg):
        return RedirectResponse("/setup?events=1", status_code=303)
    return _page(request, "index.html", "events", cfg)


@app.get("/events")
def events(request: Request) -> HTMLResponse:
    """Events report. Always the chart page — unlike ``/``, which sends a
    first run to Setup. Mapping can still be incomplete; Run says so.
    """
    return _page(request, "index.html", "events", load())


@app.get("/funnel")
def funnel(request: Request) -> HTMLResponse:
    """Funnel report on Setup's table, entity and timestamp."""
    return _page(request, "funnel.html", "funnel", load())


@app.get("/retention")
def retention(request: Request) -> HTMLResponse:
    """Retention report on Setup's table, or another table this screen picks."""
    return _page(request, "retention.html", "retention", load())


@app.get("/reports", response_class=HTMLResponse)
def reports(request: Request) -> HTMLResponse:
    """Every saved report. Opening one never runs a query."""
    cfg = load()
    user = prefs_mod.load()
    return templates.TemplateResponse(
        request,
        "reports.html",
        {
            "config": cfg,
            "prefs": user,
            "screen": "reports",
            "mapping_ready": mapping_ready(cfg),
            "listing": reports_mod.listing(cfg, user),
            "kind_labels": reports_mod.KIND_LABELS,
            "late": saves.late(request.state.ended, *REPORT_KEYS),
        },
    )


@app.get("/setup", response_class=HTMLResponse)
def setup(request: Request) -> HTMLResponse:
    cfg = load()
    kind = warehouse_kind(cfg)
    if kind == "bigquery" and not cfg.get("project"):
        cfg["project"] = bootstrap_project()
    types = type_sets(kind)
    cfg["catalog_lists"] = fresh_catalog_lists(cfg.get("catalog_lists") or {})
    return templates.TemplateResponse(
        request,
        "setup.html",
        {
            "config": cfg,
            "prefs": prefs_mod.load(),
            "screen": "setup",
            "relation_shape": RELATION_SHAPE,
            "entity_types": sorted(types["entity"]),
            "time_types": sorted(types["event_time"]),
            "event_name_types": sorted(types["event_column"]),
            "setup_docs": setup_docs_html(kind),
            "setup_docs_by_kind": {
                name: setup_docs_html(name) for name in ADAPTERS
            },
            "reporting_timezones": REPORTING_TIMEZONES,
            "capabilities": sorted(capabilities(kind)),
            "capabilities_by_kind": {
                name: sorted(capabilities(name)) for name in ADAPTERS
            },
            "type_sets": {
                name: {role: sorted(vals) for role, vals in type_sets(name).items()}
                for name in ADAPTERS
            },
            "extras": extras_status(),
            "extra_commands": extra_commands(),
            "catalog_steps_by_kind": catalog_steps_by_kind(),
            "mapping_ready": mapping_ready(cfg),
        },
    )


# The adapter's own wording is for a library caller; on screen the way past it is a Setup control.
NO_LOGIN = (
    "Factcat cannot find your Google login. Run `gcloud auth application-default login`, "
    "or use “Sign in with a key file instead” at the bottom of Setup."
)


def _catalog_error(exc: Exception, form: dict | None = None) -> JSONResponse:
    if isinstance(exc, AdapterError):
        logger.exception("catalog call failed")
    error = NO_LOGIN if getattr(exc, "no_login", False) else str(exc)
    payload = {"ok": False, "error": error}
    if isinstance(exc, ImportError) and form is not None:
        kind = form_kind(form)
        if kind in ADAPTERS and not extra_installed(kind):
            payload["missing_extra"] = kind
            payload["command"] = install_command(kind)
    return JSONResponse(payload, status_code=400)


@app.get("/api/build")
async def api_build() -> JSONResponse:
    """What this process is serving. The page compares it with its own copy
    so a tab left open across a restart says so instead of quietly showing
    yesterday's code."""
    return JSONResponse(build_info())


@app.post("/api/roles")
async def api_roles(request: Request) -> JSONResponse:
    form = await request.json()
    try:
        roles = await run_in_threadpool(roles_from_form, form)
    except (ValueError, AdapterError, LookupError, ImportError) as exc:
        return _catalog_error(exc, form)
    return JSONResponse({"ok": True, "roles": roles})


@app.post("/api/warehouses")
async def api_warehouses(request: Request) -> JSONResponse:
    form = await request.json()
    try:
        payload = await run_in_threadpool(warehouses_from_form, form)
    except (ValueError, AdapterError, LookupError, ImportError) as exc:
        return _catalog_error(exc, form)
    return JSONResponse({"ok": True, **payload})


@app.post("/api/datasets")
async def api_datasets(request: Request) -> JSONResponse:
    form = await request.json()
    try:
        datasets = await run_in_threadpool(datasets_from_form, form)
    except (ValueError, AdapterError, LookupError, ImportError) as exc:
        return _catalog_error(exc, form)
    return JSONResponse({"ok": True, "datasets": datasets})


@app.post("/api/schemas")
async def api_schemas(request: Request) -> JSONResponse:
    form = await request.json()
    try:
        schemas = await run_in_threadpool(schemas_from_form, form)
    except (ValueError, AdapterError, LookupError, ImportError) as exc:
        return _catalog_error(exc, form)
    return JSONResponse({"ok": True, "schemas": schemas})


@app.post("/api/tables")
async def api_tables(request: Request) -> JSONResponse:
    form = await request.json()
    try:
        payload = await run_in_threadpool(tables_from_form, form)
    except (ValueError, AdapterError, LookupError, ImportError) as exc:
        return _catalog_error(exc, form)
    return JSONResponse({"ok": True, **payload})


@app.post("/api/columns")
async def api_columns(request: Request) -> JSONResponse:
    form = await request.json()
    try:
        payload = await run_in_threadpool(columns_from_form, form)
    except (ValueError, AdapterError, LookupError, ImportError) as exc:
        return _catalog_error(exc, form)
    if not _other_table(form):
        save({"columns": payload.get("columns") or []})
    return JSONResponse({"ok": True, **payload})


def _other_table(form: dict[str, Any]) -> bool:
    """A catalog call about a table a report reads instead of Setup's: its
    answer belongs to that report's own saved form, not to Setup's mapping."""
    return str(form.get("scope") or "").strip().lower() == RETENTION_SCOPE


def _layout_force(form: dict[str, Any]) -> bool:
    raw = form.get("force")
    if raw is True or raw == 1:
        return True
    return str(raw or "").strip().lower() in {"1", "true", "yes", "on"}


def _want_layout_avg(form: dict[str, Any]) -> bool:
    raw = form.get("include_partition_avg")
    if raw is True or raw == 1:
        return True
    return str(raw or "").strip().lower() in {"1", "true", "yes", "on"}


@app.post("/api/layout")
async def api_layout(request: Request) -> JSONResponse:
    form = await request.json()
    stored = load().get("layout_cache") or {}
    force = _layout_force(form)
    want_avg = _want_layout_avg(form)
    try:
        def _run() -> tuple:
            return assemble_layout(
                form, stored, force=force, want_avg=want_avg
            )

        payload, store = await run_in_threadpool(_run)
    except (ValueError, AdapterError, LookupError, ImportError) as exc:
        return _catalog_error(exc, form)
    save({"layout_cache": store})
    return JSONResponse({"ok": True, **payload})


# What the last job-rights probe said about each billing project (BigQuery) or
# role + warehouse (Snowflake) this process was asked about. It lets /api/save
# refuse a mapping that would 403 on its first chart even when a client skips
# the Setup gate.
_JOB_VERDICTS: dict[str, str] = {}
# The key is whatever was typed into Setup, so the table is bounded. A denial
# that falls out no longer blocks a save here; the page still asks per key.
_JOB_VERDICTS_MAX = 64


def _remember_job_verdict(key: str, status: str) -> None:
    _JOB_VERDICTS.pop(key, None)
    _JOB_VERDICTS[key] = status
    while len(_JOB_VERDICTS) > _JOB_VERDICTS_MAX:
        _JOB_VERDICTS.pop(next(iter(_JOB_VERDICTS)), None)


@app.post("/api/job_access")
async def api_job_access(request: Request) -> JSONResponse:
    form = await request.json()
    mapping = merged_with(form)
    try:
        payload = await run_in_threadpool(job_access_from_form, mapping)
    except (ValueError, AdapterError, LookupError, ImportError) as exc:
        return _catalog_error(exc, form)
    if payload.get("status") in ("ok", "denied"):
        _remember_job_verdict(job_access_key(mapping), payload["status"])
    return JSONResponse({"ok": True, **payload})


def _job_refusal(form: dict[str, Any], unasked: bool = False) -> str:
    """Why this mapping may not be saved, or "" when it may.

    Only a verdict of ``denied`` blocks, and only after asking again, so a
    grant made in the console clears it without a restart. ``unasked`` also
    asks about a login nobody has checked: its page went before the answer.
    """
    # Judge what save will write: a field disabled mid-load is absent from the
    # form but keeps its stored value, and the probe's verdict is keyed the same way.
    mapping = merged_with(form)
    key = job_access_key(mapping)
    known = _JOB_VERDICTS.get(key)
    if known != "denied" and not (unasked and known is None):
        return ""
    try:
        payload = job_access_from_form(mapping)
    except (ValueError, AdapterError, LookupError, ImportError):
        return ""
    if payload.get("status") in ("ok", "denied"):
        _remember_job_verdict(key, payload["status"])
    if payload.get("status") != "denied":
        return ""
    if payload.get("warehouse"):
        who = payload.get("role") or "The default role"
        return f"{who} has no USAGE on {payload['warehouse']}, so it cannot run queries there."
    return f"This login cannot run queries in {payload.get('project') or 'this project'}."


@app.post("/api/write_access")
async def api_write_access(request: Request) -> JSONResponse:
    form = await request.json()
    try:
        payload = await run_in_threadpool(write_access_from_form, form)
    except (ValueError, AdapterError, LookupError, ImportError) as exc:
        return _catalog_error(exc, form)
    if payload.get("status") in ("ok", "denied"):
        # The verdict is what gates an automatic index build on Run
        # (managed._write_ok); Setup re-checks whenever the destination moves.
        save({"write_access_status": payload["status"]})
    return JSONResponse({"ok": True, **payload})


@app.post("/api/infer_epoch")
async def api_infer_epoch(request: Request) -> JSONResponse:
    form = await request.json()
    try:
        unit = await run_in_threadpool(infer_epoch_from_form, form)
    except (ValueError, AdapterError, LookupError, ImportError) as exc:
        return _catalog_error(exc, form)
    if unit and not _other_table(form):
        save({"event_time_epoch": unit})
    return JSONResponse({"ok": True, "event_time_epoch": unit})


def _event_value_text(row: dict) -> str | None:
    raw = row.get("fc_value")
    if raw is None:
        return None
    text = str(raw).strip()
    return text or None


@app.post("/api/event_values")
async def api_event_values(request: Request) -> JSONResponse:
    form = await request.json()
    sql = None
    cache_kind = None
    try:
        form = await run_in_threadpool(ensure_epoch, form)
        catalog = form.get("catalog") in (True, "true", "on", "1", 1)
        conn = connection_from_form(form, apply_scan_cap=not catalog)
        warehouse = await run_in_threadpool(connect, form_kind(form), **conn)
        if catalog:
            cfg = load()
            # The config file owns the cache fingerprint. The client's copy is
            # a mirror for status wording; an empty mirror (fresh page) must
            # not force a rebuild.
            if not stored_event_name_cache(form):
                form = {**form, "event_name_cache": cfg.get("event_name_cache") or {}}
            result, cache_kind, meta = await run_in_threadpool(
                catalog_event_values, form, warehouse.run
            )
        else:
            sql = event_values_sql(form)
            result = await run_in_threadpool(warehouse.run, sql)
            meta = None
    except (ValueError, AdapterError, LookupError, ImportError) as exc:
        return _catalog_error(exc, form)
    seen: set[str] = set()
    for row in result.rows:
        text = _event_value_text(row)
        if text:
            seen.add(text)
    values = sorted(seen, key=str.lower)
    if catalog:
        days = catalog_lookback_days(form)
        saved = {
            "event_names": values,
            "catalog_lookback_days": 0 if days is None else days,
        }
        # The lookback fallback returns meta None. A degraded load must not
        # destroy the stored fingerprint - that wipe is what locked the page
        # into "Creating event-name cache…" on every visit.
        if meta is not None:
            saved["event_name_cache"] = meta
        if "write_project" in form:
            saved["write_project"] = (form.get("write_project") or "").strip()
        if "write_dataset" in form:
            saved["write_dataset"] = (form.get("write_dataset") or "").strip()
        if "write_schema" in form:
            saved["write_schema"] = (form.get("write_schema") or "").strip()
        if "write_database" in form:
            saved["write_database"] = (form.get("write_database") or "").strip()
        save(saved)
    payload = {"ok": True, "sql": sql, "values": values}
    if cache_kind:
        payload["cache"] = cache_kind
    if meta and meta.get("kind"):
        payload["kind"] = meta["kind"]
    if catalog and cache_kind is None and meta is None:
        dest_set = bool(
            (
                str(form.get("write_project") or "").strip()
                and str(form.get("write_dataset") or "").strip()
            )
            or (
                str(form.get("write_database") or "").strip()
                and str(form.get("write_schema") or "").strip()
            )
        )
        if dest_set:
            payload["fallback"] = "lookback"
    return JSONResponse(payload)


@app.get("/preferences", response_class=HTMLResponse)
def preferences(request: Request) -> HTMLResponse:
    user = prefs_mod.load()
    return templates.TemplateResponse(
        request,
        "preferences.html",
        {
            "config": load(),
            "prefs": user,
            "hour_styles": prefs_mod.HOUR_STYLE_GROUPS,
            "hour_previews": prefs_mod.hour_style_previews(),
            "hour_clock": prefs_mod.hour_clock_of_style(user["hour_style"]),
            "hour_clock_default": prefs_mod.HOUR_CLOCK_DEFAULT,
            "reporting_timezones": REPORTING_TIMEZONES,
            "screen": "preferences",
            "mapping_ready": mapping_ready(),
        },
    )


# Posts that are not the mapping: the picker-list cache and Events' pane layout.
_NOT_MAPPING = frozenset({"catalog_lists", *EVENTS_LAYOUT_KEYS})


@app.post("/api/save")
async def api_save(request: Request) -> JSONResponse:
    form = await request.json()
    # A denied login must not keep a refetched list or a folded pane out of the
    # file, and no await here keeps those posts in order.
    if isinstance(form, dict) and set(form) <= _NOT_MAPPING:
        save(form)
        return JSONResponse({"ok": True})
    with saves.Save(request.headers.get(saves.HEADER)) as this:
        refusal = await run_in_threadpool(_job_refusal, form, this.left)
        if refusal:
            return JSONResponse(this.answer({"ok": False, "error": refusal}))
        this.write(lambda: save(_form_only(form)))
        return JSONResponse(this.answer({"ok": True}))


@app.post("/api/settled")
async def api_settled(request: Request) -> JSONResponse:
    """How the last save of a page that went ended, once it has."""
    body = await request.json()
    order = body.get("order")
    return JSONResponse(await saves.settled(
        str(body.get("page") or ""), order if isinstance(order, int) else 0, str(body.get("boot") or "")))


@app.post("/api/preferences")
async def api_preferences(request: Request) -> JSONResponse:
    form = await request.json()
    if not isinstance(form, dict):
        return JSONResponse(
            {"ok": False, "error": "preferences must be a JSON object"},
            status_code=400,
        )
    with saves.Save(request.headers.get(saves.HEADER)) as this:
        try:
            this.write(lambda: prefs_mod.save(form))
        except ValueError as exc:
            return JSONResponse(this.answer({"ok": False, "error": str(exc)}), status_code=400)
        return JSONResponse(this.answer({"ok": True, "prefs": prefs_mod.load()}))


@app.post("/api/install_extra")
async def api_install_extra(request: Request) -> JSONResponse:
    form = await request.json()
    kind = form.get("kind") if isinstance(form, dict) else None
    if not isinstance(kind, str) or kind not in ADAPTERS:
        return JSONResponse(
            {"ok": False, "error": "unknown warehouse extra"},
            status_code=400,
        )
    result = await run_in_threadpool(run_install, kind)
    status = 200 if result.get("ok") else 400
    return JSONResponse(result, status_code=status)


# Job SQL in warehouse exceptions (indented, line-numbered, or the
# google-cloud "Query Job SQL Follows" trailer). Table pane must not
# show this; the compiled job already lives in the SQL pane.
_SQL_DUMP = re.compile(
    r"-----Query Job SQL Follows-----"
    r"|(?:^|\n)\s*(?:\d+\s*:)?\s*(?:SELECT|WITH)\b"
    r"|SELECT\s+\*\s+FROM",
    re.IGNORECASE,
)
_SQL_ONLY = re.compile(r"^\s*(?:\d+\s*:)?\s*(?:SELECT|WITH)\b", re.IGNORECASE)
REFUSED = "The warehouse refused this query. The SQL is in the panel below."
# The page shows this when a run's request got no answer at all, so it has no reason to give.
NO_ANSWER = "Factcat did not answer. Check it is still running, then press Run again."
templates.env.globals["run_copy"] = {"refused": REFUSED, "no_answer": NO_ANSWER}
templates.env.globals["funnel_copy"] = FUNNEL_COPY
templates.env.globals["retention_copy"] = RETENTION_COPY


def source_line(cfg: dict, whose: str = "") -> str:
    """The line under a report's title: what it reads, who each id is, and when each event was."""
    table = str(cfg.get("table") or "")
    entity = str(cfg.get("entity") or "")
    when = str(cfg.get("event_time") or "")
    label = str(cfg.get("entity_label") or "").strip().lower()
    head = f"Reading {table}, {whose}." if whose else f"Reading {table}."
    who = f"Each {label} is {with_article(entity)}" if label else f"Each event's id is {entity}"
    return f"{head} {who}; each event's time is {when}."


templates.env.globals["source_line"] = source_line
templates.env.globals["entity_words"] = entity_words


def _client_error(exc: BaseException, sql: str | None = None) -> str:
    """Warehouse errors must not dump the job SQL into the table pane."""
    if getattr(exc, "no_login", False):
        # Report screens show a run's reason as plain text.
        return NO_LOGIN.replace("`", "")
    text = str(exc).replace("\r\n", "\n").strip() or REFUSED
    dump = _SQL_DUMP.search(text)
    if dump:
        prefix = text[: dump.start()].strip()
        text = prefix or REFUSED
    if "googleapis.com" in text and ": " in text:
        text = text.split(": ", 1)[1].strip()
        dump = _SQL_DUMP.search(text)
        if dump:
            prefix = text[: dump.start()].strip()
            text = prefix or REFUSED
    if sql:
        compact_err = re.sub(r"\s+", " ", text).strip()
        compact_sql = re.sub(r"\s+", " ", sql)
        if compact_err and compact_err in compact_sql:
            return REFUSED
    if _SQL_ONLY.match(text) or _SQL_DUMP.search(text):
        return REFUSED
    lines = []
    for ln in text.splitlines():
        stripped = ln.strip()
        if not stripped:
            continue
        if stripped.lower().startswith(("location:", "job id:", "job_id:")):
            break
        lines.append(stripped)
        if len(lines) >= 6:
            break
    return "\n".join(lines) if lines else REFUSED


MANAGED_KEYS = (
    "managed_tables",
    "managed_last_sweep",
    "write_access_status",
    "managed_mode",
    "managed_drop_days",
    "managed_refresh_days",
    "managed_lookback_days",
    # The mapped column types. `is_text_column` and `_time_column_is_date`
    # both read them, and both were inert on the Run path because the chart
    # request carries no mapping - a non-text column was INSERTed into a
    # text fc_value and failed on every run.
    "columns",
    # The census gate. `_census` reads it to decide whether the event-name
    # cache is a v2 census, and the whole self-repair (a new name with
    # backfilled history filled whole; a name whose rows shrank rebuilt)
    # is skipped when it is absent. Only the catalog request carried it, so
    # on the Run path the repair never fired at all.
    "event_name_cache",
)


def _form_only(form: Any) -> Any:
    """A posted form without the registry: that is saved only as a merge of
    what an operation changed, never whole from a copy a client held."""
    if not isinstance(form, dict):
        return form
    return {key: value for key, value in form.items() if key != "managed_tables"}


def _page_keeps(form: dict[str, Any]) -> bool:
    """A page that names itself saves its own form, each save in its turn. A run can
    reach us after a newer edit was saved, so it must not write that page's form."""
    return bool(form.get(reports_mod.PAGE_KEY))


def _with_managed(form: dict[str, Any], cfg: dict[str, Any]) -> dict[str, Any]:
    """Events requests carry the chart, not the bookkeeping: the config file
    owns the registry mirror, the sweep clock and the Setup knobs. Merge
    them in for any key the request did not send (Setup's own form does)."""
    out = dict(form)
    for key in MANAGED_KEYS:
        if key not in out or out[key] in (None, ""):
            out[key] = cfg.get(key)
    return out


def _fail(
    exc: BaseException,
    sql: str | None,
    extra: dict[str, Any] | None = None,
) -> JSONResponse:
    if isinstance(exc, ValueError) and not isinstance(exc, AdapterError):
        # A form the app refused is not an incident.
        logger.info("run rejected: %s", exc)
    else:
        # The response strips the SQL and the stack; the file keeps both,
        # for an adapter failure and for anything else the funnel catches.
        logger.exception("run failed: %s\n%s", exc, sql or "")
    body = {"ok": False, "error": _client_error(exc, sql), "sql": sql}
    if extra:
        body.update(extra)
    return JSONResponse(body, status_code=400)


def _cap_from_error(exc: BytesCapError, form: dict[str, Any]) -> int | None:
    """The cap a rejection was measured against, or the one we asked for."""
    if exc.maximum_bytes_billed is not None:
        return exc.maximum_bytes_billed
    return job_bytes_cap(form)


def _estimate_payload(processed: int | None, cap: int | None, *, over_cap: bool) -> dict:
    return {
        "ok": True,
        "bytes": processed,
        "cap": cap,
        "over_cap": over_cap
        or (
            processed is not None
            and cap is not None
            and processed > cap
        ),
    }


def _no_estimate() -> JSONResponse:
    """A kind without a dry run: say so rather than open a connection."""
    return JSONResponse(
        {
            "ok": True,
            "bytes": None,
            "cap": None,
            "over_cap": False,
            "supported": False,
        }
    )


def _cap_fail(exc: BytesCapError, sql: str | None, form: dict[str, Any]) -> JSONResponse:
    # Distinguishable from any other 400 so the report can offer the
    # override instead of showing a raw warehouse rejection.
    return _fail(
        exc,
        sql,
        {
            "over_cap": True,
            "bytes": exc.bytes_processed,
            "cap": _cap_from_error(exc, form),
        },
    )


def _sql_for_pane(sql: str, form: dict[str, Any]) -> str:
    prefs = prefs_mod.load()
    if prefs.get("vocab") == "sql" and prefs.get("sql_case") == "lower":
        return apply_sql_keyword_case(sql, form_kind(form), "lower")
    return sql


def _worded(form: dict[str, Any]) -> dict[str, Any]:
    """The form with the user's wording, for the copy around a result (series
    display names, subtitle, footnotes). Never for SQL: a preference must not
    change the statement."""
    user = prefs_mod.load()
    return {**form, "vocab": user.get("vocab"), "sql_case": user.get("sql_case")}


def _pane_sql(sql: str, *notes: str | None) -> str:
    """SQL as the pane shows it: each caption as a header comment line.
    The warehouse never receives the header."""
    head = "".join(f"-- {' '.join(note.split())}\n" for note in notes if note)
    return head + sql


@app.post("/api/sql")
async def api_sql(request: Request) -> JSONResponse:
    """Compile Events SQL from the form. No warehouse round-trip."""
    form = await request.json()
    try:
        form = await run_in_threadpool(ensure_epoch, form)
        sql = events_sql_from_form(form)
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    sql = _sql_for_pane(sql, form)
    note = active_caption(form)
    compared = compare_sentence(form)
    body = {"ok": True, "sql": _pane_sql(sql, note, compared), "active_note": note}
    if compared:
        body["compare_note"] = compared
    return JSONResponse(body)


@app.post("/api/compare_options")
async def api_compare_options(request: Request) -> JSONResponse:
    """The Compare menu with the dates each choice would compare with."""
    form = await request.json()
    try:
        options = await run_in_threadpool(compare_options, form)
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    return JSONResponse({"ok": True, "options": options})


@app.post("/api/estimate")
async def api_estimate(request: Request) -> JSONResponse:
    form = await request.json()
    sql = None
    plan = None
    try:
        form = await run_in_threadpool(ensure_epoch, form)
        kind = form_kind(form)
        caps = capabilities(kind)
        if CAP_DRY_RUN not in caps:
            return _no_estimate()
        conn = connection_from_form(form)
        form = _with_managed(form, load())
        # An estimate is a free dry run: the plan reads only cached facts
        # (no probe, no bookmark query) and nothing is written.
        plan = managed_mod.build_plan(form, None)
        sql = events_sql_from_form(form, managed=plan)
        warehouse = await run_in_threadpool(connect, kind, **conn)
        try:
            result = await run_in_threadpool(warehouse.run, sql, dry_run=True)
        except AdapterError as exc:
            # The table went away since the mirror was written. The run path
            # falls back to the live query; the estimate must price the same
            # thing rather than showing a hard error for a chart that runs.
            if not (plan.attachable() and is_missing_relation(exc)):
                raise
            for cp in plan.columns:
                cp.action = "live"
            sql = events_sql_from_form(form)
            result = await run_in_threadpool(warehouse.run, sql, dry_run=True)
        build_bytes = None
        if plan.builds():
            try:
                build_bytes = 0
                for cp in plan.builds():
                    stmt = managed_mod.backfill_select_sql(
                        form, cp.column.key, cp.column.expr
                    )
                    probe = await run_in_threadpool(warehouse.run, stmt, dry_run=True)
                    build_bytes += int(probe.bytes_processed or 0)
            except AdapterError:
                # The chart is still estimable; the build just goes unpriced.
                build_bytes = None
        volume_bytes = None
        volume_over = False
        if _bool(form, "volume_open"):
            # A second job, judged against the cap on its own like the chart.
            try:
                vsql = volume_sql_from_form(form)
                probe = await run_in_threadpool(warehouse.run, vsql, dry_run=True)
                volume_bytes = int(probe.bytes_processed or 0)
            except BytesCapError as exc:
                volume_over = True
                volume_bytes = exc.bytes_processed
            except (ValueError, AdapterError):
                volume_bytes = None
    except BytesCapError as exc:
        payload = _estimate_payload(
            exc.bytes_processed,
            _cap_from_error(exc, form),
            over_cap=True,
        )
        # Over the cap is exactly when knowing an index would make later runs
        # cheaper matters most: dropping the note here made it vanish the
        # moment a chart grew (a second group-by was enough), which read as
        # the feature being broken.
        if plan is not None:
            note = managed_mod.pending_note(plan)
            if note:
                payload["managed_note"] = note
        return JSONResponse(payload)
    except (ValueError, AdapterError, LookupError, ImportError) as exc:
        return _fail(exc, sql)
    query_bytes = result.bytes_processed
    total = query_bytes
    if build_bytes is not None and query_bytes is not None:
        total = query_bytes + build_bytes
    payload = _estimate_payload(
        total, conn.get("maximum_bytes_billed"), over_cap=False
    )
    if volume_bytes is not None and total is not None:
        payload["bytes"] = total + volume_bytes
        payload["volume_bytes"] = volume_bytes
    if volume_over:
        payload["volume_over_cap"] = True
    if plan.builds():
        payload["managed_build"] = [cp.column.label for cp in plan.builds()]
    # One short line before the run: the chip carries the bytes, this carries
    # what the Run is about to DO. Silence was the trim going one step too far.
    note = managed_mod.pending_note(plan, bytes_build=build_bytes, bytes_after=query_bytes)
    if note:
        payload["managed_note"] = note
    return JSONResponse(payload)


@app.post("/api/run")
async def api_run(request: Request) -> JSONResponse:
    form = await request.json()
    sql = None
    managed_note = ""
    managed_failed = ""
    try:
        form = await run_in_threadpool(ensure_epoch, form)
        # The periods drawn are the ones asked for: a run that ends after midnight
        # must not gain a period its query never covered.
        asked_at = _now_in_zone(form)
        conn = connection_from_form(form)
        cfg = load()
        if not _page_keeps(form):
            save(_form_only(form))
        elif managed_mod.index_table(form) is not None:
            # An index is recorded in this file: one that cannot be written is said before a build.
            save({})
        # The config file owns the registry mirror, the sweep clock and the
        # Setup knobs; the request carries the chart, not the bookkeeping.
        form = _with_managed(form, cfg)
        # A chart the compiler refuses must be refused before the sweep or a build writes.
        events_sql_from_form(form)
        keep_registry = managed_mod.RegistryFile(managed_mod.registry_from_form(form))
        warehouse = await run_in_threadpool(connect, form_kind(form), **conn)
        extra_save: dict[str, Any] = {}
        if managed_mod.index_table(form) is not None:
            if managed_mod.registry_from_form(form).get("columns"):
                # The mirror is trusted directly - reconcile
                # only protects against a destination change or the table
                # having been dropped out of band, both cheap checks - and
                # the sweep below must plan from its result too, or a
                # workstation that has not charted for the TTL would drop a
                # column another one uses every day.
                #
                # Left as-is (not "always reconcile even on an empty
                # mirror"): that would make recovery reachable from the
                # primary Run path too, not just Setup's list view - real
                # value - but it adds a warehouse
                # round trip to EVERY Run with a destination set, including
                # ones that have never indexed anything, and doing that
                # revealed a matching gap in this test suite: several
                # /api/run tests set a destination without mocking `_stats`,
                # so the suite went from ~20s to ~85s hitting real network
                # calls that happened to fail gracefully - exactly the class
                # of bug this session spent hours chasing elsewhere. Not
                # worth reintroducing for a documented, non-blocking gap.
                reconciled = await run_in_threadpool(managed_mod.reconcile_registry, form, warehouse.run)
                form = {**form, "managed_tables": reconciled}
                extra_save["managed_tables"] = reconciled
            registry, _dropped, ran = await run_in_threadpool(
                managed_mod.sweep, form, warehouse.run,
                persist=keep_registry,
            )
            if ran:
                form = {**form, "managed_tables": registry}
                extra_save["managed_tables"] = registry
                extra_save["managed_last_sweep"] = managed_mod.now_iso()
        plan = await run_in_threadpool(
            managed_mod.build_plan,
            form,
            warehouse.run,
            allow_probe=True,
        )
        if plan.builds():
            # `persist` writes `.factcat.json` after EACH column's own rows
            # land, inside apply_plan's loop - not batched behind the whole
            # plan, and not batched behind the chart query below either
            # (a cap rejection is the ordinary way that fails). Batching
            # this is exactly the bug that lost a finished backfill's
            # record: the rows land while the record of them never does.
            registry = await run_in_threadpool(
                managed_mod.apply_plan, plan, form, warehouse.run,
                persist=keep_registry,
            )
            extra_save["managed_tables"] = registry
            managed_failed = managed_mod.failure_note(plan)
        sql = events_sql_from_form(form, managed=plan)
        fell_back = False
        try:
            result = await run_in_threadpool(warehouse.run, sql)
        except AdapterError as exc:
            if not (plan.attachable() and is_missing_relation(exc)):
                raise
            # The prepared table vanished between the plan and the query:
            # answer from the full history, forget the stale bookmarks, and
            # say only that — no usage bump, no "prepared" note.
            fell_back = True
            for cp in plan.columns:
                cp.action = "live"
            sql = events_sql_from_form(form)
            result = await run_in_threadpool(warehouse.run, sql)
            managed_note = ""
            managed_failed = (
                "The indexed table was not found, so this run read the full "
                "history; the chart is correct. It is rebuilt on the next run."
            )
            extra_save["managed_tables"] = {"probes": plan.registry.get("probes") or {}}
        if not fell_back:
            if plan.built:
                # The one line after a run that indexed: what later runs cost,
                # from a free dry run of the query that just ran (the index
                # now exists, so this is the real figure), where there is one.
                after = None
                if CAP_DRY_RUN in capabilities(form_kind(form)):
                    try:
                        priced = await run_in_threadpool(warehouse.run, sql, dry_run=True)
                        after = priced.bytes_processed
                    except AdapterError:
                        # BytesCapError is an AdapterError: a cap rejection here
                        # (the cap moved between run and price) only costs the
                        # figure, never the rows already fetched.
                        after = None
                managed_note = managed_mod.built_note(plan, bytes_after=after)
            registry = await run_in_threadpool(managed_mod.bump_usage, plan)
            if plan.attachable():
                extra_save["managed_tables"] = registry
        # A density probe costs real bytes (PROBE_DAYS of one column) and is
        # cached for PROBE_TTL_DAYS - but only if it is saved. A column the
        # gate REFUSES produces no build and nothing attachable, so without
        # this merge its probe was thrown away and re-run on every chart,
        # forever. Merge rather than assign: the reconcile and the usage bump
        # above own the rest of the document.
        probes = plan.registry.get("probes") if isinstance(plan.registry, dict) else None
        if probes and not fell_back:
            base = extra_save.get("managed_tables")
            if not isinstance(base, dict):
                # plan.registry, never the request's pre-run copy: a build
                # already persisted mid-run would be overwritten by the older
                # document and rebuilt - and re-appended - on the next run.
                base = plan.registry if isinstance(plan.registry, dict) else {}
            extra_save["managed_tables"] = {
                **base, "probes": {**(base.get("probes") or {}), **probes}
            }
        if "managed_tables" in extra_save:
            keep_registry(extra_save.pop("managed_tables"), **extra_save)
        elif extra_save:
            save(extra_save)
    except BytesCapError as exc:
        return _cap_fail(exc, sql, form)
    except (ValueError, AdapterError, LookupError, ImportError) as exc:
        return _fail(exc, sql)
    raw_rows = []
    for r in result.rows:
        item = {str(k): v for k, v in r.items()}
        item["bucket"] = str(r.get("bucket", ""))
        item["value"] = r.get("value")
        raw_rows.append(item)
    earlier_rows = None
    if compare_mode(form):
        # Each window is fused, finished and counted on its own.
        raw_rows, earlier_rows = split_compare_rows(raw_rows)
    # The fuse counts rows the warehouse returned, before Active users
    # days are reduced to Week or Month points.
    fetched = len(raw_rows)
    limit = query_row_limit(form)
    rows = annotate_incomplete(
        fill_periods(
            collapse_active_rows(raw_rows, form, now=asked_at),
            form,
            truncated=fetched >= limit,
            now=asked_at,
        ),
        form,
        now=asked_at,
    )
    note = active_caption(form, asked_at)
    worded = _worded(form)
    compared = None
    if earlier_rows is not None:
        try:
            rows, compared = pair_compare(rows, earlier_rows, form, now=asked_at)
        except (ValueError, OverflowError) as exc:
            return _fail(exc, sql)
    body: dict[str, Any] = {
        "ok": True,
        "sql": _pane_sql(sql, note, compared and compared["sentence"]),
        "active_note": note,
        "rows": rows,
        # A partial point's tooltip and footnote name these days; the page never works them out.
        "partial_days": {
            start: [lo.isoformat(), hi.isoformat()]
            for start, (lo, hi) in cut_periods(form, asked_at).items()
        },
        "series_order": series_labels(form),
        "series_names": series_names(worded),
        "subtitle": chart_subtitle(worded, cut=top_n_cut(form, raw_rows)),
        "footnotes": chart_footnotes(worded),
        "truncated": fetched >= limit,
        "limit": limit,
    }
    if compared:
        body["compare"] = compared
    if managed_failed:
        body["managed_failed"] = managed_failed
    if managed_note:
        body["managed_note"] = managed_note
    return JSONResponse(body)


@app.post("/api/volume")
async def api_volume(request: Request) -> JSONResponse:
    """The event volume panel's job. Writes nothing: the page saves its own form."""
    form = await request.json()
    sql = None
    try:
        form = await run_in_threadpool(ensure_epoch, form)
        asked_at = _now_in_zone(form)
        conn = connection_from_form(form)
        _spec, names, grain = volume_spec_from_form(form)
        sql = volume_sql_from_form(form)
        warehouse = await run_in_threadpool(connect, form_kind(form), **conn)
        result = await run_in_threadpool(warehouse.run, sql)
    except BytesCapError as exc:
        return _cap_fail(exc, sql, form)
    except (ValueError, AdapterError, LookupError, ImportError) as exc:
        return _fail(exc, sql)
    raw = []
    for r in result.rows:
        item = {str(k): v for k, v in r.items()}
        item["bucket"] = str(r.get("bucket", ""))
        raw.append(item)
    limit = query_row_limit(form)
    truncated = len(raw) >= limit
    rows = volume_rows(raw, form, names, asked_at, truncated=truncated)
    return JSONResponse(
        {
            "ok": True,
            "sql": sql,
            "grain": grain,
            "week_start": _week_start(form),
            "names": [
                {"event": name, "card": card}
                for name, card in zip(names, volume_cards(form, names))
            ]
            or [{"event": None, "card": 0}],
            "rows": rows,
            "partial_days": {
                start: [lo.isoformat(), hi.isoformat()]
                for start, (lo, hi) in cut_periods(form, asked_at, grain).items()
            },
            "note": volume_note(rows, grain, asked_at.date()),
            "unusual": volume_unusual(rows),
            "truncated": truncated,
            "limit": limit,
        }
    )


@app.post("/api/funnel/save")
async def api_funnel_save(request: Request) -> JSONResponse:
    """The Funnel screen's working copy and its layout. Only its own keys,
    so it can never overwrite the Events form, and never a saved report."""
    return await _reports_call(request, lambda body: _screen_save("funnel", body, FUNNEL_LAYOUT_KEYS))


@app.post("/api/funnel/sql")
async def api_funnel_sql(request: Request) -> JSONResponse:
    """Compile Funnel SQL from the form. No warehouse round-trip."""
    form = await request.json()
    try:
        form = await run_in_threadpool(ensure_epoch, form)
        sql = funnel_sql_from_form(form)
        days = funnel_range_days(form)
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    return JSONResponse({"ok": True, "sql": _sql_for_pane(sql, form), **days})


@app.post("/api/funnel/estimate")
async def api_funnel_estimate(request: Request) -> JSONResponse:
    form = await request.json()
    sql = None
    try:
        form = await run_in_threadpool(ensure_epoch, form)
        kind = form_kind(form)
        if CAP_DRY_RUN not in capabilities(kind):
            return _no_estimate()
        conn = connection_from_form(form)
        sql = funnel_sql_from_form(form)
        warehouse = await run_in_threadpool(connect, kind, **conn)
        result = await run_in_threadpool(warehouse.run, sql, dry_run=True)
    except BytesCapError as exc:
        return JSONResponse(
            _estimate_payload(exc.bytes_processed, _cap_from_error(exc, form), over_cap=True)
        )
    except (ValueError, AdapterError, LookupError, ImportError) as exc:
        return _fail(exc, sql)
    return JSONResponse(
        _estimate_payload(
            result.bytes_processed, conn.get("maximum_bytes_billed"), over_cap=False
        )
    )


@app.post("/api/funnel/run")
async def api_funnel_run(request: Request) -> JSONResponse:
    form = await request.json()
    sql = None
    try:
        form = await run_in_threadpool(ensure_epoch, form)
        conn = connection_from_form(form)
        sql = funnel_sql_from_form(form)
        # One reading before the job, so the caption names the days it asked about.
        asked_at = _now_in_zone(form)
        days = funnel_range_days(form, asked_at)
        provisional = funnel_provisional(form, asked_at)
        if not _page_keeps(form):
            save({key: form[key] for key in FUNNEL_KEYS if key in form})
        warehouse = await run_in_threadpool(connect, form_kind(form), **conn)
        result = await run_in_threadpool(warehouse.run, sql)
    except BytesCapError as exc:
        return _cap_fail(exc, sql, form)
    except (ValueError, AdapterError, LookupError, ImportError) as exc:
        return _fail(exc, sql)
    limit = query_row_limit(form)
    return JSONResponse(
        {
            "ok": True,
            "sql": _sql_for_pane(sql, form),
            "rows": funnel_rows(list(result.rows)),
            "truncated": len(result.rows) >= limit,
            "limit": limit,
            **days,
            "asked_on": asked_at.date().isoformat(),
            "provisional": provisional,
        }
    )


@app.post("/api/retention/save")
async def api_retention_save(request: Request) -> JSONResponse:
    """The Retention screen's working copy and its layout. Only its own keys:
    another table chosen here never becomes Setup's, Events' or Funnel's."""
    return await _reports_call(request, lambda body: _screen_save("retention", body, RETENTION_LAYOUT_KEYS))


@app.post("/api/retention/sql")
async def api_retention_sql(request: Request) -> JSONResponse:
    """Compile Retention SQL from the form. No warehouse round-trip."""
    form = await request.json()
    try:
        form = await run_in_threadpool(retention_ensure_epoch, form)
        sql = retention_sql_from_form(form)
        days = retention_range_days(form)
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    return JSONResponse({"ok": True, "sql": _sql_for_pane(sql, form), **days})


@app.post("/api/retention/estimate")
async def api_retention_estimate(request: Request) -> JSONResponse:
    form = await request.json()
    sql = None
    try:
        form = await run_in_threadpool(retention_ensure_epoch, form)
        kind = form_kind(form)
        if CAP_DRY_RUN not in capabilities(kind):
            return _no_estimate()
        conn = connection_from_form(retention_source_form(form))
        sql = retention_sql_from_form(form)
        warehouse = await run_in_threadpool(connect, kind, **conn)
        result = await run_in_threadpool(warehouse.run, sql, dry_run=True)
    except BytesCapError as exc:
        return JSONResponse(
            _estimate_payload(exc.bytes_processed, _cap_from_error(exc, form), over_cap=True)
        )
    except (ValueError, AdapterError, LookupError, ImportError) as exc:
        return _fail(exc, sql)
    return JSONResponse(
        _estimate_payload(
            result.bytes_processed, conn.get("maximum_bytes_billed"), over_cap=False
        )
    )


@app.post("/api/retention/run")
async def api_retention_run(request: Request) -> JSONResponse:
    form = await request.json()
    sql = None
    try:
        form = await run_in_threadpool(retention_ensure_epoch, form)
        conn = connection_from_form(retention_source_form(form))
        sql = retention_sql_from_form(form)
        # One reading before the job, so the caption names the days it asked about.
        asked_at = _now_in_zone(form)
        days = retention_range_days(form, asked_at)
        if not _page_keeps(form):
            save({key: form[key] for key in RETENTION_KEYS if key in form})
        warehouse = await run_in_threadpool(connect, form_kind(form), **conn)
        result = await run_in_threadpool(warehouse.run, sql)
    except BytesCapError as exc:
        return _cap_fail(exc, sql, form)
    except (ValueError, AdapterError, LookupError, ImportError) as exc:
        return _fail(exc, sql)
    limit = query_row_limit(form)
    # The reading from before the job: a cell the query only partly saw is not complete.
    shaped = retention_rows(list(result.rows), form, asked_at)
    return JSONResponse(
        {
            "ok": True,
            "sql": _sql_for_pane(sql, form),
            **shaped,
            "grouping": retention_grouping(form),
            "period_days": retention_period_days(form),
            "entities_label": retention_entities(form),
            "entities_word": retention_entities_word(form),
            **retention_caption(form, days, shaped["rows"], asked_at.date()),
            "truncated": len(result.rows) >= limit,
            "limit": limit,
            **days,
            "asked_on": asked_at.date().isoformat(),
        }
    )


def _reports_fail(exc: reports_mod.ReportsError) -> JSONResponse:
    if isinstance(exc, reports_mod.ReportsWriteError):
        return _write_fail(exc, "report write failed")
    # A request the store refused is not an incident.
    logger.info("report request refused: %s", exc)
    return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)


async def _reports_call(request: Request, action) -> JSONResponse:
    """One funnel for every reports endpoint: the body is an object, and a
    refusal is answered and logged in one place."""
    body = await request.json()
    if not isinstance(body, dict):
        return JSONResponse({"ok": False, "error": "expected a JSON object"}, status_code=400)
    try:
        return JSONResponse({"ok": True, **action(body)})
    except reports_mod.ReportsError as exc:
        return _reports_fail(exc)


def _report_form(body: dict[str, Any]) -> dict[str, Any] | None:
    form = body.get("form")
    return form if isinstance(form, dict) else None


def _reports_kind(body: dict[str, Any]) -> str:
    """The Reports page deletes without saying which screen it is on: it is on none."""
    return body.get("kind") if body.get("kind") in REPORT_KEYS else next(iter(REPORT_KEYS))


def _report_replace(body: dict[str, Any]) -> dict[str, Any]:
    return {
        "form": _report_form(body),
        "name": body.get("name"),
        "force": _bool(body, "force"),
        "save_first": _bool(body, "save_first"),
        "asked": str(body.get("asked") or ""),
    }


def _report_state(kind: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"report": reports_mod.state(kind, form=_report_form(body or {}), page=body)}


def _screen_save(kind: str, body: dict[str, Any], layout_keys: tuple[str, ...]) -> dict[str, Any]:
    """A report screen's own save: its pane layout as it is, and its form
    as the working copy, answered with what the strip now says."""
    layout = {key: body[key] for key in layout_keys if key in body}
    if layout:
        save(layout)
    if not any(key in body for key in REPORT_KEYS[kind]):
        return {}
    return {"report": reports_mod.keep_working_copy(kind, body)}


@app.post("/api/events/save")
async def api_events_save(request: Request) -> JSONResponse:
    """The Events screen's autosave: its own form keys and nothing the page
    posts beside them, so the working copy holds what the strip is judging.
    Never a saved report."""
    return await _reports_call(
        request, lambda body: {"report": reports_mod.keep_working_copy("events", body)}
    )


@app.post("/api/reports/landed")
async def api_reports_landed(request: Request) -> JSONResponse:
    """Whether a page drawn while a save of its form was on the way is outdated, once that is known."""
    body = await request.json()
    return JSONResponse(await saves.landed(str(body.get("late") or "")))


@app.post("/api/reports/state")
async def api_reports_state(request: Request) -> JSONResponse:
    """Whether the form in front of the user differs from its saved copy."""
    return await _reports_call(
        request, lambda body: _report_state(body.get("kind"), body)
    )


@app.post("/api/reports/save")
async def api_reports_save(request: Request) -> JSONResponse:
    def action(body: dict[str, Any]) -> dict[str, Any]:
        saved = reports_mod.save_current(
            body.get("kind"), _report_form(body), body.get("name"), _bool(body, "as_new"), page=body
        )
        return _report_state(saved["kind"], {**body, reports_mod.SHOWN_KEY: saved["id"]})

    return await _reports_call(request, action)


@app.post("/api/reports/rename")
async def api_reports_rename(request: Request) -> JSONResponse:
    def action(body: dict[str, Any]) -> dict[str, Any]:
        renamed = reports_mod.rename(body.get("id"), body.get("name"))
        return {"id": renamed["id"], "name": renamed.get("name") or ""}

    return await _reports_call(request, action)


@app.post("/api/reports/duplicate")
async def api_reports_duplicate(request: Request) -> JSONResponse:
    def action(body: dict[str, Any]) -> dict[str, Any]:
        made = reports_mod.duplicate(body.get("id"))
        return {"id": made["id"], "name": made.get("name") or ""}

    return await _reports_call(request, action)


@app.post("/api/reports/delete")
async def api_reports_delete(request: Request) -> JSONResponse:
    def action(body: dict[str, Any]) -> dict[str, Any]:
        kept = reports_mod.up_to_date(body, _reports_kind(body))
        gone = reports_mod.delete(body.get("id"), body)
        page = {**body, reports_mod.SHOWN_KEY: ""} if reports_mod.SHOWN_KEY in body else body
        # This page's own doing: it stays with its screen.
        page = {**page, reports_mod.TURN_KEY: reports_mod.turn(gone["kind"])} if kept else page
        return {"id": gone["id"], "name": gone.get("name") or "", **_report_state(gone["kind"], page)}

    return await _reports_call(request, action)


@app.post("/api/reports/undo")
async def api_reports_undo(request: Request) -> JSONResponse:
    def action(body: dict[str, Any]) -> dict[str, Any]:
        back = reports_mod.undo_delete(body.get("id"))
        open_again = load().get(reports_mod.OPEN_REPORT_KEYS[back["kind"]]) == back["id"]
        page = {**body, reports_mod.SHOWN_KEY: back["id"]} if open_again else body
        return {"id": back["id"], "name": back.get("name") or "", **_report_state(back["kind"], page)}

    return await _reports_call(request, action)


@app.post("/api/reports/open")
async def api_reports_open(request: Request) -> JSONResponse:
    """Put a saved form on its screen. Runs nothing: Run is still the user's."""
    return await _reports_call(
        request,
        lambda body: reports_mod.open_report(body.get("id"), **_report_replace(body)),
    )


@app.post("/api/reports/new")
async def api_reports_new(request: Request) -> JSONResponse:
    def action(body: dict[str, Any]) -> dict[str, Any]:
        made = reports_mod.new_report(body.get("kind"), **_report_replace(body), page=body)
        if "url" in made:
            reports_mod.finish_page(body)
        if made.get("saved"):
            made.update(_report_state(body.get("kind"), {**body, reports_mod.SHOWN_KEY: made["saved"]}))
        return made

    return await _reports_call(request, action)


@app.post("/api/reports/revert")
async def api_reports_revert(request: Request) -> JSONResponse:
    def action(body: dict[str, Any]) -> dict[str, Any]:
        kind = reports_mod.revert(body.get("kind"), page=body)["kind"]
        reports_mod.finish_page(body)
        return _report_state(kind)

    return await _reports_call(request, action)


@app.post("/api/managed")
async def api_managed(request: Request) -> JSONResponse:
    """The Managed tables section: settings, rows, sizes. The registry
    mirror in the config file is trusted directly; a warehouse
    round trip only happens when reconciliation actually needs one - a
    destination change, or the table gone out of band - both cheap, plus
    the one metadata call this endpoint always makes for the size display."""
    form = await request.json()
    cfg = load()
    form = {**cfg, **form}
    keep_registry = managed_mod.RegistryFile(managed_mod.registry_from_form(form))
    try:
        conn = connection_from_form(form)
        warehouse = await run_in_threadpool(connect, form_kind(form), **conn)
        payload = await run_in_threadpool(managed_mod.list_payload, form, warehouse.run)
    except (ValueError, AdapterError, LookupError, ImportError) as exc:
        return _catalog_error(exc, form)
    if payload.get("registry") is not None:
        keep_registry(payload["registry"])
    return JSONResponse({"ok": True, **payload})


@app.post("/api/managed/action")
async def api_managed_action(request: Request) -> JSONResponse:
    """Drop one indexed column (and the table when it was the last one)."""
    form = await request.json()
    cfg = load()
    action = str(form.get("action") or "").strip().lower()
    merged = {**cfg, **{k: v for k, v in form.items() if k not in ("action", "key")}}
    keep_registry = managed_mod.RegistryFile(managed_mod.registry_from_form(merged))
    try:
        conn = connection_from_form(merged)
        warehouse = await run_in_threadpool(connect, form_kind(merged), **conn)
        registry = await run_in_threadpool(
            managed_mod.apply_action, merged, warehouse.run,
            action=action, key=str(form.get("key") or ""),
            persist=keep_registry,
        )
    except (ValueError, AdapterError, LookupError, ImportError) as exc:
        if isinstance(exc, ImportError):
            return _catalog_error(exc, merged)
        # Situation, then consequence (the #66 callout grammar): the reason,
        # and the state of the world after it.
        why = str(exc).rstrip(".")
        # A ValueError is raised before any statement, so the table really is
        # untouched. An AdapterError means the DELETE failed - and the
        # mirror is written first (locally, via `persist`), so the column
        # is already out of the record and only its rows remain. Saying
        # "unchanged" there is false.
        after = (
            "The table is unchanged."
            if isinstance(exc, (ValueError, LookupError))
            else "The column is no longer listed; its rows go on the next build."
        )
        return JSONResponse({"ok": False, "error": f"Drop did not run: {why}. {after}"}, status_code=400)
    keep_registry(registry)
    return JSONResponse({"ok": True, "registry": registry})


app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
