from __future__ import annotations

import math
import os
import random
import re
import time
from base64 import standard_b64decode
from collections import defaultdict
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from email.utils import parsedate_to_datetime
from html import unescape
from itertools import chain, repeat
from pathlib import Path
from queue import Queue
from threading import Lock, Thread, current_thread
from typing import Any, cast
from urllib.parse import urlparse

from requests import Response, Session
from requests.adapters import HTTPAdapter
from requests.exceptions import InvalidSchema
from rich.markup import escape
from rich.tree import Tree

from isisdl.backend.crypt import get_credentials
from isisdl.backend.status import DownloadStatus, RequestHelperStatus, StatusOptions, human_bytes
from isisdl.console import console
from isisdl.settings import (
    bandwidth_download_files_mavg_perc,
    datetime_str,
    discover_num_threads,
    download_chunk_size,
    download_static_sleep_time,
    download_timeout,
    download_timeout_multiplier,
    enable_multithread,
    error_text,
    extern_ignore,
    is_macos,
    is_windows,
    isis_ignore,
    log_file_location,
    num_tries_download,
    perc_diff_for_checksum,
    regex_is_isis_document,
    token_queue_download_refresh_rate,
    url_finder,
)
from isisdl.utils import (
    DownloadThrottler,
    HumanBytes,
    MediaType,
    User,
    args,
    calculate_local_checksum,
    config,
    database_helper,
    generate_error_message,
    get_url_from_gdrive_confirmation,
    hard_exit,
    normalize_url,
    on_kill,
    parse_google_drive_url,
    path,
    sanitize_name,
)
from isisdl.version import __version__


