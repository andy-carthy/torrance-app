"""Add Slice 2 STP tables: fund_groups, report_templates, raw TB/holdings, derived workpapers & cross-checks

Revision ID: 0004_stp_templates_and_data_flow
Revises: 0003_add_tsr_document_type
Create Date: 2026-12-22
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004_stp_templates_and_data_flow"
down_revision: str | Sequence[str] | None = "0003_add_tsr_document_type"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NEW_RLS_TABLES = (
    ("ref", "fund_groups"),
    ("fs", "report_templates"),
    ("raw", "ingestion_batches"),
    ("raw", "trial_balance_entries"),
    ("raw", "holdings_entries"),
    ("derived", "workpaper_results"),
    ("derived", "cross_check_results"),
)


def upgrade() -> None:
    # 1. ref.fund_groups (Client / Fund Group isolation boundary)
    op.create_table(
        "fund_groups",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("group_code", sa.String(length=64), nullable=False),
        sa.Column("client_name", sa.String(length=255), nullable=False),
        sa.Column("group_name", sa.String(length=255), nullable=False),
        sa.Column("regime", sa.String(length=64), nullable=False, server_default="US_1940_ACT"),
        sa.Column(
            "accounting_standard",
            sa.String(length=64),
            nullable=False,
            server_default="US_GAAP_ASC946",
        ),
        sa.Column("isolation_namespace", sa.String(length=120), nullable=False),
        sa.Column("default_template_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("default_style_library_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "metadata_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["ref.tenants.id"],
            name="fk_fund_groups_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["default_style_library_id"],
            ["sidewinder.style_libraries.id"],
            name="fk_fund_groups_default_style_library_id",
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint("tenant_id", "group_code", name="uq_fund_groups_tenant_code"),
        schema="ref",
    )
    op.create_index("ix_ref_fund_groups_tenant_id", "fund_groups", ["tenant_id"], schema="ref")
    op.create_index("ix_ref_fund_groups_group_code", "fund_groups", ["group_code"], schema="ref")

    # 2. fs.report_templates (Multi-tier SYSTEM -> CLIENT_GROUP -> FUND_OVERRIDE)
    op.create_table(
        "report_templates",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("code", sa.String(length=80), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("scope_level", sa.String(length=32), nullable=False, server_default="SYSTEM"),
        sa.Column("regime", sa.String(length=64), nullable=False, server_default="US_1940_ACT"),
        sa.Column("parent_template_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("fund_group_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("fund_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column(
            "formatting_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "mapping_rules_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column(
            "workpaper_rules_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column(
            "style_overrides_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["ref.tenants.id"],
            name="fk_report_templates_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["parent_template_id"],
            ["fs.report_templates.id"],
            name="fk_report_templates_parent_template_id",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["fund_group_id"],
            ["ref.fund_groups.id"],
            name="fk_report_templates_fund_group_id",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["fund_id"],
            ["ref.funds.id"],
            name="fk_report_templates_fund_id",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "scope_level IN ('SYSTEM', 'CLIENT_GROUP', 'FUND_OVERRIDE')",
            name="ck_report_templates_scope_level_valid",
        ),
        sa.UniqueConstraint("tenant_id", "code", name="uq_report_templates_tenant_code"),
        schema="fs",
    )
    op.create_index(
        "ix_fs_report_templates_tenant_id", "report_templates", ["tenant_id"], schema="fs"
    )
    op.create_index(
        "ix_fs_report_templates_fund_group_id", "report_templates", ["fund_group_id"], schema="fs"
    )
    op.create_index("ix_fs_report_templates_fund_id", "report_templates", ["fund_id"], schema="fs")

    # Add deferred FK from ref.fund_groups.default_template_id -> fs.report_templates.id
    op.create_foreign_key(
        "fk_fund_groups_default_template_id",
        "fund_groups",
        "report_templates",
        ["default_template_id"],
        ["id"],
        source_schema="ref",
        referent_schema="fs",
        ondelete="SET NULL",
    )

    # 3. Extend ref.users and ref.funds for client/group segregation & template binding
    op.add_column(
        "users",
        sa.Column(
            "allowed_fund_group_ids_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        schema="ref",
    )
    op.add_column(
        "funds",
        sa.Column("fund_group_id", postgresql.UUID(as_uuid=True), nullable=True),
        schema="ref",
    )
    op.add_column(
        "funds",
        sa.Column("template_override_id", postgresql.UUID(as_uuid=True), nullable=True),
        schema="ref",
    )
    op.create_foreign_key(
        "fk_funds_fund_group_id",
        "funds",
        "fund_groups",
        ["fund_group_id"],
        ["id"],
        source_schema="ref",
        referent_schema="ref",
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_funds_template_override_id",
        "funds",
        "report_templates",
        ["template_override_id"],
        ["id"],
        source_schema="ref",
        referent_schema="fs",
        ondelete="SET NULL",
    )
    op.create_index("ix_ref_funds_fund_group_id", "funds", ["fund_group_id"], schema="ref")

    # 4. raw.ingestion_batches
    op.create_table(
        "ingestion_batches",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("fund_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("period_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("fund_group_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("feed_type", sa.String(length=32), nullable=False),
        sa.Column(
            "source_system", sa.String(length=120), nullable=False, server_default="Manual Upload"
        ),
        sa.Column("filename", sa.String(length=255), nullable=False),
        sa.Column("row_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="INGESTED"),
        sa.Column("checksum_sha256", sa.String(length=64), nullable=False),
        sa.Column("ingested_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "metadata_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["ref.tenants.id"],
            name="fk_ingestion_batches_tenant_id",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["fund_id"],
            ["ref.funds.id"],
            name="fk_ingestion_batches_fund_id",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["period_id"],
            ["ref.reporting_periods.id"],
            name="fk_ingestion_batches_period_id",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["fund_group_id"],
            ["ref.fund_groups.id"],
            name="fk_ingestion_batches_fund_group_id",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["ingested_by"],
            ["ref.users.id"],
            name="fk_ingestion_batches_ingested_by",
            ondelete="SET NULL",
        ),
        sa.CheckConstraint(
            "feed_type IN ('TRIAL_BALANCE', 'HOLDINGS')",
            name="ck_ingestion_batches_feed_type_valid",
        ),
        sa.CheckConstraint(
            "status IN ('INGESTED', 'MAPPED', 'ERROR')",
            name="ck_ingestion_batches_batch_status_valid",
        ),
        schema="raw",
    )
    op.create_index(
        "ix_raw_ingestion_batches_tenant_id", "ingestion_batches", ["tenant_id"], schema="raw"
    )
    op.create_index(
        "ix_raw_ingestion_batches_fund_id", "ingestion_batches", ["fund_id"], schema="raw"
    )

    # 5. raw.trial_balance_entries
    op.create_table(
        "trial_balance_entries",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("batch_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("fund_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("period_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("account_code", sa.String(length=64), nullable=False),
        sa.Column("account_name", sa.String(length=255), nullable=False),
        sa.Column("account_category", sa.String(length=80), nullable=False, server_default="Other"),
        sa.Column("account_subcategory", sa.String(length=120), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=False, server_default="USD"),
        sa.Column("debit", sa.Numeric(20, 4), nullable=False, server_default="0"),
        sa.Column("credit", sa.Numeric(20, 4), nullable=False, server_default="0"),
        sa.Column("ending_balance", sa.Numeric(20, 4), nullable=False, server_default="0"),
        sa.Column("prior_balance", sa.Numeric(20, 4), nullable=True),
        sa.Column("share_class", sa.String(length=64), nullable=True),
        sa.Column("source_system", sa.String(length=80), nullable=False, server_default="Geneva GL"),
        sa.Column(
            "raw_payload_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["ref.tenants.id"],
            name="fk_tb_entries_tenant_id",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["batch_id"],
            ["raw.ingestion_batches.id"],
            name="fk_tb_entries_batch_id",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["fund_id"],
            ["ref.funds.id"],
            name="fk_tb_entries_fund_id",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["period_id"],
            ["ref.reporting_periods.id"],
            name="fk_tb_entries_period_id",
            ondelete="SET NULL",
        ),
        schema="raw",
    )
    op.create_index(
        "ix_raw_tb_entries_tenant_id", "trial_balance_entries", ["tenant_id"], schema="raw"
    )
    op.create_index("ix_raw_tb_entries_fund_id", "trial_balance_entries", ["fund_id"], schema="raw")
    op.create_index(
        "ix_raw_tb_entries_batch_id", "trial_balance_entries", ["batch_id"], schema="raw"
    )

    # 6. raw.holdings_entries
    op.create_table(
        "holdings_entries",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("batch_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("fund_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("period_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("security_id", sa.String(length=64), nullable=False),
        sa.Column("ticker", sa.String(length=32), nullable=True),
        sa.Column("security_name", sa.String(length=255), nullable=False),
        sa.Column("asset_class", sa.String(length=120), nullable=False),
        sa.Column("sector", sa.String(length=120), nullable=False, server_default="Diversified"),
        sa.Column("country", sa.String(length=64), nullable=False, server_default="United States"),
        sa.Column("currency", sa.String(length=3), nullable=False, server_default="USD"),
        sa.Column("fair_value_level", sa.String(length=16), nullable=False, server_default="Level 1"),
        sa.Column("quantity", sa.Numeric(20, 6), nullable=False, server_default="0"),
        sa.Column("cost_basis", sa.Numeric(20, 4), nullable=False, server_default="0"),
        sa.Column("market_value", sa.Numeric(20, 4), nullable=False, server_default="0"),
        sa.Column("coupon_rate", sa.Numeric(10, 6), nullable=True),
        sa.Column("maturity_date", sa.Date(), nullable=True),
        sa.Column("is_restricted", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column(
            "raw_payload_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["ref.tenants.id"],
            name="fk_holdings_entries_tenant_id",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["batch_id"],
            ["raw.ingestion_batches.id"],
            name="fk_holdings_entries_batch_id",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["fund_id"],
            ["ref.funds.id"],
            name="fk_holdings_entries_fund_id",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["period_id"],
            ["ref.reporting_periods.id"],
            name="fk_holdings_entries_period_id",
            ondelete="SET NULL",
        ),
        schema="raw",
    )
    op.create_index(
        "ix_raw_holdings_entries_tenant_id", "holdings_entries", ["tenant_id"], schema="raw"
    )
    op.create_index(
        "ix_raw_holdings_entries_fund_id", "holdings_entries", ["fund_id"], schema="raw"
    )
    op.create_index(
        "ix_raw_holdings_entries_batch_id", "holdings_entries", ["batch_id"], schema="raw"
    )

    # 7. derived.workpaper_results
    op.create_table(
        "workpaper_results",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("fund_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("period_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("template_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("workpaper_key", sa.String(length=80), nullable=False),
        sa.Column("var_key", sa.String(length=80), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("category", sa.String(length=100), nullable=False, server_default="Ratios & Fees"),
        sa.Column("formula", sa.Text(), nullable=False),
        sa.Column("computed_value", sa.Numeric(24, 8), nullable=False, server_default="0"),
        sa.Column("override_value", sa.Numeric(24, 8), nullable=True),
        sa.Column("effective_value", sa.Numeric(24, 8), nullable=False, server_default="0"),
        sa.Column("formatted_value", sa.String(length=120), nullable=False),
        sa.Column("unit", sa.String(length=32), nullable=False, server_default="currency"),
        sa.Column("is_overridden", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("override_reason", sa.Text(), nullable=True),
        sa.Column(
            "lineage_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("computed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["ref.tenants.id"],
            name="fk_workpaper_results_tenant_id",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["fund_id"],
            ["ref.funds.id"],
            name="fk_workpaper_results_fund_id",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["period_id"],
            ["ref.reporting_periods.id"],
            name="fk_workpaper_results_period_id",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["template_id"],
            ["fs.report_templates.id"],
            name="fk_workpaper_results_template_id",
            ondelete="SET NULL",
        ),
        schema="derived",
    )
    op.create_index(
        "ix_derived_workpaper_results_tenant_id",
        "workpaper_results",
        ["tenant_id"],
        schema="derived",
    )
    op.create_index(
        "ix_derived_workpaper_results_fund_id",
        "workpaper_results",
        ["fund_id"],
        schema="derived",
    )

    # 8. derived.cross_check_results
    op.create_table(
        "cross_check_results",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("fund_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("period_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("rule_code", sa.String(length=64), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("category", sa.String(length=80), nullable=False),
        sa.Column("lhs_label", sa.String(length=160), nullable=False),
        sa.Column("lhs_value", sa.Numeric(20, 4), nullable=False, server_default="0"),
        sa.Column("rhs_label", sa.String(length=160), nullable=False),
        sa.Column("rhs_value", sa.Numeric(20, 4), nullable=False, server_default="0"),
        sa.Column("variance", sa.Numeric(20, 4), nullable=False, server_default="0"),
        sa.Column("tolerance", sa.Numeric(20, 4), nullable=False, server_default="0"),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="PASS"),
        sa.Column(
            "details_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("computed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["ref.tenants.id"],
            name="fk_cross_check_results_tenant_id",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["fund_id"],
            ["ref.funds.id"],
            name="fk_cross_check_results_fund_id",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["period_id"],
            ["ref.reporting_periods.id"],
            name="fk_cross_check_results_period_id",
            ondelete="SET NULL",
        ),
        sa.CheckConstraint(
            "status IN ('PASS', 'FAIL', 'WARN')",
            name="ck_cross_check_results_status_valid",
        ),
        schema="derived",
    )
    op.create_index(
        "ix_derived_cross_check_results_tenant_id",
        "cross_check_results",
        ["tenant_id"],
        schema="derived",
    )
    op.create_index(
        "ix_derived_cross_check_results_fund_id",
        "cross_check_results",
        ["fund_id"],
        schema="derived",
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
                GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA ref TO torrance_app;
                GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA raw TO torrance_app;
                GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA fs TO torrance_app;
                GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA derived TO torrance_app;
            END IF;
        END
        $$
        """
    )


def downgrade() -> None:
    for schema, table in reversed(NEW_RLS_TABLES):
        op.execute(f'DROP POLICY IF EXISTS tenant_isolation ON "{schema}"."{table}"')

    op.drop_table("cross_check_results", schema="derived")
    op.drop_table("workpaper_results", schema="derived")
    op.drop_table("holdings_entries", schema="raw")
    op.drop_table("trial_balance_entries", schema="raw")
    op.drop_table("ingestion_batches", schema="raw")

    op.drop_index("ix_ref_funds_fund_group_id", table_name="funds", schema="ref")
    op.drop_constraint("fk_funds_template_override_id", "funds", schema="ref", type_="foreignkey")
    op.drop_constraint("fk_funds_fund_group_id", "funds", schema="ref", type_="foreignkey")
    op.drop_column("funds", "template_override_id", schema="ref")
    op.drop_column("funds", "fund_group_id", schema="ref")
    op.drop_column("users", "allowed_fund_group_ids_json", schema="ref")

    op.drop_constraint(
        "fk_fund_groups_default_template_id", "fund_groups", schema="ref", type_="foreignkey"
    )
    op.drop_table("report_templates", schema="fs")
    op.drop_table("fund_groups", schema="ref")
