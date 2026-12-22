"""Fever House Slice 2 API — Straight-Through Processing (STP), Multi-Tier Templates,
Client / Fund Group Data Segregation, Raw Feed Ingestion, Workpapers & Lineage.
"""

from __future__ import annotations

import time
from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_audit_event
from app.core.auth import AuthenticatedPrincipal, get_current_principal, require_roles
from app.core.database import get_db_session
from app.engines.stp_engine import (
    DEFAULT_FORMATTING,
    DEFAULT_MAPPING_RULES,
    DEFAULT_WORKPAPER_RULES,
    ingest_raw_feed,
    match_tb_entry,
    resolve_effective_template,
    run_stp_for_fund,
    run_stp_for_fund_group,
    slugify_code,
)
from app.models.fs import Statement, StatementLine
from app.models.ref import Fund, ReportingPeriod, UserRole
from app.models.sidewinder import SidewinderDocument
from app.models.stp import (
    CrossCheckResult,
    FeedType,
    FundGroup,
    HoldingsEntry,
    IngestionBatch,
    ReportTemplate,
    TemplateScopeLevel,
    TrialBalanceEntry,
    WorkpaperResult,
)

router = APIRouter(prefix="/stp", tags=["stp"])


# ---------------------------------------------------------------------------
# Pydantic Schemas
# ---------------------------------------------------------------------------


class FundGroupCreateRequest(BaseModel):
    group_code: str = Field(min_length=2, max_length=64)
    client_name: str = Field(min_length=1, max_length=255)
    group_name: str = Field(min_length=1, max_length=255)
    regime: str = Field(default="US_1940_ACT", max_length=64)
    accounting_standard: str = Field(default="US_GAAP_ASC946", max_length=64)
    default_template_id: UUID | None = None


class FundGroupOut(BaseModel):
    id: UUID
    group_code: str
    client_name: str
    group_name: str
    regime: str
    accounting_standard: str
    isolation_namespace: str
    default_template_id: UUID | None
    default_template_name: str | None = None
    fund_count: int = 0
    total_net_assets: str = "0"


class ReportTemplateCreateRequest(BaseModel):
    code: str = Field(min_length=2, max_length=80)
    name: str = Field(min_length=1, max_length=255)
    description: str | None = None
    scope_level: TemplateScopeLevel = TemplateScopeLevel.CLIENT_GROUP
    regime: str = Field(default="US_1940_ACT", max_length=64)
    parent_template_id: UUID | None = None
    fund_group_id: UUID | None = None
    fund_id: UUID | None = None
    formatting_json: dict[str, Any] = Field(default_factory=dict)
    mapping_rules_json: list[dict[str, Any]] = Field(default_factory=list)
    workpaper_rules_json: list[dict[str, Any]] = Field(default_factory=list)
    style_overrides_json: dict[str, Any] = Field(default_factory=dict)


class ReportTemplatePatchRequest(BaseModel):
    name: str | None = None
    description: str | None = None
    formatting_json: dict[str, Any] | None = None
    mapping_rules_json: list[dict[str, Any]] | None = None
    workpaper_rules_json: list[dict[str, Any]] | None = None
    style_overrides_json: dict[str, Any] | None = None
    propagate_to_group: bool = False


class ReportTemplateOut(BaseModel):
    id: UUID
    code: str
    name: str
    description: str | None
    scope_level: str
    regime: str
    parent_template_id: UUID | None
    fund_group_id: UUID | None
    fund_group_name: str | None = None
    fund_id: UUID | None
    version: int
    is_active: bool
    formatting_json: dict[str, Any]
    mapping_rules_json: list[dict[str, Any]]
    workpaper_rules_json: list[dict[str, Any]]
    style_overrides_json: dict[str, Any]
    updated_at: datetime


class StpRunFundSummaryOut(BaseModel):
    fund_id: UUID
    fund_code: str
    fund_name: str
    template_id: UUID | None
    template_name: str
    template_version: int
    statements_generated: int
    workpapers_computed: int
    cross_checks_passed: int
    cross_checks_total: int
    unmapped_accounts: int
    net_assets: str
    primary_document_id: UUID | None


class PropagateBatchResponse(BaseModel):
    template_id: UUID
    template_name: str
    fund_group_id: UUID
    funds_processed: int
    elapsed_ms: int
    results: list[StpRunFundSummaryOut]


class FundSettingsPatchRequest(BaseModel):
    target_scope: str = Field(
        default="FUND_OVERRIDE",
        description="'FUND_OVERRIDE' (affects only this fund) or 'CLIENT_GROUP' (updates group template & optionally propagates)",
    )
    formatting_json: dict[str, Any] | None = None
    mapping_rules_json: list[dict[str, Any]] | None = None
    workpaper_rules_json: list[dict[str, Any]] | None = None
    style_overrides_json: dict[str, Any] | None = None
    propagate_to_group: bool = False
    reset_fund_override: bool = False


class IngestionFeedOut(BaseModel):
    id: UUID
    fund_id: UUID
    fund_code: str
    fund_name: str
    client_name: str
    fund_group_id: UUID | None
    fund_group_name: str | None
    feed_type: str
    source_system: str
    filename: str
    row_count: int
    status: str
    checksum_sha256: str
    created_at: datetime


class TrialBalanceRowOut(BaseModel):
    id: UUID
    account_code: str
    account_name: str
    account_category: str
    currency: str
    debit: str
    credit: str
    ending_balance: str
    prior_balance: str | None
    mapped_rule_id: str | None
    mapped_statement: str | None
    mapped_section: str | None
    mapped_line_label: str | None
    sign_convention: str | None
    is_mapped: bool


