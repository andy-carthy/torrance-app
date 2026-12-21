from uuid import uuid4

import pyotp
from httpx import AsyncClient

from app.models.ref import UserRole
from tests.conftest import create_tenant_and_user


async def test_login_and_rbac_enforcement(api_client: AsyncClient) -> None:
    suffix = uuid4().hex[:8]
    prep_email = f"prep-{suffix}@torrance.com"
    ctrl_email = f"ctrl-{suffix}@torrance.com"
    await create_tenant_and_user(
        slug_prefix=f"rbac-p-{suffix}", email=prep_email, role=UserRole.PREPARER
    )
    await create_tenant_and_user(
        slug_prefix=f"rbac-c-{suffix}", email=ctrl_email, role=UserRole.CONTROLLER
    )

    # Preparer can authenticate and read /auth/me, but cannot create a fund (Controller/Admin only).
    prep_login = await api_client.post(
        "/api/v1/auth/login", json={"email": prep_email, "password": "test-password-123"}
    )
    assert prep_login.status_code == 200
    prep_token = prep_login.json()["access_token"]

    me_resp = await api_client.get(
        "/api/v1/auth/me", headers={"Authorization": f"Bearer {prep_token}"}
    )
    assert me_resp.status_code == 200
    assert me_resp.json()["role"] == "preparer"

    forbidden = await api_client.post(
        "/api/v1/funds",
        headers={"Authorization": f"Bearer {prep_token}"},
        json={
            "fund_code": f"FND-PREP-{suffix}",
            "name": "Unauthorized Fund",
            "client_name": "Client",
            "fund_type": "Hedge Fund",
        },
    )
    assert forbidden.status_code == 403

    # Controller succeeds.
    ctrl_login = await api_client.post(
        "/api/v1/auth/login", json={"email": ctrl_email, "password": "test-password-123"}
    )
    assert ctrl_login.status_code == 200
    ctrl_token = ctrl_login.json()["access_token"]
    created = await api_client.post(
        "/api/v1/funds",
        headers={"Authorization": f"Bearer {ctrl_token}"},
        json={
            "fund_code": f"FND-CTRL-{suffix}",
            "name": "Controller Created Fund",
            "client_name": "Client",
            "fund_type": "Private Equity",
            "publishing_mode": "SIDEWINDER_STANDALONE",
            "net_assets": "220000000.1234",
        },
    )
    assert created.status_code == 201
    assert created.json()["net_assets"] == "220000000.1234"
    assert created.json()["publishing_mode"] == "SIDEWINDER_STANDALONE"


async def test_mfa_totp_verification(api_client: AsyncClient) -> None:
    suffix = uuid4().hex[:8]
    secret = pyotp.random_base32()
    email = f"mfa-{suffix}@torrance.com"
    await create_tenant_and_user(
        slug_prefix=f"mfa-{suffix}",
        email=email,
        role=UserRole.CONTROLLER,
        mfa_secret=secret,
    )

    missing_code = await api_client.post(
        "/api/v1/auth/login", json={"email": email, "password": "test-password-123"}
    )
    assert missing_code.status_code == 401

    valid_code = pyotp.TOTP(secret).now()
    ok_resp = await api_client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": "test-password-123", "totp_code": valid_code},
    )
    assert ok_resp.status_code == 200


async def test_postgresql_rls_enforces_cross_tenant_isolation(api_client: AsyncClient) -> None:
    suffix = uuid4().hex[:8]
    email_a = f"tenant-a-{suffix}@torrance.com"
    email_b = f"tenant-b-{suffix}@torrance.com"
    await create_tenant_and_user(
        slug_prefix=f"ta-{suffix}", email=email_a, role=UserRole.CONTROLLER
    )
    await create_tenant_and_user(
        slug_prefix=f"tb-{suffix}", email=email_b, role=UserRole.CONTROLLER
    )

    token_a = (
        await api_client.post(
            "/api/v1/auth/login", json={"email": email_a, "password": "test-password-123"}
        )
    ).json()["access_token"]
    token_b = (
        await api_client.post(
            "/api/v1/auth/login", json={"email": email_b, "password": "test-password-123"}
        )
    ).json()["access_token"]

    # Tenant A creates a fund
    create_resp = await api_client.post(
        "/api/v1/funds",
        headers={"Authorization": f"Bearer {token_a}"},
        json={
            "fund_code": f"SECRET-{suffix}",
            "name": "Tenant A Confidential Fund",
            "client_name": "Alpha Advisors",
            "fund_type": "Hedge Fund",
            "net_assets": "500000000.0000",
        },
    )
    assert create_resp.status_code == 201
    fund_id_a = create_resp.json()["id"]

    # Tenant B cannot list or fetch Tenant A's fund (enforced by PostgreSQL RLS)
    list_b = await api_client.get(
        "/api/v1/funds", headers={"Authorization": f"Bearer {token_b}"}
    )
    assert list_b.status_code == 200
    assert all(f["id"] != fund_id_a for f in list_b.json())

    get_b = await api_client.get(
        f"/api/v1/funds/{fund_id_a}", headers={"Authorization": f"Bearer {token_b}"}
    )
    assert get_b.status_code == 404
