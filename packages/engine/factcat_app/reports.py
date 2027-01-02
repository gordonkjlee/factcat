"""Saved reports: named copies of a screen's form, in a file beside the mapping.

The flat keys in the mapping file stay each screen's working copy, written by
whatever writes them already. A saved report is a separate copy that changes
only when asked to, and holds that kind's form keys and nothing else. The file
is the app's own and not a public format. Nothing here generates SQL or asks a
warehouse.
"""

from __future__ import annotations

import copy
import json
import os
import secrets
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import prefs as prefs_mod
from . import saves
from .config import (
    DEFAULTS,
    OPEN_REPORT_KEYS,
    TURN_KEYS,
    REPORT_KEYS,
    TITLE_KEYS,
    WriteRefused,
    config_path,
    load,
    refused,
    save,
    swap_file,
)
from .filters import FILTER_OP_META
from .query import (
    _caption_day,
    _case_sensitive,
    _include_current,
    _now_in_zone,
    _report_range_form,
    _tokens_from_row,
    card_mode,
    range_words,
    window_days,
)

REPORTS_ENV = "FACTCAT_REPORTS"
REPORTS_FILE = ".factcat.reports.json"
VERSION = 1
NAME_MAX = 120
COPY_SUFFIX = " (copy)"
KIND_LABELS = {"events": "Events", "funnel": "Funnel", "retention": "Retention"}
KIND_URLS = {"events": "/events", "funnel": "/funnel", "retention": "/retention"}
_RANGE_KEYS = {"events": None, "funnel": "funnel_range", "retention": "retention_range"}

NOT_SAVED = "Not saved"
# Beside an autosaved form: the id of the report the page is showing, empty
# for one not saved. A tab left behind must not write over what is open now.
SHOWN_KEY = "shown_report"
# When that report was last saved, as the page knows it.
SHOWN_AT_KEY = "shown_saved_at"
# The mapping's turn for that screen when the page was drawn.
TURN_KEY = "page_turn"
# Which load of the page is saving, the place of this save among its own, and
# whether that page has since been reloaded.
PAGE_KEY = "page_id"
PAGE_ORDER_KEY = "page_order"
PAGE_LEFT_KEY = "page_left"
# Why its last save was refused, as that page already said.
PAGE_TOLD_KEY = "page_told"
# The pages this one replaced whose saves may still be on the way.
PAGE_BEFORE_KEY = "page_before"
MOVED_ON = (
    "Another tab opened a different report here, so changes in this tab are kept only when you press Save. "
    "Reload the page to see the other report."
)
CHANGED_ELSEWHERE = (
    "This report was changed or deleted in another tab, so it was not saved. "
    "Use Save as new report to keep what is on this page."
)
# The same two on a page reloaded since, which does not show that change any more. It does
# not say when its report was saved, so the second is only ever about a deleted one.
NOT_KEPT = {
    MOVED_ON: "Another tab opened a different report here, so your last change was not kept.",
    CHANGED_ELSEWHERE: "This report was deleted in another tab, so your last change was not kept.",
}
NOT_REVERTED = (
    "Another tab opened a different report here, so nothing was reverted. "
    "Reload the page to see the other report."
)
UNSAVED_CHANGES = "Unsaved changes"


class ReportsError(ValueError):
    """A request the store refused."""


class ReportsUnreadable(ReportsError):
    """The file is there and is not ours to rewrite. The cause comes first
    and the file's path last, so the cause shows where there is little room;
    ``advice`` says what the person can do about it."""

    def __init__(self, cause: str, path: Path, advice: str = "") -> None:
        super().__init__(f"{cause} File: {path}")
        self.cause = cause
        self.path = str(path)
        self.advice = advice or (
            "Saved reports cannot be listed or saved until it is repaired or moved away. "
            "Factcat will not write over it."
        )


class ReportsWriteError(ReportsError):
    """A file could not be written; what was there stands."""


# One reader or writer at a time: a save reads the whole list and swaps the
# whole file. Taken before the mapping file's lock, never inside it.
_lock = threading.RLock()
# Deleted reports, for Undo: its place, the report, the form its screen showed if it was
# open there, and the pages whose Save may still be on its way. Gone when the process ends,
# on purpose.
_deleted: dict[str, tuple[int, dict[str, Any], Any, list[str]]] = {}
# The latest save written for each page, newest page last. One that lands behind it
# is older than what the file holds; a page its reload has written for is done.
_latest: dict[str, float] = {}
_LATEST_PAGES = 256
_PAGES_BEFORE = 8
_DONE = 1e18
# The report each page's latest Save wrote, its place and when: an earlier one landing after it is older.
_saves: dict[str, tuple[str, float, str]] = {}
# Reports deleted since the app started: a page whose Save made one is not about it again after Undo.
_ever_deleted: set[str] = set()


def reports_path() -> Path:
    raw = os.environ.get(REPORTS_ENV)
    if raw:
        return Path(raw).expanduser().resolve()
    return config_path().with_name(REPORTS_FILE)


def _valid(report: Any) -> bool:
    return (
        isinstance(report, dict)
        and isinstance(report.get("id"), str)
        and bool(report["id"])
        and report.get("kind") in REPORT_KEYS
        and isinstance(report.get("form"), dict)
    )


