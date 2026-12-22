"""Multi-format fund document parser for Non-SEC, Exempt, Offshore, Institutional, and Registered funds.

Supports single-file or combined multi-file onboarding from:
  - PDF (.pdf): audited financial statements, investor reports, PPMs, offering documents
  - Microsoft Word (.docx): financial statement drafts, Notes Library, LPAs / PPMs
  - Microsoft Excel (.xlsx, .xlsm): financial statement workbooks & schedule bindings
"""

from __future__ import annotations

import io
import re
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any

import openpyxl
import pdfplumber
from docx import Document as DocxDocument
from docx.oxml.table import CT_Tbl
from docx.oxml.text.paragraph import CT_P
from docx.table import Table as DocxTable
from docx.text.paragraph import Paragraph as DocxParagraph

from app.core.decimal import quantize_money
from app.engines.sec_parser import (
    DEFAULT_STYLE_TOKENS,
    ExtractedLine,
    ExtractedNote,
    ExtractedStatement,
    _categorize_note,
    _classify_row_type,
    _clean_text,
    _detect_unit_scale,
    _parse_decimal,
    _split_headers_and_data,
)
from app.models.fs import StatementRowType, StatementSourceType, StatementType

SUPPORTED_UPLOAD_EXTENSIONS = {".pdf", ".docx", ".xlsx", ".xlsm"}

CURRENCY_SYMBOLS = {
    "USD": "$",
    "EUR": "€",
    "GBP": "£",
    "CAD": "C$",
    "CHF": "CHF ",
    "JPY": "¥",
}


@dataclass
class UploadedFilePayload:
    filename: str
    content: bytes
    sheet_names: list[str] | None = None
    page_range: tuple[int, int] | None = None


@dataclass
class ParsedUploadStatement:
    statement: ExtractedStatement
    source_type: StatementSourceType


@dataclass
class ParsedUploadedDocuments:
    style_tokens: dict[str, Any]
    statements: list[ParsedUploadStatement]
    notes: list[ExtractedNote]
    monikers: dict[str, str]
    detected_net_assets: Decimal | None
    source_formats: list[str] = field(default_factory=list)


def _format_currency(amount: Decimal, currency: str) -> str:
    sym = CURRENCY_SYMBOLS.get(currency.upper(), "$")
    return f"{sym}{amount:,.2f}"


