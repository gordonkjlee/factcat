"""Which saves have landed, so a page drawn before one can tell.

A reload fetches its page before the leaving page's last save arrives. The page that
goes from Setup or Preferences names that save, and the next page asks here for how it
ended before it is used. A report's form can be opened again from anywhere, so its saves
are counted as they arrive, and a page drawn while one was on its way is told so.
In memory only: a new process has a new ``BOOT`` and has not seen the saves before it.
"""

from __future__ import annotations

import asyncio
import threading
import time
import uuid
from contextlib import contextmanager
from typing import Any

from .config import REPORT_KEYS

# "<page> <order>", and " left" on the save a page sends as it goes.
HEADER = "X-Factcat-Save"
BOOT = uuid.uuid4().hex[:12]
# How long a save may take to reach the server; how long it then runs is not limited.
ARRIVE_S = 10.0
# The same for a page of another process: its save may have ended with that one.
ARRIVE_RESTARTED_S = 2.0
_PAGES_KEPT = 256
_SAVES_KEPT = 16
_DONE = float("inf")

_lock = threading.Lock()
_written = 0
_pages: dict[str, "_Page"] = {}


class _Page:
    def __init__(self) -> None:
        self.latest: float = 0  # the newest save written, or _DONE once the page is over
        self.answers: dict[int, dict[str, Any] | None] = {}  # by order; None while it runs


def _page(name: str) -> _Page:
    with _lock:
        page = _pages.pop(name, None) or _Page()
        _pages[name] = page
        while len(_pages) > _PAGES_KEPT:
            del _pages[next(iter(_pages))]
        return page


def mark() -> str:
    """How new the files are. A page's is taken before they are read, so it never claims too much."""
    return f"{BOOT}:{_written}"


class Save:
    """One settings save, from its arrival to its answer. Untagged ones only count."""

    def __init__(self, header: str | None) -> None:
        name, _, rest = (header or "").partition(" ")
        order, _, left = rest.partition(" ")
        self.page = _page(name) if name and order.isdigit() else None
        self.order = int(order) if self.page else 0
        self.left = self.page is not None and left == "left"
        if self.page:
            self.page.answers.setdefault(self.order, None)
            while len(self.page.answers) > _SAVES_KEPT:
                del self.page.answers[min(self.page.answers)]

    def write(self, write) -> None:
        """Run ``write``, unless a newer save of the same page already did or that page is over."""
        global _written
        if self.page and self.page.latest > self.order:
            return
        write()
        with _lock:
            _written += 1
        if self.page:
            self.page.latest = self.order

    def answer(self, body: dict[str, Any]) -> dict[str, Any]:
        if not self.page:
            return body
        if self.left:
            self.page.latest = _DONE
        # One given up on was not written, whatever it is told now.
        self.page.answers[self.order] = self.page.answers.get(self.order) or body
        return {**body, "saves": mark()}

    def __enter__(self) -> "Save":
        return self

    def __exit__(self, kind, exc, tb) -> None:
        # A save that broke is answered too, or the page waiting for it never ends.
        if exc is not None:
            self.answer({"ok": False, "error": str(exc) if isinstance(exc, (OSError, ValueError)) else ""})


class _Form:
    """The saves of one report screen's form."""

    def __init__(self) -> None:
        self.last = 0  # the newest that has arrived
        self.running: set[int] = set()
        self.written = 0
        self.failed = 0
        self.why = ""  # the newest failed


_forms = {kind: _Form() for kind in REPORT_KEYS}
_form_at = {f"/api/{kind}/save": form for kind, form in _forms.items()}


@contextmanager
def arriving(path: str):
    """Around a whole request, so that a form's save counts before its body has been read."""
    form = _form_at.get(path)
    if form is None:
        yield
        return
    with _lock:
        form.last += 1
        mine = form.last
        form.running.add(mine)
    try:
        yield
    finally:
        with _lock:
            form.running.discard(mine)


def wrote(kind: str) -> None:
    with _lock:
        _forms[kind].written += 1


def not_written(kind: str, why: str) -> None:
    with _lock:
        _forms[kind].failed += 1
        _forms[kind].why = why


def ended() -> dict[str, tuple[int, int]]:
    """How many saves of each form were written and how many failed. Taken before a page reads them."""
    with _lock:
        return {kind: (form.written, form.failed) for kind, form in _forms.items()}


def late(before: dict[str, tuple[int, int]], *kinds: str) -> str:
    """For a page that shows these forms, read after ``before``: the mark to ask ``landed`` with
    when it may lack a save, else empty. Only right when asked after the files were read."""
    with _lock:
        if not any(_forms[k].running or (_forms[k].written, _forms[k].failed) != before[k] for k in kinds):
            return ""
        return " ".join([BOOT, *(f"{k}:{before[k][0]}:{before[k][1]}:{_forms[k].last}" for k in kinds)])


async def landed(mark: str) -> dict[str, Any]:
    """Once the saves a page may lack have ended: whether one was written, so that the page is
    outdated, else why one could not be."""
    boot, _, rest = mark.partition(" ")
    if boot != BOOT:
        return {"outdated": True}
    waited = [(_forms[kind], *map(int, counts)) for kind, *counts in (one.split(":") for one in rest.split())]
    # One that arrived after the page was drawn is waited for too, until something was written:
    # the page has to be read again then in any case.
    while any(
        form.running and (form.written == written or min(form.running) <= last)
        for form, written, _, last in waited
    ):
        await asyncio.sleep(0.02)
    if any(form.written != written for form, written, _, _ in waited):
        return {"outdated": True}
    return {"outdated": False, "failed": next((form.why for form, _, failed, _ in waited if form.failed != failed), "")}


async def settled(name: str, order: int, boot: str) -> dict[str, Any]:
    """How that save of the page ``name`` ended, once it has. The page is over: nothing it
    sent is written after this answer."""
    page = _page(name)
    deadline = time.monotonic() + (ARRIVE_S if boot == BOOT else ARRIVE_RESTARTED_S)
    while page.answers.get(order) is None:
        if order not in page.answers and time.monotonic() > deadline:
            page.answers[order] = {"ok": False, "error": ""}
            break
        await asyncio.sleep(0.02)
    page.latest = _DONE
    return {**page.answers[order], "saves": mark()}
