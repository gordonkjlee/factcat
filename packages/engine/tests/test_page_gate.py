"""The browser tests' server ends a page's requests with the page (``ui/conftest.py``).

Mutations that must fail: admit a closed page's request
(``test_a_closed_pages_request_never_reaches_the_app``); return from ``drain``
without waiting (``test_drain_waits_for_a_request_already_running``).
"""

from __future__ import annotations

import asyncio
import threading

import pytest

from .ui.conftest import PAGE_COOKIE, PageGate


def _call(gate, app, page=None, path="/api/funnel/save"):
    """One request through the gate, from ``page``; its status."""
    sent = []

    async def send(message):
        sent.append(message)

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    headers = [] if page is None else [(b"cookie", f"other=1; {PAGE_COOKIE}={page}".encode())]
    asyncio.run(gate.serving(app)({"type": "http", "path": path, "headers": headers}, receive, send))
    return sent[0]["status"]


def _app(calls, during=lambda: None):
    async def app(scope, receive, send):
        during()
        calls.append(scope["path"])
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    return app


def test_a_closed_pages_request_never_reaches_the_app():
    gate, calls = PageGate(), []
    first, second = gate.admit(), gate.admit()
    assert _call(gate, _app(calls), first) == 200
    gate.refuse(first)
    assert _call(gate, _app(calls), first) == 410
    assert len(calls) == 1
    # Another page, and a request from no page at all, are still served.
    assert _call(gate, _app(calls), second) == _call(gate, _app(calls)) == 200


def test_drain_waits_for_a_request_already_running():
    gate, calls = PageGate(), []
    page = gate.admit()
    started, finish = threading.Event(), threading.Event()

    def during():
        started.set()
        assert finish.wait(30)

    request = threading.Thread(target=_call, args=(gate, _app(calls, during), page))
    request.start()
    assert started.wait(30)
    gate.refuse(page)
    with pytest.raises(AssertionError, match="still running"):
        gate.drain(page, timeout=0.01)
    threading.Timer(0.05, finish.set).start()
    gate.drain(page)
    assert calls == ["/api/funnel/save"]
    request.join()


def test_a_late_save_is_late_inside_the_app(monkeypatch):
    """Held in front of the app, the app could not know of it, as no real server does. Mutation: ``_held``
    waits before it returns, for a save -> red."""
    monkeypatch.setenv("FC_SAVE_DELAY_MS", "1")
    seen = []

    async def receive():
        seen.append("read")
        return {"type": "http.request", "body": b"{}", "more_body": False}

    async def app(scope, receive, send):
        seen.append("app")
        assert (await receive())["body"] == b"{}"
        await receive()  # what comes after the body: the page going away
        await send({"type": "http.response.start", "status": 200, "headers": []})

    async def send(message):
        seen.append(message["type"])

    scope = {"type": "http", "path": "/api/funnel/save", "headers": []}
    asyncio.run(PageGate().serving(app)(scope, receive, send))
    assert seen == ["app", "read", "read", "http.response.start"]
