from typing import Any

import pytest

from isisdl.settings import forbidden_chars
from isisdl.utils import config, sanitize_name


@pytest.fixture
def safe_mode(request: Any) -> Any:
    previous = config.filename_replacing
    config.filename_replacing = request.param
    yield
    config.filename_replacing = previous


@pytest.mark.parametrize("safe_mode", [False], indirect=True)
def test_default_keeps_names_readable(safe_mode: Any) -> None:
    expected = "Woche 1_ Einführung & Grundlagen" if ":" in forbidden_chars else "Woche 1: Einführung & Grundlagen"
    assert sanitize_name("Woche 1: Einführung & Grundlagen", True) == expected
    assert sanitize_name("a/b\0c", False) == "a_b_c"
    assert set(sanitize_name("..", True)) == {"_"}


@pytest.mark.parametrize("safe_mode", [True], indirect=True)
def test_safe_mode_uses_underscores(safe_mode: Any) -> None:
    assert sanitize_name("Woche 1: Einführung in die PfI & Neuronale Grundlagen", True) == "Woche_1_Einfuhrung_in_die_PfI_Neuronale_Grundlagen"
    assert sanitize_name("Slides: Machine Learning (v2).pdf", False) == "Slides_Machine_Learning_v2.pdf"
    assert sanitize_name("Straße.pdf", False) == "Strasse.pdf"


def test_long_names_keep_extension() -> None:
    name = sanitize_name("ä" * 200 + ".pdf", False)
    assert name.endswith(".pdf") and len(name.encode()) <= 255
