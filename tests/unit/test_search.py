"""Search through a harness."""

import pytest

from ariwire.core.drawing import Owner
from ariwire.core.model import Harness
from ariwire.core.search import find, natural_key, owner_of


@pytest.mark.parametrize(
    ("text", "first"),
    [
        ("X2", ("connectors", "X2")),
        ("x2", ("connectors", "X2")),
        ("x2.3", ("connectors", "X2", "3")),
        ("стенд", ("connectors", "X1")),
        ("txd", ("connectors", "X1", "3")),
        ("TERMINAL-2", ("connectors", "X3")),
        ("CABLE-4X0.5", ("cables", "W1")),
        ("L4", ("wires", "L4")),
        ("branch", ("nodes", "N2")),
    ],
)
def test_best_match_comes_first(branched: Harness, text: str, first: tuple[str, ...]) -> None:
    assert find(branched, text)[0] == first


def test_everything_that_matches_is_found(branched: Harness) -> None:
    assert [owner for owner in find(branched, "RXD") if owner[0] == "connectors"] == [
        ("connectors", "X1", "2"),
        ("connectors", "X2", "2"),
    ]


def test_nothing_is_found_for_nothing(branched: Harness) -> None:
    assert find(branched, " ") == []
    assert find(branched, "no such text") == []


def test_unfinished_harness_can_be_searched(branched: Harness) -> None:
    broken = branched.model_copy(update={"connector_types": ()})
    assert find(broken, "X1")[0] == ("connectors", "X1")


@pytest.mark.parametrize(
    ("where", "owner"),
    [
        ("X1", ("connectors", "X1")),
        ("X1.3", ("connectors", "X1", "3")),
        ("W1:1", ("connections", "C1")),
        ("L3", ("connections", "C6")),
        ("SP1", ("splices", "SP1")),
        ("DSUB-9", ("connector_types", "DSUB-9")),
        ("no such object", ()),
        ("", ()),
    ],
)
def test_place_of_an_issue_is_found(branched: Harness, where: str, owner: Owner) -> None:
    assert owner_of(branched, where) == owner


def test_numbers_are_sorted_as_numbers() -> None:
    names = ["X10.1", "X2.10", "x2.9", "X2.a", "", "W1", "X2"]
    assert sorted(names, key=natural_key) == ["", "W1", "X2", "x2.9", "X2.10", "X2.a", "X10.1"]
    assert natural_key("²") != natural_key("9" * 50)
