"""BOT-13 password check (A-65). Table-driven; the values are invented."""

import pytest

from app.bot.guards import looks_like_password

USER = "stu.2026-07"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (f"{USER} hunter2", True),
        (f"{USER.upper()}   p@ss", True),
        (f"username {USER} password secret", True),
        (f"{USER}: abc", True),
        (f"is {USER} below?", True),  # BOT-13's rule as written: username then more text
        (USER, False),
        (f"{USER}.", False),
        (f"my login is {USER}", False),
        (f"x{USER} abc", False),
        (f"{USER}x abc", False),
        (f"{USER}@mail.example abc", False),
        ("can I bunk OS", False),
        ("", False),
    ],
)
def test_looks_like_password(text: str, expected: bool) -> None:  # BOT-13
    assert looks_like_password(text, USER) is expected


def test_no_username_no_check() -> None:  # BOT-13: nothing to match before an ERP link
    assert not looks_like_password("anything at all", None)
    assert not looks_like_password("anything at all", "")
