"""Bridge connecting Slice 1 Automated Onboarding (SEC EDGAR & Bulk 100+ Fund Wizard)
directly into Slice 2 Multi-Tier Templates, Client/Fund-Group Segregation & Live STP.
"""

from __future__ import annotations

import csv
import io
import zipfile
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID

import openpyxl
from docx import Document as DocxDocument
from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import AuthenticatedPrincipal
from app.engines.bulk_classifier import detect_tabular_role
from app.engines.document_parser import UploadedFilePayload
from app.engines.stp_engine import (
    StpRunSummary,
    ingest_raw_feed,
    run_stp_for_fund,
    slugify_code,
)
from app.models.ref import Fund, ReportingPeriod
from app.models.sidewinder import SidewinderNote
from app.models.stp import (
    FeedType,
    FundGroup,
    ReportTemplate,
    TemplateScopeLevel,
)
from app.scripts.seed_stp_showcase import _balanced_tb_rows, _holdings_for_fund, _notes_for_fund


def _map_regime_to_stp(regime: str) -> tuple[str, bool]:
    norm = (regime or "").upper()
    if any(k in norm for k in ("1940", "SEC_REGISTERED", "REGISTERED", "OEF", "ETF")):
        return "US_1940_ACT", False
    if any(k in norm for k in ("OFFSHORE", "UCITS", "AIFMD", "CAYMAN", "NON_US")):
        return "OFFSHORE_ALTERNATIVE", True
    return "PRIVATE_EXEMPT", True


async def ensure_fund_group_and_template(
    session: AsyncSession,
    *,
    principal: AuthenticatedPrincipal,
    client_name: str,
    group_name: str | None,
    regime: str,
    accounting_standard: str,
    fund_group_id: UUID | None = None,
    new_fund_group_name: str | None = None,
    template_id: UUID | None = None,
    auto_create_group_template: bool = True,
    detected_unit_scale: str = "EXACT",
    style_tokens: dict[str, Any] | None = None,
) -> tuple[FundGroup, ReportTemplate | None]:
    """Resolve or create a segregated Client / Fund Group and attach or auto-seed its multi-tier Template."""
    stp_regime, is_private_lp = _map_regime_to_stp(regime)
    clean_client = (client_name or "Independent Sponsor").strip()
    clean_group_name = (new_fund_group_name or group_name or f"{clean_client} Complex").strip()

    # 1. Resolve or create segregated FundGroup
    group: FundGroup | None = None
    if fund_group_id is not None:
        if not principal.can_access_fund_group(fund_group_id):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Access denied: target client / fund group is outside your segregated scope",
            )
        group = await session.get(FundGroup, fund_group_id)
        if group is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Selected client / fund group not found",
            )
    else:
        grp_code = slugify_code(clean_group_name)[:48]
        group = (
            await session.execute(select(FundGroup).where(FundGroup.group_code == grp_code))
        ).scalar_one_or_none()
        if group is None:
            group = FundGroup(
                tenant_id=principal.tenant_id,
                group_code=grp_code,
                client_name=clean_client,
                group_name=clean_group_name,
                regime=stp_regime,
                accounting_standard=accounting_standard or "US_GAAP_ASC946",
                isolation_namespace=f"grp://{grp_code.lower()}",
            )
            session.add(group)
            await session.flush()

    # 2. Resolve explicit template OR auto-seed a CLIENT_GROUP template from harvested filing/docs
    chosen_tpl: ReportTemplate | None = None
    if template_id is not None:
        tpl = await session.get(ReportTemplate, template_id)
        if tpl is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Selected reporting template not found",
            )
        if (
            tpl.scope_level == TemplateScopeLevel.CLIENT_GROUP.value
            and tpl.fund_group_id is not None
            and tpl.fund_group_id != group.id
        ):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Data segregation violation: cannot attach another client group's template",
            )
        chosen_tpl = tpl
        if group.default_template_id is None:
            group.default_template_id = tpl.id
            await session.flush()
    elif group.default_template_id is not None:
        chosen_tpl = await session.get(ReportTemplate, group.default_template_id)
    elif auto_create_group_template:
        tpl_code = slugify_code(f"GRP-{group.group_code}")[:64]
        chosen_tpl = (
            await session.execute(select(ReportTemplate).where(ReportTemplate.code == tpl_code))
        ).scalar_one_or_none()
        if chosen_tpl is None:
            sys_code = "SYS-PRIVATE-ASC946" if is_private_lp else "SYS-1940ACT-GAAP"
            parent_sys = (
                await session.execute(select(ReportTemplate).where(ReportTemplate.code == sys_code))
            ).scalar_one_or_none()

            fmt_seed: dict[str, Any] = {
                "unit_scale": detected_unit_scale if detected_unit_scale in ("EXACT", "THOUSANDS", "MILLIONS") else "EXACT",
                "decimal_places": 0,
                "rounding_method": "LARGEST_REMAINDER",
                "negative_format": "PARENTHESES",
                "soi_grouping": "SECTOR" if is_private_lp else "ASSET_CLASS",
            }
            if is_private_lp:
                fmt_seed["section_labels"] = {
                    "SOA_TITLE": "Statement of Assets, Liabilities and Partners' Capital",
                    "SCNA_TITLE": "Statement of Changes in Partners' Capital",
                    "NET_ASSETS_LABEL": "Partners' Capital",
                }
            style_seed: dict[str, Any] = {}
            for k in ("primary_color", "accent_color", "table_header_bg", "table_stripe_bg", "font_family"):
                if style_tokens and style_tokens.get(k):
                    style_seed[k] = style_tokens[k]

            wp_seed: list[dict[str, Any]] = []
            if is_private_lp:
                wp_seed = [
                    {
                        "key": "wp_net_expense_ratio",
                        "var_key": "NET_EXPENSE_RATIO",
                        "name": "Net Expense Ratio (vs. 325 bps LP Cap)",
                        "category": "Ratios & Fees",
                        "formula": "TOTAL_EXPENSES / AVG_NET_ASSETS * 100",
                        "unit": "percent",
                        "decimals": 2,
                        "parameters": {"expense_cap_bps": 325},
                        "is_enabled": True,
                    }
                ]

            chosen_tpl = ReportTemplate(
                tenant_id=principal.tenant_id,
                code=tpl_code,
                name=f"{group.client_name} · {('Private Fund LP' if is_private_lp else '1940 Act GAAP')} Template",
                description=(
                    f"Auto-generated client group template for {group.group_name} "
                    f"from onboarded filing/documents ({fmt_seed['unit_scale']})."
                ),
                scope_level=TemplateScopeLevel.CLIENT_GROUP.value,
                regime=stp_regime,
                parent_template_id=parent_sys.id if parent_sys else None,
                fund_group_id=group.id,
                formatting_json=fmt_seed,
                mapping_rules_json=[],
                workpaper_rules_json=wp_seed,
                style_overrides_json=style_seed,
            )
            session.add(chosen_tpl)
            await session.flush()
        group.default_template_id = chosen_tpl.id
        await session.flush()

    return group, chosen_tpl


