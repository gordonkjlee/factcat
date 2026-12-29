"""Connection and mapping persist on disk, not in Docker."""

from __future__ import annotations

import copy
import errno
import json
import os
import re
import shutil
import stat
import threading
import time
from pathlib import Path
from typing import Any, Callable

from factcat.warehouses import ADAPTERS

CONFIG_ENV = "FACTCAT_CONFIG"

DEFAULTS: dict[str, Any] = {
    "kind": "bigquery",
    "project": "",
    "data_project": "",
    "location": "",
    "credentials": "",
    "account": "",
    "user": "",
    "warehouse": "",
    "database": "",
    "schema": "",
    "role": "",
    "private_key_path": "",
    "snowflake_auth": "key_pair",
    "dataset": "",
    "table_name": "",
    "table": "",
    "entity": "",
    # Blank until chosen: screens then use the id column's own name (entity_words).
    "entity_label": "",
    "entity_label_plural": "",
    "event_time": "",
    "event_column": "",
    "event_value": "",
    "event_values": [],
    "filters": [],
    "series": [],
    "measure": "uniques",
    "on": "events",
    "of_column": "",
    "of_expr": "",
    "of_json_key": "",
    "window_days": 7,
    "grain": "day",
    "exact": False,
    "lookback_days": 30,
    "range_preset": "30",
    "range_mode": "last",
    "range_n": 30,
    "range_unit": "day",
    "exclude_current": False,
    "include_current": False,
    # An earlier window laid under the chart: "previous", or "offset" by
    # compare_n whole compare_unit.
    "compare": "",
    "compare_n": 1,
    "compare_unit": "year",
    "week_start": "monday",
    "reporting_timezone": "UTC",
    "event_time_tz": "utc",
    "event_time_epoch": "",
    "start_date": "",
    "end_date": "",
    "custom_kind": "absolute",
    "rel_start_n": 12,
    "rel_end_n": 0,
    "event_names": [],
    "columns": [],
    "chart_type": "auto",
    "chart_labels": False,
    "chart_value_format": "auto",
    # The y axis's own format; empty follows chart_value_format, so a chart saved before it existed looks the same.
    "chart_axis_format": "",
    # linear | log10 | asinh: where values sit on the y axis; the numbers shown stay the real ones.
    "chart_y_scale": "linear",
    "chart_grid": "major",
    # auto | show | hide; top | right | bottom; largest | smallest | az | za.
    # The order sorts lines inside each card; cards keep the order they were built in.
    "chart_legend": "auto",
    "chart_legend_position": "top",
    "chart_legend_order": "largest",
    # Line name -> {"c": palette index, "seen": ISO time}, plus "picked" and its "auto" colour
    # when someone chose one. Kept with the report so a name keeps its colour on every run.
    "chart_series_colors": {},
    "chart_title": "",
    "chart_title_locked": False,
    "catalog_lookback_days": 90,
    "event_name_cache": {},
    "catalog_lists": {},
    "layout_cache": {},
    "write_project": "",
    "write_dataset": "",
    "write_database": "",
    "write_schema": "",
    # Factcat-managed tables: the column index and its knobs.
    # ``managed_tables`` IS the registry - columns,
    # bookmarks, pin state, use counts, the config fingerprint - written
    # the moment each column's build finishes. Single-install scope, on
    # purpose: nothing in the warehouse describes this beyond the rows
    # themselves any more.
    "managed_mode": "auto",
    "managed_drop_days": 60,
    "managed_refresh_days": 7,
    "managed_lookback_days": 3,
    "managed_tables": {},
    "managed_last_sweep": "",
    "write_access_status": "",
    "bytes_cap_gb": 10,
    "query_row_limit": 1_000_000,
    "breakdown_by_series": False,
    "breakdown_column": "",
    "breakdown_expr": "",
    "breakdown_json_key": "",
    "breakdowns": [],
    # Legacy: the app no longer sends breakdown_at (per-slot value_at
    # superseded it); the key stays so old .factcat.json files load and
    # fold per slot in query._slot_breakdown.
    "breakdown_at": "rows",
    "top_n": 8,
    "include_other": True,
    "pane_chart_open": True,
    "pane_table_open": True,
    "pane_sql_open": False,
    "pane_volume_open": True,
    "layout_config_px": 0,
    "layout_config_collapsed": False,
    # Which side the query panel sits on, on every report screen: the eye finds it in one place.
    "layout_config_side": "left",
    "layout_chart_px": 0,
    # The Funnel screen's own form. It never writes an Events key, and Events
    # never writes these (FUNNEL_KEYS is what /api/funnel/save accepts).
    "funnel_steps": [],
    "funnel_window_days": 7,
    "funnel_no_limit": False,
    "funnel_range": {
        "range_mode": "last",
        "range_n": 30,
        "range_unit": "day",
        "include_current": True,
    },
    "funnel_chart_title": "",
    "funnel_chart_title_locked": False,
    # The Retention screen's own form, saved only by /api/retention/save.
    # ``retention_source`` is Setup's table (mode "setup") or another table
    # this screen alone reads; Setup's keys never change for it.
    "retention_source": {
        "mode": "setup",
        "dataset": "",
        "database": "",
        "schema": "",
        "table_name": "",
        "table": "",
        "location": "",
        "entity": "",
        "event_time": "",
        "entry_time": "",
        "event_time_tz": "utc",
        "event_time_epoch": "",
        "entity_label_plural": "",
        "columns": [],
        "lists": {},
    },
    "retention_start": {"mode": "any", "event": "", "filters": [], "sql": "", "entry_time": ""},
    "retention_return": {"mode": "event", "event": "", "filters": [], "sql": ""},
    "retention_period_days": 1,
    "retention_n_periods": 7,
    "retention_on_or_after": False,
    "retention_cohort_bucket": "auto",
    "retention_range": {
        "range_mode": "last",
        "range_n": 30,
        "range_unit": "day",
        "include_current": True,
    },
    "retention_chart_title": "",
    "retention_chart_title_locked": False,
    # Each report screen's panes and panel, under that screen's own keys
    # (Events' are the unprefixed ones above). Never part of a saved report.
    "funnel_pane_chart_open": True,
    "funnel_pane_table_open": True,
    "funnel_pane_sql_open": False,
    "funnel_layout_config_px": 0,
    "funnel_layout_config_collapsed": False,
    "funnel_layout_chart_px": 0,
    "retention_pane_chart_open": True,
    "retention_pane_cohorts_open": True,
    "retention_pane_table_open": True,
    "retention_pane_sql_open": False,
    "retention_layout_config_px": 0,
    "retention_layout_config_collapsed": False,
    "retention_layout_chart_px": 0,
    # The saved report each screen's form came from, or empty.
    "open_report_events": "",
    "open_report_funnel": "",
    "open_report_retention": "",
    # Changes whenever another report, or a new one, is opened there. After a first Save
    # it also says which page made it, for a page that never heard the answer.
    "open_report_turn_events": "",
    "open_report_turn_funnel": "",
    "open_report_turn_retention": "",
}

