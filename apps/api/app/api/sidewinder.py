"""Sidewinder Publishing & Real-Page Editor API."""

from datetime import datetime
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_audit_event
from app.core.auth import AuthenticatedPrincipal, get_current_principal, require_roles
from app.core.database import get_db_session
from app.core.decimal import ExactDecimal
from app.engines.typst_compiler import (
    RenderNoteInput,
    RenderStatementInput,
    build_typst_source,
    compile_typst_to_pdf,
    compile_typst_to_svg_pages,
)
from app.models.fs import Statement, StatementLine
from app.models.ref import Fund, ReportingPeriod, UserRole
from app.models.sidewinder import (
    SidewinderDocument,
    SidewinderDocumentStatus,
    SidewinderDocumentType,
    SidewinderNote,
    StyleLibrary,
)

router = APIRouter(prefix="/sidewinder", tags=["sidewinder"])


class StyleLibraryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    is_default: bool
    tokens_json: dict[str, Any]
    updated_at: datetime


class StyleLibraryUpdateRequest(BaseModel):
    name: str | None = None
    tokens_json: dict[str, Any]


class StatementLineResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    row_order: int
    row_type: str
    indent_level: int
    label: str
    primary_amount: ExactDecimal | None
    values_json: list[str]
    source_lineage_json: dict[str, Any]


class StatementResponse(BaseModel):
    id: UUID
    statement_type: str
    title: str
    subtitle: str | None
    source_type: str
    columns_json: list[str]
    display_order: int
    lines: list[StatementLineResponse]


class NoteResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    note_key: str
    title: str
    category: str
    display_order: int
    body_template: str
    detected_monikers_json: list[str]
    updated_at: datetime


class NoteUpdateRequest(BaseModel):
    title: str | None = None
    category: str | None = None
    body_template: str


class DocumentListItem(BaseModel):
    id: UUID
    fund_id: UUID
    fund_name: str
    fund_code: str
    title: str
    document_type: SidewinderDocumentType
    status: SidewinderDocumentStatus
    sec_form: str | None
    share_class: str | None = None
    ticker: str | None = None
    period_label: str
    updated_at: datetime


class DocumentWorkspaceResponse(BaseModel):
    id: UUID
    fund_id: UUID
    fund_name: str
    fund_code: str
    period_label: str
    title: str
    document_type: SidewinderDocumentType
    status: SidewinderDocumentStatus
    sec_form: str | None
    share_class: str | None = None
    ticker: str | None = None
    moniker_values: dict[str, str]
    style_library: StyleLibraryResponse
    statements: list[StatementResponse]
    notes: list[NoteResponse]
    updated_at: datetime


class DocumentUpdateRequest(BaseModel):
    title: str | None = None
    status: SidewinderDocumentStatus | None = None
    moniker_values: dict[str, str] | None = None


class RenderedPagesResponse(BaseModel):
    document_id: UUID
    page_count: int
    pages: list[str]