def _inspect_payload_role(payload: UploadedFilePayload) -> str:
    """Detect whether an uploaded payload is raw TRIAL_BALANCE, raw HOLDINGS, or FINANCIAL_REPORT."""
    ext = Path(payload.filename).suffix.lower()
    if ext == ".csv":
        text = payload.content.decode("utf-8-sig", errors="replace")
        first_row = next(csv.reader(io.StringIO(text)), [])
        role = detect_tabular_role(first_row, payload.filename)
        return role if role in ("TRIAL_BALANCE", "HOLDINGS") else "TRIAL_BALANCE"
    if ext in (".xlsx", ".xlsm") and not payload.sheet_names:
        try:
            wb = openpyxl.load_workbook(io.BytesIO(payload.content), data_only=True, read_only=True)
            visible = [s for s in wb.sheetnames if getattr(wb[s], "sheet_state", "visible") == "visible"]
            if len(visible) == 1:
                ws = wb[visible[0]]
                headers: list[str] = []
                for r_idx, row in enumerate(ws.iter_rows(min_row=1, max_row=3, max_col=12, values_only=True)):
                    vals = [str(v).strip() for v in row if v is not None and str(v).strip()]
                    if vals and not headers and r_idx < 3:
                        headers = vals
                wb.close()
                role = detect_tabular_role(headers, f"{payload.filename} {visible[0]}")
                if role in ("TRIAL_BALANCE", "HOLDINGS"):
                    return role
            else:
                wb.close()
        except Exception:
            pass
    return "FINANCIAL_REPORT"


def split_raw_stp_payloads(
    payloads: list[UploadedFilePayload],
    explicit_roles: dict[str, str] | None = None,
) -> tuple[list[UploadedFilePayload], list[UploadedFilePayload], list[UploadedFilePayload]]:
    """Split payloads into (trial_balance_payloads, holdings_payloads, document_payloads)."""
    tb_list: list[UploadedFilePayload] = []
    hd_list: list[UploadedFilePayload] = []
    doc_list: list[UploadedFilePayload] = []

    for p in payloads:
        role = (explicit_roles or {}).get(p.filename) or _inspect_payload_role(p)
        if role == "TRIAL_BALANCE":
            tb_list.append(p)
        elif role == "HOLDINGS":
            hd_list.append(p)
        else:
            doc_list.append(p)
    return tb_list, hd_list, doc_list


