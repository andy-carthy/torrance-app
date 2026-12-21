from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session
from app.core.storage import StorageAdapter, get_storage_adapter

router = APIRouter(tags=["health"])


class HealthResponse(BaseModel):
    status: str
    database: str
    storage: str


@router.get("/health", response_model=HealthResponse, operation_id="getHealth")
async def get_health(
    session: AsyncSession = Depends(get_db_session),
    storage: StorageAdapter = Depends(get_storage_adapter),
) -> HealthResponse:
    db_ok = "ok"
    try:
        await session.execute(text("SELECT 1"))
    except Exception:
        db_ok = "error"

    storage_ok = "ok" if storage.ping() else "error"
    overall = "ok" if db_ok == "ok" and storage_ok == "ok" else "degraded"
    return HealthResponse(status=overall, database=db_ok, storage=storage_ok)