async def _load_document_bundle(
    session: AsyncSession, document_id: UUID
) -> tuple[
    SidewinderDocument,
    Fund,
    str,
    StyleLibrary,
    list[tuple[Statement, list[StatementLine]]],
    list[SidewinderNote],
]:
    doc = (
        await session.execute(
            select(SidewinderDocument).where(SidewinderDocument.id == document_id)
        )
    ).scalar_one_or_none()
    if doc is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Sidewinder document not found"
        )

    fund = (await session.execute(select(Fund).where(Fund.id == doc.fund_id))).scalar_one()
    period_label = "Current Period"
    if doc.period_id:
        period = (
            await session.execute(
                select(ReportingPeriod).where(ReportingPeriod.id == doc.period_id)
            )
        ).scalar_one_or_none()
        if period:
            period_label = period.period_label

    style = (
        await session.execute(
            select(StyleLibrary).where(StyleLibrary.id == doc.style_library_id)
        )
    ).scalar_one()

    stmt_ids = [UUID(sid) for sid in doc.ir_json.get("statement_ids", [])]
    stmt_pairs: list[tuple[Statement, list[StatementLine]]] = []
    if stmt_ids:
        stmts = (
            await session.execute(
                select(Statement)
                .where(Statement.id.in_(stmt_ids))
                .order_by(Statement.display_order)
            )
        ).scalars().all()
        all_lines = (
            await session.execute(
                select(StatementLine)
                .where(StatementLine.statement_id.in_([s.id for s in stmts]))
                .order_by(StatementLine.statement_id, StatementLine.row_order)
            )
        ).scalars().all()
        lines_by_stmt: dict[UUID, list[StatementLine]] = {}
        for ln in all_lines:
            lines_by_stmt.setdefault(ln.statement_id, []).append(ln)
        for s in stmts:
            stmt_pairs.append((s, lines_by_stmt.get(s.id, [])))

    note_ids = [UUID(nid) for nid in doc.ir_json.get("note_ids", [])]
    notes: list[SidewinderNote] = []
    if note_ids:
        notes = list(
            (
                await session.execute(
                    select(SidewinderNote)
                    .where(SidewinderNote.id.in_(note_ids))
                    .order_by(SidewinderNote.display_order)
                )
            ).scalars().all()
        )

    return doc, fund, period_label, style, stmt_pairs, notes


async def build_document_workspace_response(
    session: AsyncSession, document_id: UUID
) -> DocumentWorkspaceResponse:
    doc, fund, period_label, style, stmt_pairs, notes = await _load_document_bundle(
        session, document_id
    )
    return DocumentWorkspaceResponse(
        id=doc.id,
        fund_id=fund.id,
        fund_name=fund.name,
        fund_code=fund.fund_code,
        period_label=period_label,
        title=doc.title,
        document_type=SidewinderDocumentType(doc.document_type),
        status=SidewinderDocumentStatus(doc.status),
        sec_form=doc.ir_json.get("sec_form"),
        share_class=doc.ir_json.get("share_class"),
        ticker=doc.ir_json.get("ticker"),
        moniker_values=dict(doc.moniker_values_json),
        style_library=StyleLibraryResponse.model_validate(style),
        statements=[
            StatementResponse(
                id=s.id,
                statement_type=s.statement_type,
                title=s.title,
                subtitle=s.subtitle,
                source_type=s.source_type,
                columns_json=list(s.columns_json),
                display_order=s.display_order,
                lines=[StatementLineResponse.model_validate(ln) for ln in lines],
            )
            for s, lines in stmt_pairs
        ],
        notes=[NoteResponse.model_validate(n) for n in notes],
        updated_at=doc.updated_at,
    )


def _compile_source_from_bundle(
    doc: SidewinderDocument,
    fund: Fund,
    period_label: str,
    style: StyleLibrary,
    stmt_pairs: list[tuple[Statement, list[StatementLine]]],
    notes: list[SidewinderNote],
) -> str:
    render_stmts = [
        RenderStatementInput(
            title=s.title,
            subtitle=s.subtitle,
            statement_type=s.statement_type,
            columns=list(s.columns_json),
            lines=[
                {
                    "row_type": ln.row_type,
                    "indent_level": ln.indent_level,
                    "label": ln.label,
                    "values": list(ln.values_json),
                }
                for ln in lines
            ],
        )
        for s, lines in stmt_pairs
    ]
    render_notes = [
        RenderNoteInput(title=n.title, category=n.category, body_template=n.body_template)
        for n in notes
    ]
    return build_typst_source(
        title=doc.title,
        document_type=doc.document_type,
        fund_name=fund.name,
        period_label=period_label,
        sec_form=doc.ir_json.get("sec_form"),
        style_tokens=dict(style.tokens_json),
        monikers=dict(doc.moniker_values_json),
        statements=render_stmts,
        notes=render_notes,
    )


