"""Telegram update models (A-16; SRS BOT-03)."""

from typing import Any

from app.bot.models import ALLOWED_UPDATES, Update


def message(chat_type: str = "private", **extra: Any) -> dict[str, Any]:
    return {
        "update_id": 10,
        "message": {
            "message_id": 1,
            "date": 1_765_000_000,
            "chat": {"id": 42, "type": chat_type},
            "from": {"id": 42, "is_bot": False, "first_name": "Test"},
            "text": "/help",
            **extra,
        },
    }


def test_private_message_parses() -> None:  # BOT-03
    update = Update.model_validate(message())
    assert update.kind == "message"
    assert update.is_private
    assert update.message is not None
    assert update.message.sender is not None and update.message.sender.id == 42
    assert update.message.text == "/help"


def test_group_and_supergroup_messages_are_not_private() -> None:  # BOT-03
    for chat_type in ("group", "supergroup"):
        assert not Update.model_validate(message(chat_type)).is_private


def test_channel_post_is_not_handled() -> None:  # BOT-03
    update = Update.model_validate(
        {
            "update_id": 11,
            "channel_post": {"message_id": 1, "date": 1, "chat": {"id": -1, "type": "channel"}},
        }
    )
    assert update.kind == "other"
    assert update.chat is None
    assert not update.is_private


def test_callback_query_uses_its_message_chat() -> None:  # BOT-03
    raw = {
        "update_id": 12,
        "callback_query": {
            "id": "cb1",
            "from": {"id": 42, "is_bot": False},
            "data": "status",
            "message": message()["message"],
        },
    }
    update = Update.model_validate(raw)
    assert update.kind == "callback_query"
    assert update.is_private


def test_callback_without_a_message_is_not_private() -> None:  # BOT-03
    raw = {"update_id": 13, "callback_query": {"id": "cb", "from": {"id": 42}, "data": "x"}}
    assert not Update.model_validate(raw).is_private


def test_unknown_fields_are_ignored() -> None:  # A-16: the Bot API grows; parsing must not break
    raw = message(entities=[{"type": "bot_command", "offset": 0, "length": 5}])
    raw["business_connection"] = {"id": "x"}
    assert Update.model_validate(raw).is_private


def test_dump_round_trips_with_the_from_alias() -> None:  # BOT-04: the api queues the dump
    update = Update.model_validate(message())
    dumped = update.model_dump(mode="json", by_alias=True, exclude_none=True)
    assert "from" in dumped["message"]
    assert Update.model_validate(dumped) == update


def test_allowed_updates_are_the_kinds_the_bot_reads() -> None:  # BOT-04
    assert set(ALLOWED_UPDATES) == {"message", "callback_query", "my_chat_member"}
