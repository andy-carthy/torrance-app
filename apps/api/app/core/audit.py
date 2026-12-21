"""Append-only, hash-chained SOC 1 audit event recorder."""

import hashlib
import json
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.audit import AuditEvent

GENESIS_HASH = "0" * 64


def compute_event_hash(
    *,
    event_id: UUID,
    tenant_id: UUID,
    actor_id: UUID | None,
    actor_role: str,
    action: str,
    target_type: str,
    target_id: str,
    payload: dict[str, Any],
    prev_hash: str,
    created_at: datetime,
) -> str:
    canonical = json.dumps(
        {
            "id": str(event_id),
            "tenant_id": str(tenant_id),
            "actor_id": str(actor_id) if actor_id else None,
            "actor_role": actor_role,
            "action": action,
            "target_type": target_type,
            "target_id": target_id,
            "payload": payload,
            "prev_hash": prev_hash,
            "created_at": created_at.isoformat(),
        },
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


async def record_audit_event(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    actor_id: UUID | None,
    actor_role: str,
    action: str,
    target_type: str,
    target_id: str,
    payload: dict[str, Any] | None = None,
) -> AuditEvent:
    """Append a hash-chained audit event within the caller's active database transaction."""
    latest_q = (
        select(AuditEvent.event_hash)
        .where(AuditEvent.tenant_id == tenant_id)
        .order_by(desc(AuditEvent.created_at), desc(AuditEvent.id))
        .limit(1)
    )
    prev_hash = (await session.execute(latest_q)).scalar_one_or_none() or GENESIS_HASH

    event_id = uuid4()
    created_at = datetime.now(UTC)
    safe_payload = payload or {}
    event_hash = compute_event_hash(
        event_id=event_id,
        tenant_id=tenant_id,
        actor_id=actor_id,
        actor_role=actor_role,
        action=action,
        target_type=target_type,
        target_id=target_id,
        payload=safe_payload,
        prev_hash=prev_hash,
        created_at=created_at,
    )

    event = AuditEvent(
        id=event_id,
        tenant_id=tenant_id,
        actor_id=actor_id,
        actor_role=actor_role,
        action=action,
        target_type=target_type,
        target_id=target_id,
        payload=safe_payload,
        prev_hash=prev_hash,
        event_hash=event_hash,
        created_at=created_at,
    )
    session.add(event)
    await session.flush()
    return event