def _read() -> list[dict[str, Any]]:
    path = reports_path()
    try:
        with _lock:
            if not path.is_file():
                return []
            text = path.read_text(encoding="utf-8")
        data = json.loads(text)
    except (OSError, ValueError) as exc:
        raise ReportsUnreadable("The reports file is not valid JSON.", path) from exc
    version = data.get("version") if isinstance(data, dict) else None
    if isinstance(version, bool) or not isinstance(version, int):
        raise ReportsUnreadable("Not a Factcat reports file.", path)
    if version > VERSION:
        raise ReportsUnreadable(
            "The reports file was written by a newer Factcat.",
            path,
            "Update Factcat to list and save reports. This version will not write over the file.",
        )
    if version != VERSION:
        raise ReportsUnreadable("Not a reports file this Factcat reads.", path)
    reports = data.get("reports")
    # A row we cannot place is refused whole: writing without it would lose it.
    if not isinstance(reports, list) or not all(_valid(r) for r in reports):
        raise ReportsUnreadable("Not a Factcat reports file.", path)
    return reports


def _write(reports: list[dict[str, Any]]) -> None:
    path = reports_path()
    try:
        swap_file(path, json.dumps({"version": VERSION, "reports": reports}, indent=2) + "\n")
    except WriteRefused as exc:
        raise ReportsWriteError(str(exc)) from exc


def _save_mapping(data: dict[str, Any], undo: list[dict[str, Any]] | None = None, opens: str = "") -> None:
    """Write a screen's working copy. If that fails after the reports file
    was written, ``undo`` (the list as it was) goes back, so the two files
    never disagree about what was saved. ``opens`` is the kind whose screen it
    gives something else to show."""
    if opens:
        data = {**data, TURN_KEYS[opens]: secrets.token_urlsafe(6)}
    try:
        save(data)
    except OSError as exc:
        if undo is not None:
            _write(undo)
        raise ReportsWriteError(str(refused(config_path(), exc))) from exc


def _kind(raw: Any) -> str:
    if raw not in REPORT_KEYS:
        raise ReportsError("kind must be " + ", ".join(REPORT_KEYS))
    return raw


def _find(reports: list[dict[str, Any]], report_id: Any) -> dict[str, Any] | None:
    for report in reports:
        if report_id and report["id"] == report_id:
            return report
    return None


def _need(reports: list[dict[str, Any]], report_id: Any) -> dict[str, Any]:
    report = _find(reports, report_id)
    if report is None:
        raise ReportsError("That report no longer exists.")
    return report


def _of_kind(reports: list[dict[str, Any]], kind: str, report_id: Any) -> dict[str, Any] | None:
    report = _find(reports, report_id)
    return report if report is not None and report["kind"] == kind else None


def _open_report(reports: list[dict[str, Any]], kind: str, cfg: dict[str, Any]) -> dict[str, Any] | None:
    return _of_kind(reports, kind, cfg.get(OPEN_REPORT_KEYS[kind]))


def _pages_before(page: dict[str, Any]) -> list[str]:
    """The pages this one replaced whose saves may still be on the way, nearest first."""
    return str(page.get(PAGE_BEFORE_KEY) or "").split()[:_PAGES_BEFORE]


def turn(kind: str) -> str:
    """Names what that screen has open now, then the page whose first Save made it, if one did.
    The name changes when something else is opened there, not when that Save gives it an id."""
    return str(load().get(TURN_KEYS[kind]) or "")


def _same_turn(kind: str, page: dict[str, Any]) -> bool:
    return str(page.get(TURN_KEY) or "").partition(" ")[0] == turn(kind).partition(" ")[0]


def _shown_by(kind: str, page: dict[str, Any], open_id: str) -> str:
    """The report a page is about: the one it names. One that names none is about the open
    one only if its own first Save made that, unheard. A caller with no page means the open one."""
    shown = page.get(SHOWN_KEY)
    if shown is None:
        return open_id
    maker = turn(kind).partition(" ")[2]
    mine = maker in (str(page.get(PAGE_KEY) or ""), *_pages_before(page))
    if not shown and maker and mine and _same_turn(kind, page):
        return open_id
    return str(shown)


def up_to_date(body: dict[str, Any], kind: str) -> bool:
    """Whether nothing else was opened on that screen since the page was drawn."""
    with _lock:
        return not _left_behind(kind, body, str(load().get(OPEN_REPORT_KEYS[kind]) or ""))


def _left_behind(kind: str, page: dict[str, Any], open_id: str) -> bool:
    """Another tab, or this one since, opened something else on that screen. Two unsaved
    reports both have no id, so only the turn tells them apart."""
    if _shown_by(kind, page, open_id) != open_id:
        return True
    return not open_id and page.get(TURN_KEY) is not None and not _same_turn(kind, page)


def _changed_elsewhere(reports: list[dict[str, Any]], kind: str, shown: str, page: dict[str, Any]) -> bool:
    """Whether the report a tab left behind shows was saved or deleted since that tab read
    it. Only a deletion is certain for a caller that does not say when it was saved."""
    report = _of_kind(reports, kind, shown)
    known = page.get(SHOWN_AT_KEY)
    if not shown or report is None:
        return bool(shown)
    # The page may not have heard yet of its own last Save, or of one before it.
    own = [_saves.get(one, ("", 0, "")) for one in (str(page.get(PAGE_KEY) or ""), *_pages_before(page))]
    return known is not None and report.get("saved_at") not in (known, *(at for made, _, at in own if made == shown))


def _name(report: dict[str, Any]) -> str:
    return str(report.get("name") or "")