def _classify_broad_statement(
    title_hint: str, rows: list[list[str]]
) -> tuple[StatementType, str]:
    """Classify financial statements across Private Equity, Hedge, Credit, Offshore, and 1940 Act funds."""
    h_low = title_hint.lower()
    body_text = " ".join(r[0].lower() for r in rows[:45] if r)

    # 1. Title / Sheet Name classification
    if any(
        k in h_low
        for k in (
            "statement of assets",
            "financial condition",
            "balance sheet",
            "assets and liabilities",
            "soa",
        )
    ):
        clean_title = title_hint.strip() if len(title_hint.strip()) > 4 else "Statement of Assets and Liabilities"
        return StatementType.SOA, clean_title
    if any(
        k in h_low
        for k in (
            "statement of operations",
            "income statement",
            "profit and loss",
            "p&l",
            "soo",
        )
    ):
        clean_title = title_hint.strip() if len(title_hint.strip()) > 4 else "Statement of Operations"
        return StatementType.SOO, clean_title
    if any(
        k in h_low
        for k in (
            "partners' capital",
            "partners capital",
            "members' capital",
            "changes in net assets",
            "changes in equity",
            "scna",
        )
    ):
        clean_title = (
            title_hint.strip()
            if len(title_hint.strip()) > 4
            else "Statement of Changes in Net Assets / Partners' Capital"
        )
        return StatementType.SCNA, clean_title
    if any(k in h_low for k in ("financial highlights", "highlights", "per share", "irr", "moic")):
        return StatementType.FINANCIAL_HIGHLIGHTS, (
            title_hint.strip() if len(title_hint.strip()) > 4 else "Financial Highlights"
        )
    if any(
        k in h_low
        for k in (
            "schedule of investments",
            "portfolio of investments",
            "condensed schedule",
            "holdings",
            "soi",
        )
    ):
        return StatementType.SOI, (
            title_hint.strip() if len(title_hint.strip()) > 4 else "Schedule of Investments"
        )
    if any(k in h_low for k in ("fee", "expense ratio", "management fee")):
        return StatementType.FEE_TABLE, (
            title_hint.strip() if len(title_hint.strip()) > 4 else "Fees and Expenses Schedule"
        )
    if any(k in h_low for k in ("performance", "returns", "track record")):
        return StatementType.PERFORMANCE_TABLE, (
            title_hint.strip() if len(title_hint.strip()) > 4 else "Performance Summary"
        )
    if "cash flow" in h_low:
        return StatementType.OTHER, "Statement of Cash Flows"

    # 2. Body row heuristics
    if "total assets" in body_text and (
        "total liabilities" in body_text
        or "net assets" in body_text
        or "partners' capital" in body_text
        or "partners capital" in body_text
    ):
        return StatementType.SOA, (
            title_hint.strip() if len(title_hint.strip()) > 4 else "Statement of Assets and Liabilities"
        )
    if (
        "investment income" in body_text
        or "total income" in body_text
        or "interest income" in body_text
    ) and ("total expenses" in body_text or "net investment income" in body_text):
        return StatementType.SOO, (
            title_hint.strip() if len(title_hint.strip()) > 4 else "Statement of Operations"
        )
    if (
        "capital contributions" in body_text
        or "partners' capital" in body_text
        or "increase in net assets" in body_text
        or "distributions to partners" in body_text
        or "distributions to shareholders" in body_text
    ):
        return StatementType.SCNA, (
            title_hint.strip()
            if len(title_hint.strip()) > 4
            else "Statement of Changes in Net Assets / Partners' Capital"
        )
    if "total return" in body_text or "net irr" in body_text or "net asset value, beginning" in body_text:
        return StatementType.FINANCIAL_HIGHLIGHTS, (
            title_hint.strip() if len(title_hint.strip()) > 4 else "Financial Highlights"
        )
    if "cash flows from operating" in body_text or "cash flows from financing" in body_text:
        return StatementType.OTHER, "Statement of Cash Flows"

    clean = title_hint.strip()
    return StatementType.OTHER, clean if clean else "Financial Schedule"


def _extract_metrics_from_statement(
    stmt: ExtractedStatement, key_metrics: dict[str, Decimal]
) -> None:
    scale = Decimal(stmt.unit_scale or 1)
    for ln in stmt.lines:
        if ln.primary_amount is None:
            continue
        low = ln.label.lower()
        amt = quantize_money(ln.primary_amount * scale)
        if "total assets" in low and "TOTAL_ASSETS" not in key_metrics and amt > Decimal("0"):
            key_metrics["TOTAL_ASSETS"] = amt
        elif "total liabilities" in low and "TOTAL_LIABILITIES" not in key_metrics:
            key_metrics["TOTAL_LIABILITIES"] = amt
        elif (
            (
                "net assets" in low
                or "partners' capital" in low
                or "partners capital" in low
                or "members' capital" in low
                or "total equity" in low
            )
            and "beginning" not in low
            and "change" not in low
            and "increase" not in low
            and "decrease" not in low
            and "per share" not in low
            and "NET_ASSETS" not in key_metrics
            and amt > Decimal("0")
        ):
            key_metrics["NET_ASSETS"] = amt
        elif "net investment income" in low and "NET_INVESTMENT_INCOME" not in key_metrics:
            key_metrics["NET_INVESTMENT_INCOME"] = amt


