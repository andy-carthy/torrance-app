from datetime import date
from enum import StrEnum
from uuid import UUID

from sqlalchemy import CheckConstraint, Date, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TenantScopedMixin, TimestampMixin


class SecFilingCategory(StrEnum):
    N_CSR = "N_CSR"
    PROSPECTUS = "PROSPECTUS"


class SecFiling(Base, TenantScopedMixin, TimestampMixin):
    """Immutable raw SEC EDGAR filing archive record (raw schema)."""

    __tablename__ = "sec_filings"
    __table_args__ = (
        UniqueConstraint("tenant_id", "accession_number", name="uq_sec_filings_tenant_acc"),
        CheckConstraint(
            "filing_category IN ('N_CSR', 'PROSPECTUS')",
            name="filing_category_valid",
        ),
        {"schema": "raw"},
    )

    fund_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("ref.funds.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    cik: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    entity_name: Mapped[str] = mapped_column(String(255), nullable=False)
    accession_number: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    form_type: Mapped[str] = mapped_column(String(32), nullable=False)
    filing_category: Mapped[str] = mapped_column(String(32), nullable=False)
    filing_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    report_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    primary_document: Mapped[str] = mapped_column(String(255), nullable=False)
    source_url: Mapped[str] = mapped_column(String(1024), nullable=False)
    storage_key: Mapped[str] = mapped_column(String(512), nullable=False)
    raw_size_bytes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
