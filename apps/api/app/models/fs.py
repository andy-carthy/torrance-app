from decimal import Decimal
from enum import StrEnum
from typing import Any
from uuid import UUID

from sqlalchemy import CheckConstraint, ForeignKey, Integer, Numeric, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TenantScopedMixin, TimestampMixin


class StatementType(StrEnum):
    SOA = "SOA"
    SOO = "SOO"
    SCNA = "SCNA"
    FINANCIAL_HIGHLIGHTS = "FINANCIAL_HIGHLIGHTS"
    SOI = "SOI"
    FEE_TABLE = "FEE_TABLE"
    EXPENSE_EXAMPLE = "EXPENSE_EXAMPLE"
    PERFORMANCE_TABLE = "PERFORMANCE_TABLE"
    OTHER = "OTHER"


class StatementSourceType(StrEnum):
    SEC_IMPORT = "sec_import"
    CORE_FS = "core_fs"
    EXCEL_BINDING = "excel_binding"


class StatementRowType(StrEnum):
    SECTION_HEADER = "section_header"
    LINE_ITEM = "line_item"
    SUBTOTAL = "subtotal"
    TOTAL = "total"


class Statement(Base, TenantScopedMixin, TimestampMixin):
    """Canonical Financial Statement or Prospectus Schedule (fs schema)."""

    __tablename__ = "statements"
    __table_args__ = (
        CheckConstraint(
            "source_type IN ('sec_import', 'core_fs', 'excel_binding')",
            name="source_type_valid",
        ),
        {"schema": "fs"},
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
        index=True,
    )
    sec_filing_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("raw.sec_filings.id", ondelete="SET NULL"),
        nullable=True,
    )
    statement_type: Mapped[str] = mapped_column(String(48), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    subtitle: Mapped[str | None] = mapped_column(String(255), nullable=True)
    source_type: Mapped[str] = mapped_column(
        String(32), nullable=False, default=StatementSourceType.SEC_IMPORT.value
    )
    columns_json: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    display_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class StatementLine(Base, TenantScopedMixin, TimestampMixin):
    """Individual line item inside a canonical statement or schedule (fs schema)."""

    __tablename__ = "statement_lines"
    __table_args__ = (
        CheckConstraint(
            "row_type IN ('section_header', 'line_item', 'subtotal', 'total')",
            name="row_type_valid",
        ),
        {"schema": "fs"},
    )

    statement_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("fs.statements.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    row_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    row_type: Mapped[str] = mapped_column(
        String(32), nullable=False, default=StatementRowType.LINE_ITEM.value
    )
    indent_level: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    label: Mapped[str] = mapped_column(String(500), nullable=False)
    primary_amount: Mapped[Decimal | None] = mapped_column(Numeric(20, 4), nullable=True)
    values_json: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    source_lineage_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
