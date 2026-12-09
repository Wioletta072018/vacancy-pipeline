import pytest

from control.text import plural


@pytest.mark.parametrize(
    ("n", "expected"),
    [
        (1, "1 дубль"),
        (2, "2 дубля"),
        (5, "5 дублей"),
        (11, "11 дублей"),
        (21, "21 дубль"),
        (112, "112 дублей"),
        (104, "104 дубля"),
    ],
)
def test_plural(n, expected):
    assert plural(n, "дубль", "дубля", "дублей") == expected
