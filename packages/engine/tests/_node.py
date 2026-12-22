"""Node runs the page's own functions in the unit tier. Missing locally is a skip;
in CI it is a failure, so a runner image without node cannot pass these silently."""

from __future__ import annotations

import os
import shutil

import pytest


def require_node() -> str:
    node = shutil.which("node")
    if node is None:
        if os.environ.get("CI"):
            pytest.fail("node is required in CI: these tests run the page's own functions")
        pytest.skip("node runs the page's own functions")
    return node
