"""Automated SEC EDGAR Onboarding API.

Supports:
  - Entity lookup + registration form detection (N-1A, N-2, S-6)
  - Full-filing inspection discovering all Funds/Series, Item 7 GAAP statements, Notes,
    and Item 1 per-class Tailored Shareholder Reports (TSRs)
  - Confirmed batch onboarding (onboard all funds or remove individual funds), running
    full Notes & Moniker analysis per fund and building per-class Sidewinder TSRs for N-1A filers
"""

import asyncio
import json
import re
from collections import OrderedDict
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import httpx
from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Response,
    UploadFile,
    status,
)
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_audit_event
from app.core.auth import AuthenticatedPrincipal, get_current_principal, require_roles
from app.core.database import get_db_session, session_scope, set_tenant_rls_context
from app.core.decimal import quantize_money
from app.core.storage import StorageAdapter, get_storage_adapter, tenant_object_key
from app.engines.bulk_classifier import inspect_uploaded_batch
from app.engines.document_parser import (
    SUPPORTED_UPLOAD_EXTENSIONS,
    UploadedFilePayload,
    parse_uploaded_documents,
)
from app.engines.onboarding_stp_bridge import (
    build_sample_stp_zip_bytes,
    ensure_fund_group_and_template,
    ingest_and_run_stp_during_onboarding,
    split_raw_stp_payloads,
)
from app.engines.sec_edgar import (
    CURATED_SAMPLE_CIKS,
    SecEdgarClient,
    SecFilingCandidate,
    describe_filing_purpose,
    normalize_cik,
    pick_best_filing_candidate,
)
from app.engines.sec_parser import (
    DiscoveredFundSection,
    ParsedTsrReport,
    detect_filing_html_signals,
    discover_filing_funds,
    parse_sec_filing_html,
)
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

# Small in-memory LRU cache (max 4 recent EDGAR downloads) so Inspect -> Confirm Batch avoids re-downloading 25MB+ filings.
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
    registration_form: str = "UNKNOWN"
    filings: list[SecFilingOptionResponse]


class DiscoveredShareClassItem(BaseModel):
    class_name: str
    ticker: str | None = None
    cost_per_10k: str | None = None
    expense_ratio: str | None = None


class DiscoveredFundItem(BaseModel):
    index: int
    fund_name: str
    detected_statements: list[str]
    has_notes: bool
    is_combined_trust: bool
    share_classes: list[DiscoveredShareClassItem] = Field(default_factory=list)


class SecInspectResponse(BaseModel):
    cik: str
    entity_name: str
    accession_number: str
    form_type: str
    filing_category: SecFilingCategory
    registration_form: str
    filing_purpose: str
    is_n1a_filer: bool
    will_build_tsr: bool
    total_tsr_classes: int
    raw_size_bytes: int
    funds: list[DiscoveredFundItem]


class SecImportRequest(BaseModel):
    cik: str = Field(min_length=1, max_length=20)
    filing_category: SecFilingCategory = SecFilingCategory.N_CSR
    accession_number: str | None = None
    fund_section_index: int = Field(default=0, ge=0, le=50)
    build_tsr_per_class: bool = True
    fund_group_id: UUID | None = None
    new_fund_group_name: str | None = None
    template_id: UUID | None = None
    auto_create_group_template: bool = True


class SecBatchImportRequest(BaseModel):
    cik: str = Field(min_length=1, max_length=20)
    filing_category: SecFilingCategory = SecFilingCategory.N_CSR
    accession_number: str | None = None
    fund_indices: list[int] | None = None
    build_tsr_per_class: bool = True
    fund_group_id: UUID | None = None
    new_fund_group_name: str | None = None
    template_id: UUID | None = None
    auto_create_group_template: bool = True


class TsrDocumentRef(BaseModel):
    document_id: UUID
    class_name: str
    ticker: str | None = None
    title: str


class OnboardingSummaryResponse(BaseModel):
    fund_id: UUID
    fund_code: str
    fund_name: str
    lifecycle_status: str
    period_id: UUID
    period_label: str
    sec_filing_id: UUID | None = None
    form_type: str
    filing_category: SecFilingCategory | None = None
    regulatory_regime: str | None = None
    fund_structure: str | None = None
    source_formats: list[str] = Field(default_factory=list)
    document_id: UUID
    style_library_id: UUID
    statement_count: int
    note_count: int
    moniker_count: int
    tsr_documents: list[TsrDocumentRef] = Field(default_factory=list)
    steps_completed: list[str]
    fund_group_id: UUID | None = None
    fund_group_name: str | None = None
    template_id: UUID | None = None
    template_name: str | None = None
    stp_executed: bool = False
    tb_rows_ingested: int = 0
    holdings_ingested: int = 0
    cross_checks_passed: int = 0
    cross_checks_total: int = 0


class BatchOnboardingSummaryResponse(BaseModel):
    cik: str
    entity_name: str
    accession_number: str
    form_type: str
    filing_category: SecFilingCategory
    registration_form: str
    filing_purpose: str
    is_n1a_filer: bool
    total_funds_onboarded: int
    total_statements: int
    total_notes: int
    total_tsr_documents: int
    fund_group_id: UUID | None = None
    fund_group_name: str | None = None
    template_id: UUID | None = None
    template_name: str | None = None
    funds: list[OnboardingSummaryResponse]


REGULATORY_REGIME_META: dict[str, tuple[str, str, str]] = {
    "EXEMPT_PRIVATE": (
        "Exempt / Private Fund (Reg D · 3(c)(1)/3(c)(7))",
        "Exempt / Private",
        "PVT",
    ),
    "NON_US_OFFSHORE": (
        "Non-U.S. / Offshore (Cayman / UCITS / AIFMD)",
        "Offshore / Non-U.S.",
        "OFF",
    ),
    "NON_SEC_INSTITUTIONAL": (
        "Non-SEC Institutional (CIT / CPO-CTA / SMA)",
        "Institutional",
        "INST",
    ),
    "SEC_REGISTERED": (
        "SEC Registered (1940 Act · OEF / ETF / CEF / BDC)",
        "1940 Act",
        "REG",
    ),
}

DOCUMENT_PURPOSE_META: dict[str, tuple[str, str]] = {
    "ANNUAL_FINANCIALS": ("Annual Financial Statements", "Annual Report"),
    "INTERIM_FINANCIALS": ("Semi-Annual / Interim Financial Statements", "Interim Report"),
    "QUARTERLY_REPORT": ("Quarterly Investor / Partner Report", "Quarterly Report"),
    "OFFERING_DOC": ("Offering Memorandum / PPM / Prospectus", "Offering Doc"),
    "EXCEL_STATEMENTS": ("Financial Statements Workbook (Excel Direct)", "Excel Direct"),
}

UPLOAD_CONTENT_TYPES: dict[str, str] = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".xlsm": "application/vnd.ms-excel.sheet.macroEnabled.12",
    ".csv": "text/csv",
}


def get_sec_client() -> SecEdgarClient:
    return SecEdgarClient()


def _build_fund_code(cik10: str, fund_section_index: int, multi_fund: bool) -> str:
    base = f"SEC-{cik10[-6:]}"
    if multi_fund:
        return f"{base}-F{fund_section_index + 1}"
    return base


def _build_upload_fund_code(prefix: str, fund_name: str, explicit_code: str | None) -> str:
    if explicit_code and explicit_code.strip():
        cleaned = re.sub(r"[^A-Za-z0-9\-_]+", "-", explicit_code.strip().upper()).strip("-")
        if cleaned:
            return cleaned[:64]
    slug = re.sub(r"[^A-Za-z0-9]+", "", fund_name.upper())[:8] or "FUND"
    return f"{prefix}-{slug}-{uuid4().hex[:4].upper()}"


