"""Two managed operations at once: each saves only what it changed.

A Run in two tabs, or a Run during a Setup Drop, each read the registry, wait
on the warehouse, and save. Saved whole, the later save drops the earlier
one's entry: a lost build is rebuilt at full-history cost, a lost removal
leaves a record for rows that are gone.

Mutations that must fail: have ``RegistryFile`` save the document it was
handed instead of the merge (every ``interleaved`` test and the three
endpoint tests); let a changed entry bring back a removed key
(``test_a_change_does_not_bring_back_a_column_removed_meanwhile``); carry
another fingerprint's columns over, read a column rebuilt under a new
fingerprint as a change to the old one, or carry the file's columns over
when this operation replaced the table
(``test_columns_of_another_fingerprint_are_not_carried_over``); have
``table_dropped`` merge instead of replace, or stop comparing the drop mark
(``test_after_a_drop_only_the_droppers_columns_are_recorded``); save a posted
form's registry (``test_a_posted_form_never_writes_the_registry``).
"""

from __future__ import annotations

import copy
import json

from fastapi.testclient import TestClient

from factcat_app import config, managed
from factcat_app.main import app
from tests.test_app import _RECENT, _ManagedWarehouse, _managed_body

FP = {"v": 1, "table": "analytics.events", "dest": "p.fc"}


def _entry(label: str, **extra) -> dict:
    return {"expr": label, "label": label, "bookmark": _RECENT, "use_count": 1, **extra}


def _doc(*labels: str, fp: dict = FP, probes: dict | None = None) -> dict:
    doc = {"v": 1, "fp": fp, "columns": {label: _entry(label) for label in labels}}
    if probes is not None:
        doc["probes"] = probes
    return doc


def _held() -> dict:
    return config.load()["managed_tables"]


def _operation() -> tuple[dict, managed.RegistryFile]:
    """What an operation holds once it has read the file: its own copy, and
    the writer opened on that reading."""
    read = copy.deepcopy(_held())
    return read, managed.RegistryFile(read)


def test_one_operation_alone_saves_exactly_its_document():
    config.save({"managed_tables": _doc("plan", "tier")})
    doc, keep = _operation()
    del doc["columns"]["tier"]
    doc["columns"]["plan"]["use_count"] = 2
    doc["columns"]["region"] = _entry("region")
    doc["probes"] = {"region": {"density": 0.1}}
    keep(doc, managed_last_sweep="2026-01-01T00:00:00+00:00")
    assert _held() == doc
    assert config.load()["managed_last_sweep"] == "2026-01-01T00:00:00+00:00"


def test_two_interleaved_builds_of_different_columns_both_land():
    config.save({"managed_tables": _doc("plan")})
    one, keep_one = _operation()
    two, keep_two = _operation()
    one["columns"]["tier"] = _entry("tier")
    two["columns"]["region"] = _entry("region")
    two.setdefault("probes", {})["region"] = {"density": 0.2}
    keep_one(one)
    keep_two(two)
    assert set(_held()["columns"]) == {"plan", "tier", "region"}
    # And a later save by the first still leaves the second's entry alone.
    one["columns"]["tier"]["use_count"] = 5
    keep_one(one)
    held = _held()
    assert set(held["columns"]) == {"plan", "tier", "region"}
    assert held["columns"]["tier"]["use_count"] == 5 and held["probes"] == {"region": {"density": 0.2}}


def test_a_removal_interleaved_with_a_build_of_another_column_keeps_both_facts():
    config.save({"managed_tables": _doc("plan", "tier")})
    drop, keep_drop = _operation()
    build, keep_build = _operation()
    del drop["columns"]["plan"]
    build["columns"]["region"] = _entry("region")
    keep_drop(drop)
    keep_build(build)
    assert set(_held()["columns"]) == {"tier", "region"}
    # The other order: the removal saved last does not take the build with it.
    config.save({"managed_tables": _doc("plan", "tier")})
    drop, keep_drop = _operation()
    build, keep_build = _operation()
    del drop["columns"]["plan"]
    build["columns"]["region"] = _entry("region")
    keep_build(build)
    keep_drop(drop)
    assert set(_held()["columns"]) == {"tier", "region"}


def test_two_operations_on_one_column_the_later_save_decides():
    """Stated, not hoped for: one key is not merged field by field."""
    config.save({"managed_tables": _doc("plan")})
    one, keep_one = _operation()
    two, keep_two = _operation()
    one["columns"]["plan"].update(use_count=7, bookmark="first")
    two["columns"]["plan"].update(bookmark="second")
    keep_one(one)
    keep_two(two)
    assert _held()["columns"]["plan"] == _entry("plan", bookmark="second")
    # Two builds of a column neither had read: the later entry stands whole.
    config.save({"managed_tables": _doc()})
    one, keep_one = _operation()
    two, keep_two = _operation()
    one["columns"]["plan"] = _entry("plan", built_at="first")
    two["columns"]["plan"] = _entry("plan", built_at="second")
    keep_one(one)
    keep_two(two)
    assert _held()["columns"]["plan"]["built_at"] == "second"


