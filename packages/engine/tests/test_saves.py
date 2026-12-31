"""How a save ended, asked for by the page that needs to know before it is used."""

from __future__ import annotations

import asyncio
import html
import socket
import threading
import time

import pytest
from fastapi.testclient import TestClient

from factcat.warehouses import ADAPTERS
from factcat_app import prefs, reports, saves
from factcat_app.config import DEFAULTS, REPORT_KEYS, load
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


# A page that shows a report's form, drawn while a save of that form is on its way.

KINDS = tuple(REPORT_KEYS)
PAGES = {"events": "/events", "funnel": "/funnel", "retention": "/retention"}


@pytest.fixture()
def forms(monkeypatch):
    forms = {kind: saves._Form() for kind in KINDS}
    monkeypatch.setattr(saves, "_forms", forms)
    monkeypatch.setattr(saves, "_form_at", {f"/api/{kind}/save": form for kind, form in forms.items()})
    return forms


def _mark(url):
    return html.unescape(client.get(url).text.split('data-late="')[1].split('"')[0])


def _landed(mark):
    return client.post("/api/reports/landed", json={"late": mark}).json()


def _form(kind, **more):
    return {**{key: DEFAULTS[key] for key in REPORT_KEYS[kind]}, **more}


class _Drawing:
    """Something that happens after a page has read the file and before it is marked."""

    def __init__(self, monkeypatch):
        self.then, real = None, reports.state

        def state(*args, **kwargs):
            out = real(*args, **kwargs)
            then, self.then = self.then, None
            if then:
                then()
            return out

        monkeypatch.setattr(reports, "state", state)


@pytest.fixture()
def drawing(monkeypatch):
    return _Drawing(monkeypatch)


@pytest.mark.parametrize("kind", KINDS)
def test_a_page_with_no_save_on_its_way_has_no_mark(forms, kind):
    assert client.post(f"/api/{kind}/save", json=_form(kind)).json()["ok"] is True
    assert forms[kind].written == 1 and not forms[kind].running
    assert _mark(PAGES[kind]) == "" == _mark("/reports")


@pytest.mark.parametrize("kind", KINDS)
def test_only_the_pages_that_show_the_form_are_marked(forms, kind):
    with saves.arriving(f"/api/{kind}/save"):
        marked = [url for url in (*PAGES.values(), "/reports") if _mark(url)]
        assert 'data-late=""' in client.get("/setup").text and 'data-late=""' in client.get("/preferences").text
    assert marked == [PAGES[kind], "/reports"]


@pytest.mark.parametrize("kind", KINDS)
def test_a_save_written_while_the_page_is_drawn_makes_it_outdated(forms, drawing, kind):
    """Mutation: the mark asked for before the file is read, or ``ended`` taken after it -> red."""
    drawing.then = lambda: reports.keep_working_copy(kind, _form(kind))
    mark = _mark(PAGES[kind])
    assert mark and _landed(mark) == {"outdated": True}


@pytest.mark.parametrize("wrong", ("refused", "older than one already written", "cancelled"))
def test_a_save_that_was_not_written_leaves_the_page_as_it_is(forms, drawing, wrong):
    """Mutation: ``saves.wrote`` before the refusal, or for a save that is ignored -> red."""
    on_its_way = saves.arriving("/api/funnel/save")
    drawing.then = on_its_way.__enter__
    mark = _mark("/funnel")
    form = _form("funnel", page_id="p1", page_order=1)
    if wrong == "refused":
        with pytest.raises(reports.ReportsError):
            reports.keep_working_copy("funnel", {**form, "shown_report": "gone"})
    elif wrong != "cancelled":
        reports.finish_page(form)
        reports.keep_working_copy("funnel", form)
    on_its_way.__exit__(None, None, None)
    assert mark and _landed(mark) == {"outdated": False, "failed": ""}


def test_a_save_that_could_not_be_written_says_why_once(forms, drawing, monkeypatch):
    def full(data):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(reports, "save", full)
    drawing.then = lambda: client.post("/api/funnel/save", json=_form("funnel"))
    mark = _mark("/funnel")
    assert _landed(mark) == {"outdated": False, "failed": forms["funnel"].why} and forms["funnel"].why
    # An older failure is no news to a page that waits for something else.
    with saves.arriving("/api/funnel/save"):
        later = _mark("/funnel")
    assert later and _landed(later) == {"outdated": False, "failed": ""}


def test_a_page_of_another_process_is_outdated(forms):
    assert _landed("another funnel:0:0:1") == {"outdated": True}


def _asked(mark):
    """``landed`` as a task, and whether it has answered after a moment."""
    async def soon(task):
        await asyncio.sleep(0.1)
        return task.done()

    return asyncio.ensure_future(saves.landed(mark)), soon


def test_the_wait_is_for_the_saves_before_the_page_and_for_no_later_one_once_it_is_outdated(forms):
    async def order():
        before = saves.ended()
        one, two = saves.arriving("/api/funnel/save"), saves.arriving("/api/funnel/save")
        one.__enter__()
        task, soon = _asked(saves.late(before, "funnel"))
        two.__enter__()
        saves.wrote("funnel")
        assert await soon(task) is False  # the one the page may lack still runs
        one.__exit__(None, None, None)
        assert await asyncio.wait_for(task, 5) == {"outdated": True}
        two.__exit__(None, None, None)

    asyncio.run(order())


def test_a_later_save_is_waited_for_while_the_page_could_still_be_used(forms):
    """The page would be freed with a save under way that it does not show."""
    async def order():
        before = saves.ended()
        one, two = saves.arriving("/api/funnel/save"), saves.arriving("/api/funnel/save")
        one.__enter__()
        task, soon = _asked(saves.late(before, "funnel"))
        two.__enter__()
        one.__exit__(None, None, None)
        assert await soon(task) is False
        saves.wrote("funnel")
        two.__exit__(None, None, None)
        assert await asyncio.wait_for(task, 5) == {"outdated": True}

    asyncio.run(order())


@pytest.mark.parametrize("how", (RuntimeError, asyncio.CancelledError, KeyboardInterrupt))
def test_a_request_that_breaks_is_not_waited_for(forms, how):
    with pytest.raises(how):
        with saves.arriving("/api/events/save"):
            raise how
    assert not forms["events"].running


def test_a_body_that_is_no_form_ends_the_wait(forms):
    broken = TestClient(app, raise_server_exceptions=False)
    for body in (b"{", b"[]", b""):
        broken.post("/api/funnel/save", content=body)
    assert forms["funnel"].last == 3 and not forms["funnel"].running and not forms["funnel"].written


def test_a_save_whose_browser_has_gone_is_not_waited_for(forms):
    """On a real server: half of the save arrives, then the connection ends."""
    uvicorn = pytest.importorskip("uvicorn")
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="critical", lifespan="off"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    def until(done):
        deadline = time.monotonic() + 20
        while not done():
            assert time.monotonic() < deadline
            time.sleep(0.02)

    try:
        until(lambda: server.started)
        half = socket.create_connection(("127.0.0.1", port))
        half.sendall(b"POST /api/funnel/save HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\n"
                     b"Content-Length: 5000\r\n\r\n{\"funnel_steps\": ")
        until(lambda: forms["funnel"].running)
        mark = _mark("/funnel")
        answers = []
        asking = threading.Thread(target=lambda: answers.append(_landed(mark)), daemon=True)
        asking.start()
        asking.join(0.3)
        assert mark and answers == []
        half.close()
        asking.join(20)
        assert answers == [{"outdated": False, "failed": ""}] and not forms["funnel"].running
    finally:
        server.should_exit = True
        thread.join(10)