async def _upsert_sidewinder_document(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    fund_id: UUID,
    period_id: UUID,
    style_library_id: UUID,
    sec_filing_id: UUID | None,
    title: str,
    document_type: SidewinderDocumentType,
    moniker_values: dict[str, str],
    ir_payload: dict[str, Any],
) -> SidewinderDocument:
    """Create or update in place when re-importing the same filing/fund/document title."""
    stmt = select(SidewinderDocument).where(
        SidewinderDocument.fund_id == fund_id,
        SidewinderDocument.document_type == document_type.value,
        SidewinderDocument.title == title,
    )
    if sec_filing_id is not None:
        stmt = stmt.where(SidewinderDocument.sec_filing_id == sec_filing_id)
    else:
        stmt = stmt.where(
            SidewinderDocument.sec_filing_id.is_(None),
            SidewinderDocument.period_id == period_id,
        )
    existing = (await session.execute(stmt)).scalar_one_or_none()
    if existing is not None:
        existing.period_id = period_id
        existing.style_library_id = style_library_id
        existing.moniker_values_json = moniker_values
        existing.ir_json = ir_payload
        await session.flush()
        return existing

    doc = SidewinderDocument(
        tenant_id=tenant_id,
        fund_id=fund_id,
        period_id=period_id,
        style_library_id=style_library_id,
        sec_filing_id=sec_filing_id,
        title=title,
        document_type=document_type.value,
        status=SidewinderDocumentStatus.DRAFT.value,
        moniker_values_json=moniker_values,
        ir_json=ir_payload,
    )
    session.add(doc)
    await session.flush()
    return doc


async def _persist_tsr_document(
    session: AsyncSession,
    *,
    principal: AuthenticatedPrincipal,
    fund: Fund,
    period: ReportingPeriod,
    sec_filing: SecFiling,
    style_lib: StyleLibrary,
    tsr: ParsedTsrReport,
    form_type: str,
    registration_form: str,
    cik10: str,
    accession_number: str,
) -> TsrDocumentRef:
    tsr_stmt_ids: list[str] = []
    for s_idx, stmt in enumerate(tsr.statements):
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
        tsr_stmt_ids.append(str(db_stmt.id))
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

    tsr_note_ids: list[str] = []
    for n_idx, note in enumerate(tsr.notes):
        db_note = SidewinderNote(
            tenant_id=principal.tenant_id,
            fund_id=fund.id,
            sec_filing_id=sec_filing.id,
            note_key=f"tsr_{tsr.class_name.lower().replace(' ', '_')[:24]}_{note.note_key}"[:80],
            title=note.title,
            category=note.category,
            display_order=n_idx,
            body_template=note.body_template,
            detected_monikers_json=note.detected_monikers,
        )
        session.add(db_note)
        await session.flush()
        tsr_note_ids.append(str(db_note.id))

    doc_title = (
        f"TSR — {tsr.class_name} ({tsr.ticker})"
        if tsr.ticker
        else f"TSR — {tsr.class_name}"
    )
    ir_payload: dict[str, Any] = {
        "version": "1.0",
        "source": "sec_edgar_tsr",
        "sec_form": form_type,
        "registration_form": registration_form,
        "cik": cik10,
        "accession_number": accession_number,
        "share_class": tsr.class_name,
        "ticker": tsr.ticker,
        "statement_ids": tsr_stmt_ids,
        "note_ids": tsr_note_ids,
    }
    tsr_doc = await _upsert_sidewinder_document(
        session,
        tenant_id=principal.tenant_id,
        fund_id=fund.id,
        period_id=period.id,
        style_library_id=style_lib.id,
        sec_filing_id=sec_filing.id,
        title=doc_title,
        document_type=SidewinderDocumentType.TSR,
        moniker_values=tsr.monikers,
        ir_payload=ir_payload,
    )
    return TsrDocumentRef(
        document_id=tsr_doc.id,
        class_name=tsr.class_name,
        ticker=tsr.ticker,
        title=doc_title,
    )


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
    build_tsr: bool = False,
    registration_form: str = "UNKNOWN",
    discovered: list[DiscoveredFundSection] | None = None,
    skip_storage_upload: bool = False,
    fund_group_id: UUID | None = None,
    new_fund_group_name: str | None = None,
    template_id: UUID | None = None,
    auto_create_group_template: bool = True,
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
        build_tsr=build_tsr,
        discovered=discovered,
    )
    resolved_fund_name = (parsed.selected_fund_name or entity_name).strip()
    is_multi_fund = len(parsed.discovered_funds) > 1

    # Detect scale from harvested statement subtitles for auto-template seeding
    detected_scale = "EXACT"
    for st in parsed.statements:
        sub = (st.subtitle or "").lower()
        if "million" in sub:
            detected_scale = "MILLIONS"
            break
        if "thousand" in sub:
            detected_scale = "THOUSANDS"
            break

    fund_group, bound_tpl = await ensure_fund_group_and_template(
        session,
        principal=principal,
        client_name=entity_name,
        group_name=new_fund_group_name or f"{entity_name} Trust",
        regime="US_1940_ACT",
        accounting_standard="US_GAAP_ASC946",
        fund_group_id=fund_group_id,
        new_fund_group_name=new_fund_group_name,
        template_id=template_id,
        auto_create_group_template=auto_create_group_template,
        detected_unit_scale=detected_scale,
        style_tokens=parsed.style_tokens,
    )

    # 1. Archive immutable raw filing in S3-compatible object storage (once per accession in batch)
    storage_key = tenant_object_key(
        principal.tenant_id,
        f"sec/{cik10}/{accession_number}",
        primary_document,
    )
    if not skip_storage_upload:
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
            fund_group_id=fund_group.id,
        )
        session.add(fund)
        await session.flush()
    else:
        fund.fund_group_id = fund_group.id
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

    # 5. Persist extracted Style Library (reuse if already extracted for this filing)
    style_lib = (
        await session.execute(
            select(StyleLibrary).where(StyleLibrary.source_sec_filing_id == sec_filing.id)
        )
    ).scalars().first()
    if style_lib is None:
        style_lib = StyleLibrary(
            tenant_id=principal.tenant_id,
            name=f"{entity_name} — {form_type} Style",
            is_default=False,
            tokens_json=parsed.style_tokens,
            source_sec_filing_id=sec_filing.id,
        )
        session.add(style_lib)
        await session.flush()

    # 6. Persist extracted Item 7 GAAP Statements & Lines (fs schema)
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

    # 8. Assemble Canonical Document IR for the main Financial Report / Prospectus
    doc_type = (
        SidewinderDocumentType.PROSPECTUS
        if filing_category == SecFilingCategory.PROSPECTUS
        else SidewinderDocumentType.SHAREHOLDER_REPORT
    )
    doc_title = (
        f"Statutory Prospectus ({form_type})"
        if filing_category == SecFilingCategory.PROSPECTUS
        else f"Financial Statements & Notes ({form_type})"
    )
    ir_payload: dict[str, Any] = {
        "version": "1.0",
        "source": "sec_edgar",
        "sec_form": form_type,
        "registration_form": registration_form,
        "cik": cik10,
        "accession_number": accession_number,
        "fund_section_index": fund_section_index,
        "selected_fund_name": resolved_fund_name,
        "statement_ids": created_stmt_ids,
        "note_ids": created_note_ids,
    }
    doc = await _upsert_sidewinder_document(
        session,
        tenant_id=principal.tenant_id,
        fund_id=fund.id,
        period_id=period.id,
        style_library_id=style_lib.id,
        sec_filing_id=sec_filing.id,
        title=doc_title,
        document_type=doc_type,
        moniker_values=parsed.monikers,
        ir_payload=ir_payload,
    )

    # 9. Build dedicated Sidewinder TSR documents for every Share Class (N-1A N-CSR filers)
    tsr_refs: list[TsrDocumentRef] = []
    for tsr in parsed.tsr_reports:
        tsr_ref = await _persist_tsr_document(
            session,
            principal=principal,
            fund=fund,
            period=period,
            sec_filing=sec_filing,
            style_lib=style_lib,
            tsr=tsr,
            form_type=form_type,
            registration_form=registration_form,
            cik10=cik10,
            accession_number=accession_number,
        )
        tsr_refs.append(tsr_ref)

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
            "tsr_classes": len(tsr_refs),
        },
    )

    steps = [
        f"Fetched SEC {form_type} ({accession_number})",
        "Archived raw filing to object storage",
        f"Onboarded fund '{fund.name}' ({fund.fund_code} · {fund.lifecycle_status})",
        f"Extracted {len(created_stmt_ids)} GAAP statement/schedule tables",
        f"Analyzed {len(created_note_ids)} structured Notes & {len(parsed.monikers)} monikers",
    ]
    if tsr_refs:
        steps.append(f"Built {len(tsr_refs)} per-class Tailored Shareholder Reports (TSR)")
    else:
        steps.append("Extracted Style Library & compiled Sidewinder Document IR")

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
        tsr_documents=tsr_refs,
        steps_completed=steps,
        fund_group_id=fund_group.id,
        fund_group_name=fund_group.group_name,
        template_id=bound_tpl.id if bound_tpl else None,
        template_name=bound_tpl.name if bound_tpl else None,
    )


