"""Fever House Slice 2 models: Multi-tier Templates, Client/Fund-Group Segregation,
Raw Trial Balance / Holdings Ingestion, and Derived Workpapers & Cross-Checks.
"""

from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any
from uuid import UUID

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TenantScopedMixin, TimestampMixin


class TemplateScopeLevel(StrEnum):
    SYSTEM = "SYSTEM"
    CLIENT_GROUP = "CLIENT_GROUP"
    FUND_OVERRIDE = "FUND_OVERRIDE"


class FeedType(StrEnum):
    TRIAL_BALANCE = "TRIAL_BALANCE"
    HOLDINGS = "HOLDINGS"


class BatchStatus(StrEnum):
    INGESTED = "INGESTED"
    MAPPED = "MAPPED"
    ERROR = "ERROR"


class CrossCheckStatus(StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"
    WARN = "WARN"


class FundGroup(Base, TenantScopedMixin, TimestampMixin):
    """Client / Fund Group isolation boundary (ref schema).

    Segregates client-specific templates, styling, raw feeds, and user access
    within a fund administrator tenant.
    """

    __tablename__ = "fund_groups"
    __table_args__ = (
        UniqueConstraint("tenant_id", "group_code", name="uq_fund_groups_tenant_code"),
        {"schema": "ref"},
    )

    group_code: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    client_name: Mapped[str] = mapped_column(String(255), nullable=False)
    group_name: Mapped[str] = mapped_column(String(255), nullable=False)
    regime: Mapped[str] = mapped_column(String(64), nullable=False, default="US_1940_ACT")
    accounting_standard: Mapped[str] = mapped_column(
        String(64), nullable=False, default="US_GAAP_ASC946"
    )
    isolation_namespace: Mapped[str] = mapped_column(String(120), nullable=False)
    default_template_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("fs.report_templates.id", ondelete="SET NULL", use_alter=True),
        nullable=True,
    )
    default_style_library_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("sidewinder.style_libraries.id", ondelete="SET NULL"),
        nullable=True,
    )
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)


class ReportTemplate(Base, TenantScopedMixin, TimestampMixin):
    """Multi-tier STP Reporting Template (fs schema).

    Supports strict hierarchical inheritance:
      SYSTEM (Global) -> CLIENT_GROUP (Segregated per Client/Group) -> FUND_OVERRIDE
    """

    __tablename__ = "report_templates"
    __table_args__ = (
        CheckConstraint(
            "scope_level IN ('SYSTEM', 'CLIENT_GROUP', 'FUND_OVERRIDE')",
            name="scope_level_valid",
        ),
        UniqueConstraint("tenant_id", "code", name="uq_report_templates_tenant_code"),
        {"schema": "fs"},
    )

    code: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    scope_level: Mapped[str] = mapped_column(
        String(32), nullable=False, default=TemplateScopeLevel.SYSTEM.value
    )
    regime: Mapped[str] = mapped_column(String(64), nullable=False, default="US_1940_ACT")
    parent_template_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("fs.report_templates.id", ondelete="SET NULL"),
        nullable=True,
    )
    fund_group_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("ref.fund_groups.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    fund_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("ref.funds.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    formatting_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    mapping_rules_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list
    )
    workpaper_rules_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list
    )
    style_overrides_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict
    )


class IngestionBatch(Base, TenantScopedMixin, TimestampMixin):
    """Immutable metadata header for every raw Trial Balance or Holdings feed (raw schema)."""

    __tablename__ = "ingestion_batches"
    __table_args__ = (
        CheckConstraint(
            "feed_type IN ('TRIAL_BALANCE', 'HOLDINGS')",
            name="feed_type_valid",
        ),
        CheckConstraint(
            "status IN ('INGESTED', 'MAPPED', 'ERROR')",
            name="batch_status_valid",
        ),
        {"schema": "raw"},
    )

    fund_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("ref.funds.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    period_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("ref.reporting_periods.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    fund_group_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("ref.fund_groups.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    feed_type: Mapped[str] = mapped_column(String(32), nullable=False)
    source_system: Mapped[str] = mapped_column(String(120), nullable=False, default="Manual Upload")
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    row_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default=BatchStatus.INGESTED.value
    )
    checksum_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    ingested_by: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("ref.users.id", ondelete="SET NULL"),
        nullable=True,
    )
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)


