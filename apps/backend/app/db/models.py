"""Database models: the 13 tables of ARCHITECTURE §6.

Columns and constraints only. ORM relationships are added with the services
that need them. IDs are UUID v7 generated in the app; timestamps are
timestamptz (UTC); `day` columns are dates in IST. Every schema change is an
Alembic migration (CLAUDE.md rule 7), and `alembic check` must stay clean.
"""

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    SmallInteger,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from uuid_utils.compat import uuid7

# Fixed constraint names, so migrations can address them.
NAMING_CONVENTION = {
    "pk": "pk_%(table_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


Timestamp = DateTime(timezone=True)


def _id() -> Mapped[uuid.UUID]:
    return mapped_column(Uuid, primary_key=True, default=uuid7)


def _user_fk(*, primary_key: bool = False, on_delete: str = "CASCADE") -> Mapped[Any]:
    return mapped_column(
        Uuid, ForeignKey("users.id", ondelete=on_delete), primary_key=primary_key, nullable=False
    )


def _created_at() -> Mapped[datetime]:
    return mapped_column(Timestamp, nullable=False, server_default=func.now())


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("target_pct BETWEEN 50 AND 95", name="target_pct_range"),
        CheckConstraint("username = lower(username)", name="username_lowercase"),
        CheckConstraint("email = lower(email)", name="email_lowercase"),
    )

    id: Mapped[uuid.UUID] = _id()
    username: Mapped[str] = mapped_column(Text, unique=True, nullable=False)
    email: Mapped[str] = mapped_column(Text, unique=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)  # argon2id
    target_pct: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default="75")
    is_admin: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    consent_at: Mapped[datetime | None] = mapped_column(Timestamp)
    last_active_at: Mapped[datetime | None] = mapped_column(Timestamp)
    created_at: Mapped[datetime] = _created_at()
    # Soft delete: username and email become 'deleted-<id>' at once; hard delete within 7 days.
    deleted_at: Mapped[datetime | None] = mapped_column(Timestamp)


class ErpLink(Base):
    __tablename__ = "erp_links"
    __table_args__ = (CheckConstraint("status IN ('active','invalid')", name="status_values"),)

    user_id: Mapped[uuid.UUID] = _user_fk(primary_key=True)
    erp_username: Mapped[str] = mapped_column(Text, nullable=False)
    erp_user_id: Mapped[str] = mapped_column(Text, unique=True, nullable=False)
    # Internal identifiers (A-33): never shown or logged.
    erp_student_id: Mapped[str] = mapped_column(Text, nullable=False)
    secret_ciphertext: Mapped[bytes | None] = mapped_column(LargeBinary)  # [stored] mode only
    status: Mapped[str] = mapped_column(Text, nullable=False)
    semester_no: Mapped[int | None] = mapped_column(SmallInteger)
    last_ok_at: Mapped[datetime | None] = mapped_column(Timestamp)
    # SRS 6.3 rule 4: last rejected sync's hash and consecutive rejection count.
    anomaly_hash: Mapped[str | None] = mapped_column(Text)
    anomaly_count: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default="0")
    created_at: Mapped[datetime] = _created_at()


class TelegramLink(Base):
    __tablename__ = "telegram_links"

    user_id: Mapped[uuid.UUID] = _user_fk(primary_key=True)
    chat_id: Mapped[int] = mapped_column(BigInteger, unique=True, nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    alerts_on: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    briefing_on: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    linked_at: Mapped[datetime] = mapped_column(
        Timestamp, nullable=False, server_default=func.now()
    )


class Subject(Base):
    __tablename__ = "subjects"
    __table_args__ = (
        UniqueConstraint("user_id", "course_code"),
        CheckConstraint(
            "alert_state IN ('OK','EDGE','BELOW','NO_CLASSES')", name="alert_state_values"
        ),
    )

    id: Mapped[uuid.UUID] = _id()
    user_id: Mapped[uuid.UUID] = _user_fk()
    course_code: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    semester_no: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    alert_state: Mapped[str] = mapped_column(Text, nullable=False, server_default="OK")


class Attendance(Base):
    __tablename__ = "attendance"
    __table_args__ = (
        CheckConstraint("present >= 0", name="present_non_negative"),
        CheckConstraint("total >= present AND total <= 1000", name="total_range"),
    )

    subject_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("subjects.id", ondelete="CASCADE"), primary_key=True
    )
    present: Mapped[int] = mapped_column(Integer, nullable=False)
    total: Mapped[int] = mapped_column(Integer, nullable=False)
    synced_at: Mapped[datetime] = mapped_column(Timestamp, nullable=False)


