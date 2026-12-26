"""The mapping file is written by one writer at a time, and whole.

Every screen's autosave, the catalog caches and the managed-table registry
write it, some from worker threads, so two writes overlapping is ordinary.

Mutations that must fail: take the lock out of ``save``
(``test_saves_of_different_keys_at_once_all_land``); write the file in place
instead of by swap (``test_a_failed_write_leaves_the_old_file_and_no_temp_file``
and ``test_a_read_during_a_write_always_parses``); replace the stored picker
lists with the posted ones (``merged_with``)
(``test_picker_lists_are_saved_one_list_at_a_time``); try the swap once
(``test_a_swap_refused_for_a_moment_is_tried_again``).
"""

from __future__ import annotations

import json
import os
import stat
import sys
import threading
import time

import pytest

from factcat_app import config, prefs
from factcat_app.config import config_path, load, save

MARKS = {
    "managed_tables": {"columns": {"plan": {"bookmark": "b"}}},
    "layout_cache": {"relation": {"kind": "table"}},
    "event_names": ["signup_completed"],
    "grain": "week",
    "top_n": 5,
    "funnel_window_days": 14,
    "retention_n_periods": 9,
    "chart_type": "bar",
}


def test_saves_of_different_keys_at_once_all_land(monkeypatch):
    """A registry write from a worker thread and a form's autosave, together."""
    save({"table": "analytics.events"})
    swap = config.swap_file

    def slow(path, text):
        time.sleep(0.01)
        swap(path, text)

    monkeypatch.setattr(config, "swap_file", slow)
    errors: list[BaseException] = []

    def one(key: str) -> None:
        try:
            save({key: MARKS[key]})
        except BaseException as exc:  # noqa: BLE001 - reported below
            errors.append(exc)

    threads = [threading.Thread(target=one, args=(key,)) for key in MARKS]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    kept = load()
    assert {key: kept[key] for key in MARKS} == MARKS and kept["table"] == "analytics.events"


def test_picker_lists_are_saved_one_list_at_a_time():
    """Two Setup tabs, or two posts landing out of order, each send only the
    list they fetched; neither may drop the other's. None drops one list."""
    dataset = {"scope": "proj-a", "items": ["analytics"]}
    table = {"scope": "proj-a.analytics", "items": ["events"]}
    save({"catalog_lists": {"dataset": dataset}})
    save({"catalog_lists": {"table_name": table}})
    assert load()["catalog_lists"] == {"dataset": dataset, "table_name": table}
    newer = {"scope": "proj-b", "items": ["billing"]}
    save({"catalog_lists": {"dataset": newer, "table_name": None}})
    assert load()["catalog_lists"] == {"dataset": newer}
    save({"catalog_lists": {}})
    assert load()["catalog_lists"] == {"dataset": newer}
    save({"catalog_lists": ["not", "a", "dict"]})
    assert load()["catalog_lists"] == {"dataset": newer}


def test_a_failed_write_leaves_the_old_file_and_no_temp_file(monkeypatch):
    save({"table": "analytics.events", "grain": "week"})
    before = config_path().read_bytes()

    def refuse(src, dst):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "replace", refuse)
    with pytest.raises(OSError, match="No space left"):
        save({"grain": "month"})
    assert config_path().read_bytes() == before
    assert [p.name for p in config_path().parent.iterdir() if ".tmp" in p.name] == []


def test_the_temp_file_is_this_processes_own_and_ignored_by_name(monkeypatch, tmp_path):
    seen = []
    real = os.replace
    monkeypatch.setattr(os, "replace", lambda src, dst: (seen.append(os.path.basename(src)), real(src, dst)))
    monkeypatch.setenv("FACTCAT_CONFIG", str(tmp_path / ".factcat.json"))
    save({"grain": "week"})
    assert seen == [f".factcat.{os.getpid()}.tmp.json"]
    import fnmatch
    assert fnmatch.fnmatch(seen[0], ".factcat.*.json")