# What a saved Events report holds: the query, the range, the comparison and
# the chart. Never a mapping, cache, pane or layout key.
EVENTS_KEYS = (
    "event_value",
    "event_values",
    "filters",
    "series",
    "measure",
    "on",
    "of_column",
    "of_expr",
    "of_json_key",
    "window_days",
    "grain",
    "exact",
    "range_mode",
    "range_n",
    "range_unit",
    "exclude_current",
    "include_current",
    "compare",
    "compare_n",
    "compare_unit",
    "start_date",
    "end_date",
    "custom_kind",
    "rel_start_n",
    "rel_end_n",
    "chart_type",
    "chart_labels",
    "chart_value_format",
    "chart_axis_format",
    "chart_y_scale",
    "chart_grid",
    "chart_legend",
    "chart_legend_position",
    "chart_legend_order",
    "chart_series_colors",
    "chart_title",
    "chart_title_locked",
    "breakdown_by_series",
    "breakdown_column",
    "breakdown_expr",
    "breakdown_json_key",
    "breakdowns",
    "top_n",
    "include_other",
)
FUNNEL_KEYS = (
    "funnel_steps",
    "funnel_window_days",
    "funnel_no_limit",
    "funnel_range",
    "funnel_chart_title",
    "funnel_chart_title_locked",
)
RETENTION_KEYS = (
    "retention_source",
    "retention_start",
    "retention_return",
    "retention_period_days",
    "retention_n_periods",
    "retention_on_or_after",
    "retention_cohort_bucket",
    "retention_range",
    "retention_chart_title",
    "retention_chart_title_locked",
)
# The layout a report screen keeps beside its form: its save endpoint takes
# these as well, and a saved report never holds them.
LAYOUT_PREFIX = {"events": "", "funnel": "funnel_", "retention": "retention_"}
LAYOUT_SAVE_URL = {"events": "/api/save", "funnel": "/api/funnel/save", "retention": "/api/retention/save"}
EVENTS_LAYOUT_KEYS = tuple(k for k in DEFAULTS if k.startswith(("pane_", "layout_config_", "layout_chart_")))
FUNNEL_LAYOUT_KEYS = tuple(k for k in DEFAULTS if k.startswith(("funnel_pane_", "funnel_layout_"))) + ("layout_config_side",)
RETENTION_LAYOUT_KEYS = tuple(k for k in DEFAULTS if k.startswith(("retention_pane_", "retention_layout_"))) + ("layout_config_side",)
# Catalog calls the Retention screen makes about its own table carry this
# scope, so their answers never land in Setup's mapping.
RETENTION_SCOPE = "retention"
REPORT_KEYS = {"events": EVENTS_KEYS, "funnel": FUNNEL_KEYS, "retention": RETENTION_KEYS}
OPEN_REPORT_KEYS = {kind: "open_report_" + kind for kind in REPORT_KEYS}
TURN_KEYS = {kind: "open_report_turn_" + kind for kind in REPORT_KEYS}
# Each screen's chart title; "<key>_locked" says it was typed rather than automatic.
TITLE_KEYS = {"events": "chart_title", "funnel": "funnel_chart_title", "retention": "retention_chart_title"}