class HoldingRowOut(BaseModel):
    id: UUID
    security_id: str
    ticker: str | None
    security_name: str
    asset_class: str
    sector: str
    country: str
    currency: str
    fair_value_level: str
    quantity: str
    cost_basis: str
    market_value: str


class WorkpaperOut(BaseModel):
    id: UUID
    workpaper_key: str
    var_key: str
    name: str
    category: str
    formula: str
    computed_value: str
    override_value: str | None
    effective_value: str
    formatted_value: str
    unit: str
    is_overridden: bool
    override_reason: str | None
    lineage: dict[str, Any]
    computed_at: datetime


class CrossCheckOut(BaseModel):
    id: UUID
    rule_code: str
    title: str
    category: str
    lhs_label: str
    lhs_value: str
    rhs_label: str
    rhs_value: str
    variance: str
    tolerance: str
    status: str
    details: dict[str, Any]
    computed_at: datetime


class PipelineResponse(BaseModel):
    fund_id: UUID
    fund_code: str
    fund_name: str
    client_name: str
    fund_group: FundGroupOut | None
    period_label: str | None
    primary_document_id: UUID | None
    effective_template_id: UUID | None
    effective_template_name: str
    effective_template_version: int
    template_chain: list[dict[str, Any]]
    formatting: dict[str, Any]
    mapping_rules: list[dict[str, Any]]
    workpaper_rules: list[dict[str, Any]]
    style_overrides: dict[str, Any]
    inheritance_map: dict[str, str]
    available_templates: list[ReportTemplateOut]
    batches: list[IngestionFeedOut]
    trial_balance: list[TrialBalanceRowOut]
    holdings: list[HoldingRowOut]
    workpapers: list[WorkpaperOut]
    cross_checks: list[CrossCheckOut]
    statements: list[dict[str, Any]]
    monikers: dict[str, str]
    has_raw_data: bool


# ---------------------------------------------------------------------------
# Segregation Helpers
# ---------------------------------------------------------------------------


async def _get_accessible_fund(
    session: AsyncSession, principal: AuthenticatedPrincipal, fund_id: UUID
) -> Fund:
    fund = (await session.execute(select(Fund).where(Fund.id == fund_id))).scalar_one_or_none()
    if fund is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Fund not found")
    if not principal.can_access_fund_group(fund.fund_group_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: fund belongs to a segregated client / fund group",
        )
    return fund


def _assert_group_access(principal: AuthenticatedPrincipal, fund_group_id: UUID | None) -> None:
    if not principal.can_access_fund_group(fund_group_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: segregated client / fund group boundary",
        )


def _serialize_template(
    tpl: ReportTemplate, group_map: dict[UUID, str]
) -> ReportTemplateOut:
    return ReportTemplateOut(
        id=tpl.id,
        code=tpl.code,
        name=tpl.name,
        description=tpl.description,
        scope_level=tpl.scope_level,
        regime=tpl.regime,
        parent_template_id=tpl.parent_template_id,
        fund_group_id=tpl.fund_group_id,
        fund_group_name=group_map.get(tpl.fund_group_id) if tpl.fund_group_id else None,
        fund_id=tpl.fund_id,
        version=tpl.version,
        is_active=tpl.is_active,
        formatting_json=tpl.formatting_json or {},
        mapping_rules_json=tpl.mapping_rules_json or [],
        workpaper_rules_json=tpl.workpaper_rules_json or [],
        style_overrides_json=tpl.style_overrides_json or {},
        updated_at=tpl.updated_at,
    )


# ---------------------------------------------------------------------------
# Fund Groups (Client / Fund-Group Data Segregation)
# ---------------------------------------------------------------------------


@router.get("/fund-groups", response_model=list[FundGroupOut], operation_id="listFundGroups")
async def list_fund_groups(
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    session: AsyncSession = Depends(get_db_session),
) -> list[FundGroupOut]:
    query = select(FundGroup).order_by(FundGroup.client_name, FundGroup.group_name)
    if principal.is_group_scoped:
        query = query.where(FundGroup.id.in_(principal.allowed_fund_group_ids))
    groups = list((await session.execute(query)).scalars().all())
    if not groups:
        return []

    group_ids = [g.id for g in groups]
    fund_stats = (
        await session.execute(
            select(
                Fund.fund_group_id,
                func.count(Fund.id),
                func.coalesce(func.sum(Fund.net_assets), Decimal("0")),
            )
            .where(Fund.fund_group_id.in_(group_ids))
            .group_by(Fund.fund_group_id)
        )
    ).all()
    stats_map = {row[0]: (int(row[1]), Decimal(row[2])) for row in fund_stats}

    tpl_ids = [g.default_template_id for g in groups if g.default_template_id]
    tpl_map: dict[UUID, str] = {}
    if tpl_ids:
        tpl_rows = (
            await session.execute(
                select(ReportTemplate.id, ReportTemplate.name).where(ReportTemplate.id.in_(tpl_ids))
            )
        ).all()
        tpl_map = {r[0]: r[1] for r in tpl_rows}

    return [
        FundGroupOut(
            id=g.id,
            group_code=g.group_code,
            client_name=g.client_name,
            group_name=g.group_name,
            regime=g.regime,
            accounting_standard=g.accounting_standard,
            isolation_namespace=g.isolation_namespace,
            default_template_id=g.default_template_id,
            default_template_name=tpl_map.get(g.default_template_id)
            if g.default_template_id
            else None,
            fund_count=stats_map.get(g.id, (0, Decimal("0")))[0],
            total_net_assets=str(stats_map.get(g.id, (0, Decimal("0")))[1]),
        )
        for g in groups
    ]


