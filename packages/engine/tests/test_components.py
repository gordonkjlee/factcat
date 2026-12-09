"""The component library in ``factcat_app/templates/components/`` stays honest.

A component is a folder of include-able files named after it; its main file
(``.js``, else ``.html``) opens with a Jinja comment whose ``Requires:``,
``Context:``, ``Provides:`` and ``Used by:`` lines are its contract, and the
folder's README indexes it. These tests hold the index, the contracts and the
includes to one another, and ratchet duplicated page functions down.

The duplicate scan reads top-level definitions only: a ``function`` at column 0
is a script-scope global, which is where two pages' copies drift apart, while
an indented one lives inside an IIFE or another function and cannot collide
(``check`` in base.html and in static/reports.js are both private).

Mutations that must fail:
- delete a component's row from the README -> test_every_component_has_an_index_row
- delete a contract's ``Provides:`` line -> test_every_component_states_its_contract
- add ``function fmtInt`` (a third copy) or ``function readRange`` (a new one) to
  reports.html -> test_duplicated_page_functions_only_shrink
- delete retention.html's ``fmtPct`` (leaving its KNOWN_COPIES entry) -> same test
- name a function under ``Provides:`` that the component lacks -> test_provides_are_defined
- drop ``filterColumns`` from funnel.html -> test_requires_are_defined_by_every_including_page
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[1] / "factcat_app"
TEMPLATES = APP / "templates"
COMPONENTS = TEMPLATES / "components"
STATIC = APP / "static"
INDEX = COMPONENTS / "README.md"

RUN_TOOLBAR = "run/estimate toolbar copied into each report page; to become a component"

# Page functions defined in more than one file that are copies (or name
# collisions), not hooks a component requires: name -> (the files, why).
# Entries only ever shrink: a new file with the name fails as surely as a new name.
KNOWN_COPIES = {
    "authBody": (
        "index.html setup.html",
        "Events and Setup each build the catalog connection body; Setup's covers every kind",
    ),
    "cancelEstimate": ("funnel.html index.html retention.html", RUN_TOOLBAR),
    "capBlocked": ("funnel.html index.html retention.html", RUN_TOOLBAR),
    "estimateKey": ("funnel.html index.html retention.html", RUN_TOOLBAR),
    "hideEstimate": ("funnel.html retention.html", RUN_TOOLBAR),
    "runEstimate": ("funnel.html index.html retention.html", RUN_TOOLBAR),
    "scheduleEstimate": ("funnel.html index.html retention.html", RUN_TOOLBAR),
    "setEstimatePending": ("funnel.html index.html retention.html", RUN_TOOLBAR),
    "setRunningCopy": ("funnel.html index.html retention.html", RUN_TOOLBAR),
    "startRunButtonDots": ("funnel.html index.html retention.html", RUN_TOOLBAR),
    "stopRunButtonDots": ("funnel.html index.html retention.html", RUN_TOOLBAR),
    "syncCostGate": ("funnel.html index.html retention.html", RUN_TOOLBAR),
    "payload": (
        "funnel.html index.html retention.html",
        "each report's request body; a Requires hook once the run toolbar is a component",
    ),
    "formChanged": (
        "funnel.html retention.html",
        "each report's change handler (autosave, then the estimate); a filter-chips Requires: hook "
        "until that component was removed, so listed here rather than new; "
        "a Requires hook again once the run toolbar is a component",
    ),
    "formIncomplete": (
        "funnel.html retention.html",
        "each report's own form check; a Requires hook once the run toolbar is a component",
    ),
    "compileSql": (
        "funnel.html index.html retention.html",
        "SQL pane copied into each report page; to become a component",
    ),
    "showSql": (
        "funnel.html index.html retention.html",
        "SQL pane copied into each report page; to become a component",
    ),
    "renderTable": (
        "funnel.html index.html retention.html",
        "each report fills its own table pane under one name; the pane is to become a component",
    ),
    "selectTab": ("funnel.html retention.html", "Chart/Table/SQL tabs copied between Funnel and Retention"),
    "drawChart": ("funnel.html index.html", "same name, different chart: Events' series and Funnel's bars"),
    "catalogLookbackDays": (
        "funnel.html index.html retention.html",
        "lookback read from the page's hidden field, copied into each report page",
    ),
    "cssToken": (
        "funnel.html index.html retention.html",
        "theme-token reader copied into each report page; to become a shared helper",
    ),
    "decimalChar": (
        "components/number-format/number-format.js preferences.html",
        "Preferences reads its own form's separator as it is edited; reports read the saved one",
    ),
    "thousandChar": (
        "components/number-format/number-format.js preferences.html",
        "Preferences reads its own form's separator as it is edited; reports read the saved one",
    ),
    "fmtInt": (
        "funnel.html retention.html",
        "number formatting copied between Funnel and Retention; to become a shared helper",
    ),
    "fmtPct": (
        "funnel.html retention.html",
        "percentage formatting copied between Funnel and Retention; to become a shared helper",
    ),
    "dayLabel": (
        "funnel.html retention.html",
        "date label copied between Funnel and Retention, each with its own year rule",
    ),
    "fillSelect": (
        "index.html retention.html setup.html",
        "three different select fillers under one name (Events, Retention, Setup)",
    ),
    "setError": (
        "funnel.html index.html preferences.html retention.html setup.html",
        "the form's error line, copied into every page; Setup and Preferences also toast it",
    ),
    "readCard": (
        "index.html retention.html",
        "Events and Retention each read their own event card; the card is to be extracted from Events",
    ),
    "choiceFromSaved": (
        "components/report-range/report-range.js index.html",
        "Events' own range picker beside report-range, reading Events' saved keys",
    ),
    "writeDestReady": (
        "components/mapping-checks/mapping-checks.js setup.html",
        "Setup checks its own form fields; mapping-checks reads a report page's hidden ones",
    ),
    "loadStep": (
        "retention.html setup.html",
        "Retention's another-table picker copies Setup's catalog steps; to become a component",
    ),
    "stepReady": (
        "retention.html setup.html",
        "Retention's another-table picker copies Setup's catalog steps; to become a component",
    ),
    "typeSet": (
        "retention.html setup.html",
        "Retention's another-table picker copies Setup's column-type sets; to become a component",
    ),
    "setLoading": (
        "retention.html setup.html",
        "Retention's another-table picker copies Setup's loading hint; to become a component",
    ),
    "scheduleSave": (
        "preferences.html setup.html",
        "Setup and Preferences each wrap save.js's autosave; to move into save.js",
    ),
    "setStatus": (
        "preferences.html setup.html",
        "Setup and Preferences each wrap save.js's save toast; to move into save.js",
    ),
}

_HEADER = re.compile(r"\A\{#-?(.*?)-?#\}", re.S)
_INCLUDE = re.compile(r"""\{%-?\s*(?:include|extends)\s+["']([^"']+)["']""")
_SCRIPT = re.compile(r"""<script\s+src=["']/static/([\w.-]+\.js)["']""")
_TOP_FUNCTION = re.compile(r"^(?:async\s+)?function\s+([A-Za-z_$][\w$]*)", re.M)
_ROW = re.compile(r"^\|\s*\[([\w-]+)\]\(([^)]*)\)\s*\|(.*)$", re.M)


def _components() -> list[str]:
    return sorted(p.name for p in COMPONENTS.iterdir() if p.is_dir())


def _main_file(name: str) -> Path:
    for ext in (".js", ".html", ".css"):
        path = COMPONENTS / name / f"{name}{ext}"
        if path.exists():
            return path
    raise AssertionError(f"components/{name} has no {name}.js, .html or .css")


def _names(value: str) -> list[str]:
    out = [v.strip().removesuffix("()") for v in value.split(",")]
    return [] if out == ["none"] else [v for v in out if v]


def _contract(name: str) -> dict[str, list[str]]:
    text = _main_file(name).read_text(encoding="utf-8")
    match = _HEADER.match(text)
    assert match, f"{name}: the main file does not open with a {{# contract #}}"
    fields: dict[str, list[str]] = {}
    for line in match.group(1).splitlines():
        key, sep, value = line.strip().partition(":")
        if sep and key in ("Requires", "Context", "Provides", "Used by"):
            fields[key] = _names(value)
    return fields


def _pages() -> list[Path]:
    return sorted(TEMPLATES.glob("*.html"))


def _rel(path: Path) -> str:
    return path.relative_to(TEMPLATES).as_posix()


def _includes(path: Path) -> list[str]:
    return _INCLUDE.findall(path.read_text(encoding="utf-8"))


def _component_files(name: str) -> set[str]:
    return {_rel(p) for p in (COMPONENTS / name).iterdir() if p.is_file() and p.name != "README.md"}


def _used_by(name: str) -> set[str]:
    files = _component_files(name)
    return {p.name for p in _pages() if files & set(_includes(p))}


def _page_source(page: Path) -> str:
    """The page, everything it includes or extends, and the static scripts it loads."""
    seen: set[str] = set()
    parts: list[str] = []

    def walk(path: Path) -> None:
        if _rel(path) in seen:
            return
        seen.add(_rel(path))
        text = path.read_text(encoding="utf-8")
        parts.append(text)
        for inc in _INCLUDE.findall(text):
            walk(TEMPLATES / inc)
        for script in _SCRIPT.findall(text):
            parts.append((STATIC / script).read_text(encoding="utf-8"))

    walk(page)
    return "\n".join(parts)


def _defines(text: str, name: str) -> bool:
    """Is ``name`` (a JS name, ``#id``, ``.class`` or a Jinja variable) defined in ``text``?"""
    if name.startswith("#"):
        ident = re.escape(name[1:])
        return bool(re.search(rf'\bid="{ident}"', text) or re.search(rf"#{ident}(?![\w-])\s*[{{,.:\[]", text))
    if name.startswith("."):
        cls = re.escape(name[1:])
        return bool(re.search(rf'class(?:Name)?\s*=\s*"(?:[^"]*\s)?{cls}(?:\s[^"]*)?"', text)
                    or re.search(rf"\.{cls}(?![\w-])", text))
    ident = re.escape(name)
    return bool(re.search(rf"^(?:async\s+)?function\s+{ident}\b|^(?:const|let|var)\s+{ident}\b", text, re.M)
                or re.search(rf"\{{%-?\s*set\s+{ident}\b", text))


def _index_rows() -> dict[str, tuple[str, str]]:
    return {m.group(1): (m.group(2), m.group(3)) for m in _ROW.finditer(INDEX.read_text(encoding="utf-8"))}


def test_the_folder_holds_components():
    assert len(_components()) >= 8


@pytest.mark.parametrize("name", _components())
def test_every_component_has_an_index_row(name):
    rows = _index_rows()
    assert name in rows, f"components/README.md has no row for {name}"
    link, rest = rows[name]
    assert link.rstrip("/") == name, (name, link)
    listed = set(re.findall(r"\b[\w-]+\.html\b", rest))
    assert listed == _used_by(name), (name, listed)


def test_every_index_row_names_a_component():
    assert set(_index_rows()) <= set(_components())
    for name, (link, _) in _index_rows().items():
        assert (COMPONENTS / link).is_dir(), (name, link)


@pytest.mark.parametrize("name", _components())
def test_every_component_states_its_contract(name):
    contract = _contract(name)
    for field in ("Requires", "Provides", "Used by"):
        assert field in contract, f"{name}: no {field}: line"
    assert contract["Provides"], f"{name}: provides nothing"


@pytest.mark.parametrize("name", _components())
def test_every_component_is_included_where_it_says(name):
    used = _used_by(name)
    assert used, f"{name}: no page includes it"
    assert set(_contract(name)["Used by"]) == used, name


@pytest.mark.parametrize("name", _components())
def test_provides_are_defined(name):
    text = "\n".join((COMPONENTS / name / f).read_text(encoding="utf-8") for f in
                     sorted(p.name for p in (COMPONENTS / name).iterdir() if p.is_file()))
    missing = [n for n in _contract(name)["Provides"] if not _defines(text, n)]
    assert not missing, (name, missing)


@pytest.mark.parametrize("name", _components())
def test_requires_are_defined_by_every_including_page(name):
    main = _rel(_main_file(name))
    for page in _pages():
        if main not in _includes(page):
            continue
        source = _page_source(page)
        missing = [n for n in _contract(name)["Requires"] if not _defines(source, n)]
        assert not missing, (name, page.name, missing)


def test_shared_parts_live_in_components():
    """A top-level template is a page: nothing includes it except as a base."""
    for page in _pages():
        for inc in _includes(page):
            assert inc.startswith("components/") or inc == "base.html", (page.name, inc)


def _definitions() -> dict[str, set[str]]:
    files = [*TEMPLATES.rglob("*.html"), *TEMPLATES.rglob("*.js"), *STATIC.glob("*.js")]
    found: dict[str, set[str]] = {}
    for path in files:
        for name in _TOP_FUNCTION.findall(path.read_text(encoding="utf-8")):
            found.setdefault(name, set()).add(path.relative_to(APP).as_posix())
    return found


def _hook_owners(name: str) -> set[str]:
    """Pages that include a component whose contract requires ``name``."""
    owners: set[str] = set()
    for comp in _components():
        if name in _contract(comp)["Requires"]:
            main = _rel(_main_file(comp))
            owners |= {f"templates/{p.name}" for p in _pages() if main in _includes(p)}
    return owners


def _known_files(name: str) -> set[str]:
    return {f if f.startswith("static/") else f"templates/{f}" for f in KNOWN_COPIES[name][0].split()}


def test_duplicated_page_functions_only_shrink():
    duplicated = {n: files for n, files in _definitions().items() if len(files) > 1}
    hooks = {n for n, files in duplicated.items() if files <= _hook_owners(n)}
    new = sorted(n for n in duplicated if n not in hooks
                 and (n not in KNOWN_COPIES or not duplicated[n] <= _known_files(n)))
    assert not new, (
        "defined in more than one file: include a component, or list the name under a "
        f"component's Requires if every page must supply it: {[(n, sorted(duplicated[n])) for n in new]}"
    )
    gone = sorted(n for n in KNOWN_COPIES
                  if n in hooks or duplicated.get(n, set()) != _known_files(n))
    assert not gone, f"fewer copies than KNOWN_COPIES lists; strike them from the entry: {gone}"
