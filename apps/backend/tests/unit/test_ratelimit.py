"""The RATE_LIMITED message matches Retry-After (UI-UX §8; SRS AUTH-06, AUTH-07)."""

import pytest

from app.core.ratelimit import rate_limited


@pytest.mark.parametrize(
    ("retry_after_s", "header", "wait"),
    [
        (0, "1", "1 minute"),
        (1, "1", "1 minute"),
        (60, "60", "1 minute"),
        (61, "61", "2 minutes"),
        (15 * 60, "900", "15 minutes"),
        (50 * 60 - 1, "2999", "50 minutes"),
    ],
)
def test_message_names_the_retry_after_wait(  # AUTH-06, AUTH-07
    retry_after_s: int, header: str, wait: str
) -> None:
    err = rate_limited(retry_after_s)
    assert (err.code, err.http_status) == ("RATE_LIMITED", 429)
    assert err.headers == {"Retry-After": header}
    assert err.message == f"Too many attempts. Try again in {wait}."
