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
