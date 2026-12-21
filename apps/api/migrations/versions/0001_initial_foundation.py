"""Initial Fever House 7-schema foundation, anchor tables, RLS, and append-only audit log

Revision ID: 0001_initial_foundation
Revises: None
Create Date: 2026-12-21
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001_initial_foundation"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCHEMAS = ("raw", "adj", "ref", "derived", "fs", "filing", "audit")
RLS_TABLES = (
    ("ref", "users"),
    ("ref", "funds"),
    ("ref", "reporting_periods"),
    ("audit", "events"),
)


def upgrade() -> None:
    for schema in SCHEMAS:
        op.execute(f'CREATE SCHEMA IF NOT EXISTS "{schema}"')

    # ref.tenants
    op.create_table(
        "tenants",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("slug", sa.String(length=100), nullable=False),
        sa.Column("tier", sa.String(length=32), nullable=False, server_default="plus"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("tier IN ('basic', 'plus', 'premier')", name="ck_tenants_tier_valid"),
        sa.UniqueConstraint("slug", name="uq_tenants_slug"),
        schema="ref",
    )
    op.create_index("ix_ref_tenants_slug", "tenants", ["slug"], unique=True, schema="ref")

    # ref.users
    op.create_table(
        "users",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("full_name", sa.String(length=200), nullable=False),
        sa.Column("role", sa.String(length=32), nullable=False, server_default="preparer"),
        sa.Column("password_hash", sa.String(length=512), nullable=False),
        sa.Column("mfa_secret", sa.String(length=64), nullable=True),
        sa.Column("mfa_enabled", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["ref.tenants.id"], name="fk_users_tenant_id_tenants", ondelete="RESTRICT"
        ),
        sa.UniqueConstraint("tenant_id", "email", name="uq_users_tenant_email"),
        sa.CheckConstraint(
            "role IN ('admin', 'controller', 'preparer', 'auditor', 'client')",
            name="ck_users_role_valid",
        ),
        schema="ref",
    )
    op.create_index("ix_ref_users_tenant_id", "users", ["tenant_id"], schema="ref")
    op.create_index("ix_ref_users_email", "users", ["email"], schema="ref")

    # ref.funds
    op.create_table(
        "funds",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("fund_code", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("client_name", sa.String(length=255), nullable=False),
        sa.Column("series", sa.String(length=120), nullable=True),
        sa.Column("fund_type", sa.String(length=80), nullable=False),
        sa.Column(
            "lifecycle_status", sa.String(length=32), nullable=False, server_default="PENDING"
        ),
        sa.Column("publishing_mode", sa.String(length=32), nullable=False, server_default="FULL"),
        sa.Column("base_currency", sa.String(length=3), nullable=False, server_default="USD"),
        sa.Column(
            "net_assets", sa.Numeric(precision=20, scale=4), nullable=False, server_default="0.0000"
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["ref.tenants.id"], name="fk_funds_tenant_id_tenants", ondelete="RESTRICT"
        ),
        sa.UniqueConstraint("tenant_id", "fund_code", name="uq_funds_tenant_code"),
        sa.CheckConstraint(
            "lifecycle_status IN "
            "('PENDING', 'CONFIGURING', 'RECONCILING', 'LIVE', 'SUSPENDED', 'OFFBOARDING')",
            name="ck_funds_lifecycle_status_valid",
        ),
        sa.CheckConstraint(
            "publishing_mode IN ('FULL', 'SIDEWINDER_STANDALONE', 'HYBRID')",
            name="ck_funds_publishing_mode_valid",
        ),
        schema="ref",
    )
    op.create_index("ix_ref_funds_tenant_id", "funds", ["tenant_id"], schema="ref")
    op.create_index("ix_ref_funds_fund_code", "funds", ["fund_code"], schema="ref")

    # ref.reporting_periods
    op.create_table(
        "reporting_periods",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("fund_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("period_label", sa.String(length=64), nullable=False),
        sa.Column("period_start", sa.Date(), nullable=False),
        sa.Column("period_end", sa.Date(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="OPEN"),
        sa.Column("locked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("locked_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["ref.tenants.id"],
            name="fk_reporting_periods_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["fund_id"],
            ["ref.funds.id"],
            name="fk_reporting_periods_fund_id_funds",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["locked_by"],
            ["ref.users.id"],
            name="fk_reporting_periods_locked_by_users",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("tenant_id", "fund_id", "period_end", name="uq_period_fund_end"),
        sa.CheckConstraint(
            "status IN ('OPEN', 'IN_REVIEW', 'LOCKED', 'RESTATED')",
            name="ck_reporting_periods_status_valid",
        ),
        schema="ref",
    )
    op.create_index(
        "ix_ref_reporting_periods_tenant_id", "reporting_periods", ["tenant_id"], schema="ref"
    )
    op.create_index(
        "ix_ref_reporting_periods_fund_id", "reporting_periods", ["fund_id"], schema="ref"
    )

    # audit.events — append-only, hash-chained SOC 1 audit trail
    op.create_table(
        "events",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("actor_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("actor_role", sa.String(length=32), nullable=False),
        sa.Column("action", sa.String(length=120), nullable=False),
        sa.Column("target_type", sa.String(length=80), nullable=False),
        sa.Column("target_id", sa.String(length=128), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("prev_hash", sa.String(length=64), nullable=False),
        sa.Column("event_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["ref.tenants.id"],
            name="fk_events_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("event_hash", name="uq_events_event_hash"),
        schema="audit",
    )
    op.create_index("ix_audit_events_tenant_id", "events", ["tenant_id"], schema="audit")
    op.create_index("ix_audit_events_action", "events", ["action"], schema="audit")
    op.create_index("ix_audit_events_target_id", "events", ["target_id"], schema="audit")
    op.create_index("ix_audit_events_created_at", "events", ["created_at"], schema="audit")

    # Enforce append-only immutability on audit.events at the database layer.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION audit.prevent_mutation()
        RETURNS TRIGGER AS $$
        BEGIN
            RAISE EXCEPTION 'audit.events is append-only; % is not permitted', TG_OP;
        END;
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_audit_events_immutable
        BEFORE UPDATE OR DELETE ON audit.events
        FOR EACH ROW EXECUTE FUNCTION audit.prevent_mutation()
        """
    )

    # Enable and force Row-Level Security on all tenant-scoped tables.
    for schema, table in RLS_TABLES:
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
            );
            """
        )

    # Grant least-privilege runtime access to torrance_app role when provisioned.
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'torrance_app') THEN
                GRANT USAGE ON SCHEMA raw, adj, ref, derived, fs, filing, audit TO torrance_app;
                GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA ref TO torrance_app;
                GRANT SELECT, INSERT ON audit.events TO torrance_app;
                ALTER DEFAULT PRIVILEGES IN SCHEMA raw, adj, ref, derived, fs, filing
                    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO torrance_app;
                ALTER DEFAULT PRIVILEGES IN SCHEMA audit
                    GRANT SELECT, INSERT ON TABLES TO torrance_app;
            END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    for schema, table in RLS_TABLES:
        op.execute(f'DROP POLICY IF EXISTS tenant_isolation ON "{schema}"."{table}"')

    op.execute("DROP TRIGGER IF EXISTS trg_audit_events_immutable ON audit.events")
    op.execute("DROP FUNCTION IF EXISTS audit.prevent_mutation()")

    op.drop_table("events", schema="audit")
    op.drop_table("reporting_periods", schema="ref")
    op.drop_table("funds", schema="ref")
    op.drop_table("users", schema="ref")
    op.drop_table("tenants", schema="ref")

    for schema in reversed(SCHEMAS):
        op.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