class TrialBalanceEntry(Base, TenantScopedMixin, TimestampMixin):
    """Immutable raw Trial Balance GL row (raw schema). Exact NUMERIC(20,4) arithmetic."""

    __tablename__ = "trial_balance_entries"
    __table_args__ = ({"schema": "raw"},)

    batch_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("raw.ingestion_batches.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    fund_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("ref.funds.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    period_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("ref.reporting_periods.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    account_code: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    account_name: Mapped[str] = mapped_column(String(255), nullable=False)
    account_category: Mapped[str] = mapped_column(String(80), nullable=False, default="Other")
    account_subcategory: Mapped[str | None] = mapped_column(String(120), nullable=True)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="USD")
    debit: Mapped[Decimal] = mapped_column(Numeric(20, 4), nullable=False, default=Decimal("0"))
    credit: Mapped[Decimal] = mapped_column(Numeric(20, 4), nullable=False, default=Decimal("0"))
    ending_balance: Mapped[Decimal] = mapped_column(
        Numeric(20, 4), nullable=False, default=Decimal("0")
    )
    prior_balance: Mapped[Decimal | None] = mapped_column(Numeric(20, 4), nullable=True)
    share_class: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_system: Mapped[str] = mapped_column(String(80), nullable=False, default="Geneva GL")
    raw_payload_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)


class HoldingsEntry(Base, TenantScopedMixin, TimestampMixin):
    """Immutable raw portfolio position / Schedule of Investments row (raw schema)."""

    __tablename__ = "holdings_entries"
    __table_args__ = ({"schema": "raw"},)

    batch_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("raw.ingestion_batches.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    fund_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("ref.funds.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    period_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("ref.reporting_periods.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    security_id: Mapped[str] = mapped_column(String(64), nullable=False)
    ticker: Mapped[str | None] = mapped_column(String(32), nullable=True)
    security_name: Mapped[str] = mapped_column(String(255), nullable=False)
    asset_class: Mapped[str] = mapped_column(String(120), nullable=False)
    sector: Mapped[str] = mapped_column(String(120), nullable=False, default="Diversified")
    country: Mapped[str] = mapped_column(String(64), nullable=False, default="United States")
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="USD")
    fair_value_level: Mapped[str] = mapped_column(String(16), nullable=False, default="Level 1")
    quantity: Mapped[Decimal] = mapped_column(Numeric(20, 6), nullable=False, default=Decimal("0"))
    cost_basis: Mapped[Decimal] = mapped_column(
        Numeric(20, 4), nullable=False, default=Decimal("0")
    )
    market_value: Mapped[Decimal] = mapped_column(
        Numeric(20, 4), nullable=False, default=Decimal("0")
    )
    coupon_rate: Mapped[Decimal | None] = mapped_column(Numeric(10, 6), nullable=True)
    maturity_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    is_restricted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    raw_payload_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)


class WorkpaperResult(Base, TenantScopedMixin, TimestampMixin):
    """Materialized workpaper calculation binding directly to Sidewinder {{VAR_KEY}} monikers."""

    __tablename__ = "workpaper_results"
    __table_args__ = ({"schema": "derived"},)

    fund_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("ref.funds.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    period_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("ref.reporting_periods.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    template_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("fs.report_templates.id", ondelete="SET NULL"),
        nullable=True,
    )
    workpaper_key: Mapped[str] = mapped_column(String(80), nullable=False)
    var_key: Mapped[str] = mapped_column(String(80), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    category: Mapped[str] = mapped_column(String(100), nullable=False, default="Ratios & Fees")
    formula: Mapped[str] = mapped_column(Text, nullable=False)
    computed_value: Mapped[Decimal] = mapped_column(
        Numeric(24, 8), nullable=False, default=Decimal("0")
    )
    override_value: Mapped[Decimal | None] = mapped_column(Numeric(24, 8), nullable=True)
    effective_value: Mapped[Decimal] = mapped_column(
        Numeric(24, 8), nullable=False, default=Decimal("0")
    )
    formatted_value: Mapped[str] = mapped_column(String(120), nullable=False)
    unit: Mapped[str] = mapped_column(String(32), nullable=False, default="currency")
    is_overridden: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    override_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    lineage_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class CrossCheckResult(Base, TenantScopedMixin, TimestampMixin):
    """Automated institutional tie-out check computed on every STP run (derived schema)."""

    __tablename__ = "cross_check_results"
    __table_args__ = (
        CheckConstraint(
            "status IN ('PASS', 'FAIL', 'WARN')",
            name="cross_check_status_valid",
        ),
        {"schema": "derived"},
    )

    fund_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("ref.funds.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    period_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("ref.reporting_periods.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    rule_code: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    category: Mapped[str] = mapped_column(String(80), nullable=False)
    lhs_label: Mapped[str] = mapped_column(String(160), nullable=False)
    lhs_value: Mapped[Decimal] = mapped_column(Numeric(20, 4), nullable=False, default=Decimal("0"))
    rhs_label: Mapped[str] = mapped_column(String(160), nullable=False)
    rhs_value: Mapped[Decimal] = mapped_column(Numeric(20, 4), nullable=False, default=Decimal("0"))
    variance: Mapped[Decimal] = mapped_column(Numeric(20, 4), nullable=False, default=Decimal("0"))
    tolerance: Mapped[Decimal] = mapped_column(Numeric(20, 4), nullable=False, default=Decimal("0"))
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=CrossCheckStatus.PASS.value
    )
    details_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
