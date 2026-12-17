from __future__ import annotations

import enum
from datetime import timedelta
from threading import Lock
from time import monotonic
from typing import TYPE_CHECKING, Any
from urllib.parse import urlparse

from rich.console import Group, RenderableType
from rich.errors import LiveError
from rich.live import Live
from rich.progress_bar import ProgressBar
from rich.spinner import Spinner
from rich.table import Table
from rich.text import Text

from isisdl.console import console, success
from isisdl.settings import is_testing
from isisdl.utils import DownloadThrottler, HumanBytes, MediaType, args

if TYPE_CHECKING:
    from isisdl.backend.request_helper import MediaContainer, PreMediaContainer


def human_bytes(num: float | None) -> str:
    if num is None:
        return "?"
    n, unit = HumanBytes.format(num)
    return f"{n:.2f} {unit.strip()}"


def format_eta(seconds: float) -> str:
    return str(timedelta(seconds=int(seconds)))


def progress_line(completed: float, total: float, label: str, eta: float | None = None, width: int = 40) -> Table:
    grid = Table.grid(padding=(0, 1))
    grid.add_row(
        ProgressBar(total=max(total, 1), completed=min(completed, total), width=width),
        Text(f"{completed / max(total, 1):>4.0%}"),
        Text(label, style="dim"),
        Text(f"ETA {format_eta(eta)}" if eta is not None else "", style="dim"),
    )
    return grid


class Status:
    """A live status display. Rendering happens on rich's refresh thread, so workers only update counters."""

    total: int | None
    message: str
    count: int | None = None
    is_bytes: bool = False

    _lock = Lock()

    def __init__(self, message: str = "", total: int | None = None, is_bytes: bool = False) -> None:
        self.message = message
        self.count = 0
        self.total = total
        self.is_bytes = is_bytes
        self._start = monotonic()
        self._live: Live | None = None
        self._spinner = Spinner("dots", style="accent")

        if not is_testing:
            live = Live(get_renderable=self.render, console=console, refresh_per_second=8, transient=True)
            try:
                live.start()
                self._live = live
            except LiveError:
                pass

    def __enter__(self) -> Any:
        self._start = monotonic()
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self._close(finish=exc_type is None)

    def stop(self) -> None:
        self._close(finish=True)

    def _close(self, finish: bool) -> None:
        live, self._live = self._live, None
        if live is not None:
            live.stop()
            if finish:
                self.on_finish()

    def on_finish(self) -> None:
        if self.message:
            success(self.message)

    def eta(self) -> float | None:
        if not self.total or not self.count:
            return None
        elapsed = monotonic() - self._start
        if elapsed < 0.5:
            return None
        return elapsed / self.count * (self.total - self.count)

    def render(self) -> RenderableType:
        self._spinner.update(text=Text(self.message, style="bold"))
        parts: list[RenderableType] = [self._spinner]

        if self.total and self.count is not None:
            if self.is_bytes:
                label = f"{human_bytes(self.count)} / {human_bytes(self.total)}"
            else:
                label = f"{self.count} / {self.total}"
            parts.append(progress_line(self.count, self.total, label, self.eta()))

        parts.extend(self.render_details())
        return Group(*parts)

    def render_details(self) -> list[RenderableType]:
        return []

    def add(self, num: int) -> None:
        with self._lock:
            if self.count is not None:
                self.count += num

    def done(self, *args: Any, **kwargs: Any) -> None:
        with self._lock:
            if self.count is not None:
                if self.count == 0:
                    self._start = monotonic()
                self.count += 1


class StatusOptions(enum.Enum):
    startup = 0
    authenticating = 1
    getting_content = 2
    building_cache = 3
    done = 4


_status_messages = {
    StatusOptions.startup: "Starting up",
    StatusOptions.authenticating: "Logging in to ISIS",
    StatusOptions.getting_content: "Fetching course contents",
    StatusOptions.building_cache: "Checking new files",
    StatusOptions.done: "",
}


