"""Pydantic models for the Telegram Bot API updates the bot handles (A-16; ARCHITECTURE §5).

Only the fields the bot reads are declared. Telegram adds fields over time, so
unknown ones are ignored rather than rejected: an update must never fail to
parse because the Bot API grew.
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

ChatType = Literal["private", "group", "supergroup", "channel"]


class _Model(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True, populate_by_name=True)


class Chat(_Model):
    id: int
    type: ChatType | str


class TgUser(_Model):
    id: int
    is_bot: bool = False


class Message(_Model):
    message_id: int
    date: int
    chat: Chat
    sender: TgUser | None = Field(default=None, alias="from")
    text: str | None = None


class CallbackQuery(_Model):
    id: str
    sender: TgUser = Field(alias="from")
    message: Message | None = None
    data: str | None = None


class ChatMember(_Model):
    status: str  # "kicked" when the user blocked the bot, "member" when they unblocked it


class ChatMemberUpdated(_Model):
    """`my_chat_member`: the bot was blocked or unblocked in a chat (P6-05)."""

    chat: Chat
    date: int
    new_chat_member: ChatMember | None = None

    @property
    def blocked(self) -> bool | None:
        """True if the user blocked the bot, False if they unblocked it, else None."""
        status = self.new_chat_member.status if self.new_chat_member is not None else None
        if status in ("kicked", "left"):
            return True
        if status == "member":
            return False
        return None


UpdateKind = Literal["message", "callback_query", "my_chat_member", "other"]


class Update(_Model):
    update_id: int
    message: Message | None = None
    callback_query: CallbackQuery | None = None
    my_chat_member: ChatMemberUpdated | None = None

    @property
    def kind(self) -> UpdateKind:
        if self.message is not None:
            return "message"
        if self.callback_query is not None:
            return "callback_query"
        if self.my_chat_member is not None:
            return "my_chat_member"
        return "other"

    @property
    def chat(self) -> Chat | None:
        """The chat the update belongs to, or None (e.g. a callback on a too-old message)."""
        if self.message is not None:
            return self.message.chat
        if self.callback_query is not None and self.callback_query.message is not None:
            return self.callback_query.message.chat
        if self.my_chat_member is not None:
            return self.my_chat_member.chat
        return None

    @property
    def is_private(self) -> bool:
        """SRS BOT-03: only private chats are handled; groups, channels and chatless
        updates are ignored."""
        chat = self.chat
        return chat is not None and chat.type == "private"


# Update types requested from Telegram in setWebhook; others are never delivered.
ALLOWED_UPDATES: tuple[UpdateKind, ...] = ("message", "callback_query", "my_chat_member")