def _build_extracted_statement(
    *,
    title_hint: str,
    rows: list[list[str]],
    source_meta: dict[str, Any],
    subtitle_hint: str | None = None,
    row_indents: list[int] | None = None,
    row_bolds: list[bool] | None = None,
) -> ExtractedStatement | None:
    cleaned_rows = [[_clean_text(c) for c in r] for r in rows]
    cleaned_rows = [r for r in cleaned_rows if any(c for c in r)]
    if len(cleaned_rows) < 2:
        return None

    stmt_type, canonical_title = _classify_broad_statement(title_hint, cleaned_rows)
    col_cap = 11 if stmt_type == StatementType.FINANCIAL_HIGHLIGHTS else 8
    col_counts = sorted(len(r) for r in cleaned_rows[:40])
    p90 = col_counts[int(len(col_counts) * 0.9)] if col_counts else 2
    max_cols = max(2, min(p90, col_cap))

    # If row 0 is already a complete non-numeric column header row (e.g. Excel / Word / PDF tables),
    # use it directly so subsequent section headers like "Assets" remain table rows instead of merging into headers.
    first_non_empty = [c for c in cleaned_rows[0][:max_cols] if c]
    first_has_values = any(_parse_decimal(c) is not None for c in cleaned_rows[0][1:max_cols])
    if len(first_non_empty) >= 2 and not first_has_values:
        columns = list(cleaned_rows[0][:max_cols])
        while len(columns) < max_cols:
            columns.append(f"Col {len(columns)}")
        if not columns[0]:
            columns[0] = "Line Item"
        data_rows = cleaned_rows[1:]
        table_subtitle = None
    else:
        columns, data_rows, table_subtitle = _split_headers_and_data(cleaned_rows, max_cols)
    if not data_rows:
        return None

    if stmt_type == StatementType.FINANCIAL_HIGHLIGHTS:
        unit_scale, unit_label = 1, "Per share data & ratios"
    else:
        context_txt = " ".join(
            [
                title_hint,
                subtitle_hint or "",
                table_subtitle or "",
                " ".join(" ".join(r) for r in cleaned_rows[:3]),
            ]
        )
        unit_scale, unit_label = _detect_unit_scale(context_txt)

    sub_parts: list[str] = []
    for part in (subtitle_hint, table_subtitle, unit_label):
        if part and part.lower() != canonical_title.lower() and part not in sub_parts:
            sub_parts.append(part)
    subtitle = " · ".join(sub_parts)[:220] if sub_parts else None

    header_offset = max(0, len(cleaned_rows) - len(data_rows))
    lines: list[ExtractedLine] = []
    for r_idx, row in enumerate(data_rows[:120]):
        label = (row[0] if row else "")[:480]
        if not label:
            continue
        val_cells = list(row[1:max_cols])
        while len(val_cells) < max_cols - 1:
            val_cells.append("")

        primary_amt: Decimal | None = None
        for vc in val_cells:
            parsed = _parse_decimal(vc)
            if parsed is not None:
                primary_amt = parsed
                break

        row_type = _classify_row_type(label, primary_amt is not None)
        orig_idx = header_offset + r_idx
        if row_bolds and orig_idx < len(row_bolds) and row_bolds[orig_idx]:
            if row_type == StatementRowType.LINE_ITEM and primary_amt is not None:
                row_type = StatementRowType.SUBTOTAL

        indent = (
            row_indents[orig_idx]
            if row_indents and orig_idx < len(row_indents)
            else (0 if row_type in (StatementRowType.SECTION_HEADER, StatementRowType.TOTAL) else 1)
        )

        lines.append(
            ExtractedLine(
                row_order=r_idx,
                row_type=row_type,
                indent_level=indent,
                label=label,
                primary_amount=primary_amt,
                values=val_cells,
                source_lineage={**source_meta, "row": orig_idx + 1},
            )
        )

    if not lines:
        return None

    return ExtractedStatement(
        statement_type=stmt_type,
        title=canonical_title,
        subtitle=subtitle,
        columns=columns,
        lines=lines,
        unit_scale=unit_scale,
    )


