from pathlib import Path

from isisdl.backend.request_helper import Course, MediaContainer, PreMediaContainer, isis_title, section_dir_name
from isisdl.utils import MediaType, sanitize_name


def test_section_dir_name() -> None:
    assert section_dir_name({"section": 3, "name": "Woche 3/Graphen"}) == "03 Woche 3_Graphen"
    assert section_dir_name({"section": 0, "name": ""}) == "00"
    assert section_dir_name({"section": 1, "name": "Lernen &amp; Wahrnehmung"}) == "01 Lernen & Wahrnehmung"


def test_nested_location_keeps_each_part() -> None:
    course = Course("c", "Layout Test", "Layout Test", 4242)
    pre = PreMediaContainer("https://isis.tu-berlin.de/x", course, MediaType.document, "a.pdf", "01 Woche 1/Slides/sub/", 1, 1)
    assert len(pre.parent_path.relative_to(course.path()).parts) == 3


def test_dot_dot_is_neutralized() -> None:
    course = Course("c", "Layout Test", "Layout Test", 4242)
    pre = PreMediaContainer("https://isis.tu-berlin.de/y", course, MediaType.document, "a.pdf", "../../etc/", 1, 1)
    assert course.path() in pre.parent_path.parents


def test_isis_title_keeps_extension() -> None:
    assert isis_title({"name": "Exercise Sheet 1"}, "02-mlsec-ex.pdf") == "Exercise Sheet 1.pdf"
    assert isis_title({"name": "Slides.pdf"}, "x.PDF") == "Slides.pdf"
    assert isis_title({"name": "a/b"}, "x") == "a_b"
    assert isis_title({"name": ""}, "x.pdf") == "x.pdf"
    assert isis_title({"name": "Slides &amp; Notes"}, "a.pdf") == "Slides & Notes.pdf"


def test_relocate_moves_downloaded_file() -> None:
    course = Course("c", "Layout Test", "Layout Test", 4242)
    old = course.path("Old Folder", "old-upload-name.pdf")
    old.parent.mkdir(parents=True, exist_ok=True)
    old.write_bytes(b"x" * 5)

    container = MediaContainer("old-upload-name.pdf", "https://isis.tu-berlin.de/m", "https://isis.tu-berlin.de/m", old, 1, course, MediaType.document, 5)
    pre = PreMediaContainer(container.url, course, MediaType.document, "Exercise Sheet 1.pdf", "01 Woche 1/", 5, 1)
    container.relocate(pre)

    assert container.path == pre.parent_path / sanitize_name("Exercise Sheet 1.pdf", False)
    assert container.path.read_bytes() == b"x" * 5
    assert not old.exists() and not old.parent.exists()


def test_relocate_never_overwrites() -> None:
    course = Course("c", "Layout Test", "Layout Test", 4242)
    pre = PreMediaContainer("https://isis.tu-berlin.de/n", course, MediaType.document, "Taken.pdf", "02 Woche 2/", 5, 1)
    occupied = pre.parent_path / sanitize_name("Taken.pdf", False)
    occupied.parent.mkdir(parents=True, exist_ok=True)
    occupied.write_bytes(b"keep")
    old = course.path("other.pdf")
    old.write_bytes(b"mine!")

    container = MediaContainer("other.pdf", pre.url, pre.url, old, 1, course, MediaType.document, 5)
    container.relocate(pre)

    assert container.path == old and old.read_bytes() == b"mine!"
    assert occupied.read_bytes() == b"keep"


def test_relocate_ignores_files_outside_working_dir(tmp_path: Path) -> None:
    course = Course("c", "Layout Test", "Layout Test", 4242)
    outside = tmp_path / "elsewhere.pdf"
    outside.write_bytes(b"x" * 5)

    container = MediaContainer("elsewhere.pdf", "https://isis.tu-berlin.de/o", "https://isis.tu-berlin.de/o", outside, 1, course, MediaType.document, 5)
    pre = PreMediaContainer(container.url, course, MediaType.document, "Moved.pdf", "01 Woche 1/", 5, 1)
    container.relocate(pre)

    assert outside.exists() and container.path == outside
