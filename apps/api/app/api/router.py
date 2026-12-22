from fastapi import APIRouter

from app.api.audit import router as audit_router
from app.api.auth import router as auth_router
from app.api.funds import router as funds_router
from app.api.health import router as health_router
from app.api.onboarding import router as onboarding_router
from app.api.sidewinder import router as sidewinder_router
from app.api.stp import router as stp_router

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(health_router)
api_router.include_router(auth_router)
api_router.include_router(funds_router)
api_router.include_router(audit_router)
api_router.include_router(onboarding_router)
api_router.include_router(sidewinder_router)
api_router.include_router(stp_router)