def _format_excel_cell(cell: openpyxl.cell.cell.Cell) -> str:
    val = cell.value
    if val is None:
        return ""
    if isinstance(val, bool):
        return "Yes" if val else "No"
    if isinstance(val, (int, float, Decimal)):
        num_fmt = str(cell.number_format or "")
        if "%" in num_fmt:
            return f"{float(val) * 100:.2f}%"
        if "$" in num_fmt or "€" in num_fmt or "£" in num_fmt:
            sym = "€" if "€" in num_fmt else ("£" if "£" in num_fmt else "$")
            dec = Decimal(str(val))
            if dec < 0:
                return f"{sym}({abs(dec):,.2f})" if "." in num_fmt else f"{sym}({abs(dec):,.0f})"
            return f"{sym}{dec:,.2f}" if "." in num_fmt else f"{sym}{dec:,.0f}"
        dec = Decimal(str(val))
        if dec == dec.to_integral_value():
            return f"{int(dec):,}" if abs(dec) >= 1000 else str(int(dec))
        return f"{dec:,.2f}"
    return _clean_text(str(val))


def _parse_excel_bytes(
    filename: str,
    raw_bytes: bytes,
    allowed_sheets: set[str] | None = None,
) -> tuple[list[ParsedUploadStatement], list[ExtractedNote], dict[str, Any]]:
    wb = openpyxl.load_workbook(io.BytesIO(raw_bytes), data_only=True)
    statements: list[ParsedUploadStatement] = []
    notes: list[ExtractedNote] = []
    style_hints: dict[str, Any] = {}

    for sheet_name in wb.sheetnames:
        if allowed_sheets is not None and sheet_name not in allowed_sheets:
            continue
        ws = wb[sheet_name]
        if ws.sheet_state != "visible":
            continue

        # Read non-empty rows up to 200 rows / 14 columns
        grid_rows: list[list[str]] = []
        row_indents: list[int] = []
        row_bolds: list[bool] = []
        max_non_empty_col = 0

        for r_idx, row_cells in enumerate(
            ws.iter_rows(min_row=1, max_row=200, min_col=1, max_col=14), start=1
        ):
            vals = [_format_excel_cell(c) for c in row_cells]
            if not any(v for v in vals):
                continue

            # Detect leading empty spacer columns cleanly
            last_idx = max(i for i, v in enumerate(vals) if v)
            max_non_empty_col = max(max_non_empty_col, last_idx + 1)

            first_cell = row_cells[0]
            indent = int(getattr(first_cell.alignment, "indent", 0) or 0)
            is_bold = bool(first_cell.font and first_cell.font.bold)

            # Capture primary workbook font / header fill color if present
            if r_idx <= 5 and first_cell.font and first_cell.font.name and "font_family" not in style_hints:
                fn = first_cell.font.name.lower()
                if any(k in fn for k in ("times", "georgia", "garamond", "cambria", "serif")):
                    style_hints["font_family"] = "Liberation Serif"
                    style_hints["heading_font"] = "Liberation Serif"
            if r_idx <= 5 and first_cell.fill and getattr(first_cell.fill, "fgColor", None):
                rgb = getattr(first_cell.fill.fgColor, "rgb", None)
                if isinstance(rgb, str) and len(rgb) in (6, 8):
                    hex_c = f"#{rgb[-6:].lower()}"
                    if hex_c not in ("#000000", "#ffffff", "#f8fafc", "#f1f5f9") and "primary_color" not in style_hints:
                        style_hints["primary_color"] = hex_c
                        style_hints["table_header_bg"] = hex_c

            grid_rows.append(vals)
            row_indents.append(min(indent, 3))
            row_bolds.append(is_bold)

        if not grid_rows:
            continue

        # Normalize row widths to max_non_empty_col
        trimmed_rows = [r[: max(2, max_non_empty_col)] for r in grid_rows]

        # Check if this worksheet is a Notes / Disclosures narrative tab
        low_sheet = sheet_name.lower()
        numeric_cells = sum(
            1 for r in trimmed_rows for c in r[1:] if _parse_decimal(c) is not None
        )
        if any(k in low_sheet for k in ("note", "disclosure", "footnote", "narrative")) and numeric_cells < 6:
            current_title = f"Notes — {sheet_name}"
            current_body: list[str] = []
            for r in trimmed_rows:
                line_txt = " ".join(c for c in r if c).strip()
                if not line_txt:
                    continue
                if re.match(r"^(?:note\s+\d+|section\s+\d+|\d+\.\s+[A-Z])", line_txt, re.IGNORECASE) and len(line_txt) <= 120:
                    if current_body:
                        body_str = "\n\n".join(current_body)
                        notes.append(
                            ExtractedNote(
                                note_key=f"excel_note_{len(notes) + 1}",
                                title=current_title,
                                category=_categorize_note(current_title, body_str),
                                body_template=body_str,
                                detected_monikers=[],
                            )
                        )
                        current_body = []
                    current_title = line_txt
                else:
                    current_body.append(line_txt)
            if current_body:
                body_str = "\n\n".join(current_body)
                notes.append(
                    ExtractedNote(
                        note_key=f"excel_note_{len(notes) + 1}",
                        title=current_title,
                        category=_categorize_note(current_title, body_str),
                        body_template=body_str,
                        detected_monikers=[],
                    )
                )
            continue

        # Extract leading title/subtitle rows (single-cell rows at the top of the sheet)
        title_hint = sheet_name
        subtitle_parts: list[str] = []
        start_idx = 0
        while start_idx < min(3, len(trimmed_rows)):
            non_empty = [c for c in trimmed_rows[start_idx] if c]
            if len(non_empty) == 1 and _parse_decimal(non_empty[0]) is None:
                txt = non_empty[0]
                if start_idx == 0 and len(txt) <= 110:
                    title_hint = txt
                elif len(txt) <= 130:
                    subtitle_parts.append(txt)
                start_idx += 1
            else:
                break

        stmt = _build_extracted_statement(
            title_hint=title_hint,
            rows=trimmed_rows[start_idx:],
            source_meta={"source": "excel_upload", "filename": filename, "sheet": sheet_name},
            subtitle_hint=" · ".join(subtitle_parts) if subtitle_parts else None,
            row_indents=row_indents[start_idx:],
            row_bolds=row_bolds[start_idx:],
        )
        if stmt is not None:
            statements.append(
                ParsedUploadStatement(
                    statement=stmt, source_type=StatementSourceType.EXCEL_BINDING
                )
            )

    return statements, notes, style_hints


