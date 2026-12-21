from collections.abc import AsyncIterator
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import hash_password
from app.core.database import (
    dispose_engine,
    enable_system_rls_bypass,
    get_session_factory,
    set_tenant_rls_context,
)
from app.core.storage import MemoryStorageAdapter, get_storage_adapter
from app.main import app
from app.models.ref import PricingTier, Tenant, User, UserRole


@pytest.fixture(autouse=True)
async def reset_engine_per_test() -> AsyncIterator[None]:
    """Dispose asyncpg pool between tests so each pytest-asyncio event loop gets a fresh pool."""
    await dispose_engine()
    yield
    await dispose_engine()


@pytest.fixture
def memory_storage() -> MemoryStorageAdapter:
    adapter = MemoryStorageAdapter()
    app.dependency_overrides[get_storage_adapter] = lambda: adapter
    yield adapter
    app.dependency_overrides.pop(get_storage_adapter, None)


@pytest.fixture
async def api_client(memory_storage: MemoryStorageAdapter) -> AsyncIterator[AsyncClient]:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


async def create_tenant_and_user(
    *,
    slug_prefix: str,
    email: str,
    role: UserRole,
    password: str = "test-password-123",
    mfa_secret: str | None = None,
) -> tuple[Tenant, User]:
    factory = get_session_factory()
    async with factory() as session:
        await enable_system_rls_bypass(session)
        tenant = Tenant(
            name=f"Tenant {slug_prefix}",
            slug=f"{slug_prefix}-{uuid4().hex[:8]}",
            tier=PricingTier.PLUS.value,
        )
        session.add(tenant)
        await session.flush()

        await set_tenant_rls_context(session, tenant.id)
        user = User(
            tenant_id=tenant.id,
            email=email.lower(),
            full_name=f"{slug_prefix} {role.value}",
            role=role.value,
            password_hash=hash_password(password),
            mfa_secret=mfa_secret,
            mfa_enabled=mfa_secret is not None,
        )
        session.add(user)
        await session.commit()
        return tenant, user


async def get_raw_session() -> AsyncSession:
    factory = get_session_factory()
    return factory()


async def list_db_schemas() -> set[str]:
    factory = get_session_factory()
    async with factory() as session:
        result = await session.execute(
            text("SELECT schema_name FROM information_schema.schemata")
        )
        return {row[0] for row in result.all()}
