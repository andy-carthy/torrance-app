"""Idempotent local development seed script for Slice 0 anchor entities."""

import asyncio
from datetime import date
from decimal import Decimal

from sqlalchemy import select

from app.core.audit import record_audit_event
from app.core.auth import hash_password
from app.core.config import get_settings
from app.core.database import (
    dispose_engine,
    enable_system_rls_bypass,
    session_scope,
    set_tenant_rls_context,
)
from app.models.ref import (
    Fund,
    FundLifecycleStatus,
    PeriodStatus,
    PricingTier,
    PublishingMode,
    ReportingPeriod,
    Tenant,
    User,
    UserRole,
)

DEMO_PASSWORD = "torrance-dev-password"


async def seed() -> None:
    settings = get_settings()
    async with session_scope() as session:
        await enable_system_rls_bypass(session)

        tenant = (
            await session.execute(select(Tenant).where(Tenant.slug == "pennywise-admin"))
        ).scalar_one_or_none()
        if tenant is None:
            tenant = Tenant(
                name="Pennywise Fund Administration",
                slug="pennywise-admin",
                tier=PricingTier.PREMIER.value,
            )
            session.add(tenant)
            await session.flush()

        await set_tenant_rls_context(session, tenant.id)

        users_spec = [
            (
                settings.seed_admin_email.lower().strip(),
                settings.seed_admin_name,
                UserRole.ADMIN,
                settings.seed_admin_password,
            ),
            ("sarah.chen@torrance.com", "Sarah Chen", UserRole.PREPARER, DEMO_PASSWORD),
            ("james.okafor@torrance.com", "James Okafor", UserRole.CONTROLLER, DEMO_PASSWORD),
            ("audit@pwc.com", "PwC Audit Team", UserRole.AUDITOR, DEMO_PASSWORD),
        ]
        for email, full_name, role, raw_pwd in users_spec:
            existing = (
                await session.execute(select(User).where(User.email == email))
            ).scalar_one_or_none()
            if existing is None:
                session.add(
                    User(
                        tenant_id=tenant.id,
                        email=email,
                        full_name=full_name,
                        role=role.value,
                        password_hash=hash_password(raw_pwd),
                    )
                )

        funds_spec = [
            (
                "FND-2024-001",
                "Pennywise Global Diversified Fund",
                "Pennywise Capital Advisors",
                "Series I",
                "Hedge Fund",
                FundLifecycleStatus.LIVE,
                PublishingMode.FULL,
                Decimal("687400000.0000"),
            ),
            (
                "FND-2024-002",
                "Pennywise Fixed Income Opportunities Fund",
                "Pennywise Capital Advisors",
                "Series II",
                "Interval Fund",
                FundLifecycleStatus.LIVE,
                PublishingMode.FULL,
                Decimal("312000000.0000"),
            ),
            (
                "FND-2024-005",
                "Derry Credit Opportunities Fund",
                "Derry Capital Partners",
                "Series I",
                "Private Equity",
                FundLifecycleStatus.CONFIGURING,
                PublishingMode.SIDEWINDER_STANDALONE,
                Decimal("220000000.0000"),
            ),
        ]

        for code, name, client, series, ftype, status, mode, nav in funds_spec:
            fund = (
                await session.execute(select(Fund).where(Fund.fund_code == code))
            ).scalar_one_or_none()
            if fund is None:
                fund = Fund(
                    tenant_id=tenant.id,
                    fund_code=code,
                    name=name,
                    client_name=client,
                    series=series,
                    fund_type=ftype,
                    lifecycle_status=status.value,
                    publishing_mode=mode.value,
                    base_currency="USD",
                    net_assets=nav,
                )
                session.add(fund)
                await session.flush()

                session.add(
                    ReportingPeriod(
                        tenant_id=tenant.id,
                        fund_id=fund.id,
                        period_label="December 31, 2024",
                        period_start=date(2024, 1, 1),
                        period_end=date(2024, 12, 31),
                        status=PeriodStatus.OPEN.value,
                    )
                )
                await record_audit_event(
                    session,
                    tenant_id=tenant.id,
                    actor_id=None,
                    actor_role="system",
                    action="seed.fund_created",
                    target_type="fund",
                    target_id=str(fund.id),
                    payload={"fund_code": code},
                )

    await dispose_engine()
    print("Seed complete.")


if __name__ == "__main__":
    asyncio.run(seed())