@router.post(
    "/fund-groups",
    response_model=FundGroupOut,
    status_code=status.HTTP_201_CREATED,
    operation_id="createFundGroup",
)
async def create_fund_group(
    body: FundGroupCreateRequest,
    principal: AuthenticatedPrincipal = Depends(
        require_roles(UserRole.ADMIN, UserRole.CONTROLLER)
    ),
    session: AsyncSession = Depends(get_db_session),
) -> FundGroupOut:
    code = slugify_code(body.group_code)
    group = FundGroup(
        tenant_id=principal.tenant_id,
        group_code=code,
        client_name=body.client_name.strip(),
        group_name=body.group_name.strip(),
        regime=body.regime,
        accounting_standard=body.accounting_standard,
        isolation_namespace=f"grp://{code.lower()}",
        default_template_id=body.default_template_id,
    )
    session.add(group)
    try:
        await session.flush()
    except IntegrityError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Fund group code '{code}' already exists",
        ) from exc
    return FundGroupOut(
        id=group.id,
        group_code=group.group_code,
        client_name=group.client_name,
        group_name=group.group_name,
        regime=group.regime,
        accounting_standard=group.accounting_standard,
        isolation_namespace=group.isolation_namespace,
        default_template_id=group.default_template_id,
    )


# ---------------------------------------------------------------------------
# Multi-Tier Templates (SYSTEM -> CLIENT_GROUP -> FUND_OVERRIDE)
# ---------------------------------------------------------------------------


@router.get("/templates", response_model=list[ReportTemplateOut], operation_id="listReportTemplates")
async def list_report_templates(
    fund_group_id: UUID | None = Query(default=None),
    scope_level: str | None = Query(default=None),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    session: AsyncSession = Depends(get_db_session),
) -> list[ReportTemplateOut]:
    query = select(ReportTemplate).where(ReportTemplate.is_active.is_(True))
    if scope_level:
        query = query.where(ReportTemplate.scope_level == scope_level)
    if fund_group_id is not None:
        _assert_group_access(principal, fund_group_id)
        query = query.where(
            (ReportTemplate.scope_level == TemplateScopeLevel.SYSTEM.value)
            | (ReportTemplate.fund_group_id == fund_group_id)
        )
    elif principal.is_group_scoped:
        query = query.where(
            (ReportTemplate.scope_level == TemplateScopeLevel.SYSTEM.value)
            | (ReportTemplate.fund_group_id.in_(principal.allowed_fund_group_ids))
        )

    templates = list(
        (await session.execute(query.order_by(ReportTemplate.scope_level, ReportTemplate.name)))
        .scalars()
        .all()
    )
    groups = (await session.execute(select(FundGroup.id, FundGroup.group_name))).all()
    group_map = {r[0]: r[1] for r in groups}
    return [_serialize_template(t, group_map) for t in templates]


@router.post(
    "/templates",
    response_model=ReportTemplateOut,
    status_code=status.HTTP_201_CREATED,
    operation_id="createReportTemplate",
)
async def create_report_template(
    body: ReportTemplateCreateRequest,
    principal: AuthenticatedPrincipal = Depends(
        require_roles(UserRole.ADMIN, UserRole.CONTROLLER, UserRole.PREPARER)
    ),
    session: AsyncSession = Depends(get_db_session),
) -> ReportTemplateOut:
    if body.scope_level == TemplateScopeLevel.CLIENT_GROUP:
        if body.fund_group_id is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="CLIENT_GROUP templates require a fund_group_id",
            )
        _assert_group_access(principal, body.fund_group_id)
    if body.scope_level == TemplateScopeLevel.FUND_OVERRIDE:
        if body.fund_id is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="FUND_OVERRIDE templates require a fund_id",
            )
        fund = await _get_accessible_fund(session, principal, body.fund_id)
        body.fund_group_id = fund.fund_group_id

    tpl = ReportTemplate(
        tenant_id=principal.tenant_id,
        code=slugify_code(body.code),
        name=body.name.strip(),
        description=body.description,
        scope_level=body.scope_level.value,
        regime=body.regime,
        parent_template_id=body.parent_template_id,
        fund_group_id=body.fund_group_id,
        fund_id=body.fund_id,
        formatting_json=body.formatting_json,
        mapping_rules_json=body.mapping_rules_json,
        workpaper_rules_json=body.workpaper_rules_json,
        style_overrides_json=body.style_overrides_json,
    )
    session.add(tpl)
    try:
        await session.flush()
    except IntegrityError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Template code '{tpl.code}' already exists",
        ) from exc

    groups = (await session.execute(select(FundGroup.id, FundGroup.group_name))).all()
    return _serialize_template(tpl, {r[0]: r[1] for r in groups})


