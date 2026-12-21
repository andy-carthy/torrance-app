"""Add TSR (Tailored Shareholder Report) to sidewinder.documents.document_type constraint.

Revision ID: 0003_add_tsr_document_type
Revises: 0002_onboarding_and_sidewinder
Create Date: 2026-12-21 18:55:00.000000
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0003_add_tsr_document_type"
down_revision: str | None = "0002_onboarding_and_sidewinder"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint(
        "ck_documents_document_type_valid",
        "documents",
        schema="sidewinder",
        type_="check",
    )
    op.create_check_constraint(
        "ck_documents_document_type_valid",
        "documents",
        "document_type IN ('SHAREHOLDER_REPORT', 'TSR', 'PROSPECTUS', 'FINANCIAL_STATEMENTS')",
        schema="sidewinder",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_documents_document_type_valid",
        "documents",
        schema="sidewinder",
        type_="check",
    )
    op.create_check_constraint(
        "ck_documents_document_type_valid",
        "documents",
        "document_type IN ('SHAREHOLDER_REPORT', 'PROSPECTUS', 'FINANCIAL_STATEMENTS')",
        schema="sidewinder",
    )