def _extract_notes_from_paragraphs(
    paragraphs: list[tuple[str, bool]],
) -> list[ExtractedNote]:
    """Group ordered (text, is_heading) paragraphs into structured Notes."""
    notes: list[ExtractedNote] = []
    note_heading_re = re.compile(
        r"^(?:NOTE\s+\d+[A-Z]?[\s.\-:—–]+|Note\s+\d+[A-Z]?[\s.\-:—–]+|\d+\.\s+[A-Z][A-Za-z&,'\-/ ]{3,80}$)",
    )

    cur_title: str | None = None
    cur_paras: list[str] = []

    def _flush() -> None:
        nonlocal cur_title, cur_paras
        if cur_title and cur_paras:
            body = "\n\n".join(cur_paras).strip()
            if len(body) >= 35:
                notes.append(
                    ExtractedNote(
                        note_key=f"note_{len(notes) + 1}",
                        title=cur_title[:240],
                        category=_categorize_note(cur_title, body),
                        body_template=body[:4500],
                        detected_monikers=[],
                    )
                )
        cur_title = None
        cur_paras = []

    for txt, is_heading in paragraphs:
        clean = _clean_text(txt)
        if not clean or len(clean) < 3:
            continue
        is_explicit_note = bool(note_heading_re.match(clean)) and len(clean) <= 140
        if is_explicit_note or (is_heading and 4 <= len(clean) <= 115):
            # Avoid turning pure statement titles into empty notes
            low = clean.lower()
            if any(
                low.startswith(s)
                for s in (
                    "statement of assets",
                    "statement of operations",
                    "statement of changes",
                    "statement of cash flows",
                    "statement of financial condition",
                    "schedule of investments",
                    "financial highlights",
                    "table of contents",
                )
            ):
                _flush()
                continue
            _flush()
            cur_title = clean
        else:
            if cur_title is None and len(clean) >= 60:
                cur_title = "Overview & Basis of Presentation"
            if cur_title is not None:
                cur_paras.append(clean)

    _flush()
    return notes[:20]