class SessionWithKey(Session):
    key: str
    token: str

    __slots__ = tuple(__annotations__)

    _lock = Lock()

    def __init__(self, key: str, token: str):
        super().__init__()
        self.key = key
        self.token = token

        # Increase the number of recycled connections (Copied from https://stackoverflow.com/a/18845952/18680554)
        self.mount("https://", HTTPAdapter(pool_maxsize=discover_num_threads // 2, pool_block=False))

    @classmethod
    def from_scratch(cls, user: User) -> SessionWithKey | None:
        try:
            s = cls("", "")
            s.headers.update({"User-Agent": "isisdl (Python Requests)"})

            s.get_("https://isis.tu-berlin.de/auth/shibboleth/index.php?")
            s.post_(
                "https://shibboleth.tubit.tu-berlin.de/idp/profile/SAML2/Redirect/SSO?execution=e1s1",
                data={
                    "shib_idp_ls_exception.shib_idp_session_ss": "",
                    "shib_idp_ls_success.shib_idp_session_ss": "false",
                    "shib_idp_ls_value.shib_idp_session_ss": "",
                    "shib_idp_ls_exception.shib_idp_persistent_ss": "",
                    "shib_idp_ls_success.shib_idp_persistent_ss": "false",
                    "shib_idp_ls_value.shib_idp_persistent_ss": "",
                    "shib_idp_ls_supported": "",
                    "_eventId_proceed": "",
                },
            )

            response = s.post_("https://shibboleth.tubit.tu-berlin.de/idp/profile/SAML2/Redirect/SSO?execution=e1s2", data={"j_username": user.username, "j_password": user.password, "_eventId_proceed": ""})

            if response is None or response.url == "https://shibboleth.tubit.tu-berlin.de/idp/profile/SAML2/Redirect/SSO?execution=e1s3":
                # The redirection did not work → credentials are wrong
                return None

            # Post the SAML response wherever the IdP's auto-submit form points (ISIS moved from POST-SimpleSign to POST)
            data = {k: unescape(v) for k, v in re.findall('<input type="hidden" name="(.*?)" value="(.*?)"/>', response.text)}
            action = re.search(r'<form action="(.*?)" method="post"', response.text)
            saml_url = unescape(action.group(1)) if action else "https://isis.tu-berlin.de/Shibboleth.sso/SAML2/POST"
            response = s.post_(saml_url, data=data)

            if response is None:
                return None

            # Extract the session key
            _key = re.findall(r"\"sesskey\":\"(.*?)\"", response.text)
            if not _key:
                return None

            key = _key[0]

            token = ""
            try:
                # This is a somewhat dirty hack.
                # The Moodle API always wants to have a token. This is obtained through the `/login/token.php` site.
                # Since ISIS handles authentication via SSO, the entered password is invalid every time.

                # In [1] this way of obtaining the token is described.
                # I would love to get a better way working, but unfortunately it seems as if it is not supported.
                #
                # [1]: https://github.com/C0D3D3V/Moodle-Downloader-2/wiki/Obtain-a-Token#get-a-token-with-sso-login

                # Note: Don't replace .get by .get_ - Since the .get_ will catch all exceptions.

                os.environ["no_proxy"] = "*"

                s.get("https://isis.tu-berlin.de/admin/tool/mobile/launch.php", params={"service": "moodle_mobile_app", "passport": "12345", "urlscheme": "moodledownloader"})

                raise InvalidSchema

            except InvalidSchema as ex:
                token = standard_b64decode(str(ex).split("token=")[-1]).decode().split(":::")[1]

            finally:
                try:
                    del os.environ["no_proxy"]
                except Exception:
                    pass

            s.key = key
            s.token = token

            return s

        except Exception as ex:
            generate_error_message(ex)

    @staticmethod
    def _timeouter(func: Any, url: str, *args: Iterable[Any], **kwargs: dict[Any, Any]) -> Any:
        if "tubcloud.tu-berlin.de" in url:
            # The tubcloud is *really* slow
            _download_timeout = 20
        else:
            _download_timeout = download_timeout

        i = 0
        while i < num_tries_download:
            try:
                return func(url, *args, timeout=_download_timeout + download_timeout_multiplier ** (0.5 * i), **kwargs)

            except Exception:
                time.sleep(download_static_sleep_time)
                i += 1

    def get_(self, url: str, *args: Any, **kwargs: Any) -> Response | None:
        return cast(Response | None, self._timeouter(super().get, url, *args, **kwargs))

    def post_(self, url: str, *args: Any, **kwargs: Any) -> Response | None:
        return cast(Response | None, self._timeouter(super().post, url, *args, **kwargs))

    def head_(self, url: str, *args: Any, **kwargs: Any) -> Response | None:
        return cast(Response | None, self._timeouter(super().head, url, *args, **kwargs))

    def token_params(self, url: str) -> dict[str, str]:
        # The token grants full API access, so never hand it to third-party hosts
        if urlparse(url).hostname == "isis.tu-berlin.de":
            return {"token": self.token}

        return {}

    def __str__(self) -> str:
        return "~Session~"

    def __repr__(self) -> str:
        return "~Session~"


_move_lock = Lock()


def remove_empty_dirs(directory: Path, stop: Path) -> None:
    # Clean up folders the old layout left behind, but never the course folder itself
    while directory != stop and stop in directory.parents:
        try:
            directory.rmdir()
        except OSError:
            return
        directory = directory.parent


def section_dir_name(section: dict[str, Any]) -> str:
    # Prefix the section number so folders sort like the course page
    name = unescape(str(section.get("name") or "")).replace("/", "_").strip()
    return f"{int(section.get('section') or 0):02d} {name}".strip()


def isis_title(module: dict[str, Any], filename: str) -> str:
    # The title shown on the course page, keeping the uploaded file's extension
    title = unescape(str(module.get("name") or "")).replace("/", "_").strip()
    if not title:
        return filename

    ext = os.path.splitext(filename)[1]
    return title if not ext or title.lower().endswith(ext.lower()) else title + ext


class PreMediaContainer:
    url: str
    _name: str | None
    time: int | None
    size: int | None
    course: Course
    media_type: MediaType
    is_cached: bool
    parent_path: Path

    __slots__ = tuple(__annotations__)

    def __init__(self, url: str, course: Course, media_type: MediaType, name: str | None = None, relative_location: str | None = None, size: int | None = None, time: int | None = None):
        relative_location = relative_location or media_type.dir_name
        if config.make_subdirs is False:
            relative_location = ""

        # Sanitize each component on its own so nested ISIS folders survive filename replacing
        parts = [sanitize_name(part, True) for part in relative_location.split("/") if part.strip() not in {"", "."}]

        self.url = normalize_url(url)
        self._name = name
        self.time = time
        self.size = size
        self.course = course
        self.media_type = media_type
        self.is_cached = database_helper.know_url(url, course.course_id) is not True
        # Folders are only created once a file is written into them
        self.parent_path = course.path(*(part for part in parts if part))

    def __str__(self) -> str:
        return f"{self._name}: {self.course}"

    def __repr__(self) -> str:
        return self.__str__()

    @property
    def is_ready(self) -> bool:
        return self._name is not None and self.time is not None and self.size is not None


class MediaContainer:
    _name: str
    url: str
    download_url: str
    path: Path
    time: int
    course: Course
    media_type: MediaType
    size: int
    _links: list[MediaContainer]
    checksum: str | None
    current_size: int | None
    _stop: bool
    _done: bool
    _newly_downloaded: bool
    _newly_discovered: bool

    __slots__ = tuple(__annotations__)

    def __init__(
        self,
        _name: str,
        url: str,
        download_url: str,
        path: Path,
        time: int,
        course: Course,
        media_type: MediaType,
        size: int,
        checksum: str | None = None,
        _links: list[MediaContainer] | None = None,
        _newly_downloaded: bool = False,
        _newly_discovered: bool = False,
    ) -> None:
        self._name = _name
        self.url = url
        self.download_url = download_url
        self.path = path
        self.time = time
        self.course = course
        self.media_type = media_type
        self.size = size
        self.checksum = checksum
        self.current_size = None
        self._stop = False
        self._links = _links or []
        self._done = False
        self._newly_downloaded = _newly_downloaded
        self._newly_discovered = _newly_discovered

    @classmethod
    def from_dump(cls, url: str, course: Course) -> bool | MediaContainer:
        """
        The `bool` return value indicates if the container should be downloaded.
        """
        info = database_helper.know_url(url, course.course_id)
        if isinstance(info, bool):
            return info

        container = cls(*info)
        container.media_type = MediaType(container.media_type)
        container.path = Path(container.path)

        course_id: int = container.course  # type: ignore
        if course_id not in RequestHelper.course_id_mapping:
            return True

        container.course = RequestHelper.course_id_mapping[course_id]

        return container

    @classmethod
    def from_pre_container(cls, container: PreMediaContainer, session: SessionWithKey, status: RequestHelperStatus | None = None) -> MediaContainer | None:
        con: Response | None = None
        try:
            maybe_container = MediaContainer.from_dump(container.url, container.course)
            if isinstance(maybe_container, MediaContainer):
                return maybe_container.relocate(container)

            elif maybe_container is False:
                return None

            # If there was not enough information to determine name, size and time for the container, get it.
            download_url = None
            if "tu-berlin.hosted.exlibrisgroup.com" in container.url:
                pass

            elif "https://drive.google.com/" in container.url:
                drive_id = parse_google_drive_url(container.url)
                if drive_id is None:
                    database_helper.add_bad_url(container.url)
                    return None

                temp_url = f"https://drive.google.com/uc?id={drive_id}"

                try:
                    con = session.get_(temp_url, stream=True)
                    if con is None:
                        raise ValueError
                except Exception:
                    database_helper.add_bad_url(container.url)
                    return None

                if "Content-Disposition" in con.headers:
                    # This is the file
                    download_url = temp_url
                else:
                    _url = get_url_from_gdrive_confirmation(con.text)
                    if _url is None:
                        database_helper.add_bad_url(container.url)
                        return None
                    download_url = _url

                con.close()

            elif "tubcloud.tu-berlin.de" in container.url:
                if container.url.endswith("/download"):
                    download_url = container.url
                else:
                    download_url = container.url + "/download"

            # TODO: More content
            elif "youtube.com" in container.url or "youtu.be" in container.url:
                pass

            elif "link.springer.com" in container.url:
                pass

            elif "prezi.com" in container.url:
                pass

            elif "docs.google.com/document" in container.url:
                pass

            elif "doi.org" in container.url:
                pass

            elif "video.isis.tu-berlin.de" in container.url:
                pass

            elif "www.sciencedirect.com" in container.url:
                pass

            elif "onlinelibrary.wiley.com" in container.url:
                pass

            if container.is_ready:
                assert container._name is not None and container.time is not None and container.size is not None
                return cls(
                    container._name,
                    container.url,
                    container.url,
                    container.parent_path.joinpath(sanitize_name(container._name, False)),
                    container.time,
                    container.course,
                    container.media_type,
                    container.size,
                    _newly_discovered=True,
                ).dump()

            con = session.get_(download_url or container.url, params=session.token_params(download_url or container.url), stream=True)
            if con is None:
                database_helper.add_bad_url(container.url)
                return None

            media_type = container.media_type
            if not (con.ok and "Content-Type" in con.headers and (con.headers["Content-Type"].startswith("application/") or con.headers["Content-Type"].startswith("video/"))):
                media_type = MediaType.corrupted

            if container._name is not None:
                name = container._name
            else:
                if maybe_names := re.findall('filename="(.*?)"', str(con.headers)):
                    name = maybe_names[0]
                else:
                    name = os.path.basename(container.url)

            if media_type == MediaType.corrupted:
                size = 0
            elif container.size is not None:
                size = container.size
            else:
                if "Content-Length" not in con.headers:
                    size = -1
                    media_type = MediaType.corrupted
                else:
                    size = int(con.headers["Content-Length"])

            if container.time is not None:
                time = container.time
            elif "Last-Modified" in con.headers:
                try:
                    time = int(parsedate_to_datetime(con.headers["Last-Modified"]).timestamp())
                except Exception:
                    time = int(datetime.now().timestamp())
            else:
                time = int(datetime.now().timestamp())

            if not (con.ok and "Content-Type" in con.headers and (con.headers["Content-Type"].startswith("application/") or con.headers["Content-Type"].startswith("video/"))):
                media_type = MediaType.corrupted

            return cls(name, container.url, download_url or container.url, container.parent_path.joinpath(sanitize_name(name, False)), time, container.course, media_type, size, _newly_discovered=True).dump()

        finally:
            container.is_cached = True
            if con is not None:
                con.close()

            if not container.is_ready and status is not None and status.status == StatusOptions.building_cache:
                status.done()

    @property
    def should_download(self) -> bool:
        # raise ValueError
        if self._done or self.media_type == MediaType.corrupted:
            return False

        if not self.path.exists():
            actual_size = 0
        else:
            actual_size = self.path.stat().st_size

        maybe_container = MediaContainer.from_dump(self.url, self.course)

        if isinstance(maybe_container, bool):
            return maybe_container

        if actual_size == 0:
            return True

        if self.size == actual_size:
            return False

        if maybe_container.checksum is None:
            return True

        if self.size * (1 - perc_diff_for_checksum) <= actual_size <= self.size * (1 + perc_diff_for_checksum):
            return False

        return calculate_local_checksum(self.path) == maybe_container.checksum

    def hardlink(self, other: MediaContainer) -> None:

        self.current_size = other.current_size
        self.media_type = other.media_type
        self.checksum = other.checksum

        if self.path != other.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.unlink(missing_ok=True)
            os.link(other.path, self.path)

        self.dump()
        self._done = True

    def relocate(self, pre: PreMediaContainer) -> MediaContainer:
        """Moves a known file to where the current layout and ISIS title put it."""
        name = pre._name or self._name
        target = pre.parent_path.joinpath(sanitize_name(name, False))
        if target == self.path:
            return self

        with _move_lock:
            if self.move_to(target):
                self._name = name
                self.dump()

        return self

    def move_to(self, target: Path) -> bool:
        # Only ever touch files inside the working directory; the database stores absolute paths
        root = path().resolve()
        if root not in self.path.resolve().parents or root not in target.resolve().parents:
            return False

        # Never overwrite: an occupied target is left to the conflict resolution
        if target != self.path and self.path.is_file():
            if target.exists():
                return False
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                self.path.rename(target)
            except OSError:
                return False
            remove_empty_dirs(self.path.parent, self.course.path())

        self.path = target
        return True

    def dump(self) -> MediaContainer:
        database_helper.add_pre_container(self)
        return self

    def string_dump(self) -> str:
        return (
            f"Name: {sanitize_name(self._name, False)!r}\nCourse: {self.course!r}\nSize: {HumanBytes.format_str(self.size)}\n"
            f"Time: {datetime.fromtimestamp(self.time).strftime(datetime_str)}\nIs downloaded: {self.checksum is not None}\nPath: {self.path}\n"
        )

    def __str__(self) -> str:
        if config.absolute_path_filename:
            return str(self.path)

        return sanitize_name(self._name, False)

    def __repr__(self) -> str:
        return self.__str__()

    def __hash__(self) -> int:
        return self.url.__hash__()

    def __eq__(self, other: Any) -> bool:
        if self.__class__ != other.__class__:
            return False

        acc = True
        for attr in self.__slots__:
            if attr in {"current_size", "_links", "_done", "_newly_downloaded", "_newly_discovered"}:
                continue

            self_val = getattr(self, attr)
            other_val = getattr(other, attr)

            acc &= self_val == other_val and type(self_val) is type(other_val)

        return acc

    def __gt__(self, other: MediaContainer) -> bool:
        return int.__gt__(self.size, other.size)

    def stop(self) -> None:
        self._stop = True

    def download(self, throttler: DownloadThrottler, session: SessionWithKey, is_stream: bool = False) -> bool:
        """
        The bool return value indicates if any downloading took place. Used for the bandwidth calculations.
        """

        if self._stop or self.media_type == MediaType.corrupted:
            self._done = True
            return False

        if self.current_size is not None:
            return False

        self.current_size = 0

        if not self.should_download and self.url != "https://www.eecs.tu-berlin.de/fileadmin/f4/fkIVdokumente/studium/Plagiate/Merkblatt_Plagiate_Fak.IV_05-2020.pdf":
            self.current_size = self.size
            self._done = True
            return False

        if is_stream:
            throttler.start_stream(self.path)

        try:
            download = session.get_(self.download_url, params=session.token_params(self.download_url), stream=True)

            if download is None or not download.ok:
                if download is not None:
                    download.close()

                self.current_size = None
                self._done = True

                # The video server is sometimes unreliable but it _should_ always work, so retry videos on the next run
                if self.media_type == MediaType.video:
                    return False

                self.size = 0
                self.media_type = MediaType.corrupted
                database_helper.add_bad_url(self.url)

                self.path.parent.mkdir(parents=True, exist_ok=True)
                with self.path.open("wb"):
                    pass

                for link in self._links:
                    if link.should_download:
                        link.hardlink(self)

                self.dump()
                return False

            # We copy in chunks so the download rate can be limited. This could also be done with `shutil.copyfileobj(...)`
            complete = False
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("wb") as f:
                while not self._stop:
                    token = throttler.get(self.path)

                    i = 0
                    while i < num_tries_download:
                        try:
                            new = download.raw.read(token.num_bytes, decode_content=True)
                            break

                        except Exception:
                            i += 1
                    else:
                        break

                    if not new:
                        complete = True
                        break

                    f.write(new)
                    self.current_size += len(new)

            download.close()

        finally:
            if is_stream:
                throttler.end_stream()

        if not complete:
            # Interrupted or the connection died: drop the partial file so the next run retries it
            self.path.unlink(missing_ok=True)
            self._done = True
            return False

        # Only register the file after successfully downloading it.

        self.size = self.path.stat().st_size
        self.checksum = calculate_local_checksum(self.path)
        self.dump()

        # Resolve hard links
        for link in self._links:
            if link.should_download:
                link.hardlink(self)

        self._newly_downloaded = True
        self._done = True

        return True


class Course:
    displayname: str
    _name: str
    name: str
    course_id: int

    __slots__ = tuple(__annotations__)

    def __init__(self, displayname: str, _name: str, name: str, course_id: int) -> None:
        self.displayname = displayname
        self._name = _name
        self.name = name
        self.course_id = course_id

    @classmethod
    def from_dict(cls, info: dict[str, Any]) -> Course:
        displayname = cast(str, info["displayname"])
        _name = cast(str, info["shortname"] or info["displayname"])
        id = cast(int, info["id"])

        if config.renamed_courses is None:
            name = _name
        else:
            name = config.renamed_courses.get(id, "") or _name

        obj = cls(sanitize_name(displayname, True), _name, sanitize_name(name, True), id)
        obj.make_directories()

        return obj

    def make_directories(self) -> None:
        from isisdl.backend.config import was_in_configuration

        if was_in_configuration is False and self.ok:
            os.makedirs(self.path(), exist_ok=True)

    def download_documents(self, helper: RequestHelper) -> list[PreMediaContainer]:
        content = helper.post_REST("core_course_get_contents", {"courseid": self.course_id})
        if content is None or isinstance(content, dict) and "exception" in content:
            return []

        content = cast(list[dict[str, Any]], content)
        all_content: list[PreMediaContainer] = []
        parsed_url_ids = set()

        for week in content:
            if "modules" not in week:
                continue

            section = section_dir_name(week)

            module: dict[str, Any]
            for module in week["modules"]:
                parsed_url_ids.add(str(module["id"]))

                if "url" not in module:
                    continue

                url: str = module["url"]
                ignore = isis_ignore.match(url)

                if ignore is not None:
                    # Blacklist hit
                    continue

                is_no_download = re.match(".*mod/(?:folder|resource|url)/.*", url) is None
                if "contents" not in module and is_no_download:
                    continue

                if "contents" in module:
                    folder = "/" + unescape(str(module.get("name") or "")).replace("/", "_") if module.get("modname") == "folder" else ""
                    for i, file in enumerate(module["contents"]):
                        if file.get("fileurl") is None:
                            continue

                        if config.follow_links and "type" in file and file["type"] == "url" and extern_ignore.match(file["fileurl"]) is None and isis_ignore.match(file["fileurl"]) is None:
                            all_content.append(PreMediaContainer(file["fileurl"], self, MediaType.extern, relative_location=section))
                        else:
                            location = f"{section}{folder}/{file.get('filepath') or ''}"
                            name = isis_title(module, file["filename"]) if i == 0 and module.get("modname") == "resource" else file["filename"]
                            all_content.append(PreMediaContainer(file["fileurl"], self, MediaType.document, name, location, file["filesize"], file["timemodified"]))

        if config.follow_links is False:
            return all_content

        # Now check all links to find those that were not parsed yet
        links = {normalize_url(url) for url in url_finder.findall(str(content))} - {item.url for item in all_content} - parsed_url_ids
        _links = []
        for link in links:
            possible_id = re.findall(r"https://isis\.tu-berlin\.de/.*/view\.php\?id=(\d*).*", link)
            if possible_id is not None and len(possible_id) == 1 and possible_id[0] in parsed_url_ids:
                continue

            parse = urlparse(link)
            if parse.scheme and parse.netloc and extern_ignore.match(link) is None and isis_ignore.match(link) is None:
                all_content.append(PreMediaContainer(link, self, MediaType.document if regex_is_isis_document.match(link) is not None else MediaType.extern, None))
                _links.append(link)

        return all_content

    def path(self, *args: str) -> Path:
        # Custom path function that prepends the args with the course name.
        return path(sanitize_name(self.name, True), *args)

    @property
    def ok(self) -> bool:
        if config.whitelist is None and config.blacklist is None:
            return True

        if config.whitelist is None and config.blacklist is not None:
            return self.course_id not in config.blacklist

        if config.whitelist is not None and config.blacklist is None:
            return self.course_id in config.whitelist

        if config.whitelist is not None and config.blacklist is not None:
            return self.course_id in config.whitelist and self.course_id not in config.blacklist

        raise AssertionError()

    def __str__(self) -> str:
        return self.name

    def __repr__(self) -> str:
        return self.displayname

    def __eq__(self, other: Any) -> bool:
        if other is True:
            return True

        if other.__class__ == self.__class__:
            return bool(self.course_id == other.course_id)

        if isinstance(other, (str, int)):
            return str(self.course_id) == str(other)

        return False

    def __hash__(self) -> int:
        return self.course_id

    def __lt__(self, other: Course) -> bool:
        return self.course_id < other.course_id


class RequestHelper:
    user: User
    session: SessionWithKey
    courses: list[Course]
    _courses: list[Course]
    _meta_info: dict[str, str]
    course_id_mapping: dict[int, Course] = {}
    _instance: RequestHelper | None = None
    _instance_init: bool = False
    _lock = Lock()

    def __init__(self, user: User, status: RequestHelperStatus | None = None):
        if self._instance_init:
            return

        if status is not None:
            status.set_status(StatusOptions.authenticating)

        self.user = user
        session = SessionWithKey.from_scratch(self.user)

        if session is None:
            print(f"I had a problem getting the user {self.user}. You have probably entered the wrong credentials.\nBailing out…")
            hard_exit(1)

        if status is not None:
            status.set_status(StatusOptions.getting_content)

        self.session = session
        meta_info = self.post_REST("core_webservice_get_site_info")
        if not isinstance(meta_info, dict) or "userid" not in meta_info:
            print(f"{error_text} Retrieving your ISIS user info failed. Bailing out!")
            hard_exit(1)

        self._meta_info = cast(dict[str, str], meta_info)
        self.get_courses()

        RequestHelper._instance_init = True

    def __new__(cls, user: User, status: RequestHelperStatus | None = None) -> RequestHelper:
        if RequestHelper._instance is None:
            RequestHelper._instance = super().__new__(cls)

        return RequestHelper._instance

    def get_courses(self) -> None:
        _courses = self.post_REST("core_enrol_get_users_courses", {"userid": self._meta_info["userid"]}, use_timeout=False)
        if _courses is None:
            print(f"{error_text} Retrieving the courses failed. Bailing out!")
            hard_exit(1)

        courses = cast(list[dict[str, str]], _courses)
        self.courses = []
        self._courses = []

        for _course in courses:
            course = Course.from_dict(_course)
            RequestHelper.course_id_mapping[course.course_id] = course

            self._courses.append(course)
            if course.ok:
                self.courses.append(course)

        random.shuffle(self.courses)
        random.shuffle(self._courses)

    def make_course_paths(self) -> None:
        for course in self.courses:
            course.make_directories()

    def post_REST(self, function: str, data: dict[str, Any] | None = None, params: dict[str, Any] | None = None, use_timeout: bool = True) -> Any | None:
        data = data or {}

        data.update(
            {
                "moodlewssettingfilter": "true",
                "moodlewssettingfileurl": "true",
                "moodlewsrestformat": "json",
                "wsfunction": function,
                "wstoken": self.session.token,
            }
        )

        url = "https://isis.tu-berlin.de/webservice/rest/server.php"

        if use_timeout:
            response = self.session.post_(url, data=data, params=params)
        else:
            try:
                response = self.session.post(url, data=data, params=params)
            except Exception:
                response = None

        if response is None or not response.ok:
            return None

        return response.json()

    @staticmethod
    def analyze_most_common_urls(pre_containers: list[PreMediaContainer]) -> None:
        urls: defaultdict[str | None, int] = defaultdict(int)
        for container in pre_containers:
            urls[urlparse(container.url).hostname] += 1

        pass

    def download_content(self, status: RequestHelperStatus | None = None) -> dict[MediaType, list[MediaContainer]]:
        if status is not None:
            status.set_total(len(self.courses))

        if enable_multithread:
            with ThreadPoolExecutor(discover_num_threads) as ex:
                # Note the use of .map() instead of .submit(). This is done so in both cases the variable can be of type `Iterable`.
                # If done with .submit() one would have to wrap the function call into a `Future` which is too cumbersome.
                _mod_assign = ex.map(self._download_mod_assign, [0])
                _video_containers = ex.map(self._download_videos, [0])
                _document_containers = ex.map(self._download_documents, self.courses, repeat(status))

        else:
            _mod_assign = iter([self._download_mod_assign(0)])
            _video_containers = iter([self._download_videos(0)])
            _document_containers = iter([self._download_documents(course, status) for course in self.courses])

        pre_containers = [item for row in filter(lambda x: x is not None, chain(_document_containers, _video_containers, _mod_assign)) for item in row]
        pre_containers = list({f"{item.course} {item.url}": item for item in pre_containers}.values())
        random.shuffle(pre_containers)

        self.analyze_most_common_urls(pre_containers)

        if not all(pre_container.is_cached for pre_container in pre_containers):
            if status is not None:
                status.set_build_cache_files(pre_containers)
                status.set_status(StatusOptions.building_cache)
                status.set_total(len([item for item in pre_containers if not item.is_ready]))

            # Only multithread if there are actual requests going to be made.
            if enable_multithread:
                with ThreadPoolExecutor(discover_num_threads) as ex:
                    _containers = list(ex.map(MediaContainer.from_pre_container, pre_containers, repeat(self.session), repeat(status)))
            else:
                _containers = [MediaContainer.from_pre_container(pre_container, self.session, status) for pre_container in pre_containers]

        else:
            _containers = [MediaContainer.from_pre_container(pre_container, self.session, None) for pre_container in pre_containers]

        containers = check_for_conflicts_in_files([item for item in _containers if item is not None])
        mapping: dict[MediaType, list[MediaContainer]] = {typ: [] for typ in MediaType}

        for container in containers:
            mapping[container.media_type].append(container)

        return {typ: sorted(item, key=lambda x: x.time, reverse=True) for typ, item in mapping.items()}

    def _download_mod_assign(self, _: Any = None) -> list[PreMediaContainer]:
        try:
            all_content = []
            _assignments = self.post_REST("mod_assign_get_assignments", use_timeout=False)
            if _assignments is None:
                return []

            assignments: dict[str, Any] = _assignments

            allowed_ids = {item.course_id for item in self.courses}
            for _course in assignments["courses"]:
                if _course["id"] in allowed_ids:
                    for assignment in _course["assignments"]:
                        if "introattachments" not in assignment:
                            continue

                        for file in assignment["introattachments"]:
                            file["filepath"] = assignment["name"]
                            if file["fileurl"] is not None:
                                all_content.append(
                                    PreMediaContainer(file["fileurl"], RequestHelper.course_id_mapping[_course["id"]], MediaType.document, file["filename"], file["filepath"], file["filesize"], file["timemodified"])
                                )

            return all_content

        except Exception as ex:
            with self._lock:
                generate_error_message(ex)

    def _download_videos(self, _: Any) -> list[PreMediaContainer]:
        try:
            if config.download_videos is False:
                return []

            url = "https://isis.tu-berlin.de/lib/ajax/service.php"
            # Thank you isia-tub for discovering this service.
            video_data = [{"methodname": "mod_videoservice_get_videos", "args": {"courseid": course.course_id}, "index": i} for i, course in enumerate(self.courses)]

            videos_res = self.session.get_(url, params={"sesskey": self.session.key}, json=video_data)

            if videos_res is None or not videos_res.ok:
                return []

            res = []
            for course, video in zip(self.courses, videos_res.json(), strict=False):
                if video["error"]:
                    continue
                assert course.course_id == video["data"]["courseid"]

                videos_json = video["data"]["videos"]
                video_urls = [item["url"] for item in videos_json]
                video_names = [item["title"].strip() + item["fileext"] for item in videos_json]

                res.extend([PreMediaContainer(url, course, MediaType.video, name) for url, name in zip(video_urls, video_names, strict=False)])

            return res

        except Exception as ex:
            with self._lock:
                generate_error_message(ex)

    def _download_documents(self, course: Course, status: RequestHelperStatus | None = None) -> list[PreMediaContainer]:
        try:
            return course.download_documents(self)

        except Exception as ex:
            with self._lock:
                generate_error_message(ex)

        finally:
            if status is not None:
                status.done()


def check_for_conflicts_in_files(files: list[MediaContainer]) -> list[MediaContainer]:
    # TODO: Check for case insensitive filesystem and implement the fix here
    final_list: list[MediaContainer] = []
    new_files: list[MediaContainer] = []

    file: MediaContainer
    for file in files:
        if file.media_type == MediaType.corrupted:
            final_list.append(file)
        else:
            new_files.append(file)

    files = new_files

    # Now check for files with the same size in each course
    hard_link_conflicts: defaultdict[str, list[MediaContainer]] = defaultdict(list)

    for file in new_files:
        hard_link_conflicts[f"{file.course.course_id} {file._name} {file.size}"].append(file)

    new_files = []
    for conflict in hard_link_conflicts.values():
        conflict.sort(key=lambda x: x.time)
        resolution = conflict.pop(0)
        if not conflict:
            # Hand it through to the next round
            new_files.append(resolution)

        else:
            for con in conflict:
                if resolution.path != con.path:
                    resolution._links.append(con)

            final_list.append(resolution)

    files = new_files

    conflicts: defaultdict[Path, list[MediaContainer]] = defaultdict(list)
    for file in set(files):
        conflicts[file.path].append(file)

    remaining: list[MediaContainer] = []
    for _typ, conflict in conflicts.items():
        conflict.sort(key=lambda x: x.time)

        if len(conflict) == 1:
            # Don't handle the conflict here
            remaining.append(conflict[0])

        elif all(item.size == conflict[0].size for item in conflict):
            # Only same sizes
            final_list.append(conflict[0])

        elif len(set(item.size for item in conflict)) == len(conflict):
            # Only unique sizes
            for i, file in enumerate(conflict):
                basename, ext = os.path.splitext(file._name)
                new_name = basename + f".{i}" + ext
                target = file.path.parent.joinpath(sanitize_name(new_name, False))
                with _move_lock:
                    file.move_to(target)
                file.path, file._name = target, new_name
                file.dump()
                final_list.append(file)

        else:
            # Unresolvable: keep the newest so the path is only written once
            remaining.append(conflict[-1])

    # Finally filter the remaining files based on the url
    hard_link_conflicts = defaultdict(list)

    for file in remaining:
        hard_link_conflicts[file.download_url].append(file)

    for conflict in hard_link_conflicts.values():
        conflict.sort(key=lambda x: x.time)
        resolution = conflict.pop(0)
        for con in conflict:
            if resolution.path != con.path:
                resolution._links.append(con)

        final_list.append(resolution)

    return final_list


class Downloader(Thread):
    q: Queue[MediaContainer]
    ret_q: Queue[tuple[int, bool]]
    thread_id: int
    status: DownloadStatus
    throttler: DownloadThrottler
    session: SessionWithKey

    is_downloading: bool = False
    _lock = Lock()

    def __init__(self, q: Queue[MediaContainer], ret_q: Queue[tuple[int, bool]], thread_id: int, status: DownloadStatus, throttler: DownloadThrottler, session: SessionWithKey):
        self.q = q
        self.ret_q = ret_q
        self.thread_id = thread_id
        self.status = status
        self.throttler = throttler
        self.session = session

        super().__init__(daemon=True)
        self.start()

    def run(self) -> None:
        try:
            while True:
                file = self.q.get()
                self.is_downloading = True
                self.status.add_container(self.thread_id, file)

                ret = file.download(self.throttler, self.session)
                self.status.done(self.thread_id, file)
                self.is_downloading = False
                self.ret_q.put((self.thread_id, ret))

        except Exception as ex:
            with self._lock:
                generate_error_message(ex)


class CourseDownloader:
    containers: dict[MediaType, list[MediaContainer]] = {}
    _did_message: bool = False

    def start(self) -> None:
        user = get_credentials()
        with RequestHelperStatus() as status:
            helper = RequestHelper(user, status)
            containers = helper.download_content(status)
            collapsed_containers = [item for row in containers.values() for item in row]
            collapsed_containers.sort(reverse=True, key=lambda x: x.time)

            for container in collapsed_containers:
                if container.should_download:
                    container.path.parent.mkdir(parents=True, exist_ok=True)
                    container.path.open("w").close()
                else:
                    for con in container._links:
                        if con.should_download:
                            if not container.path.exists():
                                container.path.parent.mkdir(parents=True, exist_ok=True)
                                container.path.open("w").close()

                            con.hardlink(container)

        CourseDownloader.containers = containers

        if not any(item.should_download for row in containers.values() for item in row):
            for row in containers.values():
                for item in row:
                    item._done = True

            self.message_what_did_i_do(collapsed_containers)
            return

        # Make the runner a thread in case of a user needing to exit the program → downloading is done in the main thread
        throttler = DownloadThrottler()
        with DownloadStatus(containers, args.max_num_threads, throttler) as status:
            Thread(target=self.stream_files, args=(containers, throttler, status, helper.session), daemon=True).start()
            if not args.stream:
                downloader = Thread(target=self.download_files, args=(containers, throttler, helper.session, status))
                downloader.start()

            if args.stream:
                while True:
                    time.sleep(65536)

            downloader.join()

        self.message_what_did_i_do(collapsed_containers)

    @staticmethod
    def message_what_did_i_do(collapsed_containers: list[MediaContainer]) -> None:
        if CourseDownloader._did_message:
            return

        CourseDownloader._did_message = True

        downloaded = [item for item in collapsed_containers if item._newly_downloaded]
        discovered = [item for item in collapsed_containers if item._newly_discovered and not item._newly_downloaded]

        if not downloaded and not discovered:
            console.print("[dim]No new files.[/]")
            return

        now_msg = f"""
===== {datetime.now().strftime(datetime_str)} =====

Running isisdl version {__version__}

Newly downloaded files:

{chr(10).join(item.string_dump() for item in downloaded) or "None"}


Newly discovered files:

{chr(10).join(item.string_dump() for item in discovered) or "None"}



"""
        try:
            log_file = path(log_file_location)
            prev_msg = log_file.read_text() if log_file.exists() else ""
            log_file.write_text(now_msg + prev_msg)
        except OSError:
            pass

        if len(downloaded) + len(discovered) > 50:
            console.print(f"{len(downloaded)} new files, {len(discovered)} discovered but not downloaded. Full list in [accent]{path(log_file_location)}[/]")
            return

        by_course: dict[str, list[tuple[MediaContainer, bool]]] = defaultdict(list)
        for item in downloaded:
            by_course[str(item.course)].append((item, True))
        for item in discovered:
            by_course[str(item.course)].append((item, False))

        console.print()
        for course_name, items in sorted(by_course.items()):
            tree = Tree(f"[bold]{escape(course_name)}[/]")
            for item, is_new in items:
                size = f" [dim]{human_bytes(item.size)}[/]" if item.size not in {0, -1} else ""
                tree.add(f"[ok]+[/] {escape(str(item))}{size}" if is_new else f"[dim]- {escape(str(item))} (not downloaded)[/]")
            console.print(tree)

    def stream_files(self, files: dict[MediaType, list[MediaContainer]], throttler: DownloadThrottler, status: DownloadStatus, session: SessionWithKey) -> None:
        if is_windows or is_macos:
            return

        import pyinotify  # type:ignore[import]

        class EventHandler(pyinotify.ProcessEvent):  # type: ignore[misc]
            def __init__(self, files: list[MediaContainer], throttler: DownloadThrottler, session: SessionWithKey, **kwargs: Any):
                self.session = session
                self.throttler = throttler
                self.files: dict[Path, MediaContainer] = {file.path: file for file in files}

                super().__init__(**kwargs)

            def process_IN_OPEN(self, event: pyinotify.Event) -> None:
                if event.dir:
                    return

                file = self.files.get(Path(event.pathname), None)
                if file is not None and file.current_size is not None:
                    return

                if file is None:
                    return

                if file.current_size is not None:
                    return

                status.add_streaming(file)
                file.download(self.throttler, self.session, True)
                status.done_streaming()

        wm = pyinotify.WatchManager()
        notifier = pyinotify.Notifier(wm, EventHandler([item for row in files.values() for item in row], throttler, session))
        wm.add_watch(str(path()), pyinotify.ALL_EVENTS, rec=True, auto_add=True)

        notifier.loop()

    def download_files(self, files: dict[MediaType, list[MediaContainer]], throttler: DownloadThrottler, session: SessionWithKey, status: DownloadStatus) -> None:
        # TODO: Dynamic calculation of num threads such that optimal Internet Usage is achieved
        exception_lock = Lock()

        def download(file: MediaContainer) -> bool:
            if enable_multithread:
                thread_id = int(current_thread().name.split("T_")[-1])
            else:
                thread_id = 0

            status.add_container(thread_id, file)
            try:
                exit_ = file.download(throttler, session)
                status.done(thread_id, file)
                return exit_

            except Exception as ex:
                with exception_lock:
                    generate_error_message(ex)

        # TODO: Refactor this into a `sorted` expression with file.should_download as key.
        first_files: list[MediaContainer] = []
        second_files: list[MediaContainer] = []

        for _files in files.values():
            for file in _files:
                if not file.should_download:
                    first_files.append(file)
                else:
                    second_files.append(file)

        if enable_multithread:
            with ThreadPoolExecutor(args.max_num_threads, thread_name_prefix="T") as ex:
                list(ex.map(download, first_files + second_files))
        else:
            for file in first_files + second_files:
                download(file)

    def _download_files(self, files: dict[MediaType, list[MediaContainer]], throttler: DownloadThrottler, session: SessionWithKey, status: DownloadStatus) -> None:

        # The threads only have to be re-filled once there is an item in ret_q.
        # → The entire process could be blocking instead of active waiting
        # → One could always store the bandwidth from before and evaluate on waking if there was a speedup

        # We have to be explorative in + and - directions:
        #   If we are currently at the maximum number of threads recorded, then sometimes just add a thread.

        # Too many threads don't hurt: They just Make stopping the download slower.

        # Maybe add in two phases: First download all small files → (Everything below 30M?), then the big one.
        # Use the same algorithm but with the maximum number of threads doubled.

        # TODO: Add extern + corrupted + documents
        files_to_download = files[MediaType.video]
        files_to_download.sort(key=lambda it: it.should_download)

        ret_q: Queue[tuple[int, bool]] = Queue()

        if enable_multithread:
            threads = [Downloader(Queue(), ret_q, i, status, throttler, session) for i in range(args.max_num_threads)]

        else:
            threads = [Downloader(Queue(), ret_q, 0, status, throttler, session)]

        i = 0
        for i in range(args.max_num_threads // 2):
            threads[i].q.put(files_to_download.pop(0))

        num_threads_downloading = i + 1

        def eval_spawn_next_thread() -> bool | None:
            # TODO
            # 2. Predict in which direction to 'jump'

            weights: dict[bool | None, float] = {False: 0.0, True: 0.0, None: 0.0}

            # Score metric consisting of
            #   - number of times already sampled
            #   - Expected utility → Fewer threads = better
            if num_threads_downloading + 1 in bandwidths:
                weights[True] += -2 * math.log(num_times_counted[num_threads_downloading + 1]) + 2

            else:
                weights[True] += 3

            if num_threads_downloading - 1 in bandwidths:
                weights[False] += -2 * math.log(num_times_counted[num_threads_downloading - 1]) + 2

            else:
                weights[False] += 3

            choice = random.choices(list(weights.keys()), list(weights.values()))
            return choice[0]

        bandwidths: dict[int, float] = {}
        num_times_counted: dict[int, int] = {}
        time_last_measurement = time.perf_counter()

        while files_to_download:
            thread_id_woken_up, was_successful = ret_q.get()

            if was_successful:
                # Measure the bandwidth
                time_taken = min(time.perf_counter() - time_last_measurement, token_queue_download_refresh_rate)
                timestamps = [item for item in throttler.timestamps if time.perf_counter() - item < time_taken]

                bandwidth_used = float(len(timestamps) * download_chunk_size / token_queue_download_refresh_rate)

                if num_threads_downloading not in bandwidths:
                    bandwidths[num_threads_downloading] = bandwidth_used
                    num_times_counted[num_threads_downloading] = len(timestamps)
                else:
                    bandwidths[num_threads_downloading] = bandwidths[num_threads_downloading] * (1 - bandwidth_download_files_mavg_perc) + bandwidth_used * bandwidth_download_files_mavg_perc
                    num_times_counted[num_threads_downloading] += len(timestamps)

            spawn = eval_spawn_next_thread()

            if spawn is True and num_threads_downloading < args.max_num_threads:
                threads[thread_id_woken_up].q.put(files_to_download.pop(0))
                threads[num_threads_downloading].q.put(files_to_download.pop(0))
                num_threads_downloading += 1

            elif spawn is False and num_threads_downloading > 1:
                num_threads_downloading -= 1

            else:
                threads[thread_id_woken_up].q.put(files_to_download.pop(0))

            time_last_measurement = time.perf_counter()

    @staticmethod
    @on_kill(2)
    def shutdown_running_downloads(*_: Any) -> None:
        if not CourseDownloader.containers:
            return

        if args.stream:
            return

        for row in CourseDownloader.containers.values():
            for item in row:
                item.stop()

        # Now wait for the downloads to finish
        collapsed_containers = [item for row in CourseDownloader.containers.values() for item in row]

        while not all(item._done for item in collapsed_containers):
            time.sleep(0.1)

        CourseDownloader.message_what_did_i_do(collapsed_containers)


def maybe_create_log_file() -> None:
    if not path(log_file_location).exists():
        with path(log_file_location).open("w") as f:
            containers = [MediaContainer(*item) for item in database_helper._url_container_mapping.values()]
            # When getting the container mapping the media_type will be an integer corresponding to the media type.
            containers = [item for item in containers if item.media_type != MediaType.corrupted.value]  # type: ignore

            f.write(f"===== {datetime.now().strftime(datetime_str)} =====\n\n")
            f.write("Detected that the log file does not exist.\nHere is what I currently have in the database:\n\n")
            f.write("\n".join(item.string_dump() for item in containers))
            f.write("\n\n")


maybe_create_log_file()
