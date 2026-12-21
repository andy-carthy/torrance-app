"""Automated SEC EDGAR Onboarding API (N-CSR & Prospectus -> Fund, Statements, Notes, Style, Sidewinder)."""

from collections import OrderedDict
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_audit_event
from app.core.auth import AuthenticatedPrincipal, get_current_principal, require_roles
from app.core.database import get_db_session
from app.core.decimal import quantize_money
from app.core.storage import StorageAdapter, get_storage_adapter, tenant_object_key
from app.engines.sec_edgar import (
    CURATED_SAMPLE_CIKS,
    SecEdgarClient,
    SecFilingCandidate,
    normalize_cik,
    pick_best_filing_candidate,
)
from app.engines.sec_parser import discover_filing_funds, parse_sec_filing_html
from app.models.fs import Statement, StatementLine, StatementSourceType
from app.models.raw import SecFiling, SecFilingCategory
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
    StyleLibrary,
)

router = APIRouter(prefix="/onboarding", tags=["onboarding"])

# Small in-memory LRU cache (max 4 recent EDGAR downloads) so Inspect -> Import avoids re-downloading 20MB+ filings.
_FILING_DOWNLOAD_CACHE: OrderedDict[tuple[str, str], tuple[bytes, str]] = OrderedDict()
_MAX_CACHED_FILINGS = 4


def _cache_get(cik10: str, accession: str) -> tuple[bytes, str] | None:
    key = (cik10, accession)
    val = _FILING_DOWNLOAD_CACHE.get(key)
    if val is not None:
        _FILING_DOWNLOAD_CACHE.move_to_end(key)
    return val


def _cache_put(cik10: str, accession: str, raw_bytes: bytes, source_url: str) -> None:
    key = (cik10, accession)
    _FILING_DOWNLOAD_CACHE[key] = (raw_bytes, source_url)
    _FILING_DOWNLOAD_CACHE.move_to_end(key)
    while len(_FILING_DOWNLOAD_CACHE) > _MAX_CACHED_FILINGS:
        _FILING_DOWNLOAD_CACHE.popitem(last=False)


class SampleCikItem(BaseModel):
    cik: str
    name: str
    hint: str


class SecFilingOptionResponse(BaseModel):
    accession_number: str
    form_type: str
    filing_category: SecFilingCategory
    filing_date: date | None
    report_date: date | None
    primary_document: str
    description: str
    source_url: str


class SecLookupResponse(BaseModel):
    cik: str
    entity_name: str
    entity_type: str
    sic_description: str
    fiscal_year_end: str | None
    state_of_incorporation: str | None
    filings: list[SecFilingOptionResponse]


class DiscoveredFundItem(BaseModel):
    index: int
    fund_name: str
    detected_statements: list[str]
    has_notes: bool
    is_combined_trust: bool


class SecInspectResponse(BaseModel):
    cik: str
    entity_name: str
    accession_number: str
    form_type: str
    filing_category: SecFilingCategory
    raw_size_bytes: int
    funds: list[DiscoveredFundItem]


class SecImportRequest(BaseModel):
    cik: str = Field(min_length=1, max_length=20)
    filing_category: SecFilingCategory = SecFilingCategory.N_CSR
    accession_number: str | None = None
    fund_section_index: int = Field(default=0, ge=0, le=50)


class OnboardingSummaryResponse(BaseModel):
    fund_id: UUID
    fund_code: str
    fund_name: str
    lifecycle_status: str
    period_id: UUID
    period_label: str
    sec_filing_id: UUID
    form_type: str
    filing_category: SecFilingCategory
    document_id: UUID
    style_library_id: UUID
    statement_count: int
    note_count: int
    moniker_count: int
    steps_completed: list[str]


def get_sec_client() -> SecEdgarClient:
    return SecEdgarClient()


def _build_fund_code(cik10: str, fund_section_index: int, multi_fund: bool) -> str:
    base = f"SEC-{cik10[-6:]}"
    if multi_fund:
        return f"{base}-F{fund_section_index + 1}"
    return base


