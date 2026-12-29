"""The components gallery's index: what each part is for, its contract, its pictures.

No browser here. ``test_gallery.py`` takes the pictures and leaves a manifest per
component beside them; ``write_index`` turns the components README, the
contracts and those manifests into one static page. The coverage test reads
``TEXT_ONLY`` and the ``@case`` names without a browser, so it runs in the
default suite.
"""

from __future__ import annotations

import html
import json
import re
from pathlib import Path

from ..test_components import _HEADER, _index_rows, _main_file

OUT = Path("test-results/ui/gallery")
THEMES = ("light", "dark")

# Components that draw nothing of their own: a picture of them would be a picture of a page.
TEXT_ONLY = {
    "mapping-fields": "Hidden inputs only: the page carries the Setup mapping and Preferences in them, "
                      "and nothing is drawn.",
    "mapping-checks": "Functions only: they answer whether the write destination and location are ready, "
                      "and the page decides what to show.",
    "vocab": "Functions only: they pick the user's wording (plain or SQL). Every label in the other "
             "pictures is drawn through them.",
    "number-format": "Functions only: they write a number with Preferences' separators. The filter row's "
                     "number box and the volume pane's counts show the result.",
    "partial-days": "Functions only: they write the days a cut-short period covers. The chart's and the "
                    "volume pane's tooltips and the PNG footnotes show the result.",
    "chart-colours": "Functions only: they read the colours a chart is drawn in and say when those changed. "
                     "The volume pane's picture is drawn through them.",
}

CONTRACT_KEYS = ("Requires", "Context", "Provides", "Used by")


def purpose(rest: str) -> str:
    """The README row's "For" column."""
    return rest.split("|")[0].strip()


def contract(name: str) -> dict[str, str]:
    """The header's contract lines as written, for reading rather than checking."""
    match = _HEADER.match(_main_file(name).read_text(encoding="utf-8"))
    out: dict[str, str] = {}
    for line in (match.group(1) if match else "").splitlines():
        key, sep, value = line.strip().partition(":")
        if sep and key in CONTRACT_KEYS:
            out[key] = value.strip()
    return out


def manifest_path(out: Path, name: str) -> Path:
    return out / f"{name}.json"


def picture(name: str, state: str, theme: str) -> str:
    return f"{name}-{state}-{theme}.png"


def _md(text: str) -> str:
    """Escape, then turn the README's `code` spans into <code>."""
    return re.sub(r"`([^`]+)`", r"<code>\1</code>", html.escape(text, quote=False))


STYLE = """
body { font: 15px/1.5 system-ui, sans-serif; color: #1f1d1a; background: #fbf8f3; margin: 0 auto;
       max-width: 1200px; padding: 2rem 1.5rem 4rem; }
h1 { margin: 0 0 0.25rem; } .lede { color: #5b554d; margin: 0 0 1.5rem; }
nav ol { columns: 3; padding-left: 1.25rem; margin: 0 0 2rem; }
section { border-top: 1px solid #ddd5c8; padding: 1.5rem 0; }
h2 { margin: 0 0 0.25rem; font-size: 1.25rem; } h2 code { font-size: inherit; }
.for { margin: 0 0 0.75rem; }
dl { display: grid; grid-template-columns: max-content 1fr; gap: 0.2rem 1rem; margin: 0 0 1rem;
     font-size: 0.85rem; }
dt { color: #5b554d; } dd { margin: 0; word-break: break-word; }
code { font: 0.85em ui-monospace, monospace; background: #efe9df; padding: 0 0.2em; }
.text-only { background: #efe9df; padding: 0.6rem 0.8rem; margin: 0; }
.missing { color: #b42318; }
figure { margin: 0 0 1.25rem; }
figcaption { font-weight: 600; margin: 0 0 0.4rem; }
.pair { display: grid; grid-template-columns: 1fr 1fr; gap: 1rem; align-items: start; }
.pair div { padding: 0.5rem; background: #fff; border: 1px solid #ddd5c8; overflow: auto; }
.pair div.dark { background: #1a1816; border-color: #3a342e; }
.pair span { display: block; font-size: 0.75rem; color: #8a8378; margin-bottom: 0.25rem; }
.pair img { max-width: 100%; height: auto; display: block; }
"""


def write_index(out: Path = OUT) -> Path:
    """Write ``index.html`` from the README, the contracts and the manifests found in ``out``."""
    rows = _index_rows()
    parts = [
        "<!DOCTYPE html>", '<html lang="en"><head><meta charset="utf-8">',
        "<title>Factcat components</title>", f"<style>{STYLE}</style></head><body>",
        "<h1>Factcat components</h1>",
        '<p class="lede">Every shared part in <code>factcat_app/templates/components/</code>, in the '
        "README's order: what it is for, what a page must supply and what it gets, and the part in its "
        "main states, light and dark. Built by <code>tests/ui/test_gallery.py</code> with a fake warehouse.</p>",
        "<nav><ol>", *(f'<li><a href="#{n}">{n}</a></li>' for n in rows), "</ol></nav>",
    ]
    for name, (_, rest) in rows.items():
        parts.append(f'<section id="{name}"><h2><code>{name}</code></h2>')
        parts.append(f'<p class="for">{_md(purpose(rest))}</p><dl>')
        for key, value in contract(name).items():
            parts.append(f"<dt>{key}</dt><dd>{_md(value)}</dd>")
        parts.append("</dl>")
        if name in TEXT_ONLY:
            parts.append(f'<p class="text-only">No picture. {_md(TEXT_ONLY[name])}</p>')
        else:
            path = manifest_path(out, name)
            states = json.loads(path.read_text(encoding="utf-8"))["states"] if path.exists() else []
            if not states:
                parts.append('<p class="missing">No pictures yet: run the gallery test for this component.</p>')
            for st in states:
                parts.append(f"<figure><figcaption>{_md(st['caption'])}</figcaption><div class=\"pair\">")
                for theme in THEMES:
                    file = picture(name, st["state"], theme)
                    if (out / file).exists():
                        parts.append(f'<div class="{theme}"><span>{theme}</span>'
                                     f'<img src="{file}" alt="{html.escape(name)}, {html.escape(st["caption"])}, '
                                     f'{theme}" loading="lazy"></div>')
                parts.append("</div></figure>")
        parts.append("</section>")
    parts.append("</body></html>")
    out.mkdir(parents=True, exist_ok=True)
    index = out / "index.html"
    index.write_text("\n".join(parts), encoding="utf-8")
    return index
