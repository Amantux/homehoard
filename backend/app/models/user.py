from sqlalchemy import String, Boolean, DateTime, ForeignKey, false
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..extensions import db
from .base import IDMixin, TimestampMixin


class User(IDMixin, TimestampMixin, db.Model):
    __tablename__ = "users"

    name: Mapped[str] = mapped_column(String(255))
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    is_superuser: Mapped[bool] = mapped_column(Boolean, default=False)
    is_owner: Mapped[bool] = mapped_column(Boolean, default=False)
    # HA user behind ingress (from X-Remote-User-Id); NULL for local/JWT users.
    ha_user_id: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    activated_on: Mapped[str] = mapped_column(String(64), nullable=True)
    # Set on a password change; a JWT issued (iat) before it is refused, so the
    # change signs out every other session. NULL = never changed.
    password_changed_at: Mapped[str] = mapped_column(DateTime, nullable=True)
    # Bumped on sign-out; a JWT issued before it is refused, so signing out also
    # ends every copy of the user's sessions. NULL = never signed out.
    sessions_valid_after: Mapped[str] = mapped_column(DateTime, nullable=True)

    # The password is a temporary one that somebody else has seen: until it is changed,
    # a session can do nothing else (auth.enforce_password_change).
    must_change_password: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=false(), nullable=False)

    group_id: Mapped[str] = mapped_column(String(36), ForeignKey("groups.id"))
    group = relationship("Group", back_populates="users")

    tokens = relationship(
        "AuthToken", back_populates="user", cascade="all, delete-orphan"
    )
    # cascade so deleting a user (delete_self) removes their owned rows. Required
    # now that foreign_keys=ON enforces these FKs (else the delete RESTRICTs → 500).
    notifiers = relationship(
        "Notifier", back_populates="user", cascade="all, delete-orphan"
    )
    api_tokens = relationship(
        "ApiToken", back_populates="user", cascade="all, delete-orphan"
    )
    # A member's chats are theirs alone (HH-09), so they go with the account.
    chat_sessions = relationship(
        "ChatSession", back_populates="user", cascade="all, delete-orphan"
    )


class AuthToken(IDMixin, db.Model):
    __tablename__ = "auth_tokens"

    token: Mapped[str] = mapped_column(String(512), index=True)
    expires_at: Mapped[str] = mapped_column(DateTime)

    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"))
    user = relationship("User", back_populates="tokens")
