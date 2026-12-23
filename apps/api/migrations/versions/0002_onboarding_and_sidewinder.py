"""Add SEC onboarding (raw.sec_filings, fs.statements/lines) and sidewinder publishing schema

Revision ID: 0002_onboarding_and_sidewinder
Revises: 0001_initial_foundation
Create Date: 2026-12-21
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002_onboarding_and_sidewinder"
down_revision: str | Sequence[str] | None = "0001_initial_foundation"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NEW_RLS_TABLES = (
    ("raw", "sec_filings"),
    ("fs", "statements"),
    ("fs", "statement_lines"),
    ("sidewinder", "style_libraries"),
    ("sidewinder", "notes"),
    ("sidewinder", "documents"),
)


def upgrade() -> None:
    op.execute('CREATE SCHEMA IF NOT EXISTS "sidewinder"')

    # raw.sec_filings
    op.create_table(
        "sec_filings",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("fund_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("cik", sa.String(length=16), nullable=False),
        sa.Column("entity_name", sa.String(length=255), nullable=False),
        sa.Column("accession_number", sa.String(length=40), nullable=False),
        sa.Column("form_type", sa.String(length=32), nullable=False),
        sa.Column("filing_category", sa.String(length=32), nullable=False),
        sa.Column("filing_date", sa.Date(), nullable=True),
        sa.Column("report_date", sa.Date(), nullable=True),
        sa.Column("primary_document", sa.String(length=255), nullable=False),
        sa.Column("source_url", sa.String(length=1024), nullable=False),
        sa.Column("storage_key", sa.String(length=512), nullable=False),
        sa.Column("raw_size_bytes", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["ref.tenants.id"],
            name="fk_sec_filings_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["fund_id"],
            ["ref.funds.id"],
            name="fk_sec_filings_fund_id_funds",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("tenant_id", "accession_number", name="uq_sec_filings_tenant_acc"),
        sa.CheckConstraint(
            "filing_category IN ('N_CSR', 'PROSPECTUS')",
            name="ck_sec_filings_filing_category_valid",
        ),
        schema="raw",
    )
    op.create_index("ix_raw_sec_filings_tenant_id", "sec_filings", ["tenant_id"], schema="raw")
    op.create_index("ix_raw_sec_filings_cik", "sec_filings", ["cik"], schema="raw")
    op.create_index("ix_raw_sec_filings_fund_id", "sec_filings", ["fund_id"], schema="raw")

    # fs.statements
    op.create_table(
        "statements",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("fund_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("period_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("sec_filing_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("statement_type", sa.String(length=48), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("subtitle", sa.String(length=255), nullable=True),
        sa.Column("source_type", sa.String(length=32), nullable=False, server_default="sec_import"),
        sa.Column("columns_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("display_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["ref.tenants.id"],
            name="fk_statements_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["fund_id"],
            ["ref.funds.id"],
            name="fk_statements_fund_id_funds",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["period_id"],
            ["ref.reporting_periods.id"],
            name="fk_statements_period_id_periods",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["sec_filing_id"],
            ["raw.sec_filings.id"],
            name="fk_statements_sec_filing_id_sec_filings",
            ondelete="SET NULL",
        ),
        sa.CheckConstraint(
            "source_type IN ('sec_import', 'core_fs', 'excel_binding')",
            name="ck_statements_source_type_valid",
        ),
        schema="fs",
    )
    op.create_index("ix_fs_statements_tenant_id", "statements", ["tenant_id"], schema="fs")
    op.create_index("ix_fs_statements_fund_id", "statements", ["fund_id"], schema="fs")

    # fs.statement_lines
    op.create_table(
        "statement_lines",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("statement_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("row_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("row_type", sa.String(length=32), nullable=False, server_default="line_item"),
        sa.Column("indent_level", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("label", sa.String(length=500), nullable=False),
        sa.Column("primary_amount", sa.Numeric(precision=20, scale=4), nullable=True),
        sa.Column("values_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("source_lineage_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["ref.tenants.id"],
            name="fk_statement_lines_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["statement_id"],
            ["fs.statements.id"],
            name="fk_statement_lines_statement_id_statements",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "row_type IN ('section_header', 'line_item', 'subtotal', 'total')",
            name="ck_statement_lines_row_type_valid",
        ),
        schema="fs",
    )
    op.create_index(
        "ix_fs_statement_lines_tenant_id", "statement_lines", ["tenant_id"], schema="fs"
    )
    op.create_index(
        "ix_fs_statement_lines_statement_id", "statement_lines", ["statement_id"], schema="fs"
    )

    # sidewinder.style_libraries
    op.create_table(
        "style_libraries",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("is_default", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("tokens_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("source_sec_filing_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["ref.tenants.id"],
            name="fk_style_libraries_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["source_sec_filing_id"],
            ["raw.sec_filings.id"],
            name="fk_style_libraries_sec_filing_id",
            ondelete="SET NULL",
        ),
        schema="sidewinder",
    )
    op.create_index(
        "ix_sidewinder_style_libraries_tenant_id",
        "style_libraries",
        ["tenant_id"],
        schema="sidewinder",
    )

    # sidewinder.notes
    op.create_table(
        "notes",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("fund_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("sec_filing_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("note_key", sa.String(length=80), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("category", sa.String(length=120), nullable=False, server_default="Disclosures"),
        sa.Column("display_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("body_template", sa.Text(), nullable=False),
        sa.Column(
            "detected_monikers_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["ref.tenants.id"],
            name="fk_notes_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["fund_id"],
            ["ref.funds.id"],
            name="fk_notes_fund_id_funds",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["sec_filing_id"],
            ["raw.sec_filings.id"],
            name="fk_notes_sec_filing_id",
            ondelete="SET NULL",
        ),
        schema="sidewinder",
    )
    op.create_index("ix_sidewinder_notes_tenant_id", "notes", ["tenant_id"], schema="sidewinder")
    op.create_index("ix_sidewinder_notes_fund_id", "notes", ["fund_id"], schema="sidewinder")

    # sidewinder.documents
    op.create_table(
        "documents",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("fund_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("period_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("style_library_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("sec_filing_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column(
            "document_type",
            sa.String(length=48),
            nullable=False,
            server_default="SHAREHOLDER_REPORT",
        ),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="DRAFT"),
        sa.Column("moniker_values_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("ir_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["ref.tenants.id"],
            name="fk_documents_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["fund_id"],
            ["ref.funds.id"],
            name="fk_documents_fund_id_funds",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["period_id"],
            ["ref.reporting_periods.id"],
            name="fk_documents_period_id_periods",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["style_library_id"],
            ["sidewinder.style_libraries.id"],
            name="fk_documents_style_library_id",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["sec_filing_id"],
            ["raw.sec_filings.id"],
            name="fk_documents_sec_filing_id",
            ondelete="SET NULL",
        ),
        sa.CheckConstraint(
            "document_type IN ('SHAREHOLDER_REPORT', 'PROSPECTUS', 'FINANCIAL_STATEMENTS')",
            name="ck_documents_document_type_valid",
        ),
        sa.CheckConstraint(
            "status IN ('DRAFT', 'IN_REVIEW', 'APPROVED', 'PUBLISHED')",
            name="ck_documents_status_valid",
        ),
        schema="sidewinder",
    )
    op.create_index(
        "ix_sidewinder_documents_tenant_id", "documents", ["tenant_id"], schema="sidewinder"
    )
    op.create_index(
        "ix_sidewinder_documents_fund_id", "documents", ["fund_id"], schema="sidewinder"
    )

    # Enable & force PostgreSQL RLS on every new tenant-scoped table.
    for schema, table in NEW_RLS_TABLES:
        op.execute(f'ALTER TABLE "{schema}"."{table}" ENABLE ROW LEVEL SECURITY')
        op.execute(f'ALTER TABLE "{schema}"."{table}" FORCE ROW LEVEL SECURITY')
        op.execute(
            f"""
            CREATE POLICY tenant_isolation ON "{schema}"."{table}"
            USING (
                current_setting('app.bypass_rls', true) = 'on'
                OR tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
            )
            WITH CHECK (
                current_setting('app.bypass_rls', true) = 'on'
                OR tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
            )
            """
        )

    # Grant least-privilege runtime access to torrance_app role.
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'torrance_app') THEN
                GRANT USAGE ON SCHEMA sidewinder TO torrance_app;
                GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA raw TO torrance_app;
                GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA fs TO torrance_app;
                GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA sidewinder TO torrance_app;
                ALTER DEFAULT PRIVILEGES IN SCHEMA sidewinder
                    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO torrance_app;
            END IF;
        END
        $$
        """
    )


def downgrade() -> None:
    for schema, table in reversed(NEW_RLS_TABLES):
        op.execute(f'DROP POLICY IF EXISTS tenant_isolation ON "{schema}"."{table}"')

    op.drop_table("documents", schema="sidewinder")
    op.drop_table("notes", schema="sidewinder")
    op.drop_table("style_libraries", schema="sidewinder")
    op.drop_table("statement_lines", schema="fs")
    op.drop_table("statements", schema="fs")
    op.drop_table("sec_filings", schema="raw")
    op.execute('DROP SCHEMA IF EXISTS "sidewinder" CASCADE')