async def _persist_imported_filing(
    *,
    session: AsyncSession,
    storage: StorageAdapter,
    principal: AuthenticatedPrincipal,
    cik10: str,
    entity_name: str,
    accession_number: str,
    form_type: str,
    filing_category: SecFilingCategory,
    filing_date: date | None,
    report_date: date | None,
    primary_document: str,
    source_url: str,
    raw_bytes: bytes,
    fund_section_index: int = 0,
) -> OnboardingSummaryResponse:
    effective_date = report_date or filing_date or date.today()
    period_label = effective_date.strftime("%B %d, %Y")
    period_start = date(effective_date.year, 1, 1)

    parsed = parse_sec_filing_html(
        raw_bytes,
        category=filing_category,
        form_type=form_type,
        entity_name=entity_name,
        period_label=period_label,
        fund_section_index=fund_section_index,
    )
    resolved_fund_name = (parsed.selected_fund_name or entity_name).strip()
    is_multi_fund = len(parsed.discovered_funds) > 1

    # 1. Archive immutable raw filing in S3-compatible object storage
    storage_key = tenant_object_key(
        principal.tenant_id,
        f"sec/{cik10}/{accession_number}",
        primary_document,
    )
    storage.put_bytes(storage_key, raw_bytes, content_type="text/html; charset=utf-8")

    # 2. Create or reuse ref.funds anchor (lifecycle_status = CONFIGURING)
    fund_code = _build_fund_code(cik10, fund_section_index, is_multi_fund)
    fund = (
        await session.execute(select(Fund).where(Fund.fund_code == fund_code))
    ).scalar_one_or_none()
    if fund is None:
        fund = Fund(
            tenant_id=principal.tenant_id,
            fund_code=fund_code,
            name=resolved_fund_name,
            client_name=entity_name,
            series=f"CIK {cik10}",
            fund_type=parsed.detected_fund_type,
            lifecycle_status=FundLifecycleStatus.CONFIGURING.value,
            publishing_mode=PublishingMode.FULL.value,
            base_currency="USD",
            net_assets=quantize_money(parsed.detected_net_assets or Decimal("0.0000")),
        )
        session.add(fund)
        await session.flush()
    else:
        if resolved_fund_name and fund.name != resolved_fund_name:
            fund.name = resolved_fund_name
        if parsed.detected_net_assets and parsed.detected_net_assets > Decimal("0"):
            fund.net_assets = quantize_money(parsed.detected_net_assets)

    # 3. Create or reuse reporting period
    period = (
        await session.execute(
            select(ReportingPeriod).where(
                ReportingPeriod.fund_id == fund.id,
                ReportingPeriod.period_end == effective_date,
            )
        )
    ).scalar_one_or_none()
    if period is None:
        period = ReportingPeriod(
            tenant_id=principal.tenant_id,
            fund_id=fund.id,
            period_label=period_label,
            period_start=period_start,
            period_end=effective_date,
            status=PeriodStatus.OPEN.value,
        )
        session.add(period)
        await session.flush()

    # 4. Record immutable raw.sec_filings metadata (reuse if same accession already imported)
    sec_filing = (
        await session.execute(
            select(SecFiling).where(SecFiling.accession_number == accession_number)
        )
    ).scalar_one_or_none()
    if sec_filing is None:
        sec_filing = SecFiling(
            tenant_id=principal.tenant_id,
            fund_id=fund.id,
            cik=cik10,
            entity_name=entity_name,
            accession_number=accession_number,
            form_type=form_type,
            filing_category=filing_category.value,
            filing_date=filing_date,
            report_date=report_date,
            primary_document=primary_document,
            source_url=source_url,
            storage_key=storage_key,
            raw_size_bytes=len(raw_bytes),
        )
        session.add(sec_filing)
        await session.flush()

    # 5. Persist extracted Style Library
    style_lib = StyleLibrary(
        tenant_id=principal.tenant_id,
        name=f"{entity_name} — {form_type} Style",
        is_default=False,
        tokens_json=parsed.style_tokens,
        source_sec_filing_id=sec_filing.id,
    )
    session.add(style_lib)
    await session.flush()

    # 6. Persist extracted Statements & Statement Lines (fs schema)
    created_stmt_ids: list[str] = []
    for s_idx, stmt in enumerate(parsed.statements):
        db_stmt = Statement(
            tenant_id=principal.tenant_id,
            fund_id=fund.id,
            period_id=period.id,
            sec_filing_id=sec_filing.id,
            statement_type=stmt.statement_type.value,
            title=stmt.title,
            subtitle=stmt.subtitle,
            source_type=StatementSourceType.SEC_IMPORT.value,
            columns_json=stmt.columns,
            display_order=s_idx,
        )
        session.add(db_stmt)
        await session.flush()
        created_stmt_ids.append(str(db_stmt.id))

        for line in stmt.lines:
            session.add(
                StatementLine(
                    tenant_id=principal.tenant_id,
                    statement_id=db_stmt.id,
                    row_order=line.row_order,
                    row_type=line.row_type.value,
                    indent_level=line.indent_level,
                    label=line.label,
                    primary_amount=line.primary_amount,
                    values_json=line.values,
                    source_lineage_json=line.source_lineage,
                )
            )

    # 7. Persist extracted Notes Library (sidewinder.notes)
    created_note_ids: list[str] = []
    for n_idx, note in enumerate(parsed.notes):
        db_note = SidewinderNote(
            tenant_id=principal.tenant_id,
            fund_id=fund.id,
            sec_filing_id=sec_filing.id,
            note_key=note.note_key,
            title=note.title,
            category=note.category,
            display_order=n_idx,
            body_template=note.body_template,
            detected_monikers_json=note.detected_monikers,
        )
        session.add(db_note)
        await session.flush()
        created_note_ids.append(str(db_note.id))

    # 8. Assemble Canonical Document IR in sidewinder.documents
    doc_type = (
        SidewinderDocumentType.PROSPECTUS
        if filing_category == SecFilingCategory.PROSPECTUS
        else SidewinderDocumentType.SHAREHOLDER_REPORT
    )
    doc_title = (
        f"Statutory Prospectus ({form_type})"
        if filing_category == SecFilingCategory.PROSPECTUS
        else f"Shareholder Report & Financial Statements ({form_type})"
    )
    ir_payload: dict[str, Any] = {
        "version": "1.0",
        "source": "sec_edgar",
        "sec_form": form_type,
        "cik": cik10,
        "accession_number": accession_number,
        "fund_section_index": fund_section_index,
        "selected_fund_name": resolved_fund_name,
        "statement_ids": created_stmt_ids,
        "note_ids": created_note_ids,
    }
    doc = SidewinderDocument(
        tenant_id=principal.tenant_id,
        fund_id=fund.id,
        period_id=period.id,
        style_library_id=style_lib.id,
        sec_filing_id=sec_filing.id,
        title=doc_title,
        document_type=doc_type.value,
        status=SidewinderDocumentStatus.DRAFT.value,
        moniker_values_json=parsed.monikers,
        ir_json=ir_payload,
    )
    session.add(doc)
    await session.flush()

    await record_audit_event(
        session,
        tenant_id=principal.tenant_id,
        actor_id=principal.user_id,
        actor_role=principal.role.value,
        action="onboarding.sec_filing_imported",
        target_type="sidewinder_document",
        target_id=str(doc.id),
        payload={
            "cik": cik10,
            "accession_number": accession_number,
            "form_type": form_type,
            "filing_category": filing_category.value,
            "fund_id": str(fund.id),
            "fund_name": resolved_fund_name,
            "fund_section_index": fund_section_index,
            "statements": len(created_stmt_ids),
            "notes": len(created_note_ids),
        },
    )

    return OnboardingSummaryResponse(
        fund_id=fund.id,
        fund_code=fund.fund_code,
        fund_name=fund.name,
        lifecycle_status=fund.lifecycle_status,
        period_id=period.id,
        period_label=period.period_label,
        sec_filing_id=sec_filing.id,
        form_type=form_type,
        filing_category=filing_category,
        document_id=doc.id,
        style_library_id=style_lib.id,
        statement_count=len(created_stmt_ids),
        note_count=len(created_note_ids),
        moniker_count=len(parsed.monikers),
        steps_completed=[
            f"Fetched SEC {form_type} ({accession_number})",
            "Archived raw filing to object storage",
            f"Harvested fund '{fund.name}' ({fund.fund_code} · {fund.lifecycle_status})",
            f"Extracted {len(created_stmt_ids)} GAAP statement/schedule tables",
            f"Built {len(created_note_ids)} structured Notes Library sections & {len(parsed.monikers)} monikers",
            "Extracted Style Library & compiled Sidewinder Document IR",
        ],
    )