@router.get("/documents", response_model=list[DocumentListItem], operation_id="listSidewinderDocs")
async def list_documents(
    fund_id: UUID | None = None,
    _principal: AuthenticatedPrincipal = Depends(get_current_principal),
    session: AsyncSession = Depends(get_db_session),
) -> list[DocumentListItem]:
    q = select(SidewinderDocument).order_by(desc(SidewinderDocument.updated_at))
    if fund_id is not None:
        q = q.where(SidewinderDocument.fund_id == fund_id)
    docs = (await session.execute(q)).scalars().all()
    if not docs:
        return []

    fund_map = {
        f.id: f
        for f in (
            await session.execute(select(Fund).where(Fund.id.in_({d.fund_id for d in docs})))
        ).scalars().all()
    }
    period_ids = {d.period_id for d in docs if d.period_id is not None}
    period_map = (
        {
            p.id: p.period_label
            for p in (
                await session.execute(
                    select(ReportingPeriod).where(ReportingPeriod.id.in_(period_ids))
                )
            ).scalars().all()
        }
        if period_ids
        else {}
    )

    return [
        DocumentListItem(
            id=d.id,
            fund_id=d.fund_id,
            fund_name=fund_map[d.fund_id].name,
            fund_code=fund_map[d.fund_id].fund_code,
            title=d.title,
            document_type=SidewinderDocumentType(d.document_type),
            status=SidewinderDocumentStatus(d.status),
            sec_form=d.ir_json.get("sec_form"),
            share_class=d.ir_json.get("share_class"),
            ticker=d.ir_json.get("ticker"),
            period_label=period_map.get(d.period_id, "Current Period") if d.period_id else "Current Period",
            updated_at=d.updated_at,
        )
        for d in docs
    ]


@router.get(
    "/documents/{document_id}",
    response_model=DocumentWorkspaceResponse,
    operation_id="getSidewinderDoc",
)
async def get_document(
    document_id: UUID,
    _principal: AuthenticatedPrincipal = Depends(get_current_principal),
    session: AsyncSession = Depends(get_db_session),
) -> DocumentWorkspaceResponse:
    return await build_document_workspace_response(session, document_id)


@router.delete(
    "/documents/{document_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    operation_id="deleteSidewinderDoc",
)
async def delete_document(
    document_id: UUID,
    principal: AuthenticatedPrincipal = Depends(
        require_roles(UserRole.ADMIN, UserRole.CONTROLLER, UserRole.PREPARER)
    ),
    session: AsyncSession = Depends(get_db_session),
) -> Response:
    doc = (
        await session.execute(
            select(SidewinderDocument).where(SidewinderDocument.id == document_id)
        )
    ).scalar_one_or_none()
    if doc is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")
    doc_title = doc.title
    await session.delete(doc)
    await session.flush()
    await record_audit_event(
        session,
        tenant_id=principal.tenant_id,
        actor_id=principal.user_id,
        actor_role=principal.role.value,
        action="sidewinder.document_deleted",
        target_type="sidewinder_document",
        target_id=str(document_id),
        payload={"title": doc_title},
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.patch(
    "/documents/{document_id}",
    response_model=DocumentWorkspaceResponse,
    operation_id="updateSidewinderDoc",
)
async def update_document(
    document_id: UUID,
    body: DocumentUpdateRequest,
    principal: AuthenticatedPrincipal = Depends(
        require_roles(UserRole.ADMIN, UserRole.CONTROLLER, UserRole.PREPARER)
    ),
    session: AsyncSession = Depends(get_db_session),
) -> DocumentWorkspaceResponse:
    doc = (
        await session.execute(
            select(SidewinderDocument).where(SidewinderDocument.id == document_id)
        )
    ).scalar_one_or_none()
    if doc is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")

    if body.title is not None:
        doc.title = body.title.strip()
    if body.status is not None:
        doc.status = body.status.value
    if body.moniker_values is not None:
        doc.moniker_values_json = dict(body.moniker_values)
    await session.flush()

    await record_audit_event(
        session,
        tenant_id=principal.tenant_id,
        actor_id=principal.user_id,
        actor_role=principal.role.value,
        action="sidewinder.document_updated",
        target_type="sidewinder_document",
        target_id=str(doc.id),
        payload={"title": doc.title, "status": doc.status},
    )
    return await get_document(document_id, principal, session)


@router.patch(
    "/styles/{style_library_id}",
    response_model=StyleLibraryResponse,
    operation_id="updateStyleLibrary",
)
async def update_style_library(
    style_library_id: UUID,
    body: StyleLibraryUpdateRequest,
    principal: AuthenticatedPrincipal = Depends(
        require_roles(UserRole.ADMIN, UserRole.CONTROLLER, UserRole.PREPARER)
    ),
    session: AsyncSession = Depends(get_db_session),
) -> StyleLibraryResponse:
    style = (
        await session.execute(select(StyleLibrary).where(StyleLibrary.id == style_library_id))
    ).scalar_one_or_none()
    if style is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Style library not found"
        )
    if body.name is not None:
        style.name = body.name.strip()
    merged = dict(style.tokens_json)
    merged.update(body.tokens_json)
    style.tokens_json = merged
    await session.flush()

    await record_audit_event(
        session,
        tenant_id=principal.tenant_id,
        actor_id=principal.user_id,
        actor_role=principal.role.value,
        action="sidewinder.style_updated",
        target_type="style_library",
        target_id=str(style.id),
        payload={"updated_keys": sorted(body.tokens_json.keys())},
    )
    return StyleLibraryResponse.model_validate(style)


