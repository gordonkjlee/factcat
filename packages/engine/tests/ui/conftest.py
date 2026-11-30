"""The app on a loopback port for the browser tests. Warehouse is mocked."""

from __future__ import annotations

import json
import socket
import threading
import time

import pytest


@pytest.fixture(scope="module")
def base_url(tmp_path_factory):
    uvicorn = pytest.importorskip("uvicorn")
    mp = pytest.MonkeyPatch()
    cfg = tmp_path_factory.mktemp("cfg") / "cfg.json"
    cfg.write_text(json.dumps({}), encoding="utf-8")
    mp.setenv("FACTCAT_CONFIG", str(cfg))
    mp.setattr("factcat_app.main.bootstrap_project", lambda: "synthetic-project")
    mp.setattr("factcat_app.catalog.list_datasets", lambda **_: ["analytics"])
    mp.setattr("factcat_app.catalog.list_tables", lambda **_: ["events"])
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
