from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, desc, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.sidewinder import (
    DocumentListItem,
    DocumentWorkspaceResponse,
    build_document_workspace_response,
)
from app.core.audit import record_audit_event
from app.core.auth import AuthenticatedPrincipal, get_current_principal, require_roles
from app.core.database import get_db_session
from app.core.decimal import ExactDecimal, quantize_money
from app.models.fs import Statement
from app.models.raw import SecFiling
from app.models.ref import (
    Fund,
    FundLifecycleStatus,
    PeriodStatus,
    PublishingMode,
    ReportingPeriod,
    UserRole,
)
from app.models.sidewinder import (
    SidewinderDocument,
    SidewinderDocumentStatus,
    SidewinderDocumentType,
    SidewinderNote,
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


class FundShareClassSummary(BaseModel):
    class_name: str
    ticker: str | None = None
    expense_ratio: str | None = None
    cost_per_10k: str | None = None
    tsr_document_id: UUID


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
    fund_group_id: UUID | None = None
    template_override_id: UUID | None = None
    created_at: datetime
    updated_at: datetime
    # Enriched onboarding, period & Sidewinder publishing metadata
    latest_period_id: UUID | None = None
    latest_period_label: str | None = None
    latest_period_end: date | None = None
    latest_period_status: PeriodStatus | None = None
    periods: list[str] = Field(default_factory=list)
    cik: str | None = None
    sec_form: str | None = None
    registration_form: str | None = None
    statement_count: int = 0
    note_count: int = 0
    document_count: int = 0
    tsr_count: int = 0
    primary_document_id: UUID | None = None
    share_classes: list[FundShareClassSummary] = Field(default_factory=list)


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


class FundWorkspaceResponse(BaseModel):
    fund: FundResponse
    periods: list[ReportingPeriodResponse]
    primary_document: DocumentWorkspaceResponse | None
    documents: list[DocumentListItem]


def _pick_primary_document(docs: list[SidewinderDocument]) -> SidewinderDocument | None:
    """Pick the latest non-TSR document (Financial Report or Prospectus), else latest TSR."""
    if not docs:
        return None
    non_tsr = [d for d in docs if d.document_type != SidewinderDocumentType.TSR.value]
    if non_tsr:
        return non_tsr[0]
    return docs[0]


async def _enrich_funds(session: AsyncSession, funds: list[Fund]) -> list[FundResponse]:
    """Batch-load periods, Sidewinder documents, share-class TSRs, and SEC metadata with zero N+1."""
    if not funds:
        return []

    fund_ids = [f.id for f in funds]

    all_periods = (
        await session.execute(
            select(ReportingPeriod)
            .where(ReportingPeriod.fund_id.in_(fund_ids))
            .order_by(ReportingPeriod.period_end.desc())
        )
    ).scalars().all()
    periods_by_fund: dict[UUID, list[ReportingPeriod]] = {}
    for p in all_periods:
        periods_by_fund.setdefault(p.fund_id, []).append(p)

    all_docs = (
        await session.execute(
            select(SidewinderDocument)
            .where(SidewinderDocument.fund_id.in_(fund_ids))
            .order_by(desc(SidewinderDocument.updated_at))
        )
    ).scalars().all()
    docs_by_fund: dict[UUID, list[SidewinderDocument]] = {}
    sec_filing_ids: set[UUID] = set()
    for d in all_docs:
        docs_by_fund.setdefault(d.fund_id, []).append(d)
        if d.sec_filing_id is not None:
            sec_filing_ids.add(d.sec_filing_id)

    sec_filings_by_id: dict[UUID, SecFiling] = {}
    if sec_filing_ids:
        filings = (
            await session.execute(select(SecFiling).where(SecFiling.id.in_(sec_filing_ids)))
        ).scalars().all()
        sec_filings_by_id = {sf.id: sf for sf in filings}

    enriched: list[FundResponse] = []
    for fund in funds:
        base = FundResponse.model_validate(fund)
        f_periods = periods_by_fund.get(fund.id, [])
        if f_periods:
            latest = f_periods[0]
            base.latest_period_id = latest.id
            base.latest_period_label = latest.period_label
            base.latest_period_end = latest.period_end
            base.latest_period_status = PeriodStatus(latest.status)
            base.periods = [p.period_label for p in f_periods]

        f_docs = docs_by_fund.get(fund.id, [])
        base.document_count = len(f_docs)
        primary = _pick_primary_document(f_docs)
        active_period_id = (
            primary.period_id if primary and primary.period_id else base.latest_period_id
        )
        all_tsr_docs = [d for d in f_docs if d.document_type == SidewinderDocumentType.TSR.value]
        scoped_tsr_docs = (
            [d for d in all_tsr_docs if d.period_id == active_period_id]
            if active_period_id
            else all_tsr_docs
        )
        tsr_docs = scoped_tsr_docs or all_tsr_docs

        if primary is not None:
            base.primary_document_id = primary.id
            ir = primary.ir_json or {}
            base.statement_count = len(ir.get("statement_ids", []))
            base.note_count = len(ir.get("note_ids", []))
            base.cik = ir.get("cik")
            base.sec_form = ir.get("sec_form")
            reg_form = ir.get("registration_form")
            if reg_form and reg_form != "UNKNOWN":
                base.registration_form = reg_form
            elif len(tsr_docs) > 0:
                base.registration_form = "N-1A"

            if (not base.cik or not base.sec_form) and primary.sec_filing_id:
                sf = sec_filings_by_id.get(primary.sec_filing_id)
                if sf is not None:
                    base.cik = base.cik or sf.cik
                    base.sec_form = base.sec_form or sf.form_type

        share_classes: list[FundShareClassSummary] = []
        seen_classes: set[str] = set()
        for td in sorted(tsr_docs, key=lambda d: (d.ir_json.get("share_class") or d.title)):
            ir = td.ir_json or {}
            mon = td.moniker_values_json or {}
            cname = str(ir.get("share_class") or td.title).strip()
            if cname in seen_classes:
                continue
            seen_classes.add(cname)
            share_classes.append(
                FundShareClassSummary(
                    class_name=cname,
                    ticker=ir.get("ticker") or mon.get("TICKER"),
                    expense_ratio=mon.get("EXPENSE_RATIO"),
                    cost_per_10k=mon.get("COST_PER_10K"),
                    tsr_document_id=td.id,
                )
            )
        base.share_classes = share_classes
        base.tsr_count = len(share_classes)
        enriched.append(base)

    return enriched


@router.get("", response_model=list[FundResponse], operation_id="listFunds")
async def list_funds(
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    session: AsyncSession = Depends(get_db_session),
) -> list[FundResponse]:
    query = select(Fund).order_by(Fund.client_name, Fund.fund_code)
    if principal.is_group_scoped:
        query = query.where(Fund.fund_group_id.in_(principal.allowed_fund_group_ids))
    rows = list((await session.execute(query)).scalars().all())
    return await _enrich_funds(session, rows)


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
    return (await _enrich_funds(session, [fund]))[0]


@router.get("/{fund_id}", response_model=FundResponse, operation_id="getFund")
async def get_fund(
    fund_id: UUID,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    session: AsyncSession = Depends(get_db_session),
) -> FundResponse:
    fund = (await session.execute(select(Fund).where(Fund.id == fund_id))).scalar_one_or_none()
    if fund is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Fund not found")
    if not principal.can_access_fund_group(fund.fund_group_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: fund belongs to a segregated client / fund group",
        )
    return (await _enrich_funds(session, [fund]))[0]


@router.get(
    "/{fund_id}/workspace",
    response_model=FundWorkspaceResponse,
    operation_id="getFundWorkspace",
)
async def get_fund_workspace(
    fund_id: UUID,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    session: AsyncSession = Depends(get_db_session),
) -> FundWorkspaceResponse:
    """Return full fund workspace: enriched fund, periods, primary Financial Report/Prospectus, and all Sidewinder docs (incl. TSRs)."""
    fund = (await session.execute(select(Fund).where(Fund.id == fund_id))).scalar_one_or_none()
    if fund is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Fund not found")
    if not principal.can_access_fund_group(fund.fund_group_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: fund belongs to a segregated client / fund group",
        )

    enriched_fund = (await _enrich_funds(session, [fund]))[0]

    periods = (
        await session.execute(
            select(ReportingPeriod)
            .where(ReportingPeriod.fund_id == fund_id)
            .order_by(ReportingPeriod.period_end.desc())
        )
    ).scalars().all()
    period_label_map = {p.id: p.period_label for p in periods}

    docs = list(
        (
            await session.execute(
                select(SidewinderDocument)
                .where(SidewinderDocument.fund_id == fund_id)
                .order_by(desc(SidewinderDocument.updated_at))
            )
        ).scalars().all()
    )
    primary_doc_row = _pick_primary_document(docs)
    primary_workspace = (
        await build_document_workspace_response(session, primary_doc_row.id)
        if primary_doc_row is not None
        else None
    )

    doc_items = [
        DocumentListItem(
            id=d.id,
            fund_id=d.fund_id,
            fund_name=fund.name,
            fund_code=fund.fund_code,
            title=d.title,
            document_type=SidewinderDocumentType(d.document_type),
            status=SidewinderDocumentStatus(d.status),
            sec_form=(d.ir_json or {}).get("sec_form"),
            share_class=(d.ir_json or {}).get("share_class"),
            ticker=(d.ir_json or {}).get("ticker"),
            period_label=period_label_map.get(d.period_id, "Current Period")
            if d.period_id
            else "Current Period",
            updated_at=d.updated_at,
        )
        for d in docs
    ]

    return FundWorkspaceResponse(
        fund=enriched_fund,
        periods=[ReportingPeriodResponse.model_validate(p) for p in periods],
        primary_document=primary_workspace,
        documents=doc_items,
    )


@router.delete(
    "/{fund_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    operation_id="deleteFund",
)
async def delete_fund(
    fund_id: UUID,
    principal: AuthenticatedPrincipal = Depends(
        require_roles(UserRole.ADMIN, UserRole.CONTROLLER)
    ),
    session: AsyncSession = Depends(get_db_session),
) -> Response:
    fund = (await session.execute(select(Fund).where(Fund.id == fund_id))).scalar_one_or_none()
    if fund is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Fund not found")

    fund_code = fund.fund_code
    fund_name = fund.name

    # Clean dependent rows in FK-safe order; detach shared raw.sec_filings rather than deleting them
    await session.execute(delete(SidewinderDocument).where(SidewinderDocument.fund_id == fund_id))
    await session.execute(delete(SidewinderNote).where(SidewinderNote.fund_id == fund_id))
    await session.execute(delete(Statement).where(Statement.fund_id == fund_id))
    await session.execute(
        update(SecFiling).where(SecFiling.fund_id == fund_id).values(fund_id=None)
    )
    await session.execute(delete(ReportingPeriod).where(ReportingPeriod.fund_id == fund_id))
    await session.delete(fund)
    await session.flush()

    await record_audit_event(
        session,
        tenant_id=principal.tenant_id,
        actor_id=principal.user_id,
        actor_role=principal.role.value,
        action="fund.deleted",
        target_type="fund",
        target_id=str(fund_id),
        payload={"fund_code": fund_code, "name": fund_name},
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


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
