"""Driving a type-to-filter list the way a person does: click the field, type, press Enter."""

from __future__ import annotations


def field(page, select: str):
    """The text field that stands in for ``select`` (a CSS selector for the hidden select)."""
    return page.locator(f"{select} + .fc-combo .fc-combo-input").first


def pick(page, select: str, name: str) -> None:
    """Type the exact name and press Enter; the select must then hold that name, not a near match."""
    box = field(page, select)
    box.click()
    page.keyboard.type(name)
    page.keyboard.press("Enter")
    got = page.locator(select).first.input_value()
    assert got == name, f"typed {name!r} into {select}, picked {got!r}"