def _parse_docx_bytes(
    filename: str, raw_bytes: bytes
) -> tuple[list[ParsedUploadStatement], list[ExtractedNote], dict[str, Any]]:
    doc = DocxDocument(io.BytesIO(raw_bytes))
    statements: list[ParsedUploadStatement] = []
    paragraphs: list[tuple[str, bool]] = []
    style_hints: dict[str, Any] = {}

    last_heading = Path(filename).stem
    for child in doc.element.body.iterchildren():
        if isinstance(child, CT_P):
            p = DocxParagraph(child, doc)
            txt = _clean_text(p.text)
            if not txt:
                continue
            style_name = (p.style.name if p.style and p.style.name else "").lower()
            is_bold_line = bool(
                p.runs
                and all(r.bold for r in p.runs if r.text.strip())
                and len(txt) <= 120
            )
            is_heading = "heading" in style_name or "title" in style_name or is_bold_line

            # Capture primary font / brand color from document runs
            for run in p.runs:
                if run.font.name and "font_family" not in style_hints:
                    fn = run.font.name.lower()
                    if any(k in fn for k in ("times", "georgia", "garamond", "cambria", "serif")):
                        style_hints["font_family"] = "Liberation Serif"
                        style_hints["heading_font"] = "Liberation Serif"
                if run.font.color and run.font.color.rgb and "primary_color" not in style_hints:
                    hex_c = f"#{str(run.font.color.rgb).lower()}"
                    if hex_c not in ("#000000", "#ffffff", "#333333", "#1e293b"):
                        style_hints["primary_color"] = hex_c
                        style_hints["table_header_bg"] = hex_c

            if is_heading:
                last_heading = txt
            paragraphs.append((txt, is_heading))

        elif isinstance(child, CT_Tbl):
            tbl = DocxTable(child, doc)
            rows: list[list[str]] = []
            for row in tbl.rows:
                cells = [_clean_text(c.text) for c in row.cells]
                # Collapse Word merged-cell duplicates while keeping column alignment
                if any(cells):
                    rows.append(cells)
            stmt = _build_extracted_statement(
                title_hint=last_heading,
                rows=rows,
                source_meta={"source": "docx_upload", "filename": filename},
            )
            if stmt is not None:
                statements.append(
                    ParsedUploadStatement(
                        statement=stmt, source_type=StatementSourceType.CORE_FS
                    )
                )

    notes = _extract_notes_from_paragraphs(paragraphs)
    return statements, notes, style_hints


def _parse_pdf_bytes(
    filename: str,
    raw_bytes: bytes,
    page_range: tuple[int, int] | None = None,
) -> tuple[list[ParsedUploadStatement], list[ExtractedNote], dict[str, Any]]:
    statements: list[ParsedUploadStatement] = []
    paragraphs: list[tuple[str, bool]] = []
    style_hints: dict[str, Any] = {}

    with pdfplumber.open(io.BytesIO(raw_bytes)) as pdf:
        last_heading = Path(filename).stem
        start_pg = max(1, page_range[0]) if page_range else 1
        end_pg = min(len(pdf.pages), page_range[1]) if page_range else min(len(pdf.pages), 60)
        for page_idx in range(start_pg, end_pg + 1):
            page = pdf.pages[page_idx - 1]
            # Extract font cues on first few pages
            if page_idx <= 3 and "font_family" not in style_hints and page.chars:
                font_names = " ".join(
                    str(ch.get("fontname", "")).lower() for ch in page.chars[:200]
                )
                if any(k in font_names for k in ("times", "georgia", "garamond", "serif", "cambria")):
                    style_hints["font_family"] = "Liberation Serif"
                    style_hints["heading_font"] = "Liberation Serif"

            page_text = page.extract_text() or ""
            for raw_line in page_text.splitlines():
                line = _clean_text(raw_line)
                if not line:
                    continue
                is_heading = bool(
                    re.match(
                        r"^(?:NOTE\s+\d+|Note\s+\d+|Statement\s+of\s+|Schedule\s+of\s+|Balance\s+Sheet|Financial\s+Highlights|Section\s+\d+|\d+\.\s+[A-Z])",
                        line,
                    )
                    and len(line) <= 125
                )
                if is_heading:
                    last_heading = line
                paragraphs.append((line, is_heading))

            # Extract structured tables from the page
            tables = page.extract_tables() or []
            for t_idx, raw_table in enumerate(tables):
                rows = [
                    [_clean_text(cell or "") for cell in row]
                    for row in raw_table
                    if row and any((cell or "").strip() for cell in row)
                ]
                if len(rows) < 2:
                    continue
                stmt = _build_extracted_statement(
                    title_hint=last_heading,
                    rows=rows,
                    source_meta={
                        "source": "pdf_upload",
                        "filename": filename,
                        "page": page_idx,
                        "table": t_idx + 1,
                    },
                )
                if stmt is not None:
                    statements.append(
                        ParsedUploadStatement(
                            statement=stmt, source_type=StatementSourceType.CORE_FS
                        )
                    )

    notes = _extract_notes_from_paragraphs(paragraphs)
    return statements, notes, style_hints