def test_a_change_does_not_bring_back_a_column_removed_meanwhile():
    """A usage bump saved after a Drop would otherwise record rows that are gone."""
    config.save({"managed_tables": _doc("plan", "tier")})
    drop, keep_drop = _operation()
    bump, keep_bump = _operation()
    del drop["columns"]["plan"]
    bump["columns"]["plan"]["use_count"] = 2
    bump["columns"]["tier"]["use_count"] = 2
    keep_drop(drop)
    keep_bump(bump)
    held = _held()
    assert set(held["columns"]) == {"tier"} and held["columns"]["tier"]["use_count"] == 2


def test_columns_of_another_fingerprint_are_not_carried_over():
    moved = {**FP, "table": "analytics.other"}
    # This operation moves the mapping: the file's older columns do not follow.
    config.save({"managed_tables": _doc("plan")})
    _, keep = _operation()
    config.save({"managed_tables": _doc("plan", "tier")})
    keep(_doc("plan", "region", fp=moved))
    assert _held() == _doc("plan", "region", fp=moved), "a column rebuilt under the new mapping is new"
    # Another operation moved it first and built there. This one read the
    # old columns, so it replaced the table too: that build's rows are gone
    # and its record must not stand.
    config.save({"managed_tables": _doc("plan")})
    _, keep = _operation()
    config.save({"managed_tables": _doc("tier", fp=moved)})
    keep(_doc("region", fp=moved))
    assert _held() == _doc("region", fp=moved)
    # Neither had read a column, so neither dropped anything: both land.
    config.save({"managed_tables": {}})
    _, keep_one = _operation()
    _, keep_two = _operation()
    keep_one(_doc("tier", fp=moved))
    keep_two(_doc("region", fp=moved))
    assert set(_held()["columns"]) == {"tier", "region"} and _held()["fp"] == moved
    # The file moved on while this one worked under the old mapping: its
    # columns describe another table, so only its probe is kept.
    config.save({"managed_tables": _doc("plan")})
    stale, keep = _operation()
    config.save({"managed_tables": _doc("tier", fp=moved)})
    stale["columns"]["region"] = _entry("region")
    stale["probes"] = {"region": {"density": 0.3}}
    keep(stale)
    assert _held() == _doc("tier", fp=moved, probes={"region": {"density": 0.3}})


def test_after_a_drop_only_the_droppers_columns_are_recorded():
    """DROP TABLE takes every operation's rows, so it takes their records:
    the ones on file, and the ones saved later from an older reading."""
    config.save({"managed_tables": _doc("plan", probes={"plan": {"density": 0.1}})})
    dropper, keep_dropper = _operation()
    early, keep_early = _operation()
    config.save({"managed_tables": _doc("plan", "tier", probes={"plan": {"density": 0.1}})})
    del dropper["columns"]["plan"]
    keep_dropper.table_dropped(dropper)
    held = _held()
    assert held["columns"] == {} and held["probes"] == {"plan": {"density": 0.1}}
    mark = held[managed.DROP_MARK]
    # Built before the drop, saved after it: the rows went with the table.
    early["columns"]["region"] = _entry("region")
    early["probes"] = {**early["probes"], "region": {"density": 0.2}}
    keep_early(early)
    held = _held()
    assert held["columns"] == {} and set(held["probes"]) == {"plan", "region"}
    assert held[managed.DROP_MARK] == mark
    # The dropper itself, and anything that read after the drop, land as ever.
    dropper["columns"]["tier"] = _entry("tier")
    keep_dropper(dropper)
    later, keep_later = _operation()
    later["columns"]["region"] = _entry("region")
    keep_later(later)
    assert set(_held()["columns"]) == {"tier", "region"} and _held()[managed.DROP_MARK] == mark


def test_a_removal_lands_even_from_an_older_reading():
    """The rows were deleted whoever recorded them; only additions wait."""
    config.save({"managed_tables": _doc("plan", "tier")})
    early, keep_early = _operation()
    other, keep_other = _operation()
    keep_other.table_dropped(other)
    del early["columns"]["plan"]
    early["columns"]["region"] = _entry("region")
    keep_early(early)
    assert set(_held()["columns"]) == {"tier"}


def test_forgetting_everything_is_still_everything():
    """The table went away out of band: no column outlives that verdict."""
    config.save({"managed_tables": _doc("plan", probes={"plan": {"density": 0.1}})})
    _, keep = _operation()
    config.save({"managed_tables": _doc("plan", "tier", probes={"plan": {"density": 0.1}})})
    keep({"probes": {"plan": {"density": 0.1}}})
    assert _held() == {"probes": {"plan": {"density": 0.1}}}