@router.patch(
    "/templates/{template_id}",
    response_model=ReportTemplateOut,
    operation_id="updateReportTemplate",
)
async def update_report_template(
    template_id: UUID,
    body: ReportTemplatePatchRequest,
    principal: AuthenticatedPrincipal = Depends(
        require_roles(UserRole.ADMIN, UserRole.CONTROLLER, UserRole.PREPARER)
    ),
    session: AsyncSession = Depends(get_db_session),
) -> ReportTemplateOut:
    tpl = await session.get(ReportTemplate, template_id)
    if tpl is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Template not found")
    if tpl.fund_group_id is not None:
        _assert_group_access(principal, tpl.fund_group_id)

    if body.name is not None:
        tpl.name = body.name.strip()
    if body.description is not None:
        tpl.description = body.description
    if body.formatting_json is not None:
        merged_fmt = dict(tpl.formatting_json or {})
        for k, v in body.formatting_json.items():
            if k == "section_labels" and isinstance(v, dict):
                lbls = dict(merged_fmt.get("section_labels") or {})
                lbls.update(v)
                merged_fmt["section_labels"] = lbls
            else:
                merged_fmt[k] = v
        tpl.formatting_json = merged_fmt
    if body.mapping_rules_json is not None:
        tpl.mapping_rules_json = body.mapping_rules_json
    if body.workpaper_rules_json is not None:
        tpl.workpaper_rules_json = body.workpaper_rules_json
    if body.style_overrides_json is not None:
        merged_style = dict(tpl.style_overrides_json or {})
        merged_style.update(body.style_overrides_json)
        tpl.style_overrides_json = merged_style

    tpl.version += 1
    await session.flush()

    await record_audit_event(
        session,
        tenant_id=principal.tenant_id,
        actor_id=principal.user_id,
        actor_role=principal.role.value,
        action="stp.template_updated",
        target_type="report_template",
        target_id=str(tpl.id),
        payload={"code": tpl.code, "scope_level": tpl.scope_level, "version": tpl.version},
    )

    if body.propagate_to_group and tpl.fund_group_id is not None:
        await run_stp_for_fund_group(
            session,
            fund_group_id=tpl.fund_group_id,
            actor_id=principal.user_id,
            actor_role=principal.role.value,
        )

    groups = (await session.execute(select(FundGroup.id, FundGroup.group_name))).all()
    return _serialize_template(tpl, {r[0]: r[1] for r in groups})


@router.post(
    "/templates/{template_id}/propagate",
    response_model=PropagateBatchResponse,
    operation_id="propagateTemplateToGroup",
)
async def propagate_template_to_group(
    template_id: UUID,
    fund_group_id: UUID | None = Query(default=None),
    principal: AuthenticatedPrincipal = Depends(
        require_roles(UserRole.ADMIN, UserRole.CONTROLLER, UserRole.PREPARER)
    ),
    session: AsyncSession = Depends(get_db_session),
) -> PropagateBatchResponse:
    """Apply template & execute Straight-Through Processing across all funds in a Client Group."""
    tpl = await session.get(ReportTemplate, template_id)
    if tpl is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Template not found")

    target_group_id = fund_group_id or tpl.fund_group_id
    if target_group_id is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="A fund_group_id is required to propagate a SYSTEM template",
        )
    # Enforce strict client/group boundary: a CLIENT_GROUP template can NEVER be propagated to another group!
    if tpl.scope_level == TemplateScopeLevel.CLIENT_GROUP.value and tpl.fund_group_id != target_group_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Data segregation violation: a client group template cannot be applied to a different fund group",
        )
    _assert_group_access(principal, target_group_id)

    group = await session.get(FundGroup, target_group_id)
    if group is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Fund group not found")
    group.default_template_id = tpl.id
    await session.flush()

    t0 = time.perf_counter()
    summaries = await run_stp_for_fund_group(
        session,
        fund_group_id=target_group_id,
        actor_id=principal.user_id,
        actor_role=principal.role.value,
    )
    elapsed_ms = int((time.perf_counter() - t0) * 1000)

    return PropagateBatchResponse(
        template_id=tpl.id,
        template_name=tpl.name,
        fund_group_id=target_group_id,
        funds_processed=len(summaries),
        elapsed_ms=elapsed_ms,
        results=[
            StpRunFundSummaryOut(
                fund_id=s.fund_id,
                fund_code=s.fund_code,
                fund_name=s.fund_name,
                template_id=s.template_id,
                template_name=s.template_name,
                template_version=s.template_version,
                statements_generated=s.statements_generated,
                workpapers_computed=s.workpapers_computed,
                cross_checks_passed=s.cross_checks_passed,
                cross_checks_total=s.cross_checks_total,
                unmapped_accounts=s.unmapped_accounts,
                net_assets=str(s.net_assets),
                primary_document_id=s.primary_document_id,
            )
            for s in summaries
        ],
    )


# ---------------------------------------------------------------------------
# Fund-Level Live STP Pipeline, Raw Ingest & Instant Setting Edits
# ---------------------------------------------------------------------------