def _stamp() -> str:
    return datetime.now(timezone.utc).isoformat()


def _new_id(reports: list[dict[str, Any]]) -> str:
    taken = {r["id"] for r in reports} | set(_deleted)
    while True:
        token = secrets.token_urlsafe(6)
        if token not in taken:
            return token


def form_of(kind: str, source: dict[str, Any]) -> dict[str, Any]:
    """That kind's form keys from ``source``, a missing one at its default."""
    return {
        key: copy.deepcopy(DEFAULTS[key] if source.get(key) is None else source[key])
        for key in REPORT_KEYS[kind]
    }


def _canon(value: Any) -> Any:
    # A page posts "30" where the file holds 30; they are the same form.
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return str(int(value)) if float(value).is_integer() else repr(float(value))
    if isinstance(value, dict):
        return {str(k): _canon(v) for k, v in sorted(value.items(), key=lambda kv: str(kv[0]))}
    if isinstance(value, (list, tuple)):
        return [_canon(v) for v in value]
    return "" if value is None else value


_PROPERTY_MEASURES = {"sum", "property_average", "median", "distinct"}
_DAY_GRAINS = {"day", "hour", "hour_of_day"}


def _on(raw: Any) -> bool:
    return raw in (True, "true", "on", "1", 1)


def _nothing(value: Any) -> bool:
    return value is None or value is False or value in ("", [], {})


def _prune(value: Any) -> Any:
    """``value`` without what the page spells as nothing, so a key that is
    missing and a key that is empty are one spelling."""
    if isinstance(value, dict):
        kept = {key: _prune(item) for key, item in value.items()}
        return {key: item for key, item in kept.items() if not _nothing(item)}
    if isinstance(value, list):
        return [_prune(item) for item in value]
    return value.strip() if isinstance(value, str) else value


def _slots(listed: Any, fallback: dict[str, Any]) -> list[dict[str, Any]]:
    """Breakdown slots, the page's defaults read as unset. The single
    ``breakdown_column`` beside them is the first slot's mirror."""
    slots = [_prune(s) for s in listed if isinstance(s, dict)] if isinstance(listed, list) else []
    slots = [s for s in slots if s.get("breakdown_column") or s.get("breakdown_expr")]
    if not slots:
        one = _prune({k: fallback.get(k) for k in ("breakdown_column", "breakdown_expr", "breakdown_json_key")})
        slots = [one] if one.get("breakdown_column") or one.get("breakdown_expr") else []
    for slot in slots:
        for key, unset in (("value_at", "event"), ("if_missing", "null")):
            if slot.get(key) == unset:
                del slot[key]
    return slots


def _filter(raw: dict[str, Any]) -> dict[str, Any]:
    """A filter row without what the page fills in for itself: the column's
    type from the catalogue, the default operator, the default case rule."""
    row = _prune(raw)
    row.pop("type", None)
    op = str(row.pop("op", "") or "is")
    row.pop("case_sensitive", None)
    if op != "is":
        row["op"] = op
    if _case_sensitive(raw, op):
        row["case_sensitive"] = True
    return row


def _card(raw: dict[str, Any]) -> dict[str, Any]:
    filters = [_filter(row) for row in raw.get("filters") or [] if isinstance(row, dict)]
    return {"event": raw.get("event"), "filters": filters}


# An offset the Compare menu may spell either way round.
_OFFSET_UNITS = {"year": (12, "month"), "quarter": (3, "month"), "week": (7, "day")}


def _offset(form: dict[str, Any]) -> list[Any]:
    unit = str(form.get("compare_unit") or "")
    try:
        n = int(form.get("compare_n") or 1)
    except (TypeError, ValueError):
        return ["offset", form.get("compare_n"), unit]
    times, base = _OFFSET_UNITS.get(unit, (1, unit))
    return ["offset", n * times, base]


def _unit(raw: dict[str, Any], top: dict[str, Any], by_series: bool) -> dict[str, Any]:
    """One series as the page posts it: its cards, a measure that is not the
    default, and only the fields that measure reads."""
    src = raw if raw.get("measure") else {**top, **{k: v for k, v in raw.items() if not _nothing(v)}}
    measure = str(src.get("measure") or "uniques")
    if measure == "average" and src.get("on") == "property":
        measure = "property_average"
    members = raw.get("members") or raw.get("any_of")
    if raw.get("kind") == "any_of" or isinstance(members, list):
        out: dict[str, Any] = {"members": [_prune(_card(m)) for m in members or [] if isinstance(m, dict)]}
    else:
        out = _card(raw)
    if measure != "uniques":
        out["measure"] = measure
    if measure == "active":
        out["window_days"] = src.get("window_days") or 7
    if measure in _PROPERTY_MEASURES:
        out.update({key: src.get(key) for key in ("of_column", "of_expr", "of_json_key")})
    if by_series:
        out["breakdowns"] = _slots(raw.get("breakdowns"), raw)
    return _prune(out)


