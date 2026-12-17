"""Persistent Telegram conversation and validated scenario-state model."""

from __future__ import annotations

from typing import Any

from sqlalchemy import BigInteger, Index, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base
from app.models.mixins import JSONBType, TenantOwnedMixin, TimestampMixin, UUIDPrimaryKeyMixin


class ConversationSession(UUIDPrimaryKeyMixin, TenantOwnedMixin, TimestampMixin, Base):
    """Per-(tenant, chat, sender) persistent conversation history and validated prior context."""

    __tablename__ = "conversation_sessions"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "chat_id",
            "sender_id",
            name="uq_conversation_sessions_tenant_chat_sender",
        ),
        Index("ix_conversation_sessions_tenant_updated", "tenant_id", "updated_at"),
    )

    chat_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    sender_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    schema_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    active_domain: Mapped[str | None] = mapped_column(String(32), nullable=True)
    history_json: Mapped[list[dict[str, str]]] = mapped_column(JSONBType, nullable=False, default=list)
    prior_context_json: Mapped[dict[str, Any] | None] = mapped_column(JSONBType, nullable=True)
    reset_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
