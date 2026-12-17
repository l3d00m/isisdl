from isisdl.backend.request_helper import Course, PreMediaContainer, section_dir_name
from isisdl.utils import MediaType


def test_section_dir_name() -> None:
    assert section_dir_name({"section": 3, "name": "Woche 3 / Graphen"}) == "03 Woche 3   Graphen"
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