async def _fetch_or_cached(
    sec_client: SecEdgarClient,
    cik10: str,
    target: SecFilingCandidate,
) -> tuple[bytes, str]:
    cached = _cache_get(cik10, target.accession_number)
    if cached is not None:
        return cached
    raw_bytes, source_url = await sec_client.fetch_filing_bytes(
        cik10, target.accession_number, target.primary_document
    )
    _cache_put(cik10, target.accession_number, raw_bytes, source_url)
    return raw_bytes, source_url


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
        registration_form=profile.registration_form,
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
    accession_number: str | None = Query(default=None, max_length=40),
    category: SecFilingCategory = Query(default=SecFilingCategory.N_CSR),
    _principal: AuthenticatedPrincipal = Depends(get_current_principal),
    sec_client: SecEdgarClient = Depends(get_sec_client),
) -> SecInspectResponse:
    """Download & scan an SEC filing to detect filing type, all Funds/Series, and per-class TSRs before confirmation."""
    try:
        profile = await sec_client.lookup_entity(cik, category_filter=category)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Failed to query SEC EDGAR for CIK {cik}: {exc}",
        ) from exc

    target: SecFilingCandidate | None = None
    if accession_number:
        target = next((f for f in profile.filings if f.accession_number == accession_number), None)
    elif profile.filings:
        target = pick_best_filing_candidate(profile.filings, category)

    if target is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No matching {category.value} filing found on SEC EDGAR for CIK {profile.cik}",
        )

    try:
        raw_bytes, _source_url = await _fetch_or_cached(sec_client, profile.cik, target)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Failed to download SEC filing document: {exc}",
        ) from exc

    signals = detect_filing_html_signals(raw_bytes)
    reg_form = (
        profile.registration_form
        if profile.registration_form != "UNKNOWN"
        else signals["inferred_registration_form"]
    )
    is_n1a = reg_form == "N-1A" or bool(signals["has_tsr_item1"])
    discovered = discover_filing_funds(
        raw_bytes,
        category=target.filing_category,
        entity_name=profile.entity_name,
    )
    total_tsr_classes = sum(len(f.share_classes) for f in discovered)
    will_build_tsr = is_n1a and target.filing_category == SecFilingCategory.N_CSR and total_tsr_classes > 0

    return SecInspectResponse(
        cik=profile.cik,
        entity_name=profile.entity_name,
        accession_number=target.accession_number,
        form_type=target.form_type,
        filing_category=target.filing_category,
        registration_form=reg_form,
        filing_purpose=describe_filing_purpose(target.form_type, reg_form),
        is_n1a_filer=is_n1a,
        will_build_tsr=will_build_tsr,
        total_tsr_classes=total_tsr_classes,
        raw_size_bytes=len(raw_bytes),
        funds=[
            DiscoveredFundItem(
                index=f.index,
                fund_name=f.fund_name,
                detected_statements=f.detected_statements,
                has_notes=f.has_notes,
                is_combined_trust=f.is_combined_trust,
                share_classes=[
                    DiscoveredShareClassItem(
                        class_name=c.class_name,
                        ticker=c.ticker,
                        cost_per_10k=c.cost_per_10k,
                        expense_ratio=c.expense_ratio,
                    )
                    for c in f.share_classes
                ],
            )
            for f in discovered
        ],
    )


@router.post(
    "/sec/import-batch",
    response_model=BatchOnboardingSummaryResponse,
    status_code=status.HTTP_201_CREATED,
    operation_id="importSecFilingBatch",
)
async def import_sec_filing_batch(
    body: SecBatchImportRequest,
    principal: AuthenticatedPrincipal = Depends(
        require_roles(UserRole.ADMIN, UserRole.CONTROLLER, UserRole.PREPARER)
    ),
    session: AsyncSession = Depends(get_db_session),
    storage: StorageAdapter = Depends(get_storage_adapter),
    sec_client: SecEdgarClient = Depends(get_sec_client),
) -> BatchOnboardingSummaryResponse:
    """Onboard all confirmed funds in a filing with full Notes/Monikers analysis and per-class TSRs for N-1A filers."""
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
        target = next((f for f in profile.filings if f.accession_number == body.accession_number), None)
    elif profile.filings:
        target = pick_best_filing_candidate(profile.filings, body.filing_category)

    if target is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No {body.filing_category.value} HTML filings found on SEC EDGAR for CIK {profile.cik}",
        )

    try:
        raw_bytes, source_url = await _fetch_or_cached(sec_client, profile.cik, target)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Failed to download SEC filing document: {exc}",
        ) from exc

    signals = detect_filing_html_signals(raw_bytes)
    reg_form = (
        profile.registration_form
        if profile.registration_form != "UNKNOWN"
        else signals["inferred_registration_form"]
    )
    is_n1a = reg_form == "N-1A" or bool(signals["has_tsr_item1"])
    build_tsr = body.build_tsr_per_class and is_n1a and target.filing_category == SecFilingCategory.N_CSR

    discovered = discover_filing_funds(
        raw_bytes,
        category=target.filing_category,
        entity_name=profile.entity_name,
    )
    valid_indices = (
        [i for i in dict.fromkeys(body.fund_indices) if 0 <= i < len(discovered)]
        if body.fund_indices is not None
        else [f.index for f in discovered]
    )
    if not valid_indices:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Select at least one fund to onboard.",
        )

    results: list[OnboardingSummaryResponse] = []
    for pos_idx, fund_idx in enumerate(valid_indices):
        res = await _persist_imported_filing(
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
            fund_section_index=fund_idx,
            build_tsr=build_tsr,
            registration_form=reg_form,
            discovered=discovered,
            skip_storage_upload=(pos_idx > 0),
            fund_group_id=body.fund_group_id,
            new_fund_group_name=body.new_fund_group_name,
            template_id=body.template_id,
            auto_create_group_template=body.auto_create_group_template,
        )
        results.append(res)

    first = results[0] if results else None
    return BatchOnboardingSummaryResponse(
        cik=profile.cik,
        entity_name=profile.entity_name,
        accession_number=target.accession_number,
        form_type=target.form_type,
        filing_category=target.filing_category,
        registration_form=reg_form,
        filing_purpose=describe_filing_purpose(target.form_type, reg_form),
        is_n1a_filer=is_n1a,
        total_funds_onboarded=len(results),
        total_statements=sum(r.statement_count for r in results),
        total_notes=sum(r.note_count for r in results),
        total_tsr_documents=sum(len(r.tsr_documents) for r in results),
        fund_group_id=first.fund_group_id if first else None,
        fund_group_name=first.fund_group_name if first else None,
        template_id=first.template_id if first else None,
        template_name=first.template_name if first else None,
        funds=results,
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

    try:
        raw_bytes, source_url = await _fetch_or_cached(sec_client, profile.cik, target)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Failed to download SEC filing document: {exc}",
        ) from exc

    signals = detect_filing_html_signals(raw_bytes)
    reg_form = (
        profile.registration_form
        if profile.registration_form != "UNKNOWN"
        else signals["inferred_registration_form"]
    )
    is_n1a = reg_form == "N-1A" or bool(signals["has_tsr_item1"])
    build_tsr = body.build_tsr_per_class and is_n1a and target.filing_category == SecFilingCategory.N_CSR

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
        build_tsr=build_tsr,
        registration_form=reg_form,
        fund_group_id=body.fund_group_id,
        new_fund_group_name=body.new_fund_group_name,
        template_id=body.template_id,
        auto_create_group_template=body.auto_create_group_template,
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
    build_tsr_per_class: bool = Form(True),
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

    signals = detect_filing_html_signals(raw_bytes)
    reg_form = str(signals["inferred_registration_form"])
    build_tsr = build_tsr_per_class and bool(signals["has_tsr_item1"]) and filing_category == SecFilingCategory.N_CSR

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
        build_tsr=build_tsr,
        registration_form=reg_form,
    )


