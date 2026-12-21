from enum import StrEnum
from typing import Any
from uuid import UUID

from sqlalchemy import Boolean, CheckConstraint, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TenantScopedMixin, TimestampMixin


class SidewinderDocumentType(StrEnum):
    SHAREHOLDER_REPORT = "SHAREHOLDER_REPORT"
    TSR = "TSR"
    PROSPECTUS = "PROSPECTUS"
    FINANCIAL_STATEMENTS = "FINANCIAL_STATEMENTS"


class SidewinderDocumentStatus(StrEnum):
    DRAFT = "DRAFT"
    IN_REVIEW = "IN_REVIEW"
    APPROVED = "APPROVED"
    PUBLISHED = "PUBLISHED"


class StyleLibrary(Base, TenantScopedMixin, TimestampMixin):
    """Shared visual styling tokens driving Typst and all Sidewinder outputs."""

    __tablename__ = "style_libraries"
    __table_args__ = ({"schema": "sidewinder"},)

    name: Mapped[str] = mapped_column(String(200), nullable=False)
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    tokens_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    source_sec_filing_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("raw.sec_filings.id", ondelete="SET NULL"),
        nullable=True,
    )


class SidewinderNote(Base, TenantScopedMixin, TimestampMixin):
    """Notes Library / Prospectus narrative section with {{VAR_KEY}} dynamic monikers."""

    __tablename__ = "notes"
    __table_args__ = ({"schema": "sidewinder"},)

    fund_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("ref.funds.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    sec_filing_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("raw.sec_filings.id", ondelete="SET NULL"),
        nullable=True,
    )
    note_key: Mapped[str] = mapped_column(String(80), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    category: Mapped[str] = mapped_column(String(120), nullable=False, default="Disclosures")
    display_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    body_template: Mapped[str] = mapped_column(Text, nullable=False)
    detected_monikers_json: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)


class SidewinderDocument(Base, TenantScopedMixin, TimestampMixin):
    """Canonical Document IR binding template, style library, statements, notes, and monikers."""

    __tablename__ = "documents"
    __table_args__ = (
        CheckConstraint(
            "document_type IN ('SHAREHOLDER_REPORT', 'TSR', 'PROSPECTUS', 'FINANCIAL_STATEMENTS')",
            name="document_type_valid",
        ),
        CheckConstraint(
            "status IN ('DRAFT', 'IN_REVIEW', 'APPROVED', 'PUBLISHED')",
            name="status_valid",
        ),
        {"schema": "sidewinder"},
    )

    fund_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("ref.funds.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    period_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("ref.reporting_periods.id", ondelete="RESTRICT"),
        nullable=True,
    )
    style_library_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("sidewinder.style_libraries.id", ondelete="RESTRICT"),
        nullable=False,
    )
    sec_filing_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("raw.sec_filings.id", ondelete="SET NULL"),
        nullable=True,
    )
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    document_type: Mapped[str] = mapped_column(
        String(48), nullable=False, default=SidewinderDocumentType.SHAREHOLDER_REPORT.value
    )
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default=SidewinderDocumentStatus.DRAFT.value
    )
    moniker_values_json: Mapped[dict[str, str]] = mapped_column(JSONB, nullable=False, default=dict)
    ir_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
