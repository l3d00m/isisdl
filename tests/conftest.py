import os
from pathlib import Path
from typing import Any

from pytest import fixture, skip

from isisdl.backend.database_helper import DatabaseHelper
from isisdl.backend.request_helper import RequestHelper
from isisdl.utils import User, path, startup


def pytest_configure() -> None:
    assert path() == Path(os.path.expanduser("~"), "testisisdl")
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
    helper = RequestHelper(user)
    yield helper