def _events_essence(form: dict[str, Any]) -> dict[str, Any]:
    """An Events form as the page posts it once loaded, so a stored form and
    the page's own spelling of it compare equal: mirrors of the first series
    and slot, an automatic title, an empty card and range fields the chosen
    range does not read are left out."""
    by_series = _on(form.get("breakdown_by_series"))
    top = {key: form.get(key) for key in ("measure", "on", "of_column", "of_expr", "of_json_key", "window_days")}
    listed = [u for u in form.get("series") or [] if isinstance(u, dict)]
    if not listed:
        names = [n for n in form.get("event_values") or [] if n] or [form.get("event_value") or ""]
        filters = form.get("filters") or []
        if len(names) > 1:
            listed = [{"kind": "any_of", "members": [{"event": n, "filters": filters} for n in names]}]
        else:
            listed = [{"event": names[0], "filters": filters}]
    series = [unit for unit in (_unit(u, top, by_series) for u in listed) if unit]

    grain = str(form.get("grain") or "day")
    when = _when(form, grain)

    compare = str(form.get("compare") or "")
    return {
        "series": series,
        "breakdowns": _slots(form.get("breakdowns"), form),
        "by_series": by_series,
        "grain": grain,
        "exact": _on(form.get("exact")),
        "when": when,
        "compare": _offset(form) if compare == "offset" else [compare],
        "title": _title(form, "events"),
        "chart": [form.get("chart_type"), form.get("chart_value_format"),
                  form.get("chart_axis_format") or form.get("chart_value_format"), form.get("chart_grid"),
                  form.get("chart_y_scale") or "linear"],
        "legend": _legend(form),
        "colours": _picked_colours(form),
        "labels": _on(form.get("chart_labels")),
        "top_n": form.get("top_n"),
        "other": _on(form.get("include_other")),
    }


def _legend(form: dict[str, Any]) -> list[Any]:
    """The legend's settings, with a missing key read as its default. Where a
    hidden legend sits means nothing; the order still orders the lines and the table."""
    show = form.get("chart_legend") or "auto"
    position = None if show == "hide" else form.get("chart_legend_position") or "top"
    return [show, position, form.get("chart_legend_order") or "largest"]


def _picked_colours(form: dict[str, Any]) -> dict[str, Any]:
    """Only a colour someone chose: the ones a run remembers by itself are not a change."""
    raw = form.get("chart_series_colors")
    if not isinstance(raw, dict):
        return {}
    return {str(name): entry.get("c") for name, entry in raw.items()
            if isinstance(entry, dict) and entry.get("picked")}


def _when(form: dict[str, Any], grain: str) -> dict[str, Any]:
    """A range by what it covers: only the fields its mode reads."""
    mode = str(form.get("range_mode") or "last")
    when: dict[str, Any] = {"mode": mode, "unit": form.get("range_unit")}
    if mode == "last":
        include = _on(form.get("include_current"))
        if grain in _DAY_GRAINS:
            include = include or not _on(form.get("exclude_current"))
        when.update(n=form.get("range_n"), include=include)
    elif mode == "custom" and form.get("custom_kind") == "relative":
        when.update(kind="relative", first=form.get("rel_start_n"), last=form.get("rel_end_n"))
    elif mode == "custom":
        when.update(kind="absolute", first=form.get("start_date"), last=form.get("end_date"))
    return when


def _range_object(raw: Any) -> dict[str, Any]:
    """Funnel's or Retention's range as its control reads it back, at day
    grain: a missing field takes the control's own default, and a missing
    include follows the unit as the run does."""
    got = raw if isinstance(raw, dict) else {}
    flat = {"range_mode": "last", "range_n": 30, "range_unit": "day", **got}
    include = _include_current(flat, "day")
    flat.update(include_current=include, exclude_current=not include)
    return _when(flat, "day")


def _title(form: dict[str, Any], kind: str) -> list[Any]:
    """A typed title, or none: an automatic one follows the form."""
    key = TITLE_KEYS[kind]
    return [True, form.get(key)] if _on(form.get(key + "_locked")) else [False]


def _step(raw: Any) -> dict[str, Any]:
    """A Funnel step with only the fields its mode reads."""
    step = raw if isinstance(raw, dict) else {}
    if card_mode(step) == "sql":
        out = {"sql": step.get("sql")}
    else:
        out = {"event": step.get("event"), "filters": _card_filters({"filters": step.get("filters") or []})["filters"]}
    return _prune({**out, "label": step.get("label")})


def _funnel_essence(form: dict[str, Any]) -> dict[str, Any]:
    """A Funnel form as the page posts it: a step with nothing in it, the
    window's days under No limit and an automatic title are left out."""
    no_limit = _on(form.get("funnel_no_limit"))
    return {
        "steps": [step for step in map(_step, form.get("funnel_steps") or []) if step],
        "window": ["none"] if no_limit else ["days", form.get("funnel_window_days")],
        "when": _range_object(form.get("funnel_range")),
        "title": _title(form, "funnel"),
    }


# What the Retention screen works out for itself about another table: the
# lists it offers, the columns, the dataset's location and the epoch unit.
_SOURCE_DERIVED = ("lists", "columns", "location", "event_time_epoch")


def _source(raw: Any) -> dict[str, Any]:
    """Retention's table: Setup's, or another one by what was picked for it."""
    src = raw if isinstance(raw, dict) else {}
    if src.get("mode") != "table":
        return {"mode": "setup"}
    return _prune({key: value for key, value in src.items() if key not in _SOURCE_DERIVED})


def _retention_card(raw: Any, start: bool) -> dict[str, Any]:
    card = raw if isinstance(raw, dict) else {}
    mode = card_mode(card)
    if mode == "sql":
        out: dict[str, Any] = {"mode": "sql", "sql": card.get("sql")}
    else:
        out = {"mode": mode, "filters": _card_filters({"filters": card.get("filters") or []})["filters"]}
        if mode == "event":
            out["event"] = card.get("event")
    if start:
        out["entry_time"] = card.get("entry_time")
    return _prune(out)


