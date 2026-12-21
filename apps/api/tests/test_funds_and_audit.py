from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core.database import enable_system_rls_bypass, get_session_factory
from app.models.ref import UserRole
from tests.conftest import create_tenant_and_user


async def test_fund_periods_and_hash_chained_immutable_audit_log(api_client: AsyncClient) -> None:
    suffix = uuid4().hex[:8]
    email = f"audit-ctrl-{suffix}@torrance.com"
    await create_tenant_and_user(
        slug_prefix=f"aud-{suffix}", email=email, role=UserRole.CONTROLLER
    )

    login_resp = await api_client.post(
        "/api/v1/auth/login", json={"email": email, "password": "test-password-123"}
    )
    assert login_resp.status_code == 200
    token = login_resp.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    # Create fund + reporting period -> emits hash-chained audit events
    fund_resp = await api_client.post(
        "/api/v1/funds",
        headers=headers,
        json={
            "fund_code": f"FND-AUD-{suffix}",
            "name": "Audit Trail Verification Fund",
            "client_name": "Pennywise Capital Advisors",
            "fund_type": "Interval Fund",
            "net_assets": "687400000.5500",
        },
    )
    assert fund_resp.status_code == 201
    fund_id = fund_resp.json()["id"]

    period_resp = await api_client.post(
        f"/api/v1/funds/{fund_id}/periods",
        headers=headers,
        json={
            "period_label": "December 31, 2024",
            "period_start": "2024-01-01",
            "period_end": "2024-12-31",
        },
    )
    assert period_resp.status_code == 201
    assert period_resp.json()["status"] == "OPEN"

    # Fetch tenant-scoped audit trail and verify hash chain integrity
    events_resp = await api_client.get("/api/v1/audit/events", headers=headers)
    assert events_resp.status_code == 200
    events = list(reversed(events_resp.json()))  # chronological order
    actions = [e["action"] for e in events]
    assert actions == ["auth.login", "fund.created", "reporting_period.created"]
    assert events[0]["prev_hash"] == "0" * 64
    assert events[1]["prev_hash"] == events[0]["event_hash"]
    assert events[2]["prev_hash"] == events[1]["event_hash"]

    # Verify PostgreSQL trigger blocks UPDATE on audit.events (append-only SOC 1 control)
    factory = get_session_factory()
    async with factory() as session:
        await enable_system_rls_bypass(session)
        with pytest.raises(DBAPIError):
            await session.execute(
                text("UPDATE audit.events SET action = 'tampered' WHERE id = :id"),
                {"id": events[0]["id"]},
            )
            await session.commit()
