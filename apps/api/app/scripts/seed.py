"""Idempotent local development seed script for Slice 0 anchor entities."""

import asyncio

from sqlalchemy import select

from app.core.auth import hash_password
from app.core.config import get_settings
from app.core.database import (
    dispose_engine,
    enable_system_rls_bypass,
    session_scope,
    set_tenant_rls_context,
)
from app.models.ref import (
    PricingTier,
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

        from app.scripts.seed_stp_showcase import seed_stp_showcase_for_session

        await seed_stp_showcase_for_session(session, tenant)

    await dispose_engine()
    print("Seed complete.")


if __name__ == "__main__":
    asyncio.run(seed())