async def _persist_uploaded_fund_bundle(
    *,
    session: AsyncSession,
    storage: StorageAdapter,
    principal: AuthenticatedPrincipal,
    fund_name: str,
    client_name: str | None,
    fund_code: str | None,
    regulatory_regime: str,
    fund_structure: str,
    document_purpose: str,
    accounting_standard: str,
    base_currency: str,
    publishing_mode: PublishingMode,
    report_date: date | None,
    payloads: list[UploadedFilePayload],
    archive_files: bool = True,
    prestored_files: list[dict[str, Any]] | None = None,
    fund_group_id: UUID | None = None,
    new_fund_group_name: str | None = None,
    template_id: UUID | None = None,
    auto_create_group_template: bool = True,
    detected_unit_scale: str = "EXACT",
    explicit_file_roles: dict[str, str] | None = None,
) -> OnboardingSummaryResponse:
    """Shared persistence pipeline for single-fund and bulk 100+ fund uploaded document & raw STP onboarding."""
    clean_fund_name = fund_name.strip()
    if not clean_fund_name:
        raise ValueError("Fund legal name is required.")

    clean_currency = base_currency.strip().upper()
    if len(clean_currency) != 3 or not clean_currency.isalpha():
        raise ValueError("Base currency must be a 3-letter ISO currency code (e.g. USD, EUR, GBP).")

    if not payloads:
        raise ValueError("At least one source file is required.")

    regime_key = regulatory_regime.strip().upper()
    regime_label, regime_badge, code_prefix = REGULATORY_REGIME_META.get(
        regime_key,
        (regulatory_regime.strip() or "Exempt / Private Fund", "Private / Non-SEC", "FND"),
    )
    purpose_key = document_purpose.strip().upper()
    purpose_title, purpose_short = DOCUMENT_PURPOSE_META.get(
        purpose_key,
        ("Financial Statements", "Financials"),
    )
    clean_structure = fund_structure.strip() or "Private Fund"
    clean_sponsor = (client_name or "").strip() or clean_fund_name
    clean_accounting = accounting_standard.strip() or "US GAAP (ASC 946)"

    effective_date = report_date or date.today()
    period_label = effective_date.strftime("%B %d, %Y")
    period_start = date(effective_date.year, 1, 1)

    # Split raw TB / Holdings feeds from formatted PDF/Word/Excel financial reports
    tb_payloads, holdings_payloads, doc_payloads = split_raw_stp_payloads(
        payloads, explicit_roles=explicit_file_roles
    )
    has_raw_stp = bool(tb_payloads or holdings_payloads)

    parsed = None
    if doc_payloads:
        parsed = await asyncio.to_thread(
            parse_uploaded_documents,
            doc_payloads,
            fund_name=clean_fund_name,
            client_name=clean_sponsor,
            period_label=period_label,
            fund_structure=clean_structure,
            regulatory_regime=regime_label,
            accounting_standard=clean_accounting,
            base_currency=clean_currency,
        )

    # 0. Resolve or auto-create Segregated Client / Fund Group & Multi-Tier Template
    inferred_scale = detected_unit_scale
    if parsed is not None and inferred_scale == "EXACT":
        for ps in parsed.statements:
            sub = (ps.statement.subtitle or "").lower()
            if "million" in sub:
                inferred_scale = "MILLIONS"
                break
            if "thousand" in sub:
                inferred_scale = "THOUSANDS"
                break

    fund_group, bound_tpl = await ensure_fund_group_and_template(
        session,
        principal=principal,
        client_name=clean_sponsor,
        group_name=new_fund_group_name or f"{clean_sponsor} Complex",
        regime=regime_key,
        accounting_standard=clean_accounting,
        fund_group_id=fund_group_id,
        new_fund_group_name=new_fund_group_name,
        template_id=template_id,
        auto_create_group_template=auto_create_group_template,
        detected_unit_scale=inferred_scale,
        style_tokens=parsed.style_tokens if parsed is not None else None,
    )

    # 1. Create or reuse ref.funds anchor (no SEC CIK required)
    resolved_code = _build_upload_fund_code(code_prefix, clean_fund_name, fund_code)
    fund = (
        await session.execute(select(Fund).where(Fund.fund_code == resolved_code))
    ).scalar_one_or_none()
    detected_nav = parsed.detected_net_assets if parsed is not None else None
    if fund is None:
        fund = Fund(
            tenant_id=principal.tenant_id,
            fund_code=resolved_code,
            name=clean_fund_name,
            client_name=clean_sponsor,
            series=fund_group.group_name,
            fund_type=clean_structure,
            lifecycle_status=(
                FundLifecycleStatus.LIVE.value
                if has_raw_stp
                else FundLifecycleStatus.CONFIGURING.value
            ),
            publishing_mode=publishing_mode.value,
            base_currency=clean_currency,
            net_assets=quantize_money(detected_nav or Decimal("0.0000")),
            fund_group_id=fund_group.id,
        )
        session.add(fund)
        await session.flush()
    else:
        fund.name = clean_fund_name
        fund.client_name = clean_sponsor
        fund.series = fund_group.group_name
        fund.fund_type = clean_structure
        fund.publishing_mode = publishing_mode.value
        fund.base_currency = clean_currency
        fund.fund_group_id = fund_group.id
        if has_raw_stp:
            fund.lifecycle_status = FundLifecycleStatus.LIVE.value
        if detected_nav and detected_nav > Decimal("0"):
            fund.net_assets = quantize_money(detected_nav)

    # 2. Archive immutable uploaded source files in object storage (unless already archived in staging)
    stored_files: list[dict[str, Any]] = list(prestored_files or [])
    if archive_files:
        batch_id = uuid4().hex[:10]
        for p_item in payloads:
            ext = Path(p_item.filename).suffix.lower()
            key = tenant_object_key(
                principal.tenant_id,
                f"uploads/{fund.fund_code}/{batch_id}",
                p_item.filename,
            )
            storage.put_bytes(
                key,
                p_item.content,
                content_type=UPLOAD_CONTENT_TYPES.get(ext, "application/octet-stream"),
            )
            stored_files.append(
                {
                    "filename": p_item.filename,
                    "storage_key": key,
                    "size_bytes": len(p_item.content),
                }
            )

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

    # 4. Persist extracted Style Library
    style_tokens_src = parsed.style_tokens if parsed is not None else {
        "font_family": "Liberation Sans",
        "primary_color": "#0f2942",
        "accent_color": "#4f46e5",
        "table_header_bg": "#0f2942",
        "table_header_text": "#ffffff",
        "table_stripe_bg": "#f8fafc",
        "base_font_pt": 9.5,
        "margin_in": 0.75,
    }
    style_lib = StyleLibrary(
        tenant_id=principal.tenant_id,
        name=f"{clean_fund_name} — {purpose_short} Style",
        is_default=False,
        tokens_json=style_tokens_src,
        source_sec_filing_id=None,
    )
    session.add(style_lib)
    await session.flush()

    # 5. Persist extracted Financial Statements (if static docs & no raw STP replacing them)
    created_stmt_ids: list[str] = []
    if parsed is not None and not has_raw_stp:
        for s_idx, ps in enumerate(parsed.statements):
            stmt = ps.statement
            db_stmt = Statement(
                tenant_id=principal.tenant_id,
                fund_id=fund.id,
                period_id=period.id,
                sec_filing_id=None,
                statement_type=stmt.statement_type.value,
                title=stmt.title,
                subtitle=stmt.subtitle,
                source_type=ps.source_type.value,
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

    # 6. Persist extracted Notes Library (from paired Word/PDF disclosures!)
    created_note_ids: list[str] = []
    if parsed is not None:
        for n_idx, note in enumerate(parsed.notes):
            db_note = SidewinderNote(
                tenant_id=principal.tenant_id,
                fund_id=fund.id,
                sec_filing_id=None,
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

    source_formats = sorted(
        set(
            (parsed.source_formats if parsed is not None else [])
            + (["CSV"] if any(Path(p.filename).suffix.lower() == ".csv" for p in payloads) else [])
            + (
                ["EXCEL"]
                if any(Path(p.filename).suffix.lower() in (".xlsx", ".xlsm") for p in payloads)
                else []
            )
        )
    )
    format_summary = " + ".join(source_formats) if source_formats else "UPLOAD"

    # 7. Assemble Canonical Sidewinder Document IR (then run live STP if raw TB/Holdings were uploaded!)
    doc_type = (
        SidewinderDocumentType.PROSPECTUS
        if purpose_key == "OFFERING_DOC"
        else SidewinderDocumentType.FINANCIAL_STATEMENTS
    )
    doc_title = (
        f"{clean_fund_name} — Live STP Financial Statements & Notes"
        if has_raw_stp
        else f"{purpose_title} ({format_summary})"
    )
    ir_payload: dict[str, Any] = {
        "version": "1.0",
        "source": "stp_onboarding" if has_raw_stp else "document_upload",
        "sec_form": None if has_raw_stp else purpose_short,
        "registration_form": regime_badge,
        "regulatory_regime": regime_key,
        "regulatory_regime_label": regime_label,
        "fund_structure": clean_structure,
        "accounting_standard": clean_accounting,
        "document_purpose": purpose_key,
        "source_formats": source_formats,
        "uploaded_files": stored_files,
        "statement_ids": created_stmt_ids,
        "note_ids": created_note_ids,
        "stp_template_id": str(bound_tpl.id) if bound_tpl else None,
        "stp_template_name": bound_tpl.name if bound_tpl else None,
    }
    doc = await _upsert_sidewinder_document(
        session,
        tenant_id=principal.tenant_id,
        fund_id=fund.id,
        period_id=period.id,
        style_library_id=style_lib.id,
        sec_filing_id=None,
        title=doc_title,
        document_type=doc_type,
        moniker_values=dict(parsed.monikers) if parsed is not None else {},
        ir_payload=ir_payload,
    )

    stp_executed = False
    tb_rows_ingested = 0
    holdings_ingested = 0
    cc_passed = 0
    cc_total = 0
    final_stmt_count = len(created_stmt_ids)
    final_note_count = len(created_note_ids)
    final_moniker_count = len(parsed.monikers) if parsed is not None else 0
    final_doc_id = doc.id

    if has_raw_stp:
        is_priv_lp = regime_key != "SEC_REGISTERED"
        stp_summary, tb_rows_ingested, holdings_ingested = await ingest_and_run_stp_during_onboarding(
            session,
            fund=fund,
            period=period,
            principal=principal,
            tb_payloads=tb_payloads,
            holdings_payloads=holdings_payloads,
            is_private_lp=is_priv_lp,
        )
        stp_executed = True
        final_stmt_count = stp_summary.statements_generated
        cc_passed = stp_summary.cross_checks_passed
        cc_total = stp_summary.cross_checks_total
        if stp_summary.primary_document_id:
            final_doc_id = stp_summary.primary_document_id
        refreshed_doc = await session.get(SidewinderDocument, final_doc_id)
        if refreshed_doc is not None:
            final_moniker_count = len(refreshed_doc.moniker_values_json or {})
            final_note_count = len((refreshed_doc.ir_json or {}).get("note_ids") or [])

    await record_audit_event(
        session,
        tenant_id=principal.tenant_id,
        actor_id=principal.user_id,
        actor_role=principal.role.value,
        action="onboarding.documents_imported",
        target_type="sidewinder_document",
        target_id=str(final_doc_id),
        payload={
            "fund_id": str(fund.id),
            "fund_code": fund.fund_code,
            "fund_name": fund.name,
            "fund_group_id": str(fund_group.id),
            "template_id": str(bound_tpl.id) if bound_tpl else None,
            "stp_executed": stp_executed,
            "tb_rows_ingested": tb_rows_ingested,
            "holdings_ingested": holdings_ingested,
            "regulatory_regime": regime_key,
            "fund_structure": clean_structure,
            "source_formats": source_formats,
            "files": [f["filename"] for f in stored_files],
            "statements": final_stmt_count,
            "notes": final_note_count,
        },
    )

    steps = [
        f"Uploaded {len(payloads)} source file{'s' if len(payloads) != 1 else ''} ({format_summary})",
        f"Assigned segregated Client Group '{fund_group.group_name}' ({fund_group.isolation_namespace})",
        f"Bound Multi-Tier Template '{bound_tpl.name}'" if bound_tpl else "Applied Global GAAP baseline",
        f"Onboarded {clean_structure} fund '{fund.name}' ({fund.fund_code} · {regime_badge})",
    ]
    if stp_executed:
        steps.extend(
            [
                f"Ingested {tb_rows_ingested} raw GL rows & {holdings_ingested} holdings into raw.*",
                f"Executed live STP: {final_stmt_count} statements, {cc_passed}/{cc_total} cross-checks passed, {final_moniker_count} live monikers",
            ]
        )
    else:
        steps.extend(
            [
                f"Extracted {final_stmt_count} financial statement/schedule tables",
                f"Analyzed {final_note_count} structured Notes & {final_moniker_count} monikers",
            ]
        )
    steps.append("Compiled Style Library & Sidewinder Document IR")

    return OnboardingSummaryResponse(
        fund_id=fund.id,
        fund_code=fund.fund_code,
        fund_name=fund.name,
        lifecycle_status=fund.lifecycle_status,
        period_id=period.id,
        period_label=period.period_label,
        sec_filing_id=None,
        form_type="Live STP" if stp_executed else purpose_short,
        filing_category=None,
        regulatory_regime=regime_badge,
        fund_structure=clean_structure,
        source_formats=source_formats,
        document_id=final_doc_id,
        style_library_id=style_lib.id,
        statement_count=final_stmt_count,
        note_count=final_note_count,
        moniker_count=final_moniker_count,
        tsr_documents=[],
        steps_completed=steps,
        fund_group_id=fund_group.id,
        fund_group_name=fund_group.group_name,
        template_id=bound_tpl.id if bound_tpl else None,
        template_name=bound_tpl.name if bound_tpl else None,
        stp_executed=stp_executed,
        tb_rows_ingested=tb_rows_ingested,
        holdings_ingested=holdings_ingested,
        cross_checks_passed=cc_passed,
        cross_checks_total=cc_total,
    )


@router.post(
    "/documents/import",
    response_model=OnboardingSummaryResponse,
    status_code=status.HTTP_201_CREATED,
    operation_id="importFundDocuments",
)
async def import_fund_documents(
    fund_name: str = Form(...),
    client_name: str | None = Form(default=None),
    fund_code: str | None = Form(default=None),
    regulatory_regime: str = Form("EXEMPT_PRIVATE"),
    fund_structure: str = Form("Private Equity"),
    document_purpose: str = Form("ANNUAL_FINANCIALS"),
    accounting_standard: str = Form("US GAAP (ASC 946)"),
    base_currency: str = Form("USD"),
    publishing_mode: PublishingMode = Form(PublishingMode.FULL),
    report_date: date | None = Form(default=None),
    files: list[UploadFile] = File(...),
    principal: AuthenticatedPrincipal = Depends(
        require_roles(UserRole.ADMIN, UserRole.CONTROLLER, UserRole.PREPARER)
    ),
    session: AsyncSession = Depends(get_db_session),
    storage: StorageAdapter = Depends(get_storage_adapter),
) -> OnboardingSummaryResponse:
    """Onboard a single fund directly from PDF, Word, and/or Excel files."""
    if not files:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Upload at least one PDF (.pdf), Word (.docx), or Excel (.xlsx/.xlsm) file.",
        )

    payloads: list[UploadedFilePayload] = []
    for upload in files:
        raw_name = Path(upload.filename or "").name
        ext = Path(raw_name).suffix.lower()
        if ext not in SUPPORTED_UPLOAD_EXTENSIONS:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=(
                    f"Unsupported file '{raw_name or 'unnamed'}'. "
                    "Supported formats: PDF (.pdf), Word (.docx), and Excel (.xlsx, .xlsm)."
                ),
            )
        raw_bytes = await upload.read()
        if not raw_bytes:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Uploaded file '{raw_name}' is empty.",
            )
        payloads.append(UploadedFilePayload(filename=raw_name, content=raw_bytes))

    try:
        return await _persist_uploaded_fund_bundle(
            session=session,
            storage=storage,
            principal=principal,
            fund_name=fund_name,
            client_name=client_name,
            fund_code=fund_code,
            regulatory_regime=regulatory_regime,
            fund_structure=fund_structure,
            document_purpose=document_purpose,
            accounting_standard=accounting_standard,
            base_currency=base_currency,
            publishing_mode=publishing_mode,
            report_date=report_date,
            payloads=payloads,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Unable to parse uploaded document(s): {exc}",
        ) from exc


