"""Driving a type-to-filter list the way a person does: click the field, type, press Enter."""

from __future__ import annotations


def field(page, select: str):
    """The text field that stands in for ``select`` (a CSS selector for the hidden select)."""
    return page.locator(f"{select} + .fc-combo .fc-combo-input").first


def pick(page, select: str, text: str) -> None:
    box = field(page, select)
    box.click()
    page.keyboard.type(text)
    page.keyboard.press("Enter")
