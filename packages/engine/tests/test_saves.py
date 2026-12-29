"""How a settings save ended, asked for by the page that replaced the one that sent it."""

from __future__ import annotations

import asyncio
import time

import pytest
from fastapi.testclient import TestClient

from factcat.warehouses import ADAPTERS
from factcat_app import prefs, saves
from factcat_app.config import load
from factcat_app.main import app

client = TestClient(app)


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(saves, "_pages", {})


def _save(url, body, tag):
    return client.post(url, json=body, headers={saves.HEADER: tag})


def _settled(page, order=1, boot=None):
    return client.post("/api/settled", json={"page": page, "order": order, "boot": boot or saves.BOOT}).json()


def test_a_page_is_stamped_before_the_save_it_does_not_show():
    before = client.get("/preferences").text
    seen = int(before.split('data-saves="')[1].split('"')[0].split(":")[1])
    answer = _save("/api/preferences", {"week_start": "sunday"}, "p1 1 left").json()
    assert answer["ok"] is True and answer["saves"] == f"{saves.BOOT}:{seen + 1}"
    assert _settled("p1")["saves"] == f"{saves.BOOT}:{seen + 1}"
    assert f'data-saves="{saves.BOOT}:{seen + 1}"' in client.get("/preferences").text


@pytest.mark.parametrize("url,first,second,kept", [
    ("/api/preferences", {"week_start": "sunday"}, {"week_start": "monday"}, lambda: prefs.load()["week_start"]),
    ("/api/save", {"entity": "new_id"}, {"entity": "old_id"}, lambda: load()["entity"]),
])
@pytest.mark.parametrize("newer", ("p2 2", "p2 1 left"))
def test_an_older_save_landing_last_is_ignored(url, first, second, kept, newer):
    want = next(iter(first.values()))
    assert _save(url, first, newer).json()["ok"] is True
    assert _save(url, second, "p2 1").json()["ok"] is True
    assert kept() == want
    # Another page's save is its own.
    _save(url, second, "p3 1")
    assert kept() != want


def test_a_refused_save_tells_the_next_page_why():
    same = {"thousand_sep": "comma", "decimal_sep": "comma"}
    assert _save("/api/preferences", same, "p4 1 left").status_code == 400
    assert _settled("p4")["ok"] is False and "must differ" in _settled("p4")["error"]


def test_a_save_that_breaks_is_answered(monkeypatch):
    def broken(form):
        raise RuntimeError("boom")

    monkeypatch.setattr(prefs, "save", broken)
    with pytest.raises(RuntimeError):
        _save("/api/preferences", {"theme": "dark"}, "p5 1 left")
    # Read, not asked for: a page with no answer would be waited for without end.
    assert saves._pages["p5"].answers == {1: {"ok": False, "error": ""}}


def test_a_save_that_never_comes_is_given_up_and_one_that_runs_long_is_not(monkeypatch):
    monkeypatch.setattr(saves, "ARRIVE_S", 0.05)
    assert _settled("p6")["ok"] is False
    assert _save("/api/preferences", {"theme": "dark"}, "p6 1 left").json()["ok"] is True
    assert prefs.load()["theme"] == "light"
    assert _settled("p6")["ok"] is False

    async def long_one():
        running = saves.Save("p7 1 left")
        asked = asyncio.create_task(saves.settled("p7", 1, saves.BOOT))
        await asyncio.sleep(0.3)
        assert not asked.done()
        running.answer({"ok": True})
        return await asked

    assert asyncio.run(long_one())["ok"] is True


def test_a_page_asks_about_the_save_it_names_and_is_over_then():
    """The one before was refused; an ordinary save, not only the one sent on the way out, can be asked for."""
    _save("/api/preferences", {"thousand_sep": "comma", "decimal_sep": "comma"}, "p10 1")
    _save("/api/preferences", {"week_start": "sunday"}, "p10 2")
    assert (_settled("p10", 2)["ok"], _settled("p10", 1)["ok"]) == (True, False)
    _save("/api/preferences", {"week_start": "monday"}, "p10 3")
    assert prefs.load()["week_start"] == "sunday"


def test_a_save_that_ended_with_an_earlier_server_is_given_up_sooner(monkeypatch):
    monkeypatch.setattr(saves, "ARRIVE_S", 60)
    monkeypatch.setattr(saves, "ARRIVE_RESTARTED_S", 0.05)
    asked = time.monotonic()
    assert _settled("p11", boot="gone")["ok"] is False
    assert time.monotonic() - asked < 2


def test_only_the_newest_saves_of_a_page_are_remembered():
    for order in range(1, 40):
        _save("/api/preferences", {"theme": "dark"}, f"p12 {order}")
    assert len(saves._pages["p12"].answers) <= saves._SAVES_KEPT and _settled("p12", 39)["ok"] is True


def test_a_save_without_a_page_is_answered_as_before():
    assert client.post("/api/save", json={"entity": "user_id"}).json() == {"ok": True}


LOGIN = {
    "bigquery": {"project": "new-project", "credentials": "key.json"},
    "snowflake": {"account": "new-account", "user": "u", "warehouse": "WH", "role": "R",
                  "private_key_path": "key.p8", "snowflake_auth": "key_pair"},
}


@pytest.mark.parametrize("status,kept", [("denied", False), ("ok", True), ("error", True)])
@pytest.mark.parametrize("kind", list(ADAPTERS))
def test_a_login_nobody_checked_is_checked_when_its_page_has_gone(monkeypatch, kind, status, kept):
    """A page that stays asks for itself, so only the save sent on the way out waits for the check."""
    asked = []

    def check(mapping):
        asked.append(mapping["kind"])
        return {"status": status, "project": "new-project", **({"warehouse": "WH"} if kind == "snowflake" else {})}

    monkeypatch.setattr("factcat_app.main.job_access_from_form", check)
    monkeypatch.setattr("factcat_app.main._JOB_VERDICTS", {})
    form = {"kind": kind, **LOGIN[kind]}
    field = "project" if kind == "bigquery" else "account"
    assert _save("/api/save", form, "p8 1 left").json()["ok"] is kept
    assert asked == [kind] and (load()[field] == form[field]) is kept
    assert _settled("p8")["ok"] is kept
    if kept:
        asked.clear()
        monkeypatch.setattr("factcat_app.main._JOB_VERDICTS", {})
        assert _save("/api/save", form, "p9 1").json()["ok"] is True and asked == []