def test_a_read_during_a_write_always_parses():
    """Read as another process would, without this process's lock."""
    save({"event_names": ["event_%d" % i for i in range(4000)]})
    stop = threading.Event()
    errors: list[BaseException] = []

    def write() -> None:
        try:
            for i in range(60):
                for attempt in range(20):
                    try:
                        save({"top_n": i})
                        break
                    except config.WriteRefused as exc:
                        # Windows, on a busy machine: the reader was paused with the file open for
                        # longer than the swap waits. A refused save is safe to repeat.
                        if not isinstance(exc.__cause__, PermissionError) or attempt == 19:
                            raise
        except BaseException as exc:  # noqa: BLE001 - reported below
            errors.append(exc)
        finally:
            stop.set()

    def read() -> None:
        while not stop.is_set():
            try:
                with open(config_path(), encoding="utf-8") as handle:
                    text = handle.read()
            except PermissionError:
                time.sleep(0.001)
                continue  # Windows, mid-swap: nothing was read at all.
            try:
                assert len(json.loads(text)["event_names"]) == 4000
            except BaseException as exc:  # noqa: BLE001 - reported below
                errors.append(exc)
                return
            time.sleep(0.001)

    threads = [threading.Thread(target=write), threading.Thread(target=read)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == [] and load()["top_n"] == 59


def test_a_swap_refused_for_a_moment_is_tried_again(monkeypatch):
    """Windows refuses a swap while another program has the file open; that passes."""
    save({"table": "a.b.c"})
    real, tried = os.replace, []

    def busy_twice(src, dst):
        tried.append(dst)
        if len(tried) <= 2:
            raise PermissionError(13, "Access is denied")
        real(src, dst)

    monkeypatch.setattr(os, "replace", busy_twice)
    save({"table": "a.b.d"})
    assert len(tried) == 3 and load()["table"] == "a.b.d" and _temp_files() == []


def test_preferences_takes_its_keys_out_in_the_same_step():
    """Its rewrite goes through the same lock and swap, and loses no other key."""
    config_path().write_text(json.dumps({"table": "analytics.events", "week_start": "sunday", "thousand_sep": "space"}), encoding="utf-8")
    assert prefs.load()["week_start"] == "sunday" and prefs.load()["thousand_sep"] == "space"
    raw = json.loads(config_path().read_text(encoding="utf-8"))
    assert raw == {"table": "analytics.events"}
    assert [p.name for p in config_path().parent.iterdir() if ".tmp" in p.name] == []


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permission bits")
def test_a_save_keeps_the_files_permissions():
    """A mapping file its owner closed to others stays closed after a save."""
    save({"table": "a.b.c"})
    os.chmod(config_path(), 0o600)
    save({"table": "a.b.d"})
    assert stat.S_IMODE(config_path().stat().st_mode) == 0o600


def test_the_swap_copies_the_old_files_mode_onto_the_new_one(monkeypatch):
    """The same promise where the platform has no such bits to read back."""
    save({"table": "a.b.c"})
    copied = []
    real = config.shutil.copymode
    monkeypatch.setattr(config.shutil, "copymode", lambda a, b: (copied.append((a, b)), real(a, b))[1])
    save({"table": "a.b.d"})
    assert [a for a, _ in copied] == [config_path()]
    assert load()["table"] == "a.b.d"


def _temp_files():
    return [p.name for p in config_path().parent.iterdir() if ".tmp" in p.name]


def test_a_refused_write_to_a_read_only_file_leaves_no_temp_file_and_the_next_save_works(monkeypatch):
    """The temp file takes the target's read-only bit; it must still be removed."""
    save({"table": "a.b.c"})
    os.chmod(config_path(), stat.S_IREAD)
    real = os.replace

    def refuse(src, dst):
        raise PermissionError(13, "Access is denied")

    monkeypatch.setattr(os, "replace", refuse)
    with pytest.raises(config.WriteRefused, match="Nothing was changed"):
        save({"table": "a.b.d"})
    assert _temp_files() == []
    monkeypatch.setattr(os, "replace", real)
    os.chmod(config_path(), stat.S_IREAD | stat.S_IWRITE)
    save({"table": "a.b.e"})
    assert load()["table"] == "a.b.e" and _temp_files() == []


def test_a_read_only_temp_file_left_behind_does_not_refuse_the_next_save():
    save({"table": "a.b.c"})
    path = config_path()
    stale = path.with_name(f"{path.stem}.{os.getpid()}.tmp{path.suffix}")
    stale.write_text("{}", encoding="utf-8")
    os.chmod(stale, stat.S_IREAD)
    save({"table": "a.b.d"})
    assert load()["table"] == "a.b.d" and _temp_files() == []


def test_a_file_closed_to_writing_is_not_swapped_over(monkeypatch):
    """A swap could replace a read-only file; the old in-place write could not."""
    save({"table": "a.b.c"})
    before = config_path().read_bytes()
    os.chmod(config_path(), stat.S_IREAD)
    tried = []
    monkeypatch.setattr(os, "replace", lambda src, dst: tried.append(dst))
    try:
        with pytest.raises(config.WriteRefused, match="Nothing was changed"):
            save({"table": "a.b.d"})
        assert tried == [] and config_path().read_bytes() == before and _temp_files() == []
    finally:
        os.chmod(config_path(), stat.S_IREAD | stat.S_IWRITE)
