from datetime import datetime
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import AuthenticatedPrincipal, require_roles
from app.core.database import get_db_session
from app.models.audit import AuditEvent
from app.models.ref import UserRole

router = APIRouter(prefix="/audit", tags=["audit"])


class AuditEventResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_id: UUID
    actor_id: UUID | None
    actor_role: str
    action: str
    target_type: str
    target_id: str
    payload: dict[str, Any]
    prev_hash: str
    event_hash: str
    created_at: datetime


@router.get("/events", response_model=list[AuditEventResponse], operation_id="listAuditEvents")
async def list_audit_events(
    limit: int = Query(default=50, ge=1, le=200),
    principal: AuthenticatedPrincipal = Depends(
        require_roles(UserRole.ADMIN, UserRole.CONTROLLER, UserRole.AUDITOR)
    ),
    session: AsyncSession = Depends(get_db_session),
) -> list[AuditEventResponse]:
    rows = (
        await session.execute(
            select(AuditEvent)
            .order_by(desc(AuditEvent.created_at), desc(AuditEvent.id))
            .limit(limit)
        )
    ).scalars().all()
    return [AuditEventResponse.model_validate(r) for r in rows]
