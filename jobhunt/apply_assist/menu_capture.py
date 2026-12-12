"""Read the options of react-select menus during the scan, the way a user sees them.

For each react-select (single or multi) the scan finds: focus the box, ArrowDown opens the menu,
read the listbox option texts, press Escape to close the menu this module opened, and take focus
off. Nothing is typed, picked or committed, so no value on the form changes. This is the one place
in apply-assist that presses Escape, and only to close a menu it opened itself; fill.py, which
fills the form, never presses Escape or Enter (tests/test_apply_assist.py guards that).

A menu that does not open, cannot be read, looks partial (it says it holds more options than it
renders) or lists more than a stored answer list allows records no options: never a guess.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from jobhunt.apply_assist import questions, submit_guard
from jobhunt.apply_assist.schema import FieldSpec

_POLLS = 10  # x fill._OPTION_POLL_S = 1 s to see a menu open on its first option


def capture_menu_options(page: Any, fields: list[FieldSpec]) -> list[FieldSpec]:
    """The same fields, each react-select carrying `menu_options` (the option texts, [] when they
    could not be read) and `multi` (it takes several options). Only on a page that has the
    dry-run submit guard: without it nothing is opened."""
    if not submit_guard.installed(page):
        return list(fields)
    out: list[FieldSpec] = []
    for spec in fields:
        try:
            out.append(_with_menu_options(page, spec))
        except Exception:  # noqa: BLE001 — a menu that cannot be read has no options recorded
            out.append(spec)
    return out


def _with_menu_options(page: Any, spec: FieldSpec) -> FieldSpec:
    from jobhunt.apply_assist import fill  # fill imports this module: look it up when called

    if spec.kind != "text" or spec.options or not spec.selector or fill._widget(spec):
        return spec
    loc = page.locator(spec.selector).first
    combobox = fill._detect_react_select(loc)
    if combobox is None:
        return spec
    spec = replace(spec, multi=bool(combobox.get("multi")))
    before = _committed(loc, fill)
    options: list[str] | None = None
    opened = False
    try:
        loc.focus(timeout=fill._ACTION_TIMEOUT_MS)
        loc.press("ArrowDown", timeout=fill._ACTION_TIMEOUT_MS)  # opens the menu
        focused = ""
        for _ in range(_POLLS):
            focused = fill._focused_option(loc)
            if focused:
                break
            fill._pause(fill._OPTION_POLL_S)
        state = fill._detect_react_select(loc) or {}
        opened = bool(focused) or state.get("expanded") is True
        if focused and not fill._menu_is_partial(loc):
            options = fill._menu_options(loc)
    finally:
        try:
            if opened:  # Escape only closes a menu that is open
                loc.press("Escape", timeout=fill._ACTION_TIMEOUT_MS)
            loc.blur(timeout=fill._ACTION_TIMEOUT_MS)
        except Exception:  # noqa: BLE001 — a blur from the next field closes it anyway
            pass
    if _committed(loc, fill) != before:
        return replace(spec, disturbed=True)  # reading the menu changed the value: trust nothing
    shown = [" ".join(str(t).split()) for t in options or []]
    shown = [t for t in shown if t]
    keys = [t.casefold() for t in shown]
    if shown and len(set(keys)) != len(keys):
        return replace(spec, disturbed=True)  # a repeated text: no pick or typing can be trusted
    if not shown or len(shown) > questions._MAX_OPTIONS:
        return spec  # unreadable or too long: no options recorded
    return replace(spec, menu_options=shown)


def _committed(loc: Any, fill: Any) -> tuple:
    """The field's committed value: the single value text, or the chips of a multi-select."""
    state = fill._detect_react_select(loc) or {}
    chips = loc.evaluate(fill._MULTI_CHIPS_JS, timeout=fill._READBACK_TIMEOUT_MS)
    return (str(state.get("value") or ""), tuple(str(c) for c in chips or []))