def _retention_essence(form: dict[str, Any]) -> dict[str, Any]:
    """A Retention form as the page posts it: what the source table's
    pickers worked out, fields a card's mode does not read and an automatic
    title are left out."""
    return {
        "source": _source(form.get("retention_source")),
        "start": _retention_card(form.get("retention_start"), start=True),
        "return": _retention_card(form.get("retention_return"), start=False),
        "period": form.get("retention_period_days"),
        "periods": form.get("retention_n_periods"),
        "on_or_after": _on(form.get("retention_on_or_after")),
        "bucket": form.get("retention_cohort_bucket"),
        "when": _range_object(form.get("retention_range")),
        "title": _title(form, "retention"),
    }


def _card_filters(card: Any) -> Any:
    """A Funnel step or Retention card, its filters spelled one way: a list
    saved as one "a, b" string and the same list as values are one filter."""
    if not isinstance(card, dict) or not isinstance(card.get("filters"), list):
        return card
    rows = []
    for raw in card["filters"]:
        if not isinstance(raw, dict):
            continue
        row = _filter(raw)
        if FILTER_OP_META.get(row.get("op", "is"), {}).get("value") == "list":
            row.pop("value", None)
            row["values"] = _tokens_from_row(raw)
        rows.append(row)
    return {**card, "filters": rows}


_ESSENCE = {"events": _events_essence, "funnel": _funnel_essence, "retention": _retention_essence}


def _essence(kind: str, source: dict[str, Any]) -> Any:
    return _canon(_ESSENCE[kind](form_of(kind, source)))


def same_form(kind: str, one: dict[str, Any], other: dict[str, Any]) -> bool:
    """Whether two forms are the same report: both go through one loader."""
    return _essence(kind, one) == _essence(kind, other)


def clean_name(raw: Any) -> str:
    return " ".join(str(raw or "").split())[:NAME_MAX].strip()


def _copy_name(name: str) -> str:
    return (name[: NAME_MAX - len(COPY_SUFFIX)].rstrip() + COPY_SUFFIX).strip()


def default_name(kind: str, form: dict[str, Any]) -> str:
    """The chart's title, else the kind (and the range, but for Events)."""
    title = clean_name(form.get(TITLE_KEYS[kind]))
    if title or kind == "events":
        return title or KIND_LABELS[kind]
    words = range_words(form, _RANGE_KEYS[kind])["text"]
    return clean_name(" · ".join(part for part in (KIND_LABELS[kind], words) if part))


def saved_label(stamp: Any, user: dict[str, Any] | None = None) -> str:
    """When a report was last saved, in the reporting time zone."""
    user = prefs_mod.load() if user is None else user
    try:
        now = _now_in_zone(user)
        at = datetime.fromisoformat(str(stamp)).astimezone(now.tzinfo)
    except ValueError:
        return ""
    return f"{_caption_day(at.date(), now.date())}, {prefs_mod.format_clock(at.hour, at.minute, user)}"


def _describe(kind: str, report: dict[str, Any] | None, changed: bool, user: dict[str, Any]) -> dict[str, Any]:
    out = {
        "kind": kind,
        "id": "",
        "name": "",
        "state": "unsaved",
        "label": NOT_SAVED,
        "saved_label": "",
        "saved_at": "",
        "error": "",
        "reason": "",
        "turn": "",
    }
    if report is not None:
        when = saved_label(report.get("saved_at"), user)
        out.update(
            id=report["id"],
            name=_name(report),
            state="changed" if changed else "saved",
            label=UNSAVED_CHANGES if changed else ("Saved " + when).strip(),
            saved_label=when,
            saved_at=str(report.get("saved_at") or ""),
        )
    return out


