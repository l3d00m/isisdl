from collections import defaultdict
from pathlib import Path

from isisdl.backend.request_helper import MediaContainer
from isisdl.backend.sync_database import FileStatus, restore_file


def test_files_outside_synced_courses_are_left_alone(tmp_path: Path) -> None:
    synced, other = tmp_path / "Course", tmp_path / "CourseBlacklisted"
    synced.mkdir()
    other.mkdir()
    (synced / "unknown.pdf").write_bytes(b"x" * 10)
    (other / "lecture.pdf").write_bytes(b"x" * 10)

    files_for_course: dict[Path, defaultdict[int, list[MediaContainer]]] = {synced: defaultdict(list)}

    assert restore_file(other / "lecture.pdf", {}, files_for_course, set())[0] is None
    assert restore_file(synced / "unknown.pdf", {}, files_for_course, set())[0] == FileStatus.corrupted