@router.get("/sec/samples", response_model=list[SampleCikItem], operation_id="listSecSamples")
async def list_sec_samples(
    _principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> list[SampleCikItem]:
    return [SampleCikItem(**item) for item in CURATED_SAMPLE_CIKS]


@router.get("/sec/lookup", response_model=SecLookupResponse, operation_id="lookupSecEntity")
async def lookup_sec_entity(
    cik: str = Query(min_length=1, max_length=20),
    category: SecFilingCategory | None = Query(default=None),
    _principal: AuthenticatedPrincipal = Depends(get_current_principal),
    sec_client: SecEdgarClient = Depends(get_sec_client),
) -> SecLookupResponse:
    try:
        profile = await sec_client.lookup_entity(cik, category_filter=category)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    except httpx.HTTPStatusError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND
            if exc.response.status_code == 404
            else status.HTTP_502_BAD_GATEWAY,
            detail=f"SEC EDGAR returned HTTP {exc.response.status_code} for CIK {cik}",
        ) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Unable to reach SEC EDGAR: {exc}",
        ) from exc

    return SecLookupResponse(
        cik=profile.cik,
        entity_name=profile.entity_name,
        entity_type=profile.entity_type,
        sic_description=profile.sic_description,
        fiscal_year_end=profile.fiscal_year_end,
        state_of_incorporation=profile.state_of_incorporation,
        filings=[
            SecFilingOptionResponse(
                accession_number=f.accession_number,
                form_type=f.form_type,
                filing_category=f.filing_category,
                filing_date=f.filing_date,
                report_date=f.report_date,
                primary_document=f.primary_document,
                description=f.description,
                source_url=f.source_url,
            )
            for f in profile.filings
        ],
    )