@router.get("/funds/{fund_id}/pipeline", response_model=PipelineResponse, operation_id="getFundStpPipeline")
async def get_fund_stp_pipeline(
    fund_id: UUID,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    session: AsyncSession = Depends(get_db_session),
) -> PipelineResponse:
    """Return the complete live data-flow view: Raw TB/Holdings -> Rules -> Workpapers -> Statements -> Monikers."""
    fund = await _get_accessible_fund(session, principal, fund_id)
    resolved = await resolve_effective_template(session, fund)

    group_out: FundGroupOut | None = None
    group_name_map: dict[UUID, str] = {}
    if fund.fund_group_id:
        grp = await session.get(FundGroup, fund.fund_group_id)
        if grp is not None:
            group_name_map[grp.id] = grp.group_name
            cnt = (
                await session.execute(
                    select(func.count(Fund.id)).where(Fund.fund_group_id == grp.id)
                )
            ).scalar_one()
            group_out = FundGroupOut(
                id=grp.id,
                group_code=grp.group_code,
                client_name=grp.client_name,
                group_name=grp.group_name,
                regime=grp.regime,
                accounting_standard=grp.accounting_standard,
                isolation_namespace=grp.isolation_namespace,
                default_template_id=grp.default_template_id,
                fund_count=int(cnt),
            )

    period = (
        await session.execute(
            select(ReportingPeriod)
            .where(ReportingPeriod.fund_id == fund.id)
            .order_by(ReportingPeriod.period_end.desc())
            .limit(1)
        )
    ).scalar_one_or_none()

    # Available templates strictly segregated to SYSTEM + this fund's CLIENT_GROUP + this fund's override
    avail_query = select(ReportTemplate).where(ReportTemplate.is_active.is_(True))
    if fund.fund_group_id:
        avail_query = avail_query.where(
            (ReportTemplate.scope_level == TemplateScopeLevel.SYSTEM.value)
            | (ReportTemplate.fund_group_id == fund.fund_group_id)
            | (ReportTemplate.fund_id == fund.id)
        )
    else:
        avail_query = avail_query.where(
            (ReportTemplate.scope_level == TemplateScopeLevel.SYSTEM.value)
            | (ReportTemplate.fund_id == fund.id)
        )
    avail_tpls = list(
        (await session.execute(avail_query.order_by(ReportTemplate.scope_level, ReportTemplate.name)))
        .scalars()
        .all()
    )

    batches = list(
        (
            await session.execute(
                select(IngestionBatch)
                .where(IngestionBatch.fund_id == fund.id)
                .order_by(IngestionBatch.created_at.desc())
                .limit(10)
            )
        )
        .scalars()
        .all()
    )

    latest_tb_batch = next((b for b in batches if b.feed_type == FeedType.TRIAL_BALANCE.value), None)
    tb_out: list[TrialBalanceRowOut] = []
    if latest_tb_batch is not None:
        tb_rows = (
            await session.execute(
                select(TrialBalanceEntry)
                .where(TrialBalanceEntry.batch_id == latest_tb_batch.id)
                .order_by(TrialBalanceEntry.account_code.asc())
            )
        ).scalars().all()
        for row in tb_rows:
            rule = match_tb_entry(row, resolved.mapping_rules)
            tb_out.append(
                TrialBalanceRowOut(
                    id=row.id,
                    account_code=row.account_code,
                    account_name=row.account_name,
                    account_category=row.account_category,
                    currency=row.currency,
                    debit=str(row.debit),
                    credit=str(row.credit),
                    ending_balance=str(row.ending_balance),
                    prior_balance=str(row.prior_balance) if row.prior_balance is not None else None,
                    mapped_rule_id=rule["id"] if rule else None,
                    mapped_statement=rule["statement_type"] if rule else None,
                    mapped_section=rule["section_label"] if rule else None,
                    mapped_line_label=rule["line_label"] if rule else None,
                    sign_convention=rule.get("sign_convention") if rule else None,
                    is_mapped=rule is not None,
                )
            )

    latest_hd_batch = next((b for b in batches if b.feed_type == FeedType.HOLDINGS.value), None)
    hd_out: list[HoldingRowOut] = []
    if latest_hd_batch is not None:
        hd_rows = (
            await session.execute(
                select(HoldingsEntry)
                .where(HoldingsEntry.batch_id == latest_hd_batch.id)
                .order_by(HoldingsEntry.asset_class.asc(), HoldingsEntry.security_name.asc())
            )
        ).scalars().all()
        hd_out = [
            HoldingRowOut(
                id=h.id,
                security_id=h.security_id,
                ticker=h.ticker,
                security_name=h.security_name,
                asset_class=h.asset_class,
                sector=h.sector,
                country=h.country,
                currency=h.currency,
                fair_value_level=h.fair_value_level,
                quantity=str(h.quantity),
                cost_basis=str(h.cost_basis),
                market_value=str(h.market_value),
            )
            for h in hd_rows
        ]

    wp_rows = (
        await session.execute(
            select(WorkpaperResult)
            .where(WorkpaperResult.fund_id == fund.id)
            .order_by(WorkpaperResult.category.asc(), WorkpaperResult.name.asc())
        )
    ).scalars().all()
    cc_rows = (
        await session.execute(
            select(CrossCheckResult)
            .where(CrossCheckResult.fund_id == fund.id)
            .order_by(CrossCheckResult.rule_code.asc())
        )
    ).scalars().all()

    stmt_rows = (
        await session.execute(
            select(Statement)
            .where(Statement.fund_id == fund.id)
            .order_by(Statement.display_order.asc(), Statement.created_at.asc())
        )
    ).scalars().all()
    stmt_payloads: list[dict[str, Any]] = []
    for st in stmt_rows:
        lines = (
            await session.execute(
                select(StatementLine)
                .where(StatementLine.statement_id == st.id)
                .order_by(StatementLine.row_order.asc())
            )
        ).scalars().all()
        stmt_payloads.append(
            {
                "id": str(st.id),
                "statement_type": st.statement_type,
                "title": st.title,
                "subtitle": st.subtitle,
                "source_type": st.source_type,
                "columns": st.columns_json,
                "lines": [
                    {
                        "id": str(ln.id),
                        "row_order": ln.row_order,
                        "row_type": ln.row_type,
                        "indent_level": ln.indent_level,
                        "label": ln.label,
                        "primary_amount": str(ln.primary_amount)
                        if ln.primary_amount is not None
                        else None,
                        "values": ln.values_json,
                        "source_lineage": ln.source_lineage_json,
                    }
                    for ln in lines
                ],
            }
        )

    primary_doc = (
        await session.execute(
            select(SidewinderDocument)
            .where(SidewinderDocument.fund_id == fund.id)
            .order_by(SidewinderDocument.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()

    return PipelineResponse(
        fund_id=fund.id,
        fund_code=fund.fund_code,
        fund_name=fund.name,
        client_name=fund.client_name,
        fund_group=group_out,
        period_label=period.period_label if period else None,
        primary_document_id=primary_doc.id if primary_doc else None,
        effective_template_id=resolved.effective_template_id,
        effective_template_name=resolved.effective_template_name,
        effective_template_version=resolved.effective_template_version,
        template_chain=resolved.chain,
        formatting=resolved.formatting,
        mapping_rules=resolved.mapping_rules,
        workpaper_rules=resolved.workpaper_rules,
        style_overrides=resolved.style_overrides,
        inheritance_map=resolved.inheritance_map,
        available_templates=[_serialize_template(t, group_name_map) for t in avail_tpls],
        batches=[
            IngestionFeedOut(
                id=b.id,
                fund_id=fund.id,
                fund_code=fund.fund_code,
                fund_name=fund.name,
                client_name=fund.client_name,
                fund_group_id=fund.fund_group_id,
                fund_group_name=group_name_map.get(fund.fund_group_id)
                if fund.fund_group_id
                else None,
                feed_type=b.feed_type,
                source_system=b.source_system,
                filename=b.filename,
                row_count=b.row_count,
                status=b.status,
                checksum_sha256=b.checksum_sha256,
                created_at=b.created_at,
            )
            for b in batches
        ],
        trial_balance=tb_out,
        holdings=hd_out,
        workpapers=[
            WorkpaperOut(
                id=w.id,
                workpaper_key=w.workpaper_key,
                var_key=w.var_key,
                name=w.name,
                category=w.category,
                formula=w.formula,
                computed_value=str(w.computed_value),
                override_value=str(w.override_value) if w.override_value is not None else None,
                effective_value=str(w.effective_value),
                formatted_value=w.formatted_value,
                unit=w.unit,
                is_overridden=w.is_overridden,
                override_reason=w.override_reason,
                lineage=w.lineage_json or {},
                computed_at=w.computed_at,
            )
            for w in wp_rows
        ],
        cross_checks=[
            CrossCheckOut(
                id=c.id,
                rule_code=c.rule_code,
                title=c.title,
                category=c.category,
                lhs_label=c.lhs_label,
                lhs_value=str(c.lhs_value),
                rhs_label=c.rhs_label,
                rhs_value=str(c.rhs_value),
                variance=str(c.variance),
                tolerance=str(c.tolerance),
                status=c.status,
                details=c.details_json or {},
                computed_at=c.computed_at,
            )
            for c in cc_rows
        ],
        statements=stmt_payloads,
        monikers=dict(primary_doc.moniker_values_json or {}) if primary_doc else {},
        has_raw_data=bool(tb_out or hd_out),
    )


@router.patch(
    "/funds/{fund_id}/settings",
    response_model=StpRunFundSummaryOut,
    operation_id="updateFundStpSettings",
)
async def update_fund_stp_settings(
    fund_id: UUID,
    body: FundSettingsPatchRequest,
    principal: AuthenticatedPrincipal = Depends(
        require_roles(UserRole.ADMIN, UserRole.CONTROLLER, UserRole.PREPARER)
    ),
    session: AsyncSession = Depends(get_db_session),
) -> StpRunFundSummaryOut:
    """Edit formatting, CoA mappings, workpaper rules, or visual styles and immediately recompute into Sidewinder."""
    fund = await _get_accessible_fund(session, principal, fund_id)

    if body.reset_fund_override:
        if fund.template_override_id:
            old_ov = await session.get(ReportTemplate, fund.template_override_id)
            fund.template_override_id = None
            await session.flush()
            if old_ov and old_ov.scope_level == TemplateScopeLevel.FUND_OVERRIDE.value:
                await session.delete(old_ov)
                await session.flush()
        summary = await run_stp_for_fund(
            session,
            fund=fund,
            actor_id=principal.user_id,
            actor_role=principal.role.value,
            trigger_reason="stp.fund_override_reset",
        )
        return StpRunFundSummaryOut(
            fund_id=summary.fund_id,
            fund_code=summary.fund_code,
            fund_name=summary.fund_name,
            template_id=summary.template_id,
            template_name=summary.template_name,
            template_version=summary.template_version,
            statements_generated=summary.statements_generated,
            workpapers_computed=summary.workpapers_computed,
            cross_checks_passed=summary.cross_checks_passed,
            cross_checks_total=summary.cross_checks_total,
            unmapped_accounts=summary.unmapped_accounts,
            net_assets=str(summary.net_assets),
            primary_document_id=summary.primary_document_id,
        )

    target_tpl: ReportTemplate | None = None
    if body.target_scope == "CLIENT_GROUP" and fund.fund_group_id is not None:
        grp = await session.get(FundGroup, fund.fund_group_id)
        if grp and grp.default_template_id:
            target_tpl = await session.get(ReportTemplate, grp.default_template_id)
        if target_tpl is None:
            target_tpl = ReportTemplate(
                tenant_id=fund.tenant_id,
                code=slugify_code(f"GRP-{grp.group_code if grp else fund.fund_code}"),
                name=f"{grp.group_name if grp else fund.client_name} Group Template",
                scope_level=TemplateScopeLevel.CLIENT_GROUP.value,
                regime=grp.regime if grp else "US_1940_ACT",
                fund_group_id=fund.fund_group_id,
                formatting_json={},
                mapping_rules_json=[],
                workpaper_rules_json=[],
                style_overrides_json={},
            )
            session.add(target_tpl)
            await session.flush()
            if grp:
                grp.default_template_id = target_tpl.id
    else:
        # Upsert FUND_OVERRIDE template inheriting from the group/system template
        if fund.template_override_id:
            target_tpl = await session.get(ReportTemplate, fund.template_override_id)
        if target_tpl is None:
            resolved = await resolve_effective_template(session, fund)
            parent_id = resolved.effective_template_id
            target_tpl = ReportTemplate(
                tenant_id=fund.tenant_id,
                code=slugify_code(f"OV-{fund.fund_code}-{str(fund.id)[:6]}"),
                name=f"{fund.name} · Fund Override",
                scope_level=TemplateScopeLevel.FUND_OVERRIDE.value,
                parent_template_id=parent_id,
                fund_group_id=fund.fund_group_id,
                fund_id=fund.id,
                formatting_json={},
                mapping_rules_json=[],
                workpaper_rules_json=[],
                style_overrides_json={},
            )
            session.add(target_tpl)
            await session.flush()
            fund.template_override_id = target_tpl.id

    if body.formatting_json is not None:
        merged_fmt = dict(target_tpl.formatting_json or {})
        for k, v in body.formatting_json.items():
            if k == "section_labels" and isinstance(v, dict):
                lbls = dict(merged_fmt.get("section_labels") or {})
                lbls.update(v)
                merged_fmt["section_labels"] = lbls
            else:
                merged_fmt[k] = v
        target_tpl.formatting_json = merged_fmt

    if body.mapping_rules_json is not None:
        # Merge by rule id into the override layer
        existing_map = {
            str(r["id"]): dict(r) for r in (target_tpl.mapping_rules_json or []) if r.get("id")
        }
        for r in body.mapping_rules_json:
            if r.get("id"):
                existing_map[str(r["id"])] = r
        target_tpl.mapping_rules_json = list(existing_map.values())

    if body.workpaper_rules_json is not None:
        existing_wp = {
            str(w["key"]): dict(w) for w in (target_tpl.workpaper_rules_json or []) if w.get("key")
        }
        for w in body.workpaper_rules_json:
            if w.get("key"):
                existing_wp[str(w["key"])] = w
        target_tpl.workpaper_rules_json = list(existing_wp.values())

    if body.style_overrides_json is not None:
        merged_style = dict(target_tpl.style_overrides_json or {})
        merged_style.update(body.style_overrides_json)
        target_tpl.style_overrides_json = merged_style

    target_tpl.version += 1
    await session.flush()

    if body.propagate_to_group and body.target_scope == "CLIENT_GROUP" and fund.fund_group_id:
        summaries = await run_stp_for_fund_group(
            session,
            fund_group_id=fund.fund_group_id,
            actor_id=principal.user_id,
            actor_role=principal.role.value,
        )
        summary = next((s for s in summaries if s.fund_id == fund.id), summaries[0])
    else:
        summary = await run_stp_for_fund(
            session,
            fund=fund,
            actor_id=principal.user_id,
            actor_role=principal.role.value,
            trigger_reason="stp.settings_updated",
        )

    return StpRunFundSummaryOut(
        fund_id=summary.fund_id,
        fund_code=summary.fund_code,
        fund_name=summary.fund_name,
        template_id=summary.template_id,
        template_name=summary.template_name,
        template_version=summary.template_version,
        statements_generated=summary.statements_generated,
        workpapers_computed=summary.workpapers_computed,
        cross_checks_passed=summary.cross_checks_passed,
        cross_checks_total=summary.cross_checks_total,
        unmapped_accounts=summary.unmapped_accounts,
        net_assets=str(summary.net_assets),
        primary_document_id=summary.primary_document_id,
    )


@router.post(
    "/funds/{fund_id}/recompute",
    response_model=StpRunFundSummaryOut,
    operation_id="recomputeFundStp",
)
async def recompute_fund_stp(
    fund_id: UUID,
    principal: AuthenticatedPrincipal = Depends(
        require_roles(UserRole.ADMIN, UserRole.CONTROLLER, UserRole.PREPARER)
    ),
    session: AsyncSession = Depends(get_db_session),
) -> StpRunFundSummaryOut:
    fund = await _get_accessible_fund(session, principal, fund_id)
    summary = await run_stp_for_fund(
        session,
        fund=fund,
        actor_id=principal.user_id,
        actor_role=principal.role.value,
        trigger_reason="stp.manual_recompute",
    )
    return StpRunFundSummaryOut(
        fund_id=summary.fund_id,
        fund_code=summary.fund_code,
        fund_name=summary.fund_name,
        template_id=summary.template_id,
        template_name=summary.template_name,
        template_version=summary.template_version,
        statements_generated=summary.statements_generated,
        workpapers_computed=summary.workpapers_computed,
        cross_checks_passed=summary.cross_checks_passed,
        cross_checks_total=summary.cross_checks_total,
        unmapped_accounts=summary.unmapped_accounts,
        net_assets=str(summary.net_assets),
        primary_document_id=summary.primary_document_id,
    )


@router.post(
    "/funds/{fund_id}/ingest",
    response_model=StpRunFundSummaryOut,
    status_code=status.HTTP_201_CREATED,
    operation_id="ingestFundRawFeed",
)
async def ingest_fund_raw_feed(
    fund_id: UUID,
    file: UploadFile = File(...),
    feed_type: FeedType = Form(default=FeedType.TRIAL_BALANCE),
    source_system: str = Form(default="Manual Upload"),
    auto_recompute: bool = Form(default=True),
    principal: AuthenticatedPrincipal = Depends(
        require_roles(UserRole.ADMIN, UserRole.CONTROLLER, UserRole.PREPARER)
    ),
    session: AsyncSession = Depends(get_db_session),
) -> StpRunFundSummaryOut:
    """Upload a real CSV or Excel Trial Balance or Holdings feed and immediately run STP."""
    fund = await _get_accessible_fund(session, principal, fund_id)
    period = (
        await session.execute(
            select(ReportingPeriod)
            .where(ReportingPeriod.fund_id == fund.id)
            .order_by(ReportingPeriod.period_end.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if period is None:
        period = ReportingPeriod(
            tenant_id=fund.tenant_id,
            fund_id=fund.id,
            period_label="December 31, 2025",
            period_start=date(2025, 1, 1),
            period_end=date(2025, 12, 31),
        )
        session.add(period)
        await session.flush()

    content = await file.read()
    try:
        batch = await ingest_raw_feed(
            session,
            fund=fund,
            period=period,
            feed_type=feed_type,
            filename=file.filename or "upload.csv",
            content=content,
            source_system=source_system,
            actor_id=principal.user_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    await record_audit_event(
        session,
        tenant_id=fund.tenant_id,
        actor_id=principal.user_id,
        actor_role=principal.role.value,
        action="raw.feed_ingested",
        target_type="ingestion_batch",
        target_id=str(batch.id),
        payload={
            "fund_code": fund.fund_code,
            "feed_type": feed_type.value,
            "filename": batch.filename,
            "row_count": batch.row_count,
            "checksum": batch.checksum_sha256[:16],
        },
    )

    if auto_recompute:
        summary = await run_stp_for_fund(
            session,
            fund=fund,
            actor_id=principal.user_id,
            actor_role=principal.role.value,
            period_id=period.id,
            trigger_reason="stp.auto_after_ingest",
        )
    else:
        resolved = await resolve_effective_template(session, fund)
        summary = type(
            "S",
            (),
            dict(
                fund_id=fund.id,
                fund_code=fund.fund_code,
                fund_name=fund.name,
                template_id=resolved.effective_template_id,
                template_name=resolved.effective_template_name,
                template_version=resolved.effective_template_version,
                statements_generated=0,
                workpapers_computed=0,
                cross_checks_passed=0,
                cross_checks_total=0,
                unmapped_accounts=0,
                net_assets=fund.net_assets,
                primary_document_id=None,
            ),
        )()

    return StpRunFundSummaryOut(
        fund_id=summary.fund_id,
        fund_code=summary.fund_code,
        fund_name=summary.fund_name,
        template_id=summary.template_id,
        template_name=summary.template_name,
        template_version=summary.template_version,
        statements_generated=summary.statements_generated,
        workpapers_computed=summary.workpapers_computed,
        cross_checks_passed=summary.cross_checks_passed,
        cross_checks_total=summary.cross_checks_total,
        unmapped_accounts=summary.unmapped_accounts,
        net_assets=str(summary.net_assets),
        primary_document_id=summary.primary_document_id,
    )


@router.get("/feeds", response_model=list[IngestionFeedOut], operation_id="listIngestionFeeds")
async def list_ingestion_feeds(
    fund_group_id: UUID | None = Query(default=None),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    session: AsyncSession = Depends(get_db_session),
) -> list[IngestionFeedOut]:
    """List real raw Trial Balance & Holdings ingestion batches for the Data Hub."""
    query = select(IngestionBatch).order_by(IngestionBatch.created_at.desc()).limit(200)
    if fund_group_id is not None:
        _assert_group_access(principal, fund_group_id)
        query = query.where(IngestionBatch.fund_group_id == fund_group_id)
    elif principal.is_group_scoped:
        query = query.where(IngestionBatch.fund_group_id.in_(principal.allowed_fund_group_ids))

    batches = list((await session.execute(query)).scalars().all())
    if not batches:
        return []

    fund_ids = list({b.fund_id for b in batches})
    funds = (await session.execute(select(Fund).where(Fund.id.in_(fund_ids)))).scalars().all()
    fund_map = {f.id: f for f in funds}

    group_ids = list({b.fund_group_id for b in batches if b.fund_group_id})
    group_map: dict[UUID, str] = {}
    if group_ids:
        groups = (
            await session.execute(
                select(FundGroup.id, FundGroup.group_name).where(FundGroup.id.in_(group_ids))
            )
        ).all()
        group_map = {r[0]: r[1] for r in groups}

    out: list[IngestionFeedOut] = []
    for b in batches:
        f = fund_map.get(b.fund_id)
        if f is None:
            continue
        out.append(
            IngestionFeedOut(
                id=b.id,
                fund_id=b.fund_id,
                fund_code=f.fund_code,
                fund_name=f.name,
                client_name=f.client_name,
                fund_group_id=b.fund_group_id,
                fund_group_name=group_map.get(b.fund_group_id) if b.fund_group_id else None,
                feed_type=b.feed_type,
                source_system=b.source_system,
                filename=b.filename,
                row_count=b.row_count,
                status=b.status,
                checksum_sha256=b.checksum_sha256,
                created_at=b.created_at,
            )
        )
    return out


@router.get("/defaults", operation_id="getStpDefaults")
async def get_stp_defaults(
    _principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    return {
        "formatting": DEFAULT_FORMATTING,
        "mapping_rules": DEFAULT_MAPPING_RULES,
        "workpaper_rules": DEFAULT_WORKPAPER_RULES,
    }
