"""Shared, source-independent model that every parser normalizes into."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

Source = Literal["chatgpt", "claude", "gemini", "copilot"]
Role = Literal["user", "assistant", "system", "tool"]
NativeKind = Literal["instruction", "context", "project"]


class Message(BaseModel):
    """One turn of a conversation, reduced to plain text."""

    id: str | None = None
    role: Role
    text: str
    created_at: datetime | None = None


class Conversation(BaseModel):
    """A linear conversation (for ChatGPT: the active branch only)."""

    id: str
    source: Source
    title: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    messages: list[Message] = Field(default_factory=list)

    @property
    def user_messages(self) -> list[Message]:
        return [m for m in self.messages if m.role == "user"]

    @property
    def date(self) -> datetime | None:
        """Best known date for the conversation."""
        if self.created_at:
            return self.created_at
        dated = [m.created_at for m in self.messages if m.created_at]
        return min(dated) if dated else self.updated_at


class NativeMemory(BaseModel):
    """Memory the assistant already stored and included in the export.

    Examples: Claude's ``memories.json``, Claude project instructions, ChatGPT custom
    instructions found inside conversations.
    """

    source: Source
    kind: NativeKind
    text: str
    ref: str | None = None
    label: str | None = None
    created_at: datetime | None = None


class ParsedExport(BaseModel):
    """Everything memferry read from one export."""

    source: Source
    path: str
    conversations: list[Conversation] = Field(default_factory=list)
    native_memories: list[NativeMemory] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)

    @property
    def message_count(self) -> int:
        return sum(len(c.messages) for c in self.conversations)

    def date_range(self) -> tuple[datetime | None, datetime | None]:
        dates = [d for c in self.conversations if (d := c.date) is not None]
        if not dates:
            return None, None
        return min(dates), max(dates)
