"""Tables in the clipboard."""

import pytest
from hypothesis import given
from hypothesis import strategies as st

from ariwire.core.cells import format_cells, parse_cells


@pytest.mark.parametrize(
    ("text", "rows"),
    [
        ("", []),
        ("A\tB\r\nC\tD\r\n", [["A", "B"], ["C", "D"]]),
        ("A", [["A"]]),
        ("A\t\n\tB", [["A", ""], ["", "B"]]),
        ("A\n\nB\n", [["A"], [""], ["B"]]),
        ('"two\nlines"\tB\n', [["two\nlines", "B"]]),
        ('"say ""hi"""\tB', [['say "hi"', "B"]]),
        ('3/4"\tB\nC\tD', [['3/4"', "B"], ["C", "D"]]),
        ("1\r2", [["1"], ["2"]]),
    ],
)
def test_copied_table(text: str, rows: list[list[str]]) -> None:
    assert parse_cells(text) == rows


cells = st.text("ab \t\n\"'Ж;,", max_size=5)


@given(st.integers(1, 4).flatmap(lambda n: st.lists(st.lists(cells, min_size=n, max_size=n))))
def test_what_is_copied_is_pasted(rows: list[list[str]]) -> None:
    assert parse_cells(format_cells(rows)) == rows


def test_ditto_marks_do_not_join_rows() -> None:
    assert parse_cells('GND\tA\n"\tB\n"\tC\nTXD\tD\n') == [
        ["GND", "A"],
        ['"', "B"],
        ['"', "C"],
        ["TXD", "D"],
    ]
    assert parse_cells('GND\n"\n"\nTXD') == [["GND"], ['"'], ['"'], ["TXD"]]
    assert parse_cells('A\t"\nB\t"\n') == [["A", '"'], ["B", '"']]
    assert parse_cells('A\tB\tC\r\nD\t"\t"\r\n') == [["A", "B", "C"], ["D", '"', '"']]
    assert parse_cells('GND\tA\r\n"\tB\r\n"\tC\r\n') == [["GND", "A"], ['"', "B"], ['"', "C"]]
    assert parse_cells('"a\nb"\t3/4"\n"\tc\n') == [["a\nb", '3/4"'], ['"', "c"]]