# ---------------------------------------------------------------------------
# Bulk 100+ Fund Wizard: Staged Inspection + Async Batch Execution Engine
# ---------------------------------------------------------------------------


class DetectedFileSliceItem(BaseModel):
    file_id: str
    filename: str
    format_label: str
    size_bytes: int
    sheet_names: list[str] | None = None
    page_range: list[int] | None = None
    file_role: str = "FINANCIAL_REPORT"


class DetectedBulkFundItem(BaseModel):
    item_id: str
    fund_name: str
    client_name: str
    regulatory_regime: str
    fund_structure: str
    document_purpose: str
    accounting_standard: str
    base_currency: str
    publishing_mode: PublishingMode
    report_date: date | None = None
    confidence: float
    needs_review: bool
    evidence: list[str] = Field(default_factory=list)
    source_formats: list[str] = Field(default_factory=list)
    estimated_statements: int = 0
    estimated_notes: int = 0
    files: list[DetectedFileSliceItem] = Field(default_factory=list)
    has_trial_balance: bool = False
    has_holdings: bool = False
    stp_ready: bool = False
    detected_unit_scale: str = "EXACT"


class BulkInspectResponse(BaseModel):
    batch_id: str
    total_files_received: int
    total_funds_detected: int
    needs_review_count: int
    warnings: list[str] = Field(default_factory=list)
    funds: list[DetectedBulkFundItem] = Field(default_factory=list)


