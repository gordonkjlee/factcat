"""The app on a loopback port for the browser tests. Warehouse is mocked.

Every page comes from `new_page`, whose context serves the templates' CDN
scripts from `vendor/` and fails the test on any request that leaves
127.0.0.1: the tests depend on the app, not on the network.

A page saves a moment after an edit, and the app finds its files as each request
arrives, so a save that outlives its test would land in the next test's files.
``PageGate`` ends a page's requests with the page: later ones are refused, and
those already running are waited for.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import os
import socket
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

import pytest

VENDOR = Path(__file__).parent / "vendor"
CHART_JS = "https://cdn.jsdelivr.net/npm/chart.js@4.4.1/dist/chart.umd.min.js"
VENDORED = {CHART_JS: VENDOR / "chart.umd.min.js"}

PAGE_COOKIE = "fc_test_page"


class PageGate:
    """The app as the tests serve it: each request belongs to the page whose cookie it carries."""

    def __init__(self) -> None:
        self._ids = (str(n) for n in itertools.count(1))
        self._open: set[str] = set()
        self._running: list[str] = []
        self._changed = threading.Condition()

    def admit(self) -> str:
        page = next(self._ids)
        self._open.add(page)
        return page

    def refuse(self, page: str) -> None:
        with self._changed:
            self._open.discard(page)

    def drain(self, page: str, timeout: float = 30) -> None:
        with self._changed:
            done = self._changed.wait_for(lambda: page not in self._running, timeout)
        assert done, f"a request from a closed page was still running after {timeout}s"

    def serving(self, app):
        async def gated(scope, receive, send):
            if scope["type"] != "http":
                return await app(scope, receive, send)
            cookies = dict(scope["headers"]).get(b"cookie", b"").decode("latin-1")
            page = dict(c.strip().partition("=")[::2] for c in cookies.split(";")).get(PAGE_COOKIE)
            with self._changed:
                refused = page is not None and page not in self._open
                if not refused:
                    self._running.append(page)
            if refused:
                await send({"type": "http.response.start", "status": 410, "headers": []})
                return await send({"type": "http.response.body", "body": b""})
            try:
                await app(scope, await _held(scope, receive), send)
            finally:
                with self._changed:
                    self._running.remove(page)
                    self._changed.notify_all()

        return gated


async def _held(scope, receive):
    """A loaded server, on request: FC_SAVE_DELAY_MS=300 FC_LOAD_DELAY_MS=600 make each save late
    and each screen's load later still, so a save from an earlier page lands first. The app has
    a late save from the start, as from a real server, and reads it late."""
    kind = "SAVE" if scope["path"].endswith("/save") else "" if "/" in scope["path"][1:] else "LOAD"
    delay = float(os.environ.get(f"FC_{kind}_DELAY_MS") or 0) / 1000 if kind else 0
    if delay and kind == "LOAD":
        await asyncio.sleep(delay)
    if not delay or kind == "LOAD":
        return receive
    messages = []

    async def late():
        if not messages:
            # Read first: a save already received is written even if its page has gone.
            messages.append(await receive())
            while messages[-1].get("more_body"):
                messages.append(await receive())
            await asyncio.sleep(delay)
            messages.append(None)
        return messages.pop(0) if messages[0] else await receive()

    return late


GATE = PageGate()


@pytest.fixture(scope="module")
def base_url(tmp_path_factory):
    uvicorn = pytest.importorskip("uvicorn")
    mp = pytest.MonkeyPatch()
    cfg = tmp_path_factory.mktemp("cfg") / "cfg.json"
    cfg.write_text(json.dumps({}), encoding="utf-8")
    mp.setenv("FACTCAT_CONFIG", str(cfg))
    mp.setenv("FACTCAT_REPORTS", str(cfg.with_name("reports.json")))
    mp.setattr("factcat_app.main.bootstrap_project", lambda: "synthetic-project")
    mp.setattr("factcat_app.catalog.list_datasets", lambda **_: ["analytics"])
    # The real call's shape: /api/tables spreads it into its answer.
    mp.setattr("factcat_app.catalog.list_tables",
               lambda **_: {"location": "EU", "tables": [{"id": "events", "kind": "table"}]})
    # A developer's own login must not answer for the made-up project: a real
    # "denied" is remembered, and every later save then asks Google again.
    mp.setattr("factcat_app.main._JOB_VERDICTS", {})
    try:
        import google.auth
        from google.auth.exceptions import DefaultCredentialsError
    except ImportError:
        pass
    else:
        def no_login(*args, **kwargs):
            raise DefaultCredentialsError("no login in the browser tests")

        mp.setattr(google.auth, "default", no_login)
    from factcat_app.main import app

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(GATE.serving(app), host="127.0.0.1", port=port, log_level="warning"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    while not server.started:
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    t.join(5)
    mp.undo()


@pytest.fixture(scope="module")
def browser(request):
    """Headless Chromium hides scrollbars; a module that measures what one takes sets ``REAL_SCROLLBARS = True``."""
    sync_api = pytest.importorskip("playwright.sync_api")
    shown = ["--hide-scrollbars"] if getattr(request.module, "REAL_SCROLLBARS", False) else None
    with sync_api.sync_playwright() as p:
        b = p.chromium.launch(ignore_default_args=shown)
        yield b
        b.close()


def deal(files, groups):
    """Which group runs each test, given each test's file: the smallest so far. The gallery stays
    whole, because its last test writes the index of them all."""
    whole = "test_gallery.py"
    sizes = [files.count(whole)] + [0] * (groups - 1)
    out = []
    for file in files:
        to = 0 if file == whole else sizes.index(min(sizes))
        sizes[to] += file != whole
        out.append(to + 1)
    return out


@pytest.hookimpl(trylast=True)
def pytest_collection_modifyitems(config, items):
    """FC_UI_GROUP=2/6 runs the second of six groups, as CI does. After -m has picked the tests."""
    group = os.environ.get("FC_UI_GROUP")
    if not group:
        return
    mine, groups = map(int, group.split("/"))
    assert 1 <= mine <= groups, f"no group {group}"
    to = deal([item.path.name for item in items], groups)
    config.hook.pytest_deselected(items=[i for i, g in zip(items, to) if g != mine])
    items[:] = [i for i, g in zip(items, to) if g == mine]


@pytest.hookimpl(wrapper=True)
def pytest_runtest_call(item):
    # Checked in the call phase so a stray request fails the test itself, not its teardown.
    result = yield
    external = getattr(item, "fc_external", [])
    assert external == [], f"a ui test requested a non-loopback URL: {external}"
    return result


def another_tab(context):
    """One more tab in a context ``new_page`` made, so the same rules hold for its requests."""
    page = context.new_page()
    # FC_CPU_THROTTLE=20 slows the page's CPU, to reproduce a timing failure seen only on a slow CI runner.
    rate = float(os.environ.get("FC_CPU_THROTTLE") or 0)
    if rate > 1:
        context.new_cdp_session(page).send("Emulation.setCPUThrottlingRate", {"rate": rate})
    return page


@pytest.fixture()
def new_page(browser, request):
    """``new_page()`` opens a page; ``new_page.close_all()`` ends the ones open so far, so a
    test can write new files for its next page."""
    contexts = []
    external: list[str] = []
    request.node.fc_external = external

    def route(r):
        url = r.request.url
        if url in VENDORED:
            r.fulfill(path=VENDORED[url], content_type="application/javascript")
        elif urlsplit(url).hostname == "127.0.0.1":
            r.fallback()
        else:
            external.append(url)
            r.abort()

    def make(**options):
        context = browser.new_context(**options)
        context.route("**/*", route)
        page_id = GATE.admit()
        context.add_cookies([{"name": PAGE_COOKIE, "value": page_id, "domain": "127.0.0.1", "path": "/"}])
        contexts.append((page_id, context))
        return another_tab(context)

    def close_all():
        for page_id, _ in contexts:
            GATE.refuse(page_id)
        for _, context in contexts:
            context.close()
        for page_id, _ in contexts:
            GATE.drain(page_id)
        contexts.clear()

    make.close_all = close_all
    yield make
    close_all()


class Shut:
    """``hold(shut)``: every save waits until ``shut.open()``, however long the test takes to get there."""

    def __init__(self) -> None:
        self._opened = threading.Event()
        self.open = self._opened.set

    async def __call__(self) -> None:
        while not self._opened.is_set():
            await asyncio.sleep(0.02)


@pytest.fixture()
def shut(monkeypatch):
    """Named after ``new_page`` in a test, so it opens before the page waits for its saves."""
    # A held settings save has not arrived yet, and the app gives up on those.
    monkeypatch.setattr("factcat_app.saves.ARRIVE_S", 25.0)
    gate = Shut()
    yield gate
    gate.open()
