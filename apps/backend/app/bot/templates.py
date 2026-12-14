"""Bot message text (UI-UX §6.2). Plain text until P6-03 adds the HTML templates.

Messages that UI-UX doesn't spell out (linked, link expired, already linked) are
recorded in A-59.
"""


def unlinked(web_url: str) -> str:
    """BOT-12: the only reply an unlinked chat gets."""
    return f"Hi! To use this bot, link it from the web app: Settings → Connect Telegram. {web_url}"


def linked() -> str:
    """BOT-02: `/start <code>` worked."""
    return "Connected! This chat is now linked to your account. Your attendance answers come here."


def link_invalid(web_url: str) -> str:
    """BOT-01: the code is unknown, expired (10 minutes) or already used."""
    return (
        "This link has expired or was already used. Get a new one from the web app: "
        f"Settings → Connect Telegram. {web_url}"
    )


def already_linked() -> str:
    """`/start` without a code from a chat that is already linked."""
    return "This chat is already linked to your account."
