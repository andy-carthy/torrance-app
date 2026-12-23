from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from uuid import UUID, uuid4

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Numeric,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TenantScopedMixin, TimestampMixin


class UserRole(StrEnum):
    ADMIN = "admin"
    CONTROLLER = "controller"
    PREPARER = "preparer"
    AUDITOR = "auditor"
    CLIENT = "client"


class PricingTier(StrEnum):
    BASIC = "basic"
    PLUS = "plus"
    PREMIER = "premier"


class FundLifecycleStatus(StrEnum):
    PENDING = "PENDING"
    CONFIGURING = "CONFIGURING"
    RECONCILING = "RECONCILING"
    LIVE = "LIVE"
    SUSPENDED = "SUSPENDED"
    OFFBOARDING = "OFFBOARDING"


class PublishingMode(StrEnum):
    FULL = "FULL"
    SIDEWINDER_STANDALONE = "SIDEWINDER_STANDALONE"
    HYBRID = "HYBRID"


class PeriodStatus(StrEnum):
    OPEN = "OPEN"
    IN_REVIEW = "IN_REVIEW"
    LOCKED = "LOCKED"
    RESTATED = "RESTATED"


class Tenant(Base, TimestampMixin):
    __tablename__ = "tenants"
    __table_args__ = (
        CheckConstraint("tier IN ('basic', 'plus', 'premier')", name="tier_valid"),
        {"schema": "ref"},
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    slug: Mapped[str] = mapped_column(String(100), nullable=False, unique=True, index=True)
    tier: Mapped[str] = mapped_column(String(32), nullable=False, default=PricingTier.PLUS.value)


class User(Base, TenantScopedMixin, TimestampMixin):
    __tablename__ = "users"
    __table_args__ = (
        UniqueConstraint("tenant_id", "email", name="uq_users_tenant_email"),
        CheckConstraint(
            "role IN ('admin', 'controller', 'preparer', 'auditor', 'client')",
            name="role_valid",
        ),
        {"schema": "ref"},
    )

    email: Mapped[str] = mapped_column(String(320), nullable=False, index=True)
    full_name: Mapped[str] = mapped_column(String(200), nullable=False)
    role: Mapped[str] = mapped_column(String(32), nullable=False, default=UserRole.PREPARER.value)
    password_hash: Mapped[str] = mapped_column(String(512), nullable=False)
    mfa_secret: Mapped[str | None] = mapped_column(String(64), nullable=True)
    mfa_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    # Empty/null = unrestricted tenant access (admin/controller); non-empty = strict client/fund-group isolation.
    allowed_fund_group_ids_json: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list
    )


class Fund(Base, TenantScopedMixin, TimestampMixin):
    __tablename__ = "funds"
    __table_args__ = (
        UniqueConstraint("tenant_id", "fund_code", name="uq_funds_tenant_code"),
        CheckConstraint(
            "lifecycle_status IN "
            "('PENDING', 'CONFIGURING', 'RECONCILING', 'LIVE', 'SUSPENDED', 'OFFBOARDING')",
            name="lifecycle_status_valid",
        ),
        CheckConstraint(
            "publishing_mode IN ('FULL', 'SIDEWINDER_STANDALONE', 'HYBRID')",
            name="publishing_mode_valid",
        ),
        {"schema": "ref"},
    )

    fund_code: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    client_name: Mapped[str] = mapped_column(String(255), nullable=False)
    series: Mapped[str | None] = mapped_column(String(120), nullable=True)
    fund_type: Mapped[str] = mapped_column(String(80), nullable=False)
    lifecycle_status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default=FundLifecycleStatus.PENDING.value,
    )
    publishing_mode: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default=PublishingMode.FULL.value,
    )
    base_currency: Mapped[str] = mapped_column(String(3), nullable=False, default="USD")
    net_assets: Mapped[Decimal] = mapped_column(
        Numeric(20, 4),
        nullable=False,
        default=Decimal("0.0000"),
    )
    fund_group_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("ref.fund_groups.id", ondelete="SET NULL", use_alter=True),
        nullable=True,
        index=True,
    )
    template_override_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("fs.report_templates.id", ondelete="SET NULL", use_alter=True),
        nullable=True,
    )


class ReportingPeriod(Base, TenantScopedMixin, TimestampMixin):
    __tablename__ = "reporting_periods"
    __table_args__ = (
        UniqueConstraint("tenant_id", "fund_id", "period_end", name="uq_period_fund_end"),
        CheckConstraint(
            "status IN ('OPEN', 'IN_REVIEW', 'LOCKED', 'RESTATED')",
            name="status_valid",
        ),
        {"schema": "ref"},
    )

    fund_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("ref.funds.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    period_label: Mapped[str] = mapped_column(String(64), nullable=False)
    period_start: Mapped[date] = mapped_column(Date, nullable=False)
    period_end: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default=PeriodStatus.OPEN.value,
    )
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    locked_by: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("ref.users.id", ondelete="RESTRICT"),
        nullable=True,
    )