def _inject_monikers_into_notes(
    notes: list[ExtractedNote],
    *,
    fund_name: str,
    client_name: str,
    period_label: str,
    monikers: dict[str, str],
) -> None:
    fee_re = re.compile(
        r"(?:advisory|management)\s+fee[^\n.]{0,90}?(\d+(?:\.\d+)?%)",
        re.IGNORECASE,
    )
    perf_re = re.compile(
        r"(?:performance\s+fee|carried\s+interest|incentive\s+(?:fee|allocation))[^\n.]{0,90}?(\d+(?:\.\d+)?%)",
        re.IGNORECASE,
    )

    for note in notes:
        body = note.body_template
        detected: list[str] = []

        if fund_name and len(fund_name) > 4 and fund_name.lower() in body.lower():
            body = re.sub(re.escape(fund_name), "{{FUND_NAME}}", body, flags=re.IGNORECASE)
            detected.append("FUND_NAME")

        if (
            client_name
            and client_name.lower() != fund_name.lower()
            and len(client_name) > 4
            and client_name.lower() in body.lower()
        ):
            body = re.sub(re.escape(client_name), "{{SPONSOR_NAME}}", body, flags=re.IGNORECASE)
            detected.append("SPONSOR_NAME")

        if period_label and period_label.lower() in body.lower():
            body = re.sub(re.escape(period_label), "{{PERIOD_END}}", body, flags=re.IGNORECASE)
            detected.append("PERIOD_END")

        m_fee = fee_re.search(body)
        if m_fee:
            rate = m_fee.group(1)
            monikers.setdefault("MANAGEMENT_FEE_RATE", rate)
            body = body.replace(rate, "{{MANAGEMENT_FEE_RATE}}", 1)
            detected.append("MANAGEMENT_FEE_RATE")

        m_perf = perf_re.search(body)
        if m_perf:
            rate = m_perf.group(1)
            monikers.setdefault("PERFORMANCE_FEE_RATE", rate)
            body = body.replace(rate, "{{PERFORMANCE_FEE_RATE}}", 1)
            detected.append("PERFORMANCE_FEE_RATE")

        note.body_template = body
        note.detected_monikers = sorted(set(detected))


