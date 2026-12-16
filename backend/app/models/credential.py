"""Credential ORM models (spec 5: credentials table; team sharing).

`data` holds the Fernet-encrypted JSON blob (spec 12.1) --- ciphertext
at rest, decrypted only immediately before node execution (spec 29).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, LargeBinary, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base

if TYPE_CHECKING:
    from app.models import User


class Credential(Base):
    __tablename__ = "credentials"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    type: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    data: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)

    # Ownership: "user" (default) or "workspace". A workspace-owned credential
    # is usable by every workspace member; editors/admins can manage it.
    owner_scope: Mapped[str] = mapped_column(
        String(16), default="user", server_default="user", nullable=False, index=True
    )
    workspace_id: Mapped[str | None] = mapped_column(
        ForeignKey("workspaces.id", ondelete="SET NULL"), index=True, nullable=True
    )

    # End-user credential template: each user connects their own account.
    # The template stores only app configuration; the per-user tokens live in
    # a separate credential row referenced by CredentialUserConnection.
    is_template: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False, index=True
    )

    # Credential health (safe metadata only; never secret values).
    last_tested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_test_ok: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    last_test_message: Mapped[str | None] = mapped_column(String(500), nullable=True)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    # Declared so the unit of work orders inserts by FK dependency.
    user: Mapped["User"] = relationship()


class CredentialUserConnection(Base):
    """A user's private OAuth connection to an end-user credential template."""

    __tablename__ = "credential_user_connections"
    __table_args__ = (
        UniqueConstraint("template_id", "user_id", name="uq_credential_user_connection"),
        Index("ix_credential_user_connections_user", "user_id"),
        Index("ix_credential_user_connections_credential", "credential_id"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    template_id: Mapped[str] = mapped_column(
        ForeignKey("credentials.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    credential_id: Mapped[str] = mapped_column(
        ForeignKey("credentials.id", ondelete="CASCADE"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CredentialShare(Base):
    """Direct grant of ``use`` or ``manage`` on a credential.

    Exactly one of ``target_user_id`` / ``target_workspace_id`` is set. The
    service layer enforces that invariant.
    """

    __tablename__ = "credential_shares"
    __table_args__ = (
        Index("ix_credential_shares_credential", "credential_id"),
        Index("ix_credential_shares_user", "target_user_id"),
        Index("ix_credential_shares_workspace", "target_workspace_id"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    credential_id: Mapped[str] = mapped_column(
        ForeignKey("credentials.id", ondelete="CASCADE"), nullable=False
    )
    target_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=True
    )
    target_workspace_id: Mapped[str | None] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=True
    )
    permission: Mapped[str] = mapped_column(String(16), default="use", nullable=False)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
