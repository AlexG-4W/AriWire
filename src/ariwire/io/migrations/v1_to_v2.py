"""Migration to schema 2: look 2 is the default, and a field of ``slack`` is renamed."""

from typing import Any

FULL_TURN = 360
SHORTEST = 0.001  # degrees


def upgrade(data: dict[str, Any]) -> dict[str, Any]:
    """Upgrade a project; look 1 is set explicitly, so that the drawing does not change."""
    harness = dict(data["harness"])
    harness["drawing"] = {"look": 1, **harness.get("drawing", {})}
    if "slack" in harness:
        names = {"extra_place": "extra_length_place"}
        harness["slack"] = {names.get(key, key): item for key, item in harness["slack"].items()}
    if "connector_types" in harness:
        harness["connector_types"] = [_with_arcs(item) for item in harness["connector_types"]]
    return {**data, "harness": harness}


def _with_arcs(kind: dict[str, Any]) -> dict[str, Any]:
    """Schema 1 accepted any angles; schema 2 requires that an arc ends after its start."""
    picture = kind.get("picture")
    if not picture:
        return kind
    shapes = [_arc(item) if item.get("kind") == "arc" else item for item in picture["shapes"]]
    return {**kind, "picture": {**picture, "shapes": shapes}}


def _arc(shape: dict[str, Any]) -> dict[str, Any]:
    turn = shape["end"] - shape["start"]
    if 0 < turn <= FULL_TURN:
        return shape
    if turn > FULL_TURN:
        turn = FULL_TURN
    elif turn:
        turn = turn % FULL_TURN or FULL_TURN
    else:
        turn = SHORTEST  # written for arcs that were shorter than the rounding
    return {**shape, "end": shape["start"] + turn}