class ConfirmedFileSliceRequest(BaseModel):
    file_id: str = Field(min_length=1, max_length=64)
    sheet_names: list[str] | None = None
    page_range: list[int] | None = None
    file_role: str | None = None


class ConfirmedBulkFundRequest(BaseModel):
    item_id: str = Field(min_length=1, max_length=64)
    fund_name: str = Field(min_length=1, max_length=255)
    client_name: str | None = Field(default=None, max_length=255)
    fund_code: str | None = Field(default=None, max_length=64)
    regulatory_regime: str = "EXEMPT_PRIVATE"
    fund_structure: str = "Private Equity"
    document_purpose: str = "ANNUAL_FINANCIALS"
    accounting_standard: str = "US GAAP (ASC 946)"
    base_currency: str = "USD"
    publishing_mode: PublishingMode = PublishingMode.FULL
    report_date: date | None = None
    detected_unit_scale: str = "EXACT"
    fund_group_id: UUID | None = None
    new_fund_group_name: str | None = None
    template_id: UUID | None = None
    auto_create_group_template: bool = True
    files: list[ConfirmedFileSliceRequest] = Field(min_length=1)


class BulkExecuteRequest(BaseModel):
    batch_id: str = Field(min_length=1, max_length=64)
    fund_group_id: UUID | None = None
    new_fund_group_name: str | None = None
    template_id: UUID | None = None
    auto_create_group_template: bool = True
    funds: list[ConfirmedBulkFundRequest] = Field(min_length=1, max_length=250)


class BulkJobItemStatus(BaseModel):
    item_id: str
    fund_name: str
    fund_structure: str
    regulatory_regime: str
    status: str  # QUEUED | PROCESSING | COMPLETED | FAILED
    error: str | None = None
    result: OnboardingSummaryResponse | None = None


class BulkJobStatusResponse(BaseModel):
    job_id: str
    batch_id: str
    status: str  # RUNNING | COMPLETED | COMPLETED_WITH_ERRORS | FAILED
    total_funds: int
    completed_funds: int
    failed_funds: int
    total_statements: int
    total_notes: int
    started_at: datetime
    finished_at: datetime | None = None
    items: list[BulkJobItemStatus] = Field(default_factory=list)


# Tenant-scoped in-memory job cache backed by durable object-storage JSON snapshots
_BULK_JOB_STORE: dict[str, tuple[UUID, BulkJobStatusResponse]] = {}
_BULK_JOB_RETRY_SPECS: dict[str, dict[str, ConfirmedBulkFundRequest]] = {}
_ACTIVE_BATCH_TASKS: set[asyncio.Task[Any]] = set()
_MAX_CONCURRENT_BULK_FUNDS = 4


def _save_job_snapshot(
    storage: StorageAdapter,
    tenant_id: UUID,
    job: BulkJobStatusResponse,
) -> None:
    _BULK_JOB_STORE[job.job_id] = (tenant_id, job)
    job_key = tenant_object_key(tenant_id, "jobs", f"{job.job_id}.json")
    storage.put_bytes(
        job_key,
        job.model_dump_json().encode("utf-8"),
        content_type="application/json",
    )


def _load_job_snapshot(
    storage: StorageAdapter,
    tenant_id: UUID,
    job_id: str,
) -> BulkJobStatusResponse | None:
    cached = _BULK_JOB_STORE.get(job_id)
    if cached is not None:
        owner_tid, job = cached
        if owner_tid != tenant_id:
            return None
        return job
    job_key = tenant_object_key(tenant_id, "jobs", f"{job_id}.json")
    try:
        raw = storage.get_bytes(job_key)
    except Exception:
        return None
    job = BulkJobStatusResponse.model_validate_json(raw)
    _BULK_JOB_STORE[job_id] = (tenant_id, job)
    return job


