from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_audit_event
from app.core.auth import (
    AuthenticatedPrincipal,
    AuthProvider,
    get_auth_provider,
    get_current_principal,
    hash_password,
    verify_password,
)
from app.core.database import get_db_session
from app.models.ref import User, UserRole

router = APIRouter(prefix="/auth", tags=["auth"])


class LoginRequest(BaseModel):
    email: EmailStr
    password: str
    totp_code: str | None = None


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str = Field(min_length=8, max_length=128)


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


class MessageResponse(BaseModel):
    message: str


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


@router.post("/change-password", response_model=MessageResponse, operation_id="changePassword")
async def change_password(
    body: ChangePasswordRequest,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    session: AsyncSession = Depends(get_db_session),
) -> MessageResponse:
    user = (
        await session.execute(select(User).where(User.id == principal.user_id))
    ).scalar_one_or_none()
    if user is None or not verify_password(body.current_password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Current password is incorrect",
        )
    user.password_hash = hash_password(body.new_password)
    await session.flush()
    await record_audit_event(
        session,
        tenant_id=principal.tenant_id,
        actor_id=principal.user_id,
        actor_role=principal.role.value,
        action="auth.password_changed",
        target_type="user",
        target_id=str(principal.user_id),
        payload={"email": principal.email},
    )
    return MessageResponse(message="Password updated successfully")