def state(
    kind: str,
    cfg: dict[str, Any] | None = None,
    form: dict[str, Any] | None = None,
    user: dict[str, Any] | None = None,
    page: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """What the strip says: not saved, saved, or changed since. ``form`` is
    the form in front of the user where the page has not written it yet. ``page``
    names the report that tab shows: the answer is about that one, never about
    one another tab opened."""
    kind = _kind(kind)
    cfg = load() if cfg is None else cfg
    user = prefs_mod.load() if user is None else user
    try:
        reports = _read()
    except ReportsUnreadable as exc:
        out = _describe(kind, None, False, user)
        out.update(error=str(exc), reason=exc.cause)
        return out
    report = _open_report(reports, kind, cfg)
    open_id = report["id"] if report else ""
    behind = _left_behind(kind, page or {}, open_id)
    if behind:
        shown = _shown_by(kind, page or {}, open_id)
        report = _of_kind(reports, kind, shown)
        if shown and report is None:
            raise ReportsError(MOVED_ON)
    working = cfg if form is None else form
    changed = report is not None and not same_form(kind, working, report["form"])
    return {**_describe(kind, report, changed, user), "turn": "" if behind else turn(kind)}


# Keys a page keeps by itself and the essence leaves out (a line's remembered colour).
# They follow the working copy into the open report while the two say the same.
RIDE_ALONG = {"events": ("chart_series_colors",)}


def _remember(pages: dict[str, Any], page: str, value: Any) -> None:
    if not page:
        return
    pages.pop(page, None)
    pages[page] = value
    if len(pages) > _LATEST_PAGES:
        del pages[next(iter(pages))]


def _saved_from(page: str, place: float) -> None:
    _remember(_latest, page, max(place, _latest.get(page, 0)))


def _place(page: dict[str, Any]) -> float:
    order = page.get(PAGE_ORDER_KEY)
    return _DONE if page.get(PAGE_LEFT_KEY) is True else order if isinstance(order, int) else 0


def _behind(page: dict[str, Any]) -> bool:
    """A newer save of that page, or one of the page that replaced it, is already written."""
    latest = _latest.get(str(page.get(PAGE_KEY) or ""), 0)
    return latest > _place(page) or latest >= _DONE


def finish_page(page: dict[str, Any]) -> None:
    """That page's form was replaced on purpose: a save still on the way, its own or
    of a page it replaced, is ignored."""
    with _lock:
        for one in (str(page.get(PAGE_KEY) or ""), *_pages_before(page)):
            _saved_from(one, _DONE)


def keep_working_copy(kind: str, form: dict[str, Any]) -> dict[str, Any]:
    """A screen's autosave: that kind's keys into the mapping file and no
    others. A saved report takes only the ride-along keys, and only while it
    says the same as the working copy; its saved time stays. Answers with
    what the strip now says."""
    kind = _kind(kind)
    with _lock:
        if _behind(form):
            return state(kind)
        if form.get(SHOWN_KEY) is not None:
            open_id = state(kind)["id"]
            if _left_behind(kind, form, open_id):
                late = _changed_elsewhere(_read(), kind, str(form[SHOWN_KEY]), form)
                why = CHANGED_ELSEWHERE if late else MOVED_ON
                if form.get(PAGE_LEFT_KEY) is True and form.get(PAGE_TOLD_KEY) != why:
                    why = NOT_KEPT[why]
                raise ReportsError(why)
        try:
            _save_mapping({key: form[key] for key in REPORT_KEYS[kind] if form.get(key) is not None})
        except ReportsWriteError as exc:
            saves.not_written(kind, str(exc))
            raise
        saves.wrote(kind)
        _saved_from(str(form.get(PAGE_KEY) or ""), _place(form))
        for one in _pages_before(form):
            _saved_from(one, _DONE)
        _ride_along(kind)
        return state(kind)


def _ride_along(kind: str) -> None:
    keys = RIDE_ALONG.get(kind, ())
    if not keys:
        return
    cfg = load()
    try:
        reports = _read()
    except ReportsUnreadable:
        return
    report = _open_report(reports, kind, cfg)
    if report is None or not same_form(kind, cfg, report["form"]):
        return
    moved = {key: cfg[key] for key in keys if cfg.get(key) and report["form"].get(key) != cfg[key]}
    if moved:
        report["form"].update(moved)
        _write(reports)


def listing(cfg: dict[str, Any] | None = None, user: dict[str, Any] | None = None) -> dict[str, Any]:
    """Every saved report, newest save first, with what each screen has open."""
    cfg = load() if cfg is None else cfg
    user = prefs_mod.load() if user is None else user
    try:
        reports = _read()
    except ReportsUnreadable as exc:
        return {"error": exc.cause, "advice": exc.advice, "path": exc.path, "rows": []}
    now = _now_in_zone(user)
    today = now.date()
    rows = []
    for at, report in enumerate(reports):
        kind = report["kind"]
        form = {**report["form"], **_calendar(user)}
        dates = range_words(form, _RANGE_KEYS[kind], today)
        opened = ""
        if cfg.get(OPEN_REPORT_KEYS[kind]) == report["id"]:
            opened = "open" if same_form(kind, cfg, report["form"]) else "changed"
        rows.append(
            {
                "id": report["id"],
                "kind": kind,
                "kind_label": KIND_LABELS[kind],
                "name": _name(report),
                "dates": dates["text"],
                "dates_key": _dates_key(form, _RANGE_KEYS[kind], dates["fixed"], now),
                "fixed": dates["fixed"],
                "saved_at": str(report.get("saved_at") or ""),
                "saved_label": saved_label(report.get("saved_at"), user),
                "open": opened,
                "at": at,
            }
        )
    # Saves in the same second list the later one first.
    rows.sort(key=lambda row: (row["saved_at"], row.pop("at")), reverse=True)
    return {"error": "", "advice": "", "path": "", "rows": rows}


def _dates_key(form: dict[str, Any], key: str | None, fixed: bool, now: datetime) -> str:
    """What the Dates column sorts by: ranges that move with today first,
    shortest first, then typed dates by their first day."""
    try:
        first, last = window_days(_report_range_form(form, key) if key else form, now)
    except (TypeError, ValueError, OverflowError):
        return "2"
    if fixed:
        return "1:" + first.isoformat()
    return f"0:{((last or now.date()) - first).days + 1:06d}"


def _calendar(user: dict[str, Any]) -> dict[str, Any]:
    return {key: user[key] for key in ("week_start", "reporting_timezone") if user.get(key)}


def save_current(
    kind: str,
    form: dict[str, Any] | None = None,
    name: Any = "",
    as_new: bool = False,
    page: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Save the form in front of the user: a new report the first time (or
    when asked for one), over the report the page shows after that. The working copy
    takes the form too, unless the page has saved a newer one there since, or it
    belongs to a report another tab opened."""
    kind = _kind(kind)
    page = page or {}
    page_id = str(page.get(PAGE_KEY) or "")
    with _lock:
        cfg = load()
        reports = _read()
        before = copy.deepcopy(reports)
        clean = form_of(kind, cfg if form is None else form)
        opened = _open_report(reports, kind, cfg)
        open_id = opened["id"] if opened else ""
        behind = _left_behind(kind, page, open_id)
        # What it, or a page before it, last wrote.
        saved, place, _ = _saves.get(page_id) or next(
            ((made, 0, at) for one in _pages_before(page) if one in _saves for made, _, at in [_saves[one]]), ("", 0, "")
        )
        # The report the page names, whatever is open. One that names none has not been saved,
        # or its first Save made a report it has not heard of.
        shown = str(page.get(SHOWN_KEY) or "")
        made = "" if saved in _ever_deleted else saved
        if behind and _changed_elsewhere(reports, kind, made, {**page, SHOWN_AT_KEY: ""}):
            # Another tab saved it since, and this page never showed it: a report of its own.
            made = ""
        source = _of_kind(reports, kind, shown or (made if behind else open_id))
        report = None if as_new else source
        if report is not None and saved == report["id"] and place > _place(page):
            return report
        if not as_new and not shown and saved and report is None and place > _place(page):
            # Older than a Save of the same report, which was deleted since.
            raise ReportsError(CHANGED_ELSEWHERE)
        # Two tabs on the open report save over each other; one left behind cannot see it is
        # late, and one that does not say what it knows may be.
        unsaid = shown and page.get(SHOWN_AT_KEY) is None
        if behind and not as_new and (unsaid or _changed_elsewhere(reports, kind, shown, page)):
            gone = _deleted.get(shown)
            if gone and page_id in gone[3] and page.get(SHOWN_AT_KEY) == gone[1].get("saved_at"):
                # Pressed before the delete, by a page no longer there to be told: Undo brings it back.
                gone[1]["form"] = clean
            raise ReportsError(CHANGED_ELSEWHERE)
        now = _stamp()
        if report is None:
            named = clean_name(name) or default_name(kind, clean)
            # Made from a report and given no name of its own, it says it is the copy.
            if as_new and source is not None and named == _name(source):
                named = _copy_name(named)
            report = {
                "id": _new_id(reports),
                "kind": kind,
                "name": named,
                "form": clean,
                "created_at": now,
                "saved_at": now,
            }
            reports.append(report)
        else:
            report["form"] = clean
            report["saved_at"] = now
        # The report first: a write that fails leaves the working copy alone.
        _write(reports)
        if not as_new:
            _remember(_saves, page_id, (report["id"], _place(page), report["saved_at"]))
            for one in _pages_before(page):
                _remember(_saves, one, (report["id"], _DONE, report["saved_at"]))
        late = _behind(page)
        # A late one opens its report only if it was the first Save of what is still there.
        if behind or (late and (open_id or shown or as_new)):
            return report
        opened = {OPEN_REPORT_KEYS[kind]: report["id"]}
        # A first Save names what is already there; Save as new opens another report.
        moves = kind if open_id not in ("", report["id"]) else ""
        if not open_id:
            opened[TURN_KEYS[kind]] = turn(kind).partition(" ")[0] + " " + (page_id or "-")
        _save_mapping(opened if late else {**clean, **opened}, undo=before, opens=moves)
        _saved_from(page_id, _place(page))
        for one in _pages_before(page):
            _saved_from(one, _DONE)
        return report


def rename(report_id: Any, name: Any) -> dict[str, Any]:
    with _lock:
        reports = _read()
        report = _need(reports, report_id)
        report["name"] = clean_name(name) or default_name(report["kind"], report["form"])
        _write(reports)
        return report


def duplicate(report_id: Any) -> dict[str, Any]:
    with _lock:
        reports = _read()
        source = _need(reports, report_id)
        now = _stamp()
        report = {
            **copy.deepcopy(source),
            "id": _new_id(reports),
            "name": _copy_name(_name(source)),
            "created_at": now,
            "saved_at": now,
        }
        reports.append(report)
        _write(reports)
        return report


def delete(report_id: Any, page: dict[str, Any] | None = None) -> dict[str, Any]:
    """Remove a report at once, keeping it in memory for Undo. A screen that
    had it open keeps its form, as a report that is not saved. ``page`` names the
    pages before it whose Save may still be on its way."""
    with _lock:
        cfg = load()
        reports = _read()
        before = copy.deepcopy(reports)
        report = _need(reports, report_id)
        at = reports.index(report)
        key = OPEN_REPORT_KEYS[report["kind"]]
        was_open = cfg.get(key) == report["id"]
        reports.pop(at)
        _write(reports)
        if was_open:
            _save_mapping({key: ""}, undo=before, opens=report["kind"])
        shown = _essence(report["kind"], cfg) if was_open else None
        _deleted[report["id"]] = (at, report, shown, _pages_before(page or {}))
        _ever_deleted.add(report["id"])
        return report


def undo_delete(report_id: Any) -> dict[str, Any]:
    with _lock:
        if report_id not in _deleted:
            raise ReportsError("That delete can no longer be undone.")
        at, report, shown, _ = _deleted[report_id]
        reports = _read()
        before = copy.deepcopy(reports)
        reports.insert(min(at, len(reports)), report)
        _write(reports)
        kind = report["kind"]
        cfg = load()
        # Back on its screen, unsaved changes and all, only if that screen has
        # opened nothing since and still shows the form it showed at the delete.
        if shown is not None and not cfg.get(OPEN_REPORT_KEYS[kind]) and _essence(kind, cfg) == shown:
            _save_mapping({OPEN_REPORT_KEYS[kind]: report["id"]}, undo=before)
        del _deleted[report_id]
        return report


def _question(
    kind: str, report: dict[str, Any] | None, working: dict[str, Any]
) -> dict[str, Any] | None:
    """What replacing this form of ``report`` would lose, or None when nothing."""
    if report is not None:
        if same_form(kind, working, report["form"]):
            return None
        return {"kind": kind, "saved": True, "name": _name(report)}
    if same_form(kind, working, DEFAULTS):
        return None
    return {"kind": kind, "saved": False, "name": default_name(kind, form_of(kind, working))}


def _ask(question: dict[str, Any], target: dict[str, Any] | None) -> dict[str, Any]:
    """The question as the page shows it; the sentences live here only."""
    name = question["name"]
    if question["saved"]:
        lead, lost = f'"{name}" has unsaved changes.', "them"
    else:
        lead, lost = f'"{name}" on {KIND_LABELS[question["kind"]]} is not saved.', "it"
    if target is None:
        return {
            **question,
            "lead": lead,
            "then": f"A new report replaces {lost}.",
            "save": "Save, then start new",
            "skip": "Start new without saving",
        }
    return {
        **question,
        "opening": _name(target),
        "lead": lead,
        "then": f'Opening "{_name(target)}" replaces {lost}.',
        "save": "Save, then open",
        "skip": "Open without saving",
    }


def _replace(
    kind: str,
    target: dict[str, Any] | None,
    form: dict[str, Any] | None,
    name: Any,
    force: bool,
    save_first: bool,
    page: dict[str, Any] | None = None,
    asked: str = "",
) -> dict[str, Any]:
    cfg = load()
    opened = _open_report(_read(), kind, cfg)
    open_id = opened["id"] if opened else ""
    working = cfg if form is None else form
    behind = _left_behind(kind, page or {}, open_id)
    shown = _shown_by(kind, page or {}, open_id)
    # Its own first Save can give an unsaved report its id while the question shows.
    unsaved = "new " + (str((page or {}).get(TURN_KEY) or "") if behind else turn(kind)).partition(" ")[0]
    about, own, mine = shown or unsaved, (form, name, page), (shown, unsaved)
    goes_by = mine
    if behind:
        # The other tab's work first; with none to lose, what this tab shows.
        question = _question(kind, opened, cfg)
        if question:
            form, name, page = None, "", None
            about = open_id or "new " + turn(kind).partition(" ")[0]
            goes_by = (about,)
        else:
            question = _question(kind, _of_kind(_read(), kind, shown), working)
    else:
        question = _question(kind, opened, working)
    if question and asked and asked not in goes_by:
        # Another tab put its own work there while the question showed: the answer was not
        # about that. What it was about is still saved if it said so, and nothing else is done.
        saved = save_current(kind, own[0], own[1], page=own[2])["id"] if save_first and asked in mine else ""
        return {"moved": True, "saved": saved, "error": MOVED_ON if behind else ""}
    if question and save_first:
        # The last Save of this page: one of its own still on the way is older.
        save_current(kind, form, name, page={**(page or {}), PAGE_LEFT_KEY: True})
    elif question and not force:
        return {"ask": {**_ask(question, target), "about": about}}
    source = DEFAULTS if target is None else target["form"]
    _save_mapping(
        {**form_of(kind, source), OPEN_REPORT_KEYS[kind]: "" if target is None else target["id"]},
        opens=kind,
    )
    return {"url": KIND_URLS[kind]}


def open_report(
    report_id: Any,
    form: dict[str, Any] | None = None,
    name: Any = "",
    force: bool = False,
    save_first: bool = False,
    asked: str = "",
) -> dict[str, Any]:
    """Put a saved form on its screen. Unsaved work there is asked about
    first (``ask`` in the answer) unless told what to do with it."""
    with _lock:
        target = _need(_read(), report_id)
        kind = target["kind"]
        if load().get(OPEN_REPORT_KEYS[kind]) == target["id"]:
            # Already there: going to it must not discard its changes.
            return {"url": KIND_URLS[kind]}
        return _replace(kind, target, form, name, force, save_first, asked=asked)


def new_report(
    kind: str,
    form: dict[str, Any] | None = None,
    name: Any = "",
    force: bool = False,
    save_first: bool = False,
    page: dict[str, Any] | None = None,
    asked: str = "",
) -> dict[str, Any]:
    """A blank form on that screen, with the same question first. ``asked`` names what the
    question answered here was about."""
    kind = _kind(kind)
    with _lock:
        return _replace(kind, None, form, name, force, save_first, page, asked)


def revert(kind: str, page: dict[str, Any] | None = None) -> dict[str, Any]:
    """Put the open report's saved form back. Refused in a tab left behind: what it
    would replace is another tab's work."""
    kind = _kind(kind)
    with _lock:
        report = _open_report(_read(), kind, load())
        open_id = report["id"] if report else ""
        if _left_behind(kind, page or {}, open_id):
            raise ReportsError(NOT_REVERTED)
        if report is None:
            raise ReportsError("This report has not been saved, so there is nothing to revert to.")
        _save_mapping(form_of(kind, report["form"]))
        return report
