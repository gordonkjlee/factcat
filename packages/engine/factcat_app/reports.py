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
from .config import DEFAULTS, OPEN_REPORT_KEYS, REPORT_KEYS, config_path, load, save
from .query import _caption_day, _now_in_zone, range_words

REPORTS_ENV = "FACTCAT_REPORTS"
REPORTS_FILE = ".factcat.reports.json"
VERSION = 1
NAME_MAX = 120
COPY_SUFFIX = " (copy)"
KIND_LABELS = {"events": "Events", "funnel": "Funnel", "retention": "Retention"}
KIND_URLS = {"events": "/events", "funnel": "/funnel", "retention": "/retention"}
_RANGE_KEYS = {"events": None, "funnel": "funnel_range", "retention": "retention_range"}

NOT_SAVED = "Not saved"
UNSAVED_CHANGES = "Unsaved changes"


class ReportsError(ValueError):
    """A request the store refused."""


class ReportsUnreadable(ReportsError):
    """The file is there and is not ours to rewrite."""


class ReportsWriteError(ReportsError):
    """The file could not be replaced; the old one stands."""


# One writer at a time: a save reads the whole list and swaps the whole file.
_lock = threading.RLock()
# Deleted reports, for Undo. Gone when the process ends, on purpose.
_deleted: dict[str, tuple[int, dict[str, Any], bool]] = {}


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
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ReportsUnreadable(f"{path.name} could not be read as JSON.") from exc
    version = data.get("version") if isinstance(data, dict) else None
    if isinstance(version, bool) or not isinstance(version, int):
        raise ReportsUnreadable(f"{path.name} is not a Factcat reports file.")
    if version > VERSION:
        raise ReportsUnreadable(f"{path.name} was written by a newer Factcat.")
    reports = data.get("reports")
    # A row we cannot place is refused whole: writing without it would lose it.
    if not isinstance(reports, list) or not all(_valid(r) for r in reports):
        raise ReportsUnreadable(f"{path.name} is not a Factcat reports file.")
    return reports


def _write(reports: list[dict[str, Any]]) -> None:
    path = reports_path()
    # Named so the ignore rule that covers the file covers a stray one of these.
    tmp = path.with_name(f"{path.stem}.tmp{path.suffix}")
    try:
        tmp.write_text(
            json.dumps({"version": VERSION, "reports": reports}, indent=2) + "\n",
            encoding="utf-8",
        )
        os.replace(tmp, path)
    except OSError as exc:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise ReportsWriteError(
            f"Could not write {path.name}: {exc.strerror or exc}. Nothing was changed."
        ) from exc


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


def _open_report(reports: list[dict[str, Any]], kind: str, cfg: dict[str, Any]) -> dict[str, Any] | None:
    report = _find(reports, cfg.get(OPEN_REPORT_KEYS[kind]))
    return report if report is not None and report["kind"] == kind else None


def _stamp() -> str:
    return datetime.now(timezone.utc).isoformat()


def _new_id(reports: list[dict[str, Any]]) -> str:
    taken = {r["id"] for r in reports} | set(_deleted)
    while True:
        token = secrets.token_urlsafe(6)
        if token not in taken:
            return token


def form_of(kind: str, source: dict[str, Any]) -> dict[str, Any]:
    """That kind's form keys from ``source``, a missing one at its default:
    the one loader both sides of a comparison go through."""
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


def same_form(kind: str, one: dict[str, Any], other: dict[str, Any]) -> bool:
    return _canon(form_of(kind, one)) == _canon(form_of(kind, other))


def clean_name(raw: Any) -> str:
    return " ".join(str(raw or "").split())[:NAME_MAX].strip()


def default_name(kind: str, form: dict[str, Any]) -> str:
    if kind == "events":
        return clean_name(form.get("chart_title")) or KIND_LABELS[kind]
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
        "saved_at": "",
        "saved_label": "",
        "error": "",
    }
    if report is not None:
        when = saved_label(report.get("saved_at"), user)
        out.update(
            id=report["id"],
            name=str(report.get("name") or ""),
            state="changed" if changed else "saved",
            label=UNSAVED_CHANGES if changed else ("Saved " + when).strip(),
            saved_at=str(report.get("saved_at") or ""),
            saved_label=when,
        )
    return out


