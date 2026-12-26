"""Safe writing: the old file stays until the new one is complete."""

from pathlib import Path
from uuid import UUID

import pytest

from ariwire.core.base import DataError
from ariwire.io import files


def test_file_is_written_and_replaced(tmp_path: Path) -> None:
    path = tmp_path / "a.txt"
    for data in (b"first", b"second"):
        files.replace_file(path, data)
        assert path.read_bytes() == data
    assert list(tmp_path.glob("*.txt")) == [path]


def test_temporary_name_is_short_and_never_somebody_elses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(files, "uuid4", lambda: UUID(int=0))
    other = tmp_path / "~000000"
    other.write_text("mine", encoding="utf-8")
    with pytest.raises(FileExistsError):
        files.replace_file(tmp_path / "a.txt", b"data")
    assert other.read_text(encoding="utf-8") == "mine"


def test_missing_folder_is_named(tmp_path: Path) -> None:
    with pytest.raises(DataError, match="missing: there is no such folder"):
        files.replace_file(tmp_path / "missing/a.txt", b"data")