WAREHOUSE_KINDS = tuple(ADAPTERS)


def warehouse_kind(data: dict[str, Any] | None = None) -> str:
    raw = str((data or {}).get("kind") or "bigquery").strip().lower() or "bigquery"
    if raw not in ADAPTERS:
        raise ValueError("kind must be " + ", ".join(ADAPTERS))
    return raw


_ENTITY_PLURALS = {
    "User": "Users",
    "Customer": "Customers",
    "Account": "Accounts",
    "Subscription": "Subscriptions",
}


def entity_plural(singular: str) -> str:
    raw = (singular or "").strip()
    if not raw:
        return ""
    for key, value in _ENTITY_PLURALS.items():
        if key.lower() == raw.lower():
            return value
    if raw.endswith("s"):
        return raw
    return raw + "s"


def with_article(word: str) -> str:
    """"a" or "an" before a word, by its first letters, any case; nothing before no word."""
    if not word:
        return ""
    vowel = re.match(r"(?:[ai]|e(?!u)|o(?!ne)|u(?![sn]i|[sruit]))", word, re.I)
    return ("an " if vowel else "a ") + word


def entity_words(cfg: dict[str, Any]) -> dict[str, Any]:
    """What every screen calls the entity: the caller's label, else the
    mapped id column's own name, never a guessed word such as users."""
    label = str(cfg.get("entity_label") or "").strip()
    if label:
        many = str(cfg.get("entity_label_plural") or "").strip() or entity_plural(label)
        return {"one": label, "many": many, "heading": many[:1].upper() + many[1:], "labelled": True,
                "an_one": with_article(label.lower())}
    column = str(cfg.get("entity") or "").strip()
    if not column:
        # Nothing mapped yet: the plain noun, so an unfinished page still reads.
        return {"one": "entity", "many": "entities", "heading": "Entities", "labelled": False, "an_one": "an entity"}
    return {"one": column, "many": column, "heading": column, "labelled": False, "an_one": with_article(column)}


def config_path() -> Path:
    raw = os.environ.get(CONFIG_ENV, ".factcat.json")
    return Path(raw).expanduser().resolve()


# One reader or writer of the mapping file at a time in this process. Order:
# the reports lock is taken first and this one inside it, never the reverse.
MAPPING_LOCK = threading.RLock()


def _discard(tmp: Path) -> None:
    """Remove a temp file, read-only or not; a missing one is fine."""
    try:
        os.chmod(tmp, stat.S_IREAD | stat.S_IWRITE)
        tmp.unlink()
    except OSError:
        pass


class WriteRefused(OSError):
    """A file the app keeps could not be written. Its text is the sentence a
    page shows: the file, the reason, and ``after``, what that left behind."""

    def __init__(self, path: Path | str, reason: str, after: str = "Nothing was changed.") -> None:
        super().__init__(f"Could not write {path}: {reason}. {after}")
        self.path, self.reason, self.after = str(path), reason, after


def refused(path: Path, exc: OSError) -> WriteRefused:
    if isinstance(exc, WriteRefused):
        return exc
    return WriteRefused(path, str(exc.strerror or exc))