@router.get("/sec/inspect", response_model=SecInspectResponse, operation_id="inspectSecFiling")
async def inspect_sec_filing(
    cik: str = Query(min_length=1, max_length=20),
    accession_number: str = Query(min_length=5, max_length=40),
    category: SecFilingCategory = Query(default=SecFilingCategory.N_CSR),
    _principal: AuthenticatedPrincipal = Depends(get_current_principal),
    sec_client: SecEdgarClient = Depends(get_sec_client),
) -> SecInspectResponse:
    """Download (and cache) an SEC filing to discover all individual Funds/Series and statements inside it."""
    try:
        profile = await sec_client.lookup_entity(cik, category_filter=category)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Failed to query SEC EDGAR for CIK {cik}: {exc}",
        ) from exc

    target = next((f for f in profile.filings if f.accession_number == accession_number), None)
    if target is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Accession {accession_number} not found in recent {category.value} filings for CIK {profile.cik}",
        )

    cached = _cache_get(profile.cik, target.accession_number)
    if cached is not None:
        raw_bytes, _source_url = cached
    else:
        try:
            raw_bytes, source_url = await sec_client.fetch_filing_bytes(
                profile.cik, target.accession_number, target.primary_document
            )
            _cache_put(profile.cik, target.accession_number, raw_bytes, source_url)
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"Failed to download SEC filing document: {exc}",
            ) from exc

    discovered = discover_filing_funds(
        raw_bytes,
        category=target.filing_category,
        entity_name=profile.entity_name,
    )
    return SecInspectResponse(
        cik=profile.cik,
        entity_name=profile.entity_name,
        accession_number=target.accession_number,
        form_type=target.form_type,
        filing_category=target.filing_category,
        raw_size_bytes=len(raw_bytes),
        funds=[
            DiscoveredFundItem(
                index=f.index,
                fund_name=f.fund_name,
                detected_statements=f.detected_statements,
                has_notes=f.has_notes,
                is_combined_trust=f.is_combined_trust,
            )
            for f in discovered
        ],
    )