# --- through the endpoints -------------------------------------------------------


def _seed(tmp_path, monkeypatch, *labels: str) -> dict:
    monkeypatch.setenv("FACTCAT_CONFIG", str(tmp_path / "cfg.json"))
    fp = managed.config_fingerprint({**_managed_body(), "kind": "bigquery"})
    registry = {
        "v": 1,
        "fp": fp,
        "columns": {
            label: {"expr": label, "label": label, "built_at": _RECENT, "refreshed_at": _RECENT,
                    "last_used_at": _RECENT, "bookmark": _RECENT, "use_count": 1}
            for label in labels
        },
    }
    (tmp_path / "cfg.json").write_text(json.dumps({"managed_tables": registry}), encoding="utf-8")
    # The table is there: no test here may ask a real warehouse whether it is.
    monkeypatch.setattr(managed, "_stats", lambda form, table: {"name": table, "bytes": 1, "rows": 1})
    return registry


def _another_tab_builds(label: str) -> None:
    """A whole other operation, start to finish, while the caller waits."""
    read = _held()
    doc = copy.deepcopy(read)
    doc["columns"][label] = {**next(iter(doc["columns"].values())), "expr": label, "label": label}
    managed.RegistryFile(read)(doc)


class _Meanwhile(_ManagedWarehouse):
    """The warehouse answers slowly enough for another operation to finish:
    on the first statement containing ``when``, ``then`` runs."""

    def __init__(self, when: str, then) -> None:
        super().__init__()
        self.when, self.then, self.fired = when.upper(), then, False

    def run(self, sql: str, *, dry_run: bool = False):
        if not self.fired and not dry_run and self.when in sql.upper():
            self.fired = True
            self.then()
        return super().run(sql, dry_run=dry_run)


def _saved(tmp_path) -> dict:
    return json.loads((tmp_path / "cfg.json").read_text(encoding="utf-8"))["managed_tables"]


def test_a_run_keeps_what_another_tab_built_while_it_waited(monkeypatch, tmp_path):
    _seed(tmp_path, monkeypatch, "plan")
    wh = _Meanwhile("FC_VALUES", lambda: _another_tab_builds("region"))
    monkeypatch.setattr("factcat_app.main.connect", lambda kind, **kw: wh)
    res = TestClient(app).post("/api/run", json=_managed_body())
    assert res.status_code == 200 and wh.fired, res.text
    cols = _saved(tmp_path)["columns"]
    assert set(cols) == {"plan", "region"}
    assert cols["plan"]["use_count"] == 2, "this run's own change did not land"


def test_a_drop_keeps_what_a_run_built_while_it_waited(monkeypatch, tmp_path):
    _seed(tmp_path, monkeypatch, "plan", "tier")
    wh = _Meanwhile("DELETE FROM", lambda: _another_tab_builds("region"))
    monkeypatch.setattr("factcat_app.main.connect", lambda kind, **kw: wh)
    res = TestClient(app).post("/api/managed/action", json={**_managed_body(), "action": "drop", "key": "plan"})
    assert res.status_code == 200 and wh.fired, res.text
    assert set(_saved(tmp_path)["columns"]) == {"tier", "region"}


def test_the_setup_list_keeps_what_a_run_built_while_it_waited(monkeypatch, tmp_path):
    _seed(tmp_path, monkeypatch, "plan")
    asked = []

    def stats(form, table):
        if not asked:
            _another_tab_builds("region")
        asked.append(table)
        return {"name": table, "kind": "table", "bytes": 1, "rows": 1}

    monkeypatch.setattr(managed, "_stats", stats)
    monkeypatch.setattr("factcat_app.main.connect", lambda kind, **kw: _ManagedWarehouse())
    res = TestClient(app).post("/api/managed", json=_managed_body())
    assert res.status_code == 200 and asked, res.text
    assert set(_saved(tmp_path)["columns"]) == {"plan", "region"}


def test_a_posted_form_never_writes_the_registry(monkeypatch, tmp_path):
    """A client's copy is a reading, never the record: neither form save takes it."""
    registry = _seed(tmp_path, monkeypatch, "plan", "tier")
    monkeypatch.setattr("factcat_app.main.connect", lambda kind, **kw: _ManagedWarehouse())
    client = TestClient(app)
    assert client.post("/api/save", json={"catalog_lists": {}, "managed_tables": {}}).json()["ok"]
    assert _saved(tmp_path) == registry
    stale = {**registry, "columns": {"plan": registry["columns"]["plan"]}}
    res = client.post("/api/run", json=_managed_body(managed_tables=stale))
    assert res.status_code == 200, res.text
    assert set(_saved(tmp_path)["columns"]) == {"plan", "tier"}