async def ingest_and_run_stp_during_onboarding(
    session: AsyncSession,
    *,
    fund: Fund,
    period: ReportingPeriod,
    principal: AuthenticatedPrincipal,
    tb_payloads: list[UploadedFilePayload],
    holdings_payloads: list[UploadedFilePayload],
    is_private_lp: bool,
) -> tuple[StpRunSummary, int, int]:
    """Ingest raw TB & Holdings files discovered during onboarding and execute STP straight-through."""
    tb_rows_total = 0
    hd_rows_total = 0

    for p in tb_payloads:
        batch = await ingest_raw_feed(
            session,
            fund=fund,
            period=period,
            feed_type=FeedType.TRIAL_BALANCE,
            filename=p.filename,
            content=p.content,
            source_system="Onboarding Bulk Wizard",
            actor_id=principal.user_id,
        )
        tb_rows_total += batch.row_count

    for p in holdings_payloads:
        batch = await ingest_raw_feed(
            session,
            fund=fund,
            period=period,
            feed_type=FeedType.HOLDINGS,
            filename=p.filename,
            content=p.content,
            source_system="Onboarding Bulk Wizard",
            actor_id=principal.user_id,
        )
        hd_rows_total += batch.row_count

    # Ensure institutional Notes with live {{MONIKER}} tokens exist if no Word/PDF notes were paired
    existing_notes = (
        await session.execute(select(SidewinderNote).where(SidewinderNote.fund_id == fund.id).limit(1))
    ).scalar_one_or_none()
    if existing_notes is None:
        for idx, (nkey, ntitle, ncat, nbody) in enumerate(_notes_for_fund(fund.name, is_private_lp)):
            session.add(
                SidewinderNote(
                    tenant_id=fund.tenant_id,
                    fund_id=fund.id,
                    note_key=nkey,
                    title=ntitle,
                    category=ncat,
                    display_order=idx,
                    body_template=nbody,
                    detected_monikers_json=[
                        "FUND_NAME",
                        "CLIENT_NAME",
                        "PERIOD_END",
                        "NET_ASSETS",
                        "TOTAL_INVESTMENTS",
                        "NET_INVESTMENT_INCOME",
                        "NET_EXPENSE_RATIO",
                        "MANAGEMENT_FEE_EXPENSE",
                        "LEVEL_3_PCT",
                        "NAV_PER_SHARE",
                    ],
                )
            )
        await session.flush()

    summary = await run_stp_for_fund(
        session,
        fund=fund,
        period_id=period.id,
        actor_id=principal.user_id,
        actor_role=principal.role.value,
        trigger_reason="stp.onboarding_wizard_auto",
    )
    return summary, tb_rows_total, hd_rows_total


def build_sample_stp_zip_bytes() -> bytes:
    """Build a ready-to-upload 3-fund ZIP containing Trial Balance CSVs + Holdings CSVs + Word Footnotes."""
    specs = [
        ("Kestrel_Senior_Direct_Lending_LP", "Kestrel Senior Direct Lending Fund I, L.P.", Decimal("0.85"), True),
        ("Kestrel_Opportunistic_Credit_LP", "Kestrel Opportunistic Credit Fund II, L.P.", Decimal("0.55"), True),
        ("Kestrel_Specialty_Income_LP", "Kestrel Specialty Income Co-Invest, L.P.", Decimal("0.32"), True),
    ]

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for folder, fund_name, scale, is_priv in specs:
            tb_rows = _balanced_tb_rows(scale=scale, is_private_credit=is_priv)
            tb_io = io.StringIO()
            writer = csv.writer(tb_io)
            writer.writerow(
                ["account_code", "account_name", "account_category", "debit", "credit", "ending_balance", "prior_balance"]
            )
            total_inv = Decimal("0")
            for r in tb_rows:
                if r["account_code"].startswith("11"):
                    total_inv += r["ending_balance"]
                writer.writerow(
                    [
                        r["account_code"],
                        r["account_name"],
                        r["account_category"],
                        str(r["debit"]),
                        str(r["credit"]),
                        str(r["ending_balance"]),
                        str(r["prior_balance"]),
                    ]
                )
            zf.writestr(f"{folder}/{folder}_trial_balance.csv", tb_io.getvalue().encode("utf-8"))

            hd_rows = _holdings_for_fund(total_investments_fv=total_inv, is_private_credit=is_priv)
            hd_io = io.StringIO()
            hwriter = csv.writer(hd_io)
            hwriter.writerow(
                ["security_id", "ticker", "security_name", "asset_class", "sector", "fair_value_level", "quantity", "cost_basis", "market_value"]
            )
            for h in hd_rows:
                hwriter.writerow(
                    [
                        h["security_id"],
                        h["ticker"],
                        h["security_name"],
                        h["asset_class"],
                        h["sector"],
                        h["fair_value_level"],
                        str(h["quantity"]),
                        str(h["cost_basis"]),
                        str(h["market_value"]),
                    ]
                )
            zf.writestr(f"{folder}/{folder}_holdings.csv", hd_io.getvalue().encode("utf-8"))

            doc = DocxDocument()
            doc.add_heading(f"{fund_name} — Notes to Financial Statements", level=1)
            doc.add_paragraph(
                "Prepared under U.S. GAAP (ASC 946) ($ in thousands) as of December 31, 2025. "
                "Managed by Kestrel Credit Advisors LLC (Exempt Private Fund under Regulation D / Section 3(c)(7))."
            )
            for _key, title, _cat, body in _notes_for_fund(fund_name, is_priv):
                doc.add_heading(title, level=2)
                for para in body.split("\n\n"):
                    doc.add_paragraph(para)
            doc_buf = io.BytesIO()
            doc.save(doc_buf)
            zf.writestr(f"{folder}/{folder}_notes.docx", doc_buf.getvalue())

    return buf.getvalue()
