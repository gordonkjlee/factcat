"""The app on a loopback port for the browser tests. Warehouse is mocked.

Every page comes from `new_page`, whose context serves the templates' CDN
scripts from `vendor/` and fails the test on any request that leaves
127.0.0.1: the tests depend on the app, not on the network.
"""

from __future__ import annotations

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
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    while not server.started:
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    t.join(5)
    mp.undo()


@pytest.fixture(scope="module")
def browser():
    sync_api = pytest.importorskip("playwright.sync_api")
    with sync_api.sync_playwright() as p:
        b = p.chromium.launch()
        yield b
        b.close()


@pytest.hookimpl(wrapper=True)
def pytest_runtest_call(item):
    # Checked in the call phase so a stray request fails the test itself, not its teardown.
    result = yield
    external = getattr(item, "fc_external", [])
    assert external == [], f"a ui test requested a non-loopback URL: {external}"
    return result


@pytest.fixture()
def new_page(browser, request):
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
        contexts.append(context)
        page = context.new_page()
        # FC_CPU_THROTTLE=20 slows the page's CPU, to reproduce a timing failure seen only on a slow CI runner.
        rate = float(os.environ.get("FC_CPU_THROTTLE") or 0)
        if rate > 1:
            context.new_cdp_session(page).send("Emulation.setCPUThrottlingRate", {"rate": rate})
        return page

    yield make
    for context in contexts:
        context.close()