def parse_uploaded_documents(
    files: list[UploadedFilePayload],
    *,
    fund_name: str,
    client_name: str,
    period_label: str,
    fund_structure: str,
    regulatory_regime: str,
    accounting_standard: str,
    base_currency: str,
) -> ParsedUploadedDocuments:
    """Parse one or more uploaded PDF, Word (.docx), or Excel (.xlsx/.xlsm) files into a unified fund bundle."""
    excel_stmts: list[ParsedUploadStatement] = []
    doc_stmts: list[ParsedUploadStatement] = []
    all_notes: list[ExtractedNote] = []
    merged_style = dict(DEFAULT_STYLE_TOKENS)
    source_formats: list[str] = []

    for f in files:
        ext = Path(f.filename).suffix.lower()
        if ext in (".xlsx", ".xlsm"):
            source_formats.append("EXCEL")
            allowed = set(f.sheet_names) if f.sheet_names else None
            stmts, notes, hints = _parse_excel_bytes(f.filename, f.content, allowed_sheets=allowed)
            excel_stmts.extend(stmts)
            all_notes.extend(notes)
            merged_style.update(hints)
        elif ext == ".docx":
            source_formats.append("WORD")
            stmts, notes, hints = _parse_docx_bytes(f.filename, f.content)
            doc_stmts.extend(stmts)
            all_notes.extend(notes)
            merged_style.update(hints)
        elif ext == ".pdf":
            source_formats.append("PDF")
            stmts, notes, hints = _parse_pdf_bytes(f.filename, f.content, page_range=f.page_range)
            doc_stmts.extend(stmts)
            all_notes.extend(notes)
            merged_style.update(hints)

    # When combining Excel + PDF/Word: prioritize precision Excel statements, then append any non-duplicate PDF/Word tables
    combined_stmts: list[ParsedUploadStatement] = list(excel_stmts)
    excel_types = {s.statement.statement_type for s in excel_stmts}
    for ds in doc_stmts:
        if ds.statement.statement_type == StatementType.OTHER or ds.statement.statement_type not in excel_types:
            combined_stmts.append(ds)

    key_metrics: dict[str, Decimal] = {}
    for ps in combined_stmts:
        _extract_metrics_from_statement(ps.statement, key_metrics)

    monikers: dict[str, str] = {
        "FUND_NAME": fund_name,
        "SPONSOR_NAME": client_name,
        "PERIOD_END": period_label,
        "FUND_STRUCTURE": fund_structure,
        "REGULATORY_REGIME": regulatory_regime,
        "ACCOUNTING_STANDARD": accounting_standard,
        "BASE_CURRENCY": base_currency.upper(),
    }
    if "NET_ASSETS" in key_metrics:
        monikers["NET_ASSETS"] = _format_currency(key_metrics["NET_ASSETS"], base_currency)
    if "TOTAL_ASSETS" in key_metrics:
        monikers["TOTAL_ASSETS"] = _format_currency(key_metrics["TOTAL_ASSETS"], base_currency)
    if "TOTAL_LIABILITIES" in key_metrics:
        monikers["TOTAL_LIABILITIES"] = _format_currency(
            key_metrics["TOTAL_LIABILITIES"], base_currency
        )
    if "NET_INVESTMENT_INCOME" in key_metrics:
        monikers["NET_INVESTMENT_INCOME"] = _format_currency(
            key_metrics["NET_INVESTMENT_INCOME"], base_currency
        )

    if not all_notes:
        all_notes.append(
            ExtractedNote(
                note_key="note_1_organization",
                title="Note 1 — Organization and Basis of Presentation",
                category="Organization",
                body_template=(
                    "{{FUND_NAME}} is a {{FUND_STRUCTURE}} managed by {{SPONSOR_NAME}} "
                    "({{REGULATORY_REGIME}}). These financial statements have been prepared in "
                    "accordance with {{ACCOUNTING_STANDARD}} for the reporting period ended "
                    "{{PERIOD_END}} and are presented in {{BASE_CURRENCY}}."
                ),
                detected_monikers=[
                    "ACCOUNTING_STANDARD",
                    "BASE_CURRENCY",
                    "FUND_NAME",
                    "FUND_STRUCTURE",
                    "PERIOD_END",
                    "REGULATORY_REGIME",
                    "SPONSOR_NAME",
                ],
            )
        )
    else:
        _inject_monikers_into_notes(
            all_notes,
            fund_name=fund_name,
            client_name=client_name,
            period_label=period_label,
            monikers=monikers,
        )

    return ParsedUploadedDocuments(
        style_tokens=merged_style,
        statements=combined_stmts,
        notes=all_notes,
        monikers=monikers,
        detected_net_assets=key_metrics.get("NET_ASSETS"),
        source_formats=sorted(set(source_formats)),
    )
