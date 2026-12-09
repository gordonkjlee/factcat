"""The components gallery lists every component, and only components.

``tests/ui/test_gallery.py`` pictures a component through an ``@case("name")``;
one that draws nothing has a reason in ``gallery.TEXT_ONLY``. The cases are read
from the source, not imported, so this runs without a browser.

Mutations that must fail:
- drop a component's ``@case`` -> test_every_component_is_in_the_gallery
- a ``TEXT_ONLY`` entry for a component that is not in the folder -> test_the_gallery_names_only_components
- a component both pictured and in ``TEXT_ONLY`` -> test_the_gallery_names_only_components
- ``event-card`` moved into ``TEXT_ONLY`` with its case deleted -> test_a_text_only_component_has_no_styles
"""

from __future__ import annotations

import ast
from pathlib import Path

from .test_components import COMPONENTS, _components, _index_rows
from .ui import gallery

GALLERY_TEST = Path(__file__).parent / "ui" / "test_gallery.py"


def _cases() -> list[str]:
    tree = ast.parse(GALLERY_TEST.read_text(encoding="utf-8"))
    return [d.args[0].value for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)
            for d in node.decorator_list
            if isinstance(d, ast.Call) and getattr(d.func, "id", "") == "case"]


def test_every_component_is_in_the_gallery():
    covered = set(_cases()) | set(gallery.TEXT_ONLY)
    missing = sorted(set(_components()) - covered)
    assert not missing, f"add a @case to tests/ui/test_gallery.py, or a reason to gallery.TEXT_ONLY: {missing}"


def test_the_gallery_names_only_components():
    cases = _cases()
    assert len(cases) == len(set(cases)), "a component has two cases"
    both = set(cases) & set(gallery.TEXT_ONLY)
    assert not both, f"both pictured and text-only: {sorted(both)}"
    unknown = sorted((set(cases) | set(gallery.TEXT_ONLY)) - set(_components()))
    assert not unknown, f"the gallery names components that are not in the folder: {unknown}"


def test_a_text_only_component_has_no_styles():
    """A part with a stylesheet draws something, so it gets a picture, not a reason."""
    styled = sorted(n for n in gallery.TEXT_ONLY if any((COMPONENTS / n).glob("*.css")))
    assert not styled, f"these have styles, so they draw: give them a @case instead: {styled}"


def test_the_index_follows_the_readme_and_shows_each_contract(tmp_path):
    page = gallery.write_index(tmp_path).read_text(encoding="utf-8")
    at = [page.index(f'<section id="{name}">') for name in _index_rows()]
    assert at == sorted(at)
    assert "<dt>Requires</dt><dd>FILTER_UI, #chart-subtitle</dd>" in page
    assert "<dt>Context</dt><dd>config, prefs</dd>" in page
    assert "No picture. Hidden inputs only" in page
    assert "http://" not in page and "https://" not in page