def _recompute_job_totals(job: BulkJobStatusResponse, *, mark_finished: bool = False) -> None:
    job.completed_funds = sum(1 for it in job.items if it.status == "COMPLETED")
    job.failed_funds = sum(1 for it in job.items if it.status == "FAILED")
    job.total_statements = sum(
        it.result.statement_count for it in job.items if it.result is not None
    )
    job.total_notes = sum(it.result.note_count for it in job.items if it.result is not None)
    if mark_finished:
        job.finished_at = datetime.now(UTC)
        if job.failed_funds == 0:
            job.status = "COMPLETED"
        elif job.completed_funds > 0:
            job.status = "COMPLETED_WITH_ERRORS"
        else:
            job.status = "FAILED"


async def _run_bulk_onboarding_job(
    *,
    job: BulkJobStatusResponse,
    specs: list[ConfirmedBulkFundRequest],
    manifest: dict[str, dict[str, Any]],
    principal: AuthenticatedPrincipal,
    storage: StorageAdapter,
) -> None:
    """Process confirmed funds concurrently (bounded) with isolated per-fund DB transactions."""
    sem = asyncio.Semaphore(_MAX_CONCURRENT_BULK_FUNDS)
    item_by_id = {it.item_id: it for it in job.items}

    async def _process_one(spec: ConfirmedBulkFundRequest) -> None:
        item_state = item_by_id[spec.item_id]
        async with sem:
            item_state.status = "PROCESSING"
            item_state.error = None
            _save_job_snapshot(storage, principal.tenant_id, job)
            try:
                payloads: list[UploadedFilePayload] = []
                prestored: list[dict[str, Any]] = []
                explicit_roles: dict[str, str] = {}
                for f_slice in spec.files:
                    meta = manifest.get(f_slice.file_id)
                    if meta is None:
                        raise ValueError(f"Staged file '{f_slice.file_id}' not found in batch.")
                    raw_bytes = await asyncio.to_thread(storage.get_bytes, meta["storage_key"])
                    pg_range = (
                        (int(f_slice.page_range[0]), int(f_slice.page_range[1]))
                        if f_slice.page_range and len(f_slice.page_range) == 2
                        else None
                    )
                    payloads.append(
                        UploadedFilePayload(
                            filename=meta["filename"],
                            content=raw_bytes,
                            sheet_names=f_slice.sheet_names,
                            page_range=pg_range,
                        )
                    )
                    if f_slice.file_role:
                        explicit_roles[meta["filename"]] = f_slice.file_role
                    prestored.append(
                        {
                            "filename": meta["filename"],
                            "storage_key": meta["storage_key"],
                            "size_bytes": meta["size_bytes"],
                        }
                    )

                async with session_scope() as session:
                    await set_tenant_rls_context(session, principal.tenant_id)
                    summary = await _persist_uploaded_fund_bundle(
                        session=session,
                        storage=storage,
                        principal=principal,
                        fund_name=spec.fund_name,
                        client_name=spec.client_name,
                        fund_code=spec.fund_code,
                        regulatory_regime=spec.regulatory_regime,
                        fund_structure=spec.fund_structure,
                        document_purpose=spec.document_purpose,
                        accounting_standard=spec.accounting_standard,
                        base_currency=spec.base_currency,
                        publishing_mode=spec.publishing_mode,
                        report_date=spec.report_date,
                        payloads=payloads,
                        archive_files=False,
                        prestored_files=prestored,
                        fund_group_id=spec.fund_group_id,
                        new_fund_group_name=spec.new_fund_group_name,
                        template_id=spec.template_id,
                        auto_create_group_template=spec.auto_create_group_template,
                        detected_unit_scale=spec.detected_unit_scale,
                        explicit_file_roles=explicit_roles,
                    )

                item_state.status = "COMPLETED"
                item_state.result = summary
            except Exception as exc:
                item_state.status = "FAILED"
                item_state.error = str(exc)[:400]
            finally:
                _recompute_job_totals(job, mark_finished=False)
                _save_job_snapshot(storage, principal.tenant_id, job)

    await asyncio.gather(*(_process_one(spec) for spec in specs))
    _recompute_job_totals(job, mark_finished=True)
    _save_job_snapshot(storage, principal.tenant_id, job)


@router.get(
    "/documents/sample-stp-zip",
    operation_id="downloadSampleStpZip",
)
async def download_sample_stp_zip(
    _principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> Response:
    """Download a ready-to-drop 3-fund ZIP (Trial Balance CSV + Holdings CSV + Word Footnotes)."""
    zip_bytes = await asyncio.to_thread(build_sample_stp_zip_bytes)
    return Response(
        content=zip_bytes,
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="kestrel_credit_3_funds_stp.zip"'},
    )


@router.post(
    "/documents/inspect-batch",
    response_model=BulkInspectResponse,
    operation_id="inspectBulkDocuments",
)
async def inspect_bulk_documents(
    default_client_name: str | None = Form(default=None),
    default_report_date: date | None = Form(default=None),
    default_publishing_mode: PublishingMode | None = Form(default=None),
    files: list[UploadFile] = File(...),
    principal: AuthenticatedPrincipal = Depends(
        require_roles(UserRole.ADMIN, UserRole.CONTROLLER, UserRole.PREPARER)
    ),
    storage: StorageAdapter = Depends(get_storage_adapter),
) -> BulkInspectResponse:
    """Stage up to 350 files / ZIP archives (incl. raw TB/Holdings CSV/Excel), auto-pair & detect fund types."""
    if not files:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Upload at least one PDF, Word (.docx), Excel (.xlsx/.xlsm), CSV, or ZIP archive.",
        )

    raw_uploads: list[tuple[str, bytes]] = []
    for upload in files:
        data = await upload.read()
        raw_uploads.append((upload.filename or "upload", data))

    inspection = await asyncio.to_thread(
        inspect_uploaded_batch,
        raw_uploads,
        default_client_name=default_client_name,
        default_report_date=default_report_date,
        default_publishing_mode=default_publishing_mode.value if default_publishing_mode else None,
    )

    if not inspection.unpacked_files:
        detail = (
            inspection.warnings[0]
            if inspection.warnings
            else "No supported PDF, Word (.docx), Excel (.xlsx/.xlsm), or CSV files found."
        )
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=detail,
        )

    # Stage unpacked files durably in tenant-prefixed object storage so Step 4 doesn't re-upload
    batch_id = uuid4().hex[:14]
    manifest: dict[str, dict[str, Any]] = {}
    for item in inspection.unpacked_files:
        ext = Path(item.filename).suffix.lower()
        key = tenant_object_key(
            principal.tenant_id,
            f"staging/{batch_id}",
            f"{item.file_id}_{item.filename}",
        )
        await asyncio.to_thread(
            storage.put_bytes,
            key,
            item.content,
            UPLOAD_CONTENT_TYPES.get(ext, "application/octet-stream"),
        )
        manifest[item.file_id] = {
            "file_id": item.file_id,
            "filename": item.filename,
            "format_label": item.format_label,
            "storage_key": key,
            "size_bytes": len(item.content),
        }

    manifest_key = tenant_object_key(principal.tenant_id, f"staging/{batch_id}", "manifest.json")
    await asyncio.to_thread(
        storage.put_bytes,
        manifest_key,
        json.dumps(manifest).encode("utf-8"),
        "application/json",
    )

    fund_items = [
        DetectedBulkFundItem(
            item_id=f.item_id,
            fund_name=f.fund_name,
            client_name=f.client_name,
            regulatory_regime=f.regulatory_regime,
            fund_structure=f.fund_structure,
            document_purpose=f.document_purpose,
            accounting_standard=f.accounting_standard,
            base_currency=f.base_currency,
            publishing_mode=PublishingMode(f.publishing_mode),
            report_date=f.report_date,
            confidence=f.confidence,
            needs_review=f.needs_review,
            evidence=f.evidence,
            source_formats=f.source_formats,
            estimated_statements=f.estimated_statements,
            estimated_notes=f.estimated_notes,
            has_trial_balance=f.has_trial_balance,
            has_holdings=f.has_holdings,
            stp_ready=f.stp_ready,
            detected_unit_scale=f.detected_unit_scale,
            files=[
                DetectedFileSliceItem(
                    file_id=fs.file_id,
                    filename=fs.filename,
                    format_label=fs.format_label,
                    size_bytes=fs.size_bytes,
                    sheet_names=fs.sheet_names,
                    page_range=list(fs.page_range) if fs.page_range else None,
                    file_role=fs.file_role,
                )
                for fs in f.files
            ],
        )
        for f in inspection.detected_funds
    ]

    return BulkInspectResponse(
        batch_id=batch_id,
        total_files_received=len(inspection.unpacked_files),
        total_funds_detected=len(fund_items),
        needs_review_count=sum(1 for f in fund_items if f.needs_review),
        warnings=inspection.warnings,
        funds=fund_items,
    )


