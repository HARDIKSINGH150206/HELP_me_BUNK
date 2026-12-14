"""Message checks that run before any reply (SRS BOT-13; A-65). Pure."""

import re


def looks_like_password(text: str, erp_username: str | None) -> bool:
    """BOT-13: the student's ERP username followed by more text, as if they were
    sending their login (`user123 hunter2`, `username: user123 pass: hunter2`).
    Case-insensitive; the username must stand as a whole word."""
    if not erp_username:
        return False
    pattern = rf"(?<![\w.@-]){re.escape(erp_username)}(?![\w.@-])\W*\s+\S"
    return re.search(pattern, text, re.IGNORECASE) is not None
