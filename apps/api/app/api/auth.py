from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, EmailStr
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_audit_event
from app.core.auth import (
    AuthenticatedPrincipal,
    AuthProvider,
    get_auth_provider,
    get_current_principal,
)
from app.core.database import get_db_session
from app.models.ref import UserRole

router = APIRouter(prefix="/auth", tags=["auth"])


class LoginRequest(BaseModel):
    email: EmailStr
    password: str
    totp_code: str | None = None


class PrincipalResponse(BaseModel):
    user_id: UUID
    tenant_id: UUID
    email: str
    full_name: str
    role: UserRole


class LoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    principal: PrincipalResponse


@router.post("/login", response_model=LoginResponse, operation_id="login")
async def login(
    body: LoginRequest,
    session: AsyncSession = Depends(get_db_session),
    auth_provider: AuthProvider = Depends(get_auth_provider),
) -> LoginResponse:
    principal = await auth_provider.authenticate_credentials(
        session=session,
        email=body.email,
        password=body.password,
        totp_code=body.totp_code,
    )
    token = auth_provider.issue_access_token(principal)
    await record_audit_event(
        session,
        tenant_id=principal.tenant_id,
        actor_id=principal.user_id,
        actor_role=principal.role.value,
        action="auth.login",
        target_type="user",
        target_id=str(principal.user_id),
        payload={"email": principal.email},
    )
    return LoginResponse(
        access_token=token,
        principal=PrincipalResponse(
            user_id=principal.user_id,
            tenant_id=principal.tenant_id,
            email=principal.email,
            full_name=principal.full_name,
            role=principal.role,
        ),
    )


@router.get("/me", response_model=PrincipalResponse, operation_id="getCurrentUser")
async def get_me(
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> PrincipalResponse:
    return PrincipalResponse(
        user_id=principal.user_id,
        tenant_id=principal.tenant_id,
        email=principal.email,
        full_name=principal.full_name,
        role=principal.role,
    )
