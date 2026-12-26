"""Limits of YAML files: realistic files pass, hostile ones are refused."""

import pytest

from ariwire.core.base import DataError
from ariwire.core.safe_yaml import MAX_DEPTH, load_yaml, load_yaml_texts


@pytest.mark.parametrize("item", ["- [1]", "- {a: 1}", "- a: 1", "- - 1"])
def test_long_flat_file_is_not_deep(item: str) -> None:
    data = load_yaml("\n".join([item] * 500), "a.yml")
    assert isinstance(data, list)
    assert len(data) == 500


def test_depth_is_limited_exactly() -> None:
    load_yaml("[" * MAX_DEPTH + "]" * MAX_DEPTH, "a.yml")
    with pytest.raises(DataError, match=r"a\.yml: nested too deeply"):
        load_yaml("[" * (MAX_DEPTH + 1) + "]" * (MAX_DEPTH + 1), "a.yml")


def test_aliases_are_allowed_only_on_request() -> None:
    text = "a: &a {b: x}\nc: {<<: *a, d: y}"
    assert load_yaml_texts(text, "a.yml") == {"a": {"b": "x"}, "c": {"b": "x", "d": "y"}}
    with pytest.raises(DataError, match="aliases"):
        load_yaml(text, "a.yml")


def test_values_of_other_programs_stay_as_they_are_written() -> None:
    text = "[+5, 010, 1.50, true, 2024-12-25, ~, 0xff, '7', NO]"
    expected = ["+5", "010", "1.50", "true", "2024-12-25", None, "0xff", "7", "NO"]
    assert load_yaml_texts(text, "a.yml") == expected
    assert load_yaml("[+5, true]", "a.yml") == [5, True], "own files keep their types"


def test_nested_merges_do_not_hang() -> None:
    lines = ["a0: &a0 {x: 1}"]
    lines += [f"a{n}: &a{n} {{<<: [{', '.join([f'*a{n - 1}'] * 9)}]}}" for n in range(1, 10)]
    with pytest.raises(DataError, match="too many values"):
        load_yaml_texts("\n".join(lines), "a.yml")
    chain = ["a0: &a0 {x: 1}", *(f"a{n}: &a{n} {{<<: *a{n - 1}, y{n}: 1}}" for n in range(1, 10))]
    data = load_yaml_texts("\n".join(chain), "a.yml")
    assert isinstance(data, dict)
    assert len(data["a9"]) == 10


def test_several_templates_may_be_joined_in_one_mapping() -> None:
    text = """
a: &a {type: A, color: RD}
b: &b {type: B, length: 1}
c: &c {length: 2}
two: {<<: *a, <<: *b}
own: {type: C, <<: *a, <<: *b}
mixed: {<<: [*a, *b], <<: *c}
"""
    data = load_yaml_texts(text, "a.yml")
    assert isinstance(data, dict)
    assert data["two"] == {"type": "B", "color": "RD", "length": "1"}, "the last template wins"
    assert data["own"] == {"type": "C", "color": "RD", "length": "1"}, "an own value wins"
    assert data["mixed"] == {"type": "A", "color": "RD", "length": "2"}
    with pytest.raises(DataError, match="duplicate"):
        load_yaml_texts("{a: 1, a: 2}", "a.yml")
