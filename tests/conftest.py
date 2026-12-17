import os
import tempfile
from pathlib import Path
from typing import Any

# isisdl resolves its paths at import time, so point HOME at a scratch dir first.
_home = tempfile.mkdtemp(prefix="isisdl-test-home-")
for var in ("HOME", "USERPROFILE"):
    os.environ[var] = _home
for var in ("XDG_DATA_HOME", "XDG_CONFIG_HOME", "ISISDL_USERNAME", "ISISDL_PASSWORD"):
    os.environ.pop(var, None)

from pytest import fixture, skip  # noqa: E402

from isisdl.backend.database_helper import DatabaseHelper  # noqa: E402
from isisdl.backend.request_helper import RequestHelper  # noqa: E402
from isisdl.utils import User, path, startup  # noqa: E402


def pytest_configure() -> None:
    assert path() == Path(_home, "isisdl")
    startup()


@fixture(scope="session")
def user() -> User:
    username, password = os.getenv("ISISDL_ACTUAL_USERNAME"), os.getenv("ISISDL_ACTUAL_PASSWORD")
    if not username or not password:
        skip("needs ISISDL_ACTUAL_USERNAME and ISISDL_ACTUAL_PASSWORD")

    return User(username, password)


@fixture(scope="session")
def database_helper() -> Any:
    helper = DatabaseHelper()
    yield helper

    helper.close_connection()


@fixture(scope="session")
def request_helper(user: User) -> Any:
    return RequestHelper(user)