@router.post(
    "/documents/execute-batch",
    response_model=BulkJobStatusResponse,
    status_code=status.HTTP_202_ACCEPTED,
    operation_id="executeBulkDocuments",
)
async def execute_bulk_documents(
    body: BulkExecuteRequest,
    principal: AuthenticatedPrincipal = Depends(
        require_roles(UserRole.ADMIN, UserRole.CONTROLLER, UserRole.PREPARER)
    ),
    session: AsyncSession = Depends(get_db_session),
    storage: StorageAdapter = Depends(get_storage_adapter),
) -> BulkJobStatusResponse:
    """Launch an async batch onboarding job for 1–250 confirmed/overridden funds with shared Client Group & Template."""
    manifest_key = tenant_object_key(
        principal.tenant_id, f"staging/{body.batch_id}", "manifest.json"
    )
    try:
        manifest_raw = await asyncio.to_thread(storage.get_bytes, manifest_key)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Staged upload batch not found or expired. Please re-upload your files.",
        ) from exc

    # Resolve/create the shared Client Group & Template ONCE upfront so 100 concurrent workers have zero race conditions
    first_spec = body.funds[0]
    shared_group, shared_tpl = await ensure_fund_group_and_template(
        session,
        principal=principal,
        client_name=first_spec.client_name or first_spec.fund_name,
        group_name=body.new_fund_group_name
        or first_spec.new_fund_group_name
        or f"{first_spec.client_name or first_spec.fund_name} Complex",
        regime=first_spec.regulatory_regime,
        accounting_standard=first_spec.accounting_standard,
        fund_group_id=body.fund_group_id or first_spec.fund_group_id,
        new_fund_group_name=body.new_fund_group_name or first_spec.new_fund_group_name,
        template_id=body.template_id or first_spec.template_id,
        auto_create_group_template=body.auto_create_group_template,
        detected_unit_scale=first_spec.detected_unit_scale,
    )
    await session.commit()

    # Apply resolved shared group & template defaults onto every fund spec in the batch
    normalized_specs: list[ConfirmedBulkFundRequest] = []
    for sp in body.funds:
        normalized_specs.append(
            sp.model_copy(
                update={
                    "fund_group_id": sp.fund_group_id or shared_group.id,
                    "template_id": sp.template_id or (shared_tpl.id if shared_tpl else None),
                    "auto_create_group_template": body.auto_create_group_template,
                }
            )
        )

    manifest: dict[str, dict[str, Any]] = json.loads(manifest_raw.decode("utf-8"))
    job_id = uuid4().hex[:14]

    job = BulkJobStatusResponse(
        job_id=job_id,
        batch_id=body.batch_id,
        status="RUNNING",
        total_funds=len(normalized_specs),
        completed_funds=0,
        failed_funds=0,
        total_statements=0,
        total_notes=0,
        started_at=datetime.now(UTC),
        finished_at=None,
        items=[
            BulkJobItemStatus(
                item_id=f.item_id,
                fund_name=f.fund_name,
                fund_structure=f.fund_structure,
                regulatory_regime=REGULATORY_REGIME_META.get(
                    f.regulatory_regime.strip().upper(),
                    ("", f.regulatory_regime, ""),
                )[1],
                status="QUEUED",
            )
            for f in normalized_specs
        ],
    )
    _BULK_JOB_RETRY_SPECS[job_id] = {f.item_id: f for f in normalized_specs}
    _save_job_snapshot(storage, principal.tenant_id, job)

    task = asyncio.create_task(
        _run_bulk_onboarding_job(
            job=job,
            specs=normalized_specs,
            manifest=manifest,
            principal=principal,
            storage=storage,
        )
    )
    _ACTIVE_BATCH_TASKS.add(task)
    task.add_done_callback(_ACTIVE_BATCH_TASKS.discard)

    return job


@router.get(
    "/batches/{job_id}",
    response_model=BulkJobStatusResponse,
    operation_id="getBulkOnboardingJob",
)
async def get_bulk_onboarding_job(
    job_id: str,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    storage: StorageAdapter = Depends(get_storage_adapter),
) -> BulkJobStatusResponse:
    """Poll live progress & per-fund results for an async bulk onboarding job."""
    job = _load_job_snapshot(storage, principal.tenant_id, job_id)
    if job is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Bulk onboarding job not found.",
        )
    return job


@router.post(
    "/batches/{job_id}/retry-failed",
    response_model=BulkJobStatusResponse,
    status_code=status.HTTP_202_ACCEPTED,
    operation_id="retryFailedBulkFunds",
)
async def retry_failed_bulk_funds(
    job_id: str,
    principal: AuthenticatedPrincipal = Depends(
        require_roles(UserRole.ADMIN, UserRole.CONTROLLER, UserRole.PREPARER)
    ),
    storage: StorageAdapter = Depends(get_storage_adapter),
) -> BulkJobStatusResponse:
    """Retry only failed funds inside an existing bulk onboarding job."""
    job = _load_job_snapshot(storage, principal.tenant_id, job_id)
    if job is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Bulk onboarding job not found.",
        )
    spec_map = _BULK_JOB_RETRY_SPECS.get(job_id, {})
    failed_specs = [
        spec_map[it.item_id]
        for it in job.items
        if it.status == "FAILED" and it.item_id in spec_map
    ]
    if not failed_specs:
        return job

    manifest_key = tenant_object_key(
        principal.tenant_id, f"staging/{job.batch_id}", "manifest.json"
    )
    try:
        manifest_raw = await asyncio.to_thread(storage.get_bytes, manifest_key)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Staged upload batch no longer available for retry.",
        ) from exc
    manifest: dict[str, dict[str, Any]] = json.loads(manifest_raw.decode("utf-8"))

    for it in job.items:
        if it.status == "FAILED" and it.item_id in spec_map:
            it.status = "QUEUED"
            it.error = None
    job.status = "RUNNING"
    job.finished_at = None
    _recompute_job_totals(job, mark_finished=False)
    _save_job_snapshot(storage, principal.tenant_id, job)

    task = asyncio.create_task(
        _run_bulk_onboarding_job(
            job=job,
            specs=failed_specs,
            manifest=manifest,
            principal=principal,
            storage=storage,
        )
    )
    _ACTIVE_BATCH_TASKS.add(task)
    task.add_done_callback(_ACTIVE_BATCH_TASKS.discard)
    return job


