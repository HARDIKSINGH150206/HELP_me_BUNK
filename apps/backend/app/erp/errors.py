"""Typed ERP errors. Each carries one job error code (SRS §4, `sync_jobs.error_code`).

Messages name the endpoint and, for a parse failure, the field locations and
error types only. They never hold a response value, the auid or a token
(CLAUDE.md hard rule 6).
"""

from typing import ClassVar


class ErpError(Exception):
    code: ClassVar[str]


class ErpSchemaChanged(ErpError):
    """A response did not match the contract shape (SRS 6.3 rule 1)."""

    code = "ERP_SCHEMA_CHANGED"

    def __init__(self, endpoint: str, problems: list[str]) -> None:
        super().__init__(f"{endpoint}: {'; '.join(problems)}")
        self.endpoint = endpoint
        self.problems = problems


class ErpDataInvalid(ErpError):
    """A response had the right shape but data we refuse to use (SRS 6.3 rules 2-4)."""

    code = "ERP_DATA_INVALID"

    def __init__(self, endpoint: str, reason: str) -> None:
        super().__init__(f"{endpoint}: {reason}")
        self.endpoint = endpoint
        self.reason = reason


class ErpHttpError(ErpError):
    """An HTTP-level failure. The message names the endpoint and status only, never a URL."""

    def __init__(self, endpoint: str, status: int | None = None) -> None:
        super().__init__(f"{endpoint}: {'no response' if status is None else status}")
        self.endpoint = endpoint
        self.status = status


class ErpAuthInvalid(ErpHttpError):
    """401 on login: wrong ERP credentials (ERP-04, ERP-10)."""

    code = "ERP_AUTH_INVALID"


class ErpForbidden(ErpHttpError):
    code = "ERP_FORBIDDEN"


class ErpRateLimited(ErpHttpError):
    code = "ERP_RATE_LIMITED"


class ErpUnavailable(ErpHttpError):
    """5xx, a redirect, a timeout, or a connection or TLS error."""

    code = "ERP_UNAVAILABLE"


class ErpUnexpectedStatus(ErpHttpError):
    """Any other 4xx: our request no longer matches the ERP's API (A-45)."""

    code = "ERP_SCHEMA_CHANGED"


class ErpTokenRejected(ErpHttpError):
    """401 on a data call. `credentials.CredentialProvider.call` drops the token
    and, in [stored] mode, logs in once more (ERP-11). Uncaught, it ends the job
    as ERP_SESSION_EXPIRED."""

    code = "ERP_SESSION_EXPIRED"


class ErpSessionExpired(ErpError):
    """No usable ERP credential: [token_only] no cached token (ERP-08); [stored]
    no readable ciphertext (A-46). The student re-enters the ERP password."""

    code = "ERP_SESSION_EXPIRED"


class ErpNotFound(Exception):
    """404 on a data call: the stored student id or semester may be stale (A-33).

    An internal signal, not a job outcome, so it has no error code.
    `ErpClient.with_student_refresh` catches it, refetches student details
    once and retries; a second 404 raises `ErpStudentNotFound`.
    """

    def __init__(self, endpoint: str, status: int = 404) -> None:
        super().__init__(f"{endpoint}: {status}")
        self.endpoint = endpoint
        self.status = status


class ErpStudentNotFound(ErpHttpError):
    """A data call still returns 404 after student details were refetched (A-33, A-45)."""

    code = "ERP_SCHEMA_CHANGED"


class ErpAccountInUse(ErpError):
    """The ERP account is already linked to another app account (ERP-05)."""

    code = "ERP_ACCOUNT_IN_USE"


class CircuitOpen(ErpError):
    """The ERP circuit is open; jobs fail fast (SYNC-08)."""

    code = "CIRCUIT_OPEN"
