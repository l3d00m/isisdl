from pathlib import Path
from typing import Any

from isisdl.backend.request_helper import Course, MediaContainer
from isisdl.utils import MediaType, Token, database_helper


class Raw:
    def __init__(self, chunks: Any, fail_after: int = -1, on_read: Any = None) -> None:
        self.chunks, self.fail_after, self.n, self.on_read = list(chunks), fail_after, 0, on_read

    def read(self, n: int, decode_content: bool = True) -> bytes:
        if self.on_read:
            self.on_read()
        if self.n == self.fail_after:
            raise OSError("connection reset")
        self.n += 1
        return self.chunks.pop(0) if self.chunks else b""


class Resp:
    def __init__(self, raw: Raw, ok: bool = True) -> None:
        self.raw, self.ok = raw, ok

    def close(self) -> None:
        pass


class Sess:
    token = "SECRET"

    def __init__(self, resp: Any) -> None:
        self.resp, self.params = resp, None

    def token_params(self, url: str) -> Any:
        from isisdl.backend.request_helper import SessionWithKey

        return SessionWithKey.token_params(self, url)  # type: ignore

    def get_(self, url: str, params: Any = None, stream: bool = True) -> Any:
        self.params = params
        return self.resp


class Thr:
    ended = 0

    def get(self, p: Path) -> Token:
        return Token()

    def start_stream(self, p: Path) -> None:
        pass

    def end_stream(self) -> None:
        Thr.ended += 1


def make(tmp_path: Path, name: str, url: str, typ: MediaType = MediaType.document) -> MediaContainer:
    return MediaContainer(name, url, url, tmp_path / name, 0, Course("c", "c", "c", 1), typ, 6)


def test_success(tmp_path: Path) -> None:
    c = make(tmp_path, "ok", "https://isis.tu-berlin.de/a")
    s = Sess(Resp(Raw([b"abc", b"def"])))
    assert c.download(Thr(), s) is True  # type: ignore
    assert c.path.read_bytes() == b"abcdef" and c.checksum is not None
    assert s.params == {"token": "SECRET"}


def test_partial_failure_is_not_recorded(tmp_path: Path) -> None:
    c = make(tmp_path, "partial", "https://isis.tu-berlin.de/b")
    assert c.download(Thr(), Sess(Resp(Raw([b"abc", b"def"], fail_after=1)))) is False  # type: ignore
    assert not c.path.exists() and c.checksum is None


def test_stop_interrupts(tmp_path: Path) -> None:
    c = make(tmp_path, "stop", "https://isis.tu-berlin.de/c")
    raw = Raw([b"a"] * 1000)
    raw.on_read = lambda: c.stop() if raw.n == 3 else None
    assert c.download(Thr(), Sess(Resp(raw))) is False  # type: ignore
    assert raw.n < 10 and not c.path.exists()


def test_failed_video_not_bad_url(tmp_path: Path) -> None:
    c = make(tmp_path, "vid", "https://isis.tu-berlin.de/vid", MediaType.video)
    before = Thr.ended
    assert c.download(Thr(), Sess(Resp(Raw([]), ok=False)), True) is False  # type: ignore
    assert c.url not in database_helper.get_bad_urls() and c.media_type == MediaType.video
    assert Thr.ended == before + 1


def test_no_token_to_third_party(tmp_path: Path) -> None:
    c = make(tmp_path, "ext", "https://youtu.be/x")
    s = Sess(Resp(Raw([b"abcdef"])))
    c.download(Thr(), s)  # type: ignore
    assert s.params == {}


def test_conflict_resolution_emits_each_path_once(tmp_path: Path) -> None:
    from isisdl.backend.request_helper import check_for_conflicts_in_files

    course = Course("c", "c", "c", 1)

    def mc(name: str, url: str, size: int, time: int, fname: str = "") -> MediaContainer:
        return MediaContainer(name, url, url, tmp_path / (fname or name), time, course, MediaType.document, size)

    files = [
        mc("a.pdf", "https://isis.tu-berlin.de/1", 10, 1),
        mc("b.pdf", "https://isis.tu-berlin.de/2", 20, 1),
        # Same name and size: hard link
        mc("c.pdf", "https://isis.tu-berlin.de/3", 30, 1, "c.pdf"),
        mc("c.pdf", "https://isis.tu-berlin.de/4", 30, 2, "c2.pdf"),
        # Same path, different sizes: renamed
        mc("d.pdf", "https://isis.tu-berlin.de/5", 40, 1),
        mc("d.pdf", "https://isis.tu-berlin.de/6", 41, 2),
    ]
    out = check_for_conflicts_in_files(files)
    paths = [str(f.path) for f in out]

    assert len(out) == len(set(map(id, out)))
    assert len(paths) == len(set(paths))
    assert sorted(f.url[-1] for f in out) == ["1", "2", "3", "5", "6"]
