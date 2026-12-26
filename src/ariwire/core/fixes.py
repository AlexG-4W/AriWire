"""Automatic fixes for simple issues, for one issue or for several at once."""

from enum import Enum, auto

from ariwire.core import assemble, edit
from ariwire.core.edit import Kind
from ariwire.core.model import Harness
from ariwire.core.pinout import drop_lost_signals, lost_signals
from ariwire.core.validation import Issue


class Fix(Enum):
    """The available fixes; their display names are defined in ``app``."""

    DELETE = auto()
    TRIM = auto()  # strip spaces around a name
    NEW_LOOK = auto()
    NO_STYLE = auto()
    NO_SHEET = auto()
    NO_SIGNALS = auto()  # signals of pins that the type does not have


_KINDS: dict[str, Kind] = {
    "unused-splice": "splices",
    "unused-node": "nodes",
    "unused-wire": "wires",
    "unused-cable": "cables",
    "self-connection": "connections",
}


def fix_for(harness: Harness, issue: Issue) -> Fix | None:
    """Return the fix for an issue, or None if it needs a decision by the user."""
    if issue.code in _KINDS:
        return Fix.DELETE
    if issue.code == "padded-id":
        # Pins and cores are edited in the type editor.
        is_object = any(_has(harness, kind, issue.where) for kind in edit.KINDS)
        return Fix.TRIM if is_object else None
    if issue.code == "unknown-reference":
        is_connector = _has(harness, "connectors", issue.where)
        return Fix.NO_SIGNALS if is_connector and lost_signals(harness, issue.where) else None
    if issue.code == "idle-option":
        return Fix.NO_SHEET if issue.where == "sheet" else Fix.NEW_LOOK
    return {"unknown-style": Fix.NO_STYLE, "small-text": Fix.NO_SHEET}.get(issue.code)


def apply_fix(harness: Harness, issue: Issue) -> Harness:
    """Fix one issue; DataError states why this is not possible, e.g. a duplicate id."""
    match fix_for(harness, issue):
        case Fix.DELETE:
            harness = assemble.discard(harness, _KINDS[issue.code], issue.where)
        case Fix.TRIM:
            harness = _trimmed(harness, issue.where)
        case Fix.NEW_LOOK:
            harness = edit.change_drawing(harness, look=2)
        case Fix.NO_STYLE:
            harness = edit.change_drawing(harness, style="", sheet=None)
        case Fix.NO_SHEET:
            harness = edit.change_drawing(harness, sheet=None)
        case Fix.NO_SIGNALS:
            harness = drop_lost_signals(harness, issue.where)
    return harness


def apply_all(harness: Harness, issues: list[Issue]) -> Harness:
    """Fix several issues as one step; issues solved by an earlier fix are skipped."""
    for issue in issues:
        kind = _KINDS.get(issue.code)
        if kind and not _has(harness, kind, issue.where):
            continue
        harness = apply_fix(harness, issue)
    return harness


def lost_parts(harness: Harness, issues: list[Issue]) -> tuple[str, ...]:
    """Return the accessories that a fix would delete with their cable or splice.

    They were added deliberately, so the user must confirm the deletion.
    """
    found: dict[str, None] = {}
    for issue in issues:
        kind = _KINDS.get(issue.code)
        if kind and _has(harness, kind, issue.where):
            for other, name in assemble.losses(harness, kind, issue.where):
                if other == "accessories":
                    found[name] = None
    return tuple(found)


def _has(harness: Harness, kind: Kind, name: str) -> bool:
    return any(edit.id_of(kind, item) == name for item in edit.items(harness, kind))


def _trimmed(harness: Harness, name: str) -> Harness:
    """Strip the spaces around the id of all objects with this name."""
    for kind in edit.KINDS:
        if _has(harness, kind, name):
            harness = edit.rename(harness, kind, name, name.strip())
    return harness