class RequestHelperStatus(Status):
    status: StatusOptions
    files: list[PreMediaContainer]

    def __init__(self) -> None:
        self.status = StatusOptions.startup
        self.files = []
        super().__init__(_status_messages[StatusOptions.startup])

    def set_total(self, total: int) -> None:
        self.total = total

    def set_build_cache_files(self, files: list[PreMediaContainer]) -> None:
        self.files = files

    def set_status(self, status: StatusOptions) -> None:
        if self._live is not None and self.status not in {StatusOptions.startup, status}:
            success(self.message)

        self.status = status
        self.count = 0 if status in {StatusOptions.getting_content, StatusOptions.building_cache} else None
        self.total = None
        self.message = _status_messages[status]
        self._start = monotonic()

    def render_details(self) -> list[RenderableType]:
        if self.status != StatusOptions.building_cache:
            return []

        counts: dict[MediaType, list[int]] = {typ: [0, 0] for typ in MediaType if typ != MediaType.corrupted}
        for file in self.files:
            if file.media_type in counts:
                counts[file.media_type][0] += file.is_cached
                counts[file.media_type][1] += 1

        return [Text("  ".join(f"{typ}s {cached}/{total}" for typ, (cached, total) in counts.items() if total), style="dim")]


class DownloadStatus(Status):
    def __init__(self, files: dict[MediaType, list[MediaContainer]], num_threads: int, throttler: DownloadThrottler):
        self.files = [item for row in list(files.values()) for item in row]
        self.finished_files = 0
        self.total_size = sum(item.size for item in self.files if item.size != -1)
        self.total_downloaded = 0

        self.num_threads = num_threads
        self.throttler = throttler

        self.thread_files: dict[int, MediaContainer | None] = {i: None for i in range(num_threads)}
        self.stream_file: MediaContainer | None = None
        super().__init__("Downloading", total=len(self.files))

    def add_container(self, thread_id: int, container: MediaContainer) -> None:
        self.thread_files[thread_id] = container

    def add_streaming(self, container: MediaContainer) -> None:
        self.stream_file = container

    def done_streaming(self) -> None:
        self.stream_file = None

    def done(self, thread_num: int, container: MediaContainer, *args: Any, **kwargs: Any) -> None:
        with self._lock:
            item = self.thread_files[thread_num]
            self.thread_files[thread_num] = None

            if item is None:
                return

            self.finished_files += 1

            if item.current_size is not None:
                self.total_downloaded += item.current_size
            elif item._stop:
                self.total_downloaded += item.size

    def on_finish(self) -> None:
        num = sum(1 for item in self.files if item._newly_downloaded)
        success(f"Downloaded {num} new file{'s' if num != 1 else ''} ({human_bytes(self.total_downloaded)})")

    def render(self) -> RenderableType:
        active = [item for item in self.thread_files.values() if item is not None]
        downloaded = self.total_downloaded + sum(item.current_size for item in active if item.current_size is not None)
        bandwidth = self.throttler.bandwidth_used
        limit = f" (limit {self.throttler.download_rate} MiB/s)" if self.throttler.download_rate != -1 else ""

        self._spinner.update(text=Text.assemble(("Downloading ", "bold"), (f"{self.finished_files} / {len(self.files)} files", "dim")))
        eta = (self.total_size - downloaded) / bandwidth if bandwidth > 0 else None
        overall = progress_line(downloaded, self.total_size, f"{human_bytes(downloaded)} / {human_bytes(self.total_size)}  {human_bytes(bandwidth)}/s{limit}", eta)

        parts: list[RenderableType] = [self._spinner, overall]

        rows = [(item, False) for item in active]
        if self.stream_file is not None:
            rows.append((self.stream_file, True))

        if rows:
            table = Table.grid(padding=(0, 1))
            table.add_column(width=20)
            table.add_column(justify="right", no_wrap=True, style="dim")
            table.add_column(max_width=28, no_wrap=True, overflow="ellipsis", style="cyan")
            table.add_column(no_wrap=True, overflow="ellipsis")

            for item, is_stream in rows:
                host = urlparse(item.url).hostname or ""
                name = Text(str(item))
                if is_stream:
                    name = Text.assemble(("stream ", "magenta"), name)
                if host and not host.endswith("tu-berlin.de"):
                    name.append(f"  {host}", style="dim")

                current = item.current_size or 0
                size = item.size if item.size not in {0, -1} else 0
                table.add_row(
                    ProgressBar(total=max(size, 1), completed=min(current, size) if size else 0, width=20),
                    f"{human_bytes(current)} / {human_bytes(size or None)}",
                    str(item.course),
                    name,
                )
            parts.append(table)

        elif args.stream:
            parts.append(Text("Stream: waiting", style="dim"))

        return Group(*parts)