@router.patch("/notes/{note_id}", response_model=NoteResponse, operation_id="updateSidewinderNote")
async def update_note(
    note_id: UUID,
    body: NoteUpdateRequest,
    principal: AuthenticatedPrincipal = Depends(
        require_roles(UserRole.ADMIN, UserRole.CONTROLLER, UserRole.PREPARER)
    ),
    session: AsyncSession = Depends(get_db_session),
) -> NoteResponse:
    note = (
        await session.execute(select(SidewinderNote).where(SidewinderNote.id == note_id))
    ).scalar_one_or_none()
    if note is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Note not found")
    if body.title is not None:
        note.title = body.title.strip()
    if body.category is not None:
        note.category = body.category.strip()
    note.body_template = body.body_template
    await session.flush()

    await record_audit_event(
        session,
        tenant_id=principal.tenant_id,
        actor_id=principal.user_id,
        actor_role=principal.role.value,
        action="sidewinder.note_updated",
        target_type="sidewinder_note",
        target_id=str(note.id),
        payload={"title": note.title},
    )
    return NoteResponse.model_validate(note)


@router.get(
    "/documents/{document_id}/pages",
    response_model=RenderedPagesResponse,
    operation_id="renderSidewinderPages",
)
async def render_document_pages(
    document_id: UUID,
    _principal: AuthenticatedPrincipal = Depends(get_current_principal),
    session: AsyncSession = Depends(get_db_session),
) -> RenderedPagesResponse:
    bundle = await _load_document_bundle(session, document_id)
    typst_source = _compile_source_from_bundle(*bundle)
    try:
        pages = compile_typst_to_svg_pages(typst_source)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Typst compilation failed: {exc}",
        ) from exc
    return RenderedPagesResponse(document_id=document_id, page_count=len(pages), pages=pages)


@router.get("/documents/{document_id}/pdf", operation_id="downloadSidewinderPdf")
async def download_document_pdf(
    document_id: UUID,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    session: AsyncSession = Depends(get_db_session),
) -> Response:
    bundle = await _load_document_bundle(session, document_id)
    doc, fund = bundle[0], bundle[1]
    typst_source = _compile_source_from_bundle(*bundle)
    try:
        pdf_bytes = compile_typst_to_pdf(typst_source)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Typst PDF generation failed: {exc}",
        ) from exc

    await record_audit_event(
        session,
        tenant_id=principal.tenant_id,
        actor_id=principal.user_id,
        actor_role=principal.role.value,
        action="sidewinder.pdf_exported",
        target_type="sidewinder_document",
        target_id=str(doc.id),
        payload={"fund_code": fund.fund_code, "bytes": len(pdf_bytes)},
    )
    safe_name = f"{fund.fund_code}_{doc.document_type.lower()}.pdf"
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{safe_name}"'},
    )
