"""The documents in the root of the repository and the example projects."""

import re
from pathlib import Path

import pytest

from ariwire.core.validation import validate
from ariwire.io import project_file
from tools import readme_pictures

ROOT = Path(__file__).parents[2]
LINK = re.compile(r"\]\(([^)#]+)(?:#[^)]*)?\)")
DOCUMENTS = [*ROOT.glob("*.md"), *(ROOT / "docs").rglob("*.md")]


@pytest.mark.parametrize("path", DOCUMENTS, ids=lambda path: path.relative_to(ROOT).as_posix())
def test_links_lead_to_files(path: Path) -> None:
    links = LINK.findall(path.read_text(encoding="utf-8"))
    local = [link for link in links if not link.startswith(("https://", "../../releases"))]
    assert [link for link in local if not (path.parent / link).exists()] == []


def test_every_picture_of_the_readme_is_used() -> None:
    texts = "".join((ROOT / name).read_text("utf-8") for name in ("README.md", "README.ru.md"))
    pictures = {path.name for path in readme_pictures.PICTURES.iterdir()}
    assert pictures == set(re.findall(r"docs/images/readme/([\w-]+\.png)", texts))


@pytest.mark.parametrize("language", readme_pictures.LANGUAGES)
def test_example_is_valid_and_up_to_date(language: str) -> None:
    path = readme_pictures.EXAMPLES / readme_pictures.WORDS[language].file
    harness = project_file.load(path)
    assert validate(harness) == []
    assert harness == readme_pictures.example(language)
