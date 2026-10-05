"""Audit events (SRS ACC-04; DECISIONS A-42).

`add` stages an event in the caller's session, so it commits in the same
transaction as the change it records. IPs arrive already hashed: the
HMAC-SHA256 of the IP keyed with AUDIT_IP_SALT that the routes compute for
rate limiting. Raw IPs are never stored (ACC-04) or logged (hard rule 6).
"""

import uuid
from enum import StrEnum

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import AuditEvent


class Action(StrEnum):
    """Every action ACC-04 lists. The ones after `PASSWORD_RESET` are recorded by later tasks."""

    LOGIN_SUCCESS = "login_success"
    LOGIN_FAIL = "login_fail"
    LOGOUT = "logout"
    PASSWORD_RESET = "password_reset"  # noqa: S105 (an action name, not a password)
    ERP_LINK = "erp_link"
    ERP_UNLINK = "erp_unlink"
    ERP_REFRESH = "erp_refresh"
    TELEGRAM_LINK = "telegram_link"
    TELEGRAM_UNLINK = "telegram_unlink"
    EXPORT = "export"
    ACCOUNT_DELETE = "account_delete"
    TERM_CHANGE = "term_change"
    TERM_HOLIDAY_CHANGE = "term_holiday_change"


def add(db: AsyncSession, action: Action, user_id: uuid.UUID | None, ip_hash: str | None) -> None:
    """Stage an audit event; the caller commits it with the change it records."""
    db.add(AuditEvent(user_id=user_id, action=action.value, ip_hash=ip_hash))