def _changed(
    kind: str, report: dict[str, Any], working: dict[str, Any], anchor: dict[str, Any] | None
) -> bool:
    """Whether a form differs from its saved copy. A page that loaded this
    save unchanged posts that load as its anchor: the page's own spelling of
    the saved form, so a key the page derives is never read as a change."""
    if (
        isinstance(anchor, dict)
        and isinstance(anchor.get("form"), dict)
        and anchor.get("id") == report["id"]
        and anchor.get("saved_at") == report.get("saved_at")
    ):
        return not same_form(kind, working, anchor["form"])
    return not same_form(kind, working, report["form"])


def state(
    kind: str,
    cfg: dict[str, Any] | None = None,
    form: dict[str, Any] | None = None,
    user: dict[str, Any] | None = None,
    anchor: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """What the strip says: not saved, saved, or changed since. ``form`` is
    the form in front of the user where the page has not written it yet."""
    kind = _kind(kind)
    cfg = load() if cfg is None else cfg
    user = prefs_mod.load() if user is None else user
    try:
        report = _open_report(_read(), kind, cfg)
    except ReportsUnreadable as exc:
        out = _describe(kind, None, False, user)
        out["error"] = str(exc)
        return out
    working = cfg if form is None else form
    changed = report is not None and _changed(kind, report, working, anchor)
    return _describe(kind, report, changed, user)


def listing(cfg: dict[str, Any] | None = None, user: dict[str, Any] | None = None) -> dict[str, Any]:
    """Every saved report, newest save first, with what each screen has open."""
    cfg = load() if cfg is None else cfg
    user = prefs_mod.load() if user is None else user
    try:
        reports = _read()
    except ReportsUnreadable as exc:
        return {"error": str(exc), "rows": []}
    today = _now_in_zone(user).date()
    rows = []
    for at, report in enumerate(reports):
        kind = report["kind"]
        dates = range_words({**report["form"], **_calendar(user)}, _RANGE_KEYS[kind], today)
        opened = ""
        if cfg.get(OPEN_REPORT_KEYS[kind]) == report["id"]:
            opened = "open" if same_form(kind, cfg, report["form"]) else "changed"
        rows.append(
            {
                "id": report["id"],
                "kind": kind,
                "kind_label": KIND_LABELS[kind],
                "name": str(report.get("name") or ""),
                "dates": dates["text"],
                "fixed": dates["fixed"],
                "saved_at": str(report.get("saved_at") or ""),
                "saved_label": saved_label(report.get("saved_at"), user),
                "open": opened,
                "at": at,
            }
        )
    # Saves in the same second list the later one first.
    rows.sort(key=lambda row: (row["saved_at"], row.pop("at")), reverse=True)
    return {"error": "", "rows": rows}


def _calendar(user: dict[str, Any]) -> dict[str, Any]:
    return {key: user[key] for key in ("week_start", "reporting_timezone") if user.get(key)}


def save_current(
    kind: str, form: dict[str, Any] | None = None, name: Any = "", as_new: bool = False
) -> dict[str, Any]:
    """Save the form in front of the user: a new report the first time (or
    when asked for one), over the open report after that."""
    kind = _kind(kind)
    with _lock:
        cfg = load()
        reports = _read()
        clean = form_of(kind, cfg if form is None else form)
        report = None if as_new else _open_report(reports, kind, cfg)
        now = _stamp()
        if report is None:
            report = {
                "id": _new_id(reports),
                "kind": kind,
                "name": clean_name(name) or default_name(kind, clean),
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
        save({**clean, OPEN_REPORT_KEYS[kind]: report["id"]})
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
        base = str(source.get("name") or "")[: NAME_MAX - len(COPY_SUFFIX)].rstrip()
        report = {
            **copy.deepcopy(source),
            "id": _new_id(reports),
            "name": base + COPY_SUFFIX,
            "created_at": now,
            "saved_at": now,
        }
        reports.append(report)
        _write(reports)
        return report


def delete(report_id: Any) -> dict[str, Any]:
    """Remove a report at once, keeping it in memory for Undo. A screen that
    had it open keeps its form, as a report that is not saved."""
    with _lock:
        cfg = load()
        reports = _read()
        report = _need(reports, report_id)
        at = reports.index(report)
        key = OPEN_REPORT_KEYS[report["kind"]]
        was_open = cfg.get(key) == report["id"]
        reports.pop(at)
        _write(reports)
        _deleted[report["id"]] = (at, report, was_open)
        if was_open:
            save({key: ""})
        return report


def undo_delete(report_id: Any) -> dict[str, Any]:
    with _lock:
        if report_id not in _deleted:
            raise ReportsError("That delete can no longer be undone.")
        at, report, was_open = _deleted[report_id]
        reports = _read()
        reports.insert(min(at, len(reports)), report)
        _write(reports)
        del _deleted[report_id]
        key = OPEN_REPORT_KEYS[report["kind"]]
        # Back on its screen too, unless that screen has opened something since.
        if was_open and not load().get(key):
            save({key: report["id"]})
        return report


def _question(
    kind: str,
    cfg: dict[str, Any],
    reports: list[dict[str, Any]],
    form: dict[str, Any] | None,
    baseline: dict[str, Any] | None,
    anchor: dict[str, Any] | None,
) -> dict[str, Any] | None:
    """What replacing this screen's form would lose, or None when nothing.
    ``baseline`` is the form the page loaded with: a blank page posts more
    than the defaults (a derived title, an empty card), so an unsaved form is
    work only if the file holds one or the page has moved since it loaded."""
    working = cfg if form is None else form
    report = _open_report(reports, kind, cfg)
    if report is not None:
        if not _changed(kind, report, working, anchor):
            return None
        return {"kind": kind, "saved": True, "name": str(report.get("name") or "")}
    moved = form is not None and not same_form(kind, form, DEFAULTS if baseline is None else baseline)
    if same_form(kind, cfg, DEFAULTS) and not moved:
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
        "opening": str(target.get("name") or ""),
        "lead": lead,
        "then": f'Opening "{target.get("name") or ""}" replaces {lost}.',
        "save": "Save, then open",
        "skip": "Open without saving",
    }


def _replace(
    kind: str,
    target: dict[str, Any] | None,
    form: dict[str, Any] | None,
    baseline: dict[str, Any] | None,
    anchor: dict[str, Any] | None,
    name: Any,
    force: bool,
    save_first: bool,
) -> dict[str, Any]:
    cfg = load()
    question = _question(kind, cfg, _read(), form, baseline, anchor)
    if question and save_first:
        save_current(kind, form, name)
    elif question and not force:
        return {"ask": _ask(question, target)}
    source = DEFAULTS if target is None else target["form"]
    save({**form_of(kind, source), OPEN_REPORT_KEYS[kind]: "" if target is None else target["id"]})
    return {"url": KIND_URLS[kind]}


def open_report(
    report_id: Any,
    form: dict[str, Any] | None = None,
    baseline: dict[str, Any] | None = None,
    anchor: dict[str, Any] | None = None,
    name: Any = "",
    force: bool = False,
    save_first: bool = False,
) -> dict[str, Any]:
    """Put a saved form on its screen. Unsaved work there is asked about
    first (``ask`` in the answer) unless told what to do with it."""
    with _lock:
        target = _need(_read(), report_id)
        kind = target["kind"]
        if load().get(OPEN_REPORT_KEYS[kind]) == target["id"]:
            # Already there: going to it must not discard its changes.
            return {"url": KIND_URLS[kind]}
        return _replace(kind, target, form, baseline, anchor, name, force, save_first)


def new_report(
    kind: str,
    form: dict[str, Any] | None = None,
    baseline: dict[str, Any] | None = None,
    anchor: dict[str, Any] | None = None,
    name: Any = "",
    force: bool = False,
    save_first: bool = False,
) -> dict[str, Any]:
    """A blank form on that screen, with the same question first."""
    kind = _kind(kind)
    with _lock:
        return _replace(kind, None, form, baseline, anchor, name, force, save_first)


def revert(kind: str) -> dict[str, Any]:
    kind = _kind(kind)
    with _lock:
        report = _open_report(_read(), kind, load())
        if report is None:
            raise ReportsError("This report has not been saved, so there is nothing to revert to.")
        save(form_of(kind, report["form"]))
        return report