def swap_file(path: Path, text: str) -> None:
    """Replace ``path`` with ``text`` whole: a temp file beside it, then a
    swap, so no reader meets half a file and a failed write leaves the old
    one. The temp name is this process's own."""
    tmp = path.with_name(f"{path.stem}.{os.getpid()}.tmp{path.suffix}")
    try:
        if path.exists() and not os.access(path, os.W_OK):
            # A swap needs only the directory; a file closed to writing stays closed.
            raise PermissionError(errno.EACCES, os.strerror(errno.EACCES), str(path))
        path.parent.mkdir(parents=True, exist_ok=True)
        # One left by a refused write must not refuse the next.
        _discard(tmp)
        tmp.write_text(text, encoding="utf-8")
        if path.exists():
            # The new file would otherwise take default permissions.
            shutil.copymode(path, tmp)
        for attempt in range(5):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                # Another process has it open for a moment; that passes.
                if attempt == 4:
                    raise
                time.sleep(0.02)
    except OSError as exc:
        _discard(tmp)
        raise refused(path, exc) from exc


def rewrite(change: Callable[[dict[str, Any]], bool]) -> None:
    """Read the mapping file as it is, let ``change`` edit it in place, and
    write it back if ``change`` says it did: one step, so nothing written in
    between is lost."""
    with MAPPING_LOCK:
        path = config_path()
        if not path.is_file():
            return
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if isinstance(raw, dict) and change(raw):
            swap_file(path, json.dumps(raw, indent=2) + "\n")


def _merge(raw: dict[str, Any]) -> dict[str, Any]:
    # Deep copy: DEFAULTS holds mutable dicts (managed_tables, caches) and a
    # shallow copy hands every caller the same object to mutate.
    data = copy.deepcopy(DEFAULTS)
    for key in DEFAULTS:
        if key in raw and raw[key] is not None:
            data[key] = raw[key]
    return data


def load() -> dict[str, Any]:
    path = config_path()
    data = copy.deepcopy(DEFAULTS)
    loaded: dict[str, Any] = {}
    with MAPPING_LOCK:
        text = path.read_text(encoding="utf-8") if path.is_file() else None
    if text is not None:
        loaded = json.loads(text)
        if not isinstance(loaded, dict):
            raise ValueError("config must be a JSON object")
        data = _merge(loaded)
    if "entity_label_plural" not in loaded:
        label = str(data.get("entity_label") or "").strip()
        data["entity_label_plural"] = entity_plural(label) if label else ""
    slots = data.get("breakdowns")
    filled = isinstance(slots, list) and any(
        isinstance(item, dict)
        and (
            item.get("breakdown_column")
            or item.get("column")
            or item.get("breakdown_expr")
            or item.get("expr")
        )
        for item in slots
    )
    if not filled and (data.get("breakdown_column") or data.get("breakdown_expr")):
        data["breakdowns"] = [
            {
                "breakdown_column": data.get("breakdown_column") or "",
                "breakdown_expr": data.get("breakdown_expr") or "",
                "breakdown_json_key": data.get("breakdown_json_key") or "",
            }
        ]
    return data


def mapping_ready(cfg: dict[str, Any] | None = None) -> bool:
    data = cfg if cfg is not None else load()
    kind = warehouse_kind(data)
    shared = ("table", "entity", "event_time")
    if kind == "snowflake":
        keys = (
            "account",
            "user",
            "warehouse",
            "database",
            "schema",
        ) + shared
        if str(data.get("snowflake_auth") or "key_pair").strip() != "externalbrowser":
            keys = keys + ("private_key_path",)
    else:
        keys = ("project", "location") + shared
    return all(str(data.get(key) or "").strip() for key in keys)


def merged_with(data: dict[str, Any]) -> dict[str, Any]:
    """The mapping ``save(data)`` would write: a key the form leaves out keeps its stored value."""
    merged = load()
    for key in DEFAULTS:
        if key in data and data[key] is not None and key != "catalog_lists":
            merged[key] = data[key]
    if isinstance(data.get("catalog_lists"), dict):
        # Per list, so two Setup tabs or posts landing out of order cannot drop
        # a list the other fetched; None drops that one list.
        stored = merged.get("catalog_lists")
        lists = dict(stored) if isinstance(stored, dict) else {}
        lists.update(data["catalog_lists"])
        merged["catalog_lists"] = {k: v for k, v in lists.items() if v is not None}
    for key in ("thousand_sep", "decimal_sep"):
        merged.pop(key, None)
    return merged


def save(data: dict[str, Any]) -> None:
    # Read, merge and write as one step: two saves of different keys both land.
    with MAPPING_LOCK:
        merged = merged_with(data)
        swap_file(config_path(), json.dumps(merged, indent=2) + "\n")
