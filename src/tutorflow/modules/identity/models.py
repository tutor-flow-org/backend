"""SQLAlchemy-модели таблиц Identity."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
    false,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from tutorflow.database import Base


class AccountRoleModel(Base):
    __tablename__ = "identity_account_roles"
    __table_args__ = (
        CheckConstraint(
            "role IN ('teacher', 'student', 'adult')", name="ck_identity_account_role_value"
        ),
    )
    account_id: Mapped[UUID] = mapped_column(
        ForeignKey("identity_accounts.id", ondelete="CASCADE"), primary_key=True
    )
    role: Mapped[str] = mapped_column(String(10), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class AccountModel(Base):
    __tablename__ = "identity_accounts"
    __table_args__ = (
        UniqueConstraint("contact_kind", "contact", name="uq_identity_account_contact"),
        CheckConstraint(
            "contact_kind IN ('email', 'phone', 'child')", name="ck_identity_account_contact_kind"
        ),
        CheckConstraint("length(trim(contact)) > 0", name="ck_identity_account_contact_present"),
        CheckConstraint(
            "contact_kind = 'child' OR (manager_id IS NULL AND pending_manager_id IS NULL)",
            name="ck_identity_child_management_kind",
        ),
        CheckConstraint(
            "manager_id IS DISTINCT FROM id AND pending_manager_id IS DISTINCT FROM id "
            "AND (pending_manager_id IS NULL OR pending_manager_id IS DISTINCT FROM manager_id)",
            name="ck_identity_child_management_distinct",
        ),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True)
    contact_kind: Mapped[str] = mapped_column(String(5))
    contact: Mapped[str] = mapped_column(String(254))
    verified_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    password_hash: Mapped[str] = mapped_column(String(255))
    manager_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("identity_accounts.id", ondelete="SET NULL"), index=True
    )
    pending_manager_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("identity_accounts.id", ondelete="SET NULL"), index=True
    )
    role_assignments: Mapped[list[AccountRoleModel]] = relationship(
        lazy="selectin", cascade="all, delete-orphan"
    )
    display_name: Mapped[str | None] = mapped_column(String(120))
    timezone: Mapped[str | None] = mapped_column(String(80))


class RegistrationModel(Base):
    __tablename__ = "identity_registrations"
    __table_args__ = (
        CheckConstraint(
            "(role = 'teacher' AND invitation_id IS NULL) "
            "OR (role IN ('student', 'adult') AND invitation_id IS NOT NULL)",
            name="ck_identity_registration_purpose",
        ),
        CheckConstraint(
            "(NOT password_reset AND reset_account_id IS NULL) "
            "OR (password_reset AND role = 'teacher' AND invitation_id IS NULL)",
            name="ck_identity_registration_password_reset",
        ),
        CheckConstraint(
            "contact_kind IN ('email', 'phone')", name="ck_identity_registration_contact_kind"
        ),
        CheckConstraint(
            "length(trim(contact)) > 0", name="ck_identity_registration_contact_present"
        ),
        CheckConstraint(
            "remaining_attempts >= 0", name="ck_identity_registration_remaining_attempts"
        ),
        CheckConstraint(
            "delivery_attempts >= 0", name="ck_identity_registration_delivery_attempts"
        ),
        CheckConstraint("expires_at > sent_at", name="ck_identity_registration_expiry"),
    )
    contact_kind: Mapped[str] = mapped_column(String(5), primary_key=True)
    contact: Mapped[str] = mapped_column(String(254), primary_key=True)
    password_reset: Mapped[bool] = mapped_column(Boolean, primary_key=True, server_default=false())
    reset_account_id: Mapped[UUID | None] = mapped_column()
    id: Mapped[UUID] = mapped_column(unique=True)
    role: Mapped[str] = mapped_column(String(10), server_default="teacher")
    invitation_id: Mapped[UUID | None] = mapped_column()
    code_digest: Mapped[str] = mapped_column(String(64))
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    remaining_attempts: Mapped[int] = mapped_column(Integer)
    delivery_due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    delivery_attempts: Mapped[int] = mapped_column(Integer, server_default="0")


class LoginSessionModel(Base):
    __tablename__ = "identity_sessions"
    token_digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    account_id: Mapped[UUID] = mapped_column(
        ForeignKey("identity_accounts.id", ondelete="CASCADE"), index=True
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class RateWindowModel(Base):
    __tablename__ = "identity_rate_windows"
    __table_args__ = (CheckConstraint("attempts > 0", name="ck_identity_rate_window_attempts"),)
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    reset_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    attempts: Mapped[int] = mapped_column(Integer)
