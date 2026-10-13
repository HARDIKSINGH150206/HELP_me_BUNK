"""sync_jobs.trigger gains `bot_open`: a sync the bot starts on its own (A-50).

[token_only] The bot syncs data older than 2 hours when the student uses it
(SRS SYNC-10). That is not a sync the student asked for, so it must not start
the SYNC-02 cooldown, which counts `manual` and `bot`.
Downgrade turns `bot_open` rows into `bot`, then restores the old CHECK.

Revision ID: 0002
Revises: 0001
Create Date: 2026-10-13
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0002"
down_revision: str | Sequence[str] | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NAME = "ck_sync_jobs_trigger_values"
OLD = "trigger IN ('manual','scheduled','bot','web_open','link')"
NEW = "trigger IN ('manual','scheduled','bot','web_open','bot_open','link')"


def upgrade() -> None:
    op.drop_constraint(op.f(NAME), "sync_jobs", type_="check")
    op.create_check_constraint(op.f(NAME), "sync_jobs", NEW)


def downgrade() -> None:
    op.execute("UPDATE sync_jobs SET trigger = 'bot' WHERE trigger = 'bot_open'")
    op.drop_constraint(op.f(NAME), "sync_jobs", type_="check")
    op.create_check_constraint(op.f(NAME), "sync_jobs", OLD)