@router.post(
    "/sec/import",
    response_model=OnboardingSummaryResponse,
    status_code=status.HTTP_201_CREATED,
    operation_id="importSecFiling",
)
async def import_sec_filing(
    body: SecImportRequest,
    principal: AuthenticatedPrincipal = Depends(
        require_roles(UserRole.ADMIN, UserRole.CONTROLLER, UserRole.PREPARER)
    ),
    session: AsyncSession = Depends(get_db_session),
    storage: StorageAdapter = Depends(get_storage_adapter),
    sec_client: SecEdgarClient = Depends(get_sec_client),
) -> OnboardingSummaryResponse:
    try:
        profile = await sec_client.lookup_entity(body.cik, category_filter=body.filing_category)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Failed to query SEC EDGAR for CIK {body.cik}: {exc}",
        ) from exc

    target: SecFilingCandidate | None = None
    if body.accession_number:
        target = next(
            (f for f in profile.filings if f.accession_number == body.accession_number),
            None,
        )
    elif profile.filings:
        target = pick_best_filing_candidate(profile.filings, body.filing_category)

    if target is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=(
                f"No {body.filing_category.value} HTML filings found on SEC EDGAR "
                f"for CIK {profile.cik}"
            ),
        )

    cached = _cache_get(profile.cik, target.accession_number)
    if cached is not None:
        raw_bytes, source_url = cached
    else:
        try:
            raw_bytes, source_url = await sec_client.fetch_filing_bytes(
                profile.cik, target.accession_number, target.primary_document
            )
            _cache_put(profile.cik, target.accession_number, raw_bytes, source_url)
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"Failed to download SEC filing document: {exc}",
            ) from exc

    return await _persist_imported_filing(
        session=session,
        storage=storage,
        principal=principal,
        cik10=profile.cik,
        entity_name=profile.entity_name,
        accession_number=target.accession_number,
        form_type=target.form_type,
        filing_category=target.filing_category,
        filing_date=target.filing_date,
        report_date=target.report_date,
        primary_document=target.primary_document,
        source_url=source_url,
        raw_bytes=raw_bytes,
        fund_section_index=body.fund_section_index,
    )


@router.post(
    "/sec/import-html",
    response_model=OnboardingSummaryResponse,
    status_code=status.HTTP_201_CREATED,
    operation_id="importSecFilingHtml",
)
async def import_sec_filing_html(
    cik: str = Form(...),
    entity_name: str = Form(...),
    form_type: str = Form("N-CSR"),
    filing_category: SecFilingCategory = Form(SecFilingCategory.N_CSR),
    accession_number: str = Form(...),
    report_date: date | None = Form(default=None),
    fund_section_index: int = Form(0),
    file: UploadFile = File(...),
    principal: AuthenticatedPrincipal = Depends(
        require_roles(UserRole.ADMIN, UserRole.CONTROLLER, UserRole.PREPARER)
    ),
    session: AsyncSession = Depends(get_db_session),
    storage: StorageAdapter = Depends(get_storage_adapter),
) -> OnboardingSummaryResponse:
    try:
        cik10 = normalize_cik(cik)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc

    raw_bytes = await file.read()
    if not raw_bytes:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Uploaded file is empty")

    filename = file.filename or "filing.htm"
    return await _persist_imported_filing(
        session=session,
        storage=storage,
        principal=principal,
        cik10=cik10,
        entity_name=entity_name.strip(),
        accession_number=accession_number.strip(),
        form_type=form_type.strip(),
        filing_category=filing_category,
        filing_date=report_date,
        report_date=report_date,
        primary_document=filename,
        source_url=f"upload://{filename}",
        raw_bytes=raw_bytes,
        fund_section_index=fund_section_index,
    )
