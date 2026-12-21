from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_audit_event
from app.core.auth import AuthenticatedPrincipal, get_current_principal, require_roles
from app.core.database import get_db_session
from app.core.decimal import ExactDecimal, quantize_money
from app.models.ref import (
    Fund,
    FundLifecycleStatus,
    PeriodStatus,
    PublishingMode,
    ReportingPeriod,
    UserRole,
)

router = APIRouter(prefix="/funds", tags=["funds"])


class FundCreateRequest(BaseModel):
    fund_code: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=255)
    client_name: str = Field(min_length=1, max_length=255)
    series: str | None = Field(default=None, max_length=120)
    fund_type: str = Field(min_length=1, max_length=80)
    lifecycle_status: FundLifecycleStatus = FundLifecycleStatus.PENDING
    publishing_mode: PublishingMode = PublishingMode.FULL
    base_currency: str = Field(default="USD", min_length=3, max_length=3)
    net_assets: Decimal = Field(default=Decimal("0.0000"))


class FundResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_id: UUID
    fund_code: str
    name: str
    client_name: str
    series: str | None
    fund_type: str
    lifecycle_status: FundLifecycleStatus
    publishing_mode: PublishingMode
    base_currency: str
    net_assets: ExactDecimal
    created_at: datetime
    updated_at: datetime


class ReportingPeriodCreateRequest(BaseModel):
    period_label: str = Field(min_length=1, max_length=64)
    period_start: date
    period_end: date


class ReportingPeriodResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_id: UUID
    fund_id: UUID
    period_label: str
    period_start: date
    period_end: date
    status: PeriodStatus
    locked_at: datetime | None
    locked_by: UUID | None
    created_at: datetime
    updated_at: datetime


@router.get("", response_model=list[FundResponse], operation_id="listFunds")
async def list_funds(
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    session: AsyncSession = Depends(get_db_session),
) -> list[FundResponse]:
    rows = (
        await session.execute(select(Fund).order_by(Fund.client_name, Fund.fund_code))
    ).scalars().all()
    return [FundResponse.model_validate(r) for r in rows]


@router.post(
    "",
    response_model=FundResponse,
    status_code=status.HTTP_201_CREATED,
    operation_id="createFund",
)
async def create_fund(
    body: FundCreateRequest,
    principal: AuthenticatedPrincipal = Depends(
        require_roles(UserRole.ADMIN, UserRole.CONTROLLER)
    ),
    session: AsyncSession = Depends(get_db_session),
) -> FundResponse:
    fund = Fund(
        tenant_id=principal.tenant_id,
        fund_code=body.fund_code.strip(),
        name=body.name.strip(),
        client_name=body.client_name.strip(),
        series=body.series,
        fund_type=body.fund_type.strip(),
        lifecycle_status=body.lifecycle_status.value,
        publishing_mode=body.publishing_mode.value,
        base_currency=body.base_currency.upper(),
        net_assets=quantize_money(body.net_assets),
    )
    session.add(fund)
    try:
        await session.flush()
    except IntegrityError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Fund code '{body.fund_code}' already exists in this tenant",
        ) from exc

    await record_audit_event(
        session,
        tenant_id=principal.tenant_id,
        actor_id=principal.user_id,
        actor_role=principal.role.value,
        action="fund.created",
        target_type="fund",
        target_id=str(fund.id),
        payload={
            "fund_code": fund.fund_code,
            "name": fund.name,
            "publishing_mode": fund.publishing_mode,
            "net_assets": format(fund.net_assets, "f"),
        },
    )
    return FundResponse.model_validate(fund)


@router.get("/{fund_id}", response_model=FundResponse, operation_id="getFund")
async def get_fund(
    fund_id: UUID,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    session: AsyncSession = Depends(get_db_session),
) -> FundResponse:
    fund = (await session.execute(select(Fund).where(Fund.id == fund_id))).scalar_one_or_none()
    if fund is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Fund not found")
    return FundResponse.model_validate(fund)


@router.get(
    "/{fund_id}/periods",
    response_model=list[ReportingPeriodResponse],
    operation_id="listFundPeriods",
)
async def list_fund_periods(
    fund_id: UUID,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    session: AsyncSession = Depends(get_db_session),
) -> list[ReportingPeriodResponse]:
    fund = (await session.execute(select(Fund).where(Fund.id == fund_id))).scalar_one_or_none()
    if fund is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Fund not found")
    rows = (
        await session.execute(
            select(ReportingPeriod)
            .where(ReportingPeriod.fund_id == fund_id)
            .order_by(ReportingPeriod.period_end.desc())
        )
    ).scalars().all()
    return [ReportingPeriodResponse.model_validate(r) for r in rows]


@router.post(
    "/{fund_id}/periods",
    response_model=ReportingPeriodResponse,
    status_code=status.HTTP_201_CREATED,
    operation_id="createFundPeriod",
)
async def create_fund_period(
    fund_id: UUID,
    body: ReportingPeriodCreateRequest,
    principal: AuthenticatedPrincipal = Depends(
        require_roles(UserRole.ADMIN, UserRole.CONTROLLER, UserRole.PREPARER)
    ),
    session: AsyncSession = Depends(get_db_session),
) -> ReportingPeriodResponse:
    if body.period_end < body.period_start:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="period_end must be on or after period_start",
        )
    fund = (await session.execute(select(Fund).where(Fund.id == fund_id))).scalar_one_or_none()
    if fund is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Fund not found")

    period = ReportingPeriod(
        tenant_id=principal.tenant_id,
        fund_id=fund_id,
        period_label=body.period_label.strip(),
        period_start=body.period_start,
        period_end=body.period_end,
        status=PeriodStatus.OPEN.value,
    )
    session.add(period)
    try:
        await session.flush()
    except IntegrityError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Reporting period ending {body.period_end} already exists for this fund",
        ) from exc

    await record_audit_event(
        session,
        tenant_id=principal.tenant_id,
        actor_id=principal.user_id,
        actor_role=principal.role.value,
        action="reporting_period.created",
        target_type="reporting_period",
        target_id=str(period.id),
        payload={"fund_id": str(fund_id), "period_label": period.period_label},
    )
    return ReportingPeriodResponse.model_validate(period)
