from isisdl.backend.request_helper import RequestHelper


def test_login_and_course_list(request_helper: RequestHelper) -> None:
    assert request_helper.session is not None
    assert len(request_helper.courses) > 0
