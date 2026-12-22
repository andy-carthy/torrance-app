"""Authentication & RBAC seam.

LocalAuthProvider implements Argon2id + JWT + optional TOTP MFA for MVP.
To migrate to Enterprise SSO (WorkOS, Okta, Entra ID, Auth0), implement the
AuthProvider protocol without touching downstream endpoints or tenant RLS.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Protocol
from uuid import UUID

import jwt
import pyotp
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import (
    enable_system_rls_bypass,
    get_db_session,
    set_tenant_rls_context,
)
from app.models.ref import User, UserRole

_password_hasher = PasswordHasher()
_bearer_scheme = HTTPBearer(auto_error=False)


def hash_password(plain_password: str) -> str:
    return _password_hasher.hash(plain_password)


def verify_password(plain_password: str, password_hash: str) -> bool:
    try:
        return _password_hasher.verify(password_hash, plain_password)
    except VerifyMismatchError:
        return False


@dataclass(frozen=True)
class AuthenticatedPrincipal:
    user_id: UUID
    tenant_id: UUID
    email: str
    full_name: str
    role: UserRole
    allowed_fund_group_ids: tuple[UUID, ...] = ()

    @property
    def is_group_scoped(self) -> bool:
        return len(self.allowed_fund_group_ids) > 0

    def can_access_fund_group(self, fund_group_id: UUID | None) -> bool:
        if not self.is_group_scoped:
            return True
        return fund_group_id is not None and fund_group_id in self.allowed_fund_group_ids


class AuthProvider(Protocol):
    async def authenticate_credentials(
        self,
        session: AsyncSession,
        email: str,
        password: str,
        totp_code: str | None = None,
    ) -> AuthenticatedPrincipal: ...

    def issue_access_token(self, principal: AuthenticatedPrincipal) -> str: ...

    def verify_access_token(self, token: str) -> AuthenticatedPrincipal: ...


class LocalAuthProvider:
    def __init__(self) -> None:
        settings = get_settings()
        self._secret = settings.auth_jwt_secret
        self._algorithm = settings.auth_jwt_algorithm
        self._expire_minutes = settings.auth_jwt_expire_minutes

    async def authenticate_credentials(
        self,
        session: AsyncSession,
        email: str,
        password: str,
        totp_code: str | None = None,
    ) -> AuthenticatedPrincipal:
        # Narrow pre-auth bypass strictly to look up the user by email before tenant is known.
        await enable_system_rls_bypass(session)
        result = await session.execute(
            select(User)
            .where(User.email == email.lower().strip(), User.is_active.is_(True))
            .order_by(User.created_at.asc())
        )
        user = result.scalars().first()
        if user is None or not verify_password(password, user.password_hash):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid email or password",
            )

        if user.mfa_enabled and user.mfa_secret:
            if not totp_code or not pyotp.TOTP(user.mfa_secret).verify(totp_code, valid_window=1):
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Invalid or missing MFA code",
                )

        # Immediately bind transaction RLS to the authenticated user's tenant.
        await set_tenant_rls_context(session, user.tenant_id)
        allowed_groups = tuple(
            UUID(str(gid)) for gid in (user.allowed_fund_group_ids_json or []) if gid
        )
        return AuthenticatedPrincipal(
            user_id=user.id,
            tenant_id=user.tenant_id,
            email=user.email,
            full_name=user.full_name,
            role=UserRole(user.role),
            allowed_fund_group_ids=allowed_groups,
        )

    def issue_access_token(self, principal: AuthenticatedPrincipal) -> str:
        now = datetime.now(UTC)
        payload = {
            "sub": str(principal.user_id),
            "tid": str(principal.tenant_id),
            "email": principal.email,
            "name": principal.full_name,
            "role": principal.role.value,
            "fgids": [str(gid) for gid in principal.allowed_fund_group_ids],
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(minutes=self._expire_minutes)).timestamp()),
        }
        return jwt.encode(payload, self._secret, algorithm=self._algorithm)

    def verify_access_token(self, token: str) -> AuthenticatedPrincipal:
        try:
            payload = jwt.decode(token, self._secret, algorithms=[self._algorithm])
            raw_fgids = payload.get("fgids") or []
            allowed_groups = tuple(UUID(str(gid)) for gid in raw_fgids if gid)
            return AuthenticatedPrincipal(
                user_id=UUID(payload["sub"]),
                tenant_id=UUID(payload["tid"]),
                email=str(payload["email"]),
                full_name=str(payload["name"]),
                role=UserRole(payload["role"]),
                allowed_fund_group_ids=allowed_groups,
            )
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or expired access token",
            ) from exc


def get_auth_provider() -> AuthProvider:
    return LocalAuthProvider()


async def get_current_principal(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    session: AsyncSession = Depends(get_db_session),
    auth_provider: AuthProvider = Depends(get_auth_provider),
) -> AuthenticatedPrincipal:
    if credentials is None or not credentials.credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
        )
    principal = auth_provider.verify_access_token(credentials.credentials)
    await set_tenant_rls_context(session, principal.tenant_id)
    return principal


def require_roles(*allowed_roles: UserRole) -> Callable[..., AuthenticatedPrincipal]:
    async def _guard(
        principal: AuthenticatedPrincipal = Depends(get_current_principal),
    ) -> AuthenticatedPrincipal:
        if principal.role not in allowed_roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Role '{principal.role.value}' is not permitted for this operation",
            )
        return principal

    return _guard