class AttendanceSnapshot(Base):
    __tablename__ = "attendance_snapshots"

    user_id: Mapped[uuid.UUID] = _user_fk(primary_key=True)
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    totals: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)


class AcademicTerm(Base):
    """Semester dates from the official academic calendar, entered by the admin (A-35)."""

    __tablename__ = "academic_terms"
    __table_args__ = (
        UniqueConstraint("semester_no", "starts_on"),
        CheckConstraint("semester_no BETWEEN 1 AND 12", name="semester_no_range"),
        CheckConstraint("ends_on >= starts_on", name="ends_after_start"),
    )

    id: Mapped[uuid.UUID] = _id()
    semester_no: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    starts_on: Mapped[date] = mapped_column(Date, nullable=False)
    ends_on: Mapped[date] = mapped_column(Date, nullable=False)  # last working day
    notes: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(
        Timestamp, nullable=False, server_default=func.now()
    )


class TermHoliday(Base):
    """Admin-entered holidays or exam days the ERP calendar doesn't show (A-35).

    `day` must lie within the term's dates; that is checked by the app (P5-07).
    """

    __tablename__ = "term_holidays"

    term_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("academic_terms.id", ondelete="CASCADE"), primary_key=True
    )
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)


class CalendarEntry(Base):
    """Class blocks only. One class = one (erp_time_table_id, day) (BR-07)."""

    __tablename__ = "calendar_entries"
    __table_args__ = (
        UniqueConstraint("user_id", "day", "erp_time_table_id"),
        CheckConstraint("ends_at > starts_at", name="ends_after_start"),
        Index(None, "user_id", "subject_id", "starts_at"),
    )

    id: Mapped[uuid.UUID] = _id()
    user_id: Mapped[uuid.UUID] = _user_fk()
    day: Mapped[date] = mapped_column(Date, nullable=False)
    # NULL for blocks that match no subject.
    subject_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("subjects.id", ondelete="CASCADE")
    )
    erp_time_table_id: Mapped[str] = mapped_column(Text, nullable=False)
    label: Mapped[str] = mapped_column(Text, nullable=False)  # trimmed ERP course_code
    starts_at: Mapped[datetime] = mapped_column(Timestamp, nullable=False)
    ends_at: Mapped[datetime] = mapped_column(Timestamp, nullable=False)


class Holiday(Base):
    __tablename__ = "holidays"

    user_id: Mapped[uuid.UUID] = _user_fk(primary_key=True)
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    name: Mapped[str | None] = mapped_column(Text)  # as shown by the ERP


class SyncJob(Base):
    __tablename__ = "sync_jobs"
    __table_args__ = (
        CheckConstraint("kind IN ('link','sync','refresh')", name="kind_values"),
        CheckConstraint(
            "trigger IN ('manual','scheduled','bot','web_open','bot_open','link')",
            name="trigger_values",
        ),
        CheckConstraint(
            "status IN ('queued','running','succeeded','failed')", name="status_values"
        ),
        Index("ix_sync_jobs_user_id_created_at", "user_id", text("created_at DESC")),
        Index(None, "status", "created_at"),
    )

    id: Mapped[uuid.UUID] = _id()  # also the Arq job id
    user_id: Mapped[uuid.UUID] = _user_fk()
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    trigger: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    attempt: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default="0")
    error_code: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _created_at()
    started_at: Mapped[datetime | None] = mapped_column(Timestamp)
    finished_at: Mapped[datetime | None] = mapped_column(Timestamp)


class AuditEvent(Base):
    __tablename__ = "audit_events"
    __table_args__ = (Index(None, "user_id", "at"),)

    id: Mapped[uuid.UUID] = _id()
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL")
    )
    action: Mapped[str] = mapped_column(Text, nullable=False)
    ip_hash: Mapped[str | None] = mapped_column(Text)  # HMAC-SHA256(ip, AUDIT_IP_SALT)
    at: Mapped[datetime] = mapped_column(Timestamp, nullable=False, server_default=func.now())


class UserActivityDay(Base):
    """SRS OPS-04; kept 365 days."""

    __tablename__ = "user_activity_days"

    user_id: Mapped[uuid.UUID] = _user_fk(primary_key=True)
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    via_web: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    via_bot: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
