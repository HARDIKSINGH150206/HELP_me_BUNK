from sqlalchemy import DateTime

from app.db import Base

TABLES = {
    "users",
    "erp_links",
    "telegram_links",
    "subjects",
    "attendance",
    "attendance_snapshots",
    "academic_terms",
    "term_holidays",
    "calendar_entries",
    "holidays",
    "sync_jobs",
    "audit_events",
    "user_activity_days",
}


def test_all_thirteen_tables_exist() -> None:  # ARCH §6
    assert set(Base.metadata.tables) == TABLES


def test_ids_default_to_uuid7() -> None:  # ARCH §6: all IDs are UUID v7, generated in the app
    for table in Base.metadata.tables.values():
        if "id" in table.c and table.c.id.primary_key:
            default = table.c.id.default
            assert default is not None, table.name
            assert default.arg(None).version == 7, table.name  # type: ignore[attr-defined]


def test_every_timestamp_is_timezone_aware() -> None:  # ARCH §6: timestamptz (UTC)
    for table in Base.metadata.tables.values():
        for column in table.c:
            if isinstance(column.type, DateTime):
                assert column.type.timezone, f"{table.name}.{column.name}"
