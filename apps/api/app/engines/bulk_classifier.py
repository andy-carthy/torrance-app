"""Bulk fund auto-detection, ZIP unpacking, file pairing, and multi-fund splitting engine.

Designed for 100+ fund enterprise onboarding:
  - Unpacks mixed PDF, Word (.docx), Excel (.xlsx/.xlsm), and ZIP archives safely
  - Splits multi-fund Excel workbooks and multi-fund PDF reports into individual funds
  - Auto-pairs complementary files (e.g. FundA_Statements.xlsx + FundA_Notes.docx)
  - Auto-detects Regulatory Regime, Fund Structure (20 vehicle types), Document Purpose,
    Accounting Standard, Base Currency, Period End Date, and Confidence + Evidence snippets
"""

from __future__ import annotations

import csv
import io
import re
import zipfile
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from uuid import uuid4

import openpyxl
import pdfplumber
from docx import Document as DocxDocument

from app.engines.document_parser import SUPPORTED_UPLOAD_EXTENSIONS
from app.engines.sec_parser import _clean_text

BULK_UPLOAD_EXTENSIONS = SUPPORTED_UPLOAD_EXTENSIONS | {".csv"}
MAX_BATCH_FILES = 350
MAX_TOTAL_UNPACKED_BYTES = 300 * 1024 * 1024  # 300 MB safety ceiling

_FILE_SUFFIX_NOISE_RE = re.compile(
    r"(?:^|[\s_\-.])("
    r"fs|fin|financials?|statements?|stms?|notes?|footnotes?|disclosures?|"
    r"annual|semi[\s_\-]?annual|interim|quarterly|report|audit|audited|unaudited|"
    r"draft|final|v\d+|rev\d+|ppm|om|prospectus|offering|memo|memorandum|"
    r"workbook|schedule|soi|soa|soo|scna|highlights|tb|trial[\s_\-]?balance|"
    r"holdings?|positions?|portfolio|gl|raw|feed|q[1-4]|fy\d{2,4}|20\d{2}"
    r")(?=$|[\s_\-.])",
    re.IGNORECASE,
)

_STATEMENT_TAB_RE = re.compile(
    r"^(?:statement\s+of|balance\s+sheet|schedule\s+of|financial\s+highlights|"
    r"notes?|disclosures?|footnotes?|soa|soo|scna|soi|cash\s+flows?|summary|cover|toc|index)$",
    re.IGNORECASE,
)

_TAB_SPLIT_RE = re.compile(
    r"^(.{3,45}?)\s*(?:\||—|–| - |:)\s*(soa|soo|scna|soi|balance\s+sheet|"
    r"statement\s+of.*|schedule\s+of.*|financial\s+highlights|cash\s+flows?|notes?|operations|assets)$",
    re.IGNORECASE,
)

_MONTH_DATE_RE = re.compile(
    r"\b("
    r"January|February|March|April|May|June|July|August|September|October|November|December|"
    r"Jan\.?|Feb\.?|Mar\.?|Apr\.?|Jun\.?|Jul\.?|Aug\.?|Sep\.?|Sept\.?|Oct\.?|Nov\.?|Dec\.?"
    r")\s+(\d{1,2}),?\s+(20\d{2})\b",
    re.IGNORECASE,
)

_NUMERIC_DATE_RE = re.compile(r"\b(\d{1,2})/(\d{1,2})/(20\d{2})\b")

_FUND_ENTITY_LINE_RE = re.compile(
    r"([A-Z][A-Za-z0-9&,'\-./() ]{3,95}?\s(?:"
    r"Fund(?:\s+[IVX0-9]+)?|Partners(?:\s+[IVX0-9]+)?|LP|L\.P\.|LLC|L\.L\.C\.|"
    r"Ltd\.?|Limited|SICAV|ICAV|Trust|ETF|BDC|Portfolio|Series|Master\s+Fund|Feeder\s+Fund"
    r")(?:\s*\([^)]{2,30}\))?(?:\s*,?\s*(?:LP|L\.P\.|LLC|Ltd\.?))?)"
)

_SPONSOR_LINE_RE = re.compile(
    r"(?:managed\s+by|investment\s+(?:manager|adviser|advisor)\s*(?:is|:)|"
    r"general\s+partner\s*(?:is|:)|sponsored\s+by)\s+"
    r"([A-Z][A-Za-z0-9&,'\-./ ]{2,75}?(?:LLC|L\.L\.C\.|LP|L\.P\.|Inc\.?|Ltd\.?|Limited|"
    r"Advisors?|Advisers?|Management|Capital|Partners|Asset\s+Management|Group))",
    re.IGNORECASE,
)


@dataclass
class UnpackedFileItem:
    file_id: str
    filename: str
    content: bytes
    format_label: str  # PDF | WORD | EXCEL | CSV
    folder_hint: str | None = None
    archive_source: str | None = None


@dataclass
class DetectedFileSlice:
    file_id: str
    filename: str
    format_label: str
    size_bytes: int
    sheet_names: list[str] | None = None
    page_range: tuple[int, int] | None = None
    file_role: str = "FINANCIAL_REPORT"  # FINANCIAL_REPORT | TRIAL_BALANCE | HOLDINGS


@dataclass
class DetectedBulkFund:
    item_id: str
    fund_name: str
    client_name: str
    regulatory_regime: str
    fund_structure: str
    document_purpose: str
    accounting_standard: str
    base_currency: str
    publishing_mode: str
    report_date: date | None
    confidence: float
    needs_review: bool
    evidence: list[str]
    source_formats: list[str]
    estimated_statements: int
    estimated_notes: int
    files: list[DetectedFileSlice] = field(default_factory=list)
    has_trial_balance: bool = False
    has_holdings: bool = False
    stp_ready: bool = False
    detected_unit_scale: str = "EXACT"


@dataclass
class BulkInspectionResult:
    unpacked_files: list[UnpackedFileItem]
    detected_funds: list[DetectedBulkFund]
    warnings: list[str]


def _format_from_ext(ext: str) -> str:
    if ext == ".csv":
        return "CSV"
    if ext in (".xlsx", ".xlsm"):
        return "EXCEL"
    if ext == ".docx":
        return "WORD"
    return "PDF"


def detect_tabular_role(headers: list[str], filename: str) -> str:
    """Classify a CSV or Excel sheet as TRIAL_BALANCE, HOLDINGS, or FINANCIAL_REPORT."""
    norm_headers = {str(h or "").strip().lower().replace(" ", "_") for h in headers if h}
    lower_name = filename.lower()

    tb_header_hits = norm_headers & {
        "account_code",
        "acct",
        "gl_account",
        "ending_balance",
        "account_number",
    }
    if tb_header_hits or ({"debit", "credit"} <= norm_headers):
        return "TRIAL_BALANCE"

    hd_header_hits = norm_headers & {
        "security_id",
        "cusip",
        "isin",
        "sedol",
        "market_value",
        "fair_value_level",
        "fvlevel",
        "cost_basis",
    }
    if len(hd_header_hits) >= 2 or ({"security_name", "market_value"} <= norm_headers):
        return "HOLDINGS"

    if any(k in lower_name for k in ("trial_balance", "trial-balance", "_tb.", "-tb.", "gl_")):
        return "TRIAL_BALANCE"
    if any(k in lower_name for k in ("holdings", "positions", "_soi.", "-soi.")):
        return "HOLDINGS"
    return "FINANCIAL_REPORT"


def unpack_uploaded_files(
    raw_uploads: list[tuple[str, bytes]],
) -> tuple[list[UnpackedFileItem], list[str]]:
    """Unpack raw uploaded files & ZIP archives into flat list of supported PDF/Word/Excel/CSV items."""
    unpacked: list[UnpackedFileItem] = []
    warnings: list[str] = []
    total_bytes = 0

    for raw_name, raw_bytes in raw_uploads:
        clean_name = Path(raw_name or "upload").name
        ext = Path(clean_name).suffix.lower()

        if ext == ".zip":
            try:
                with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
                    for info in zf.infolist():
                        if info.is_dir():
                            continue
                        member_path = Path(info.filename)
                        parts = [p for p in member_path.parts if p not in ("", ".", "/")]
                        if not parts or any(p.startswith("__MACOSX") or p.startswith(".") for p in parts):
                            continue
                        member_name = parts[-1]
                        m_ext = Path(member_name).suffix.lower()
                        if m_ext not in BULK_UPLOAD_EXTENSIONS:
                            warnings.append(f"Skipped unsupported archive file '{info.filename}'")
                            continue
                        if len(unpacked) >= MAX_BATCH_FILES:
                            warnings.append(
                                f"Reached batch limit ({MAX_BATCH_FILES} files); remaining files skipped."
                            )
                            break
                        data = zf.read(info)
                        if not data:
                            warnings.append(f"Skipped empty archive file '{info.filename}'")
                            continue
                        total_bytes += len(data)
                        if total_bytes > MAX_TOTAL_UNPACKED_BYTES:
                            warnings.append("Exceeded maximum unpacked batch size (300 MB).")
                            break
                        # Preserve immediate parent folder inside ZIP for grouping
                        folder_hint = parts[-2] if len(parts) >= 2 else None
                        unpacked.append(
                            UnpackedFileItem(
                                file_id=uuid4().hex[:12],
                                filename=member_name,
                                content=data,
                                format_label=_format_from_ext(m_ext),
                                folder_hint=folder_hint,
                                archive_source=clean_name,
                            )
                        )
            except zipfile.BadZipFile:
                warnings.append(f"'{clean_name}' is not a valid ZIP archive and was skipped.")
            continue

        if ext not in BULK_UPLOAD_EXTENSIONS:
            warnings.append(
                f"Skipped unsupported file '{clean_name}' (supported: .pdf, .docx, .xlsx, .xlsm, .csv, .zip)."
            )
            continue
        if not raw_bytes:
            warnings.append(f"Skipped empty file '{clean_name}'.")
            continue
        if len(unpacked) >= MAX_BATCH_FILES:
            warnings.append(f"Reached batch limit ({MAX_BATCH_FILES} files); remaining files skipped.")
            break
        total_bytes += len(raw_bytes)
        if total_bytes > MAX_TOTAL_UNPACKED_BYTES:
            warnings.append("Exceeded maximum unpacked batch size (300 MB).")
            break

        unpacked.append(
            UnpackedFileItem(
                file_id=uuid4().hex[:12],
                filename=clean_name,
                content=raw_bytes,
                format_label=_format_from_ext(ext),
            )
        )

    return unpacked, warnings


def _humanize_stem(name: str) -> str:
    stem = Path(name).stem
    stripped = _FILE_SUFFIX_NOISE_RE.sub(" ", stem)
    cleaned = re.sub(r"[_\-.]+", " ", stripped)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if len(cleaned) < 3:
        cleaned = re.sub(r"[_\-.]+", " ", stem).strip()
    return cleaned.title() if cleaned.islower() or cleaned.isupper() else cleaned


def _pairing_key(name: str) -> str:
    base = _humanize_stem(name).lower()
    return re.sub(r"[^a-z0-9]+", "", base)


def _extract_report_date(text: str) -> date | None:
    for m in _MONTH_DATE_RE.finditer(text[:8000]):
        month_str = m.group(1).rstrip(".")
        day_val = int(m.group(2))
        year_val = int(m.group(3))
        for fmt in ("%B", "%b"):
            try:
                month_num = datetime.strptime(month_str[:4] if month_str.lower() == "sept" else month_str, fmt if month_str.lower() != "sept" else "%b").month
                return date(year_val, month_num, day_val)
            except ValueError:
                if month_str.lower() == "sept":
                    try:
                        return date(year_val, 9, day_val)
                    except ValueError:
                        pass
                continue
    m_num = _NUMERIC_DATE_RE.search(text[:6000])
    if m_num:
        try:
            return date(int(m_num.group(3)), int(m_num.group(1)), int(m_num.group(2)))
        except ValueError:
            return None
    return None


def _extract_fund_name_from_text(text: str, fallback_hint: str) -> str:
    # Check top lines first for a clean legal entity name
    top_lines = [_clean_text(ln) for ln in text.splitlines()[:25] if _clean_text(ln)]
    for line in top_lines:
        if len(line) > 110:
            continue
        low = line.lower()
        if any(
            low.startswith(skip)
            for skip in (
                "statement of",
                "schedule of",
                "balance sheet",
                "financial highlights",
                "note ",
                "notes to",
                "table of contents",
                "as of ",
                "for the ",
                "year ended",
                "line item",
            )
        ):
            continue
        m = _FUND_ENTITY_LINE_RE.search(line)
        if m:
            candidate = _clean_text(m.group(1))
            if 5 <= len(candidate) <= 100:
                return candidate

    # Fall back to scanning first 4000 chars for an explicit legal entity phrase
    m_body = _FUND_ENTITY_LINE_RE.search(text[:4000])
    if m_body:
        candidate = _clean_text(m_body.group(1))
        if 5 <= len(candidate) <= 100 and not candidate.lower().startswith("statement of"):
            return candidate

    return _humanize_stem(fallback_hint)


def _extract_sponsor_from_text(text: str, default_sponsor: str | None, fund_name: str) -> str:
    m = _SPONSOR_LINE_RE.search(text[:8000])
    if m:
        candidate = _clean_text(m.group(1)).rstrip(".,;")
        if 3 <= len(candidate) <= 90 and candidate.lower() != fund_name.lower():
            return candidate
    if default_sponsor and default_sponsor.strip():
        return default_sponsor.strip()
    return fund_name


def classify_fund_signals(
    *,
    text_sample: str,
    name_hint: str,
    formats: list[str],
    estimated_statements: int,
    estimated_notes: int,
    default_sponsor: str | None = None,
    default_report_date: date | None = None,
    default_publishing_mode: str | None = None,
) -> dict[str, object]:
    """Auto-detect fund name, regulatory regime, fund structure, accounting standard, currency, and confidence."""
    combined = f"{name_hint}\n{text_sample}"
    low = combined.lower()
    evidence: list[str] = []

    fund_name = _extract_fund_name_from_text(text_sample, name_hint)
    sponsor_name = _extract_sponsor_from_text(text_sample, default_sponsor, fund_name)
    detected_date = _extract_report_date(text_sample) or default_report_date

    # Score the 4 regulatory regimes
    scores: dict[str, int] = {
        "EXEMPT_PRIVATE": 0,
        "NON_US_OFFSHORE": 0,
        "NON_SEC_INSTITUTIONAL": 0,
        "SEC_REGISTERED": 0,
    }

    has_exempt_1940 = bool(
        re.search(
            r"exempt\s+from\s+registration|section\s+3\(c\)\([17]\)|3\(c\)\([17]\)|regulation\s+d|\breg\s+d\b",
            low,
        )
    )
    if has_exempt_1940:
        scores["EXEMPT_PRIVATE"] += 5
        evidence.append("Exempt / 3(c)(1) or 3(c)(7) / Reg D signal")

    if any(k in low for k in ("cayman islands", "exempted company", "exempted limited partnership", "cayman")):
        scores["NON_US_OFFSHORE"] += 6
        evidence.append("Cayman Islands / Exempted entity")
    if any(k in low for k in ("ucits", "aifmd", "sicav", "icav", "luxembourg", "irish collective")):
        scores["NON_US_OFFSHORE"] += 6
        evidence.append("UCITS / AIFMD / SICAV signal")
    if any(k in low for k in ("bermuda", "british virgin islands", "bvi", "guernsey", "jersey", "offshore")):
        scores["NON_US_OFFSHORE"] += 4
        evidence.append("Offshore domicile signal")

    if any(k in low for k in ("collective investment trust", "group trust", "erisa")) or re.search(r"\bcit\b", low):
        scores["NON_SEC_INSTITUTIONAL"] += 6
        evidence.append("Collective Investment Trust (CIT) / ERISA")
    if any(k in low for k in ("commodity pool", "cftc", "national futures association")) or re.search(
        r"\b(?:cpo|cta)\b", low
    ):
        scores["NON_SEC_INSTITUTIONAL"] += 6
        evidence.append("Commodity Pool (CPO / CTA / CFTC)")
    if any(k in low for k in ("separately managed account", "pension plan", "endowment")) or re.search(
        r"\bsma\b", low
    ):
        scores["NON_SEC_INSTITUTIONAL"] += 5
        evidence.append("Institutional SMA / Pension / Endowment")

    if not has_exempt_1940 and any(
        k in low
        for k in (
            "investment company act of 1940",
            "form n-csr",
            "form n-1a",
            "form n-2",
            "rule 30e-1",
            "rule 2a-7",
            "485bpos",
            "registered management investment company",
        )
    ):
        scores["SEC_REGISTERED"] += 6
        evidence.append("1940 Act / SEC registered filing signal")
    if any(
        k in low
        for k in (
            "open-end management investment company",
            "closed-end management investment company",
            "exchange-traded fund",
            "business development company",
            "interval fund",
            "unit investment trust",
            "money market fund",
        )
    ):
        scores["SEC_REGISTERED"] += 4
        evidence.append("1940 Act registered vehicle language")

    if any(
        k in low
        for k in (
            "partners' capital",
            "partners capital",
            "general partner",
            "limited partnership",
            "carried interest",
            "capital commitments",
            "private placement memorandum",
        )
    ):
        scores["EXEMPT_PRIVATE"] += 4
        evidence.append("LP / Partners' Capital / Carried Interest")
    if re.search(r"\b(?:l\.?p\.?|llc)\b", fund_name.lower()):
        scores["EXEMPT_PRIVATE"] += 2

    best_regime = max(scores, key=lambda k: scores[k])
    best_score = scores[best_regime]
    if best_score == 0:
        best_regime = "EXEMPT_PRIVATE"

    # Determine specific Fund Structure within the winning regime
    if best_regime == "NON_US_OFFSHORE":
        if "ucits" in low or "aifmd" in low:
            fund_structure = "UCITS / AIFMD"
        elif "sicav" in low or "luxembourg" in low:
            fund_structure = "Luxembourg SICAV"
        else:
            fund_structure = "Offshore / Cayman Fund"
    elif best_regime == "NON_SEC_INSTITUTIONAL":
        if "commodity pool" in low or "cftc" in low or re.search(r"\b(?:cpo|cta)\b", low):
            fund_structure = "Commodity Pool (CPO / CTA)"
        elif "separately managed" in low or re.search(r"\bsma\b", low):
            fund_structure = "Separately Managed Account (SMA)"
        elif "pension" in low or "endowment" in low:
            fund_structure = "Pension / Endowment"
        else:
            fund_structure = "Collective Investment Trust (CIT)"
    elif best_regime == "SEC_REGISTERED":
        if "2a-7" in low or "money market" in low:
            fund_structure = "Money Market Fund (2a-7)"
        elif "exchange-traded" in low or re.search(r"\betf\b", low):
            fund_structure = "Exchange-Traded Fund (ETF)"
        elif "business development company" in low or re.search(r"\bbdc\b", low):
            fund_structure = "Business Development Company (BDC)"
        elif "interval fund" in low or "23c-3" in low or "tender offer" in low:
            fund_structure = "Interval / Tender Offer Fund"
        elif "closed-end" in low or "form n-2" in low or re.search(r"\bcef\b", low):
            fund_structure = "Closed-End Fund (CEF)"
        elif "unit investment trust" in low or "form s-6" in low:
            fund_structure = "Unit Investment Trust (UIT)"
        else:
            fund_structure = "Open-End Mutual Fund (OEF)"
    else:
        # EXEMPT_PRIVATE sub-structures
        if any(
            k in low
            for k in (
                "direct lending",
                "private credit",
                "senior secured loan",
                "unitranche",
                "mezzanine",
                "credit opportunities",
                "loan portfolio",
                "credit fund",
            )
        ):
            fund_structure = "Private Credit"
            evidence.append("Direct lending / senior loan portfolio")
        elif any(
            k in low
            for k in (
                "hedge fund",
                "long/short",
                "high-water mark",
                "high water mark",
                "prime broker",
                "master-feeder",
                "incentive fee",
                "performance fee",
                "short positions",
            )
        ):
            fund_structure = "Hedge Fund"
            evidence.append("Hedge fund / performance fee / high-water mark")
        elif any(k in low for k in ("real estate", "real property", "infrastructure", "rental income")):
            fund_structure = "Real Estate / Infrastructure"
            evidence.append("Real estate / infrastructure assets")
        elif any(k in low for k in ("venture capital", "series a", "series b", "seed stage", "early stage")):
            fund_structure = "Venture Capital"
            evidence.append("Venture capital / early-stage holdings")
        elif any(k in low for k in ("fund of funds", "fund-of-funds", "underlying funds")):
            fund_structure = "Fund of Funds"
            evidence.append("Fund-of-funds structure")
        else:
            fund_structure = "Private Equity"
            if any(k in low for k in ("private equity", "buyout", "portfolio companies", "moic", "tvpi")):
                evidence.append("Private equity / buyout metrics")

    # Accounting framework
    if "ifrs" in low or "international financial reporting standards" in low:
        accounting_standard = "IFRS"
        evidence.append("IFRS accounting basis")
    elif "tax basis" in low or "income tax basis" in low:
        accounting_standard = "Tax Basis"
        evidence.append("Income tax basis")
    elif "luxembourg gaap" in low or "statutory basis" in low or "local gaap" in low:
        accounting_standard = "Statutory / Local GAAP"
    else:
        accounting_standard = "US GAAP (ASC 946)"
        if "asc 946" in low or "asc topic 946" in low or "u.s. gaap" in low:
            evidence.append("US GAAP (ASC 946)")

    # Base currency
    if "€" in combined or re.search(r"\b(?:eur|euro)\b", low):
        base_currency = "EUR"
    elif "£" in combined or re.search(r"\b(?:gbp|sterling)\b", low):
        base_currency = "GBP"
    elif re.search(r"\b(?:cad|canadian dollars?)\b", low):
        base_currency = "CAD"
    elif re.search(r"\b(?:chf|swiss francs?)\b", low):
        base_currency = "CHF"
    elif "¥" in combined or re.search(r"\b(?:jpy|japanese yen)\b", low):
        base_currency = "JPY"
    else:
        base_currency = "USD"

    # Document purpose
    if any(k in low for k in ("offering memorandum", "private placement memorandum", "prospectus", "ppm")):
        document_purpose = "OFFERING_DOC"
    elif any(k in low for k in ("quarterly", "three months ended", "q1 ", "q2 ", "q3 ", "q4 ")):
        document_purpose = "QUARTERLY_REPORT"
    elif any(k in low for k in ("semi-annual", "semiannual", "six months ended", "interim")):
        document_purpose = "INTERIM_FINANCIALS"
    elif formats == ["EXCEL"] and estimated_notes == 0:
        document_purpose = "EXCEL_STATEMENTS"
    else:
        document_purpose = "ANNUAL_FINANCIALS"

    # Publishing mode recommendation
    if default_publishing_mode in ("FULL", "SIDEWINDER_STANDALONE"):
        publishing_mode = default_publishing_mode
    elif formats == ["EXCEL"] and best_regime != "SEC_REGISTERED":
        publishing_mode = "SIDEWINDER_STANDALONE"
    else:
        publishing_mode = "FULL"

    # Confidence calculation (0.45 - 0.97)
    if best_score >= 8:
        confidence = 0.95
    elif best_score >= 5:
        confidence = 0.88
    elif best_score >= 3:
        confidence = 0.78
    elif best_score >= 1:
        confidence = 0.64
    else:
        confidence = 0.48
        evidence.append("No explicit regulatory text found — please confirm")

    # Deduplicate evidence preserving order
    unique_evidence = list(dict.fromkeys(evidence))[:4]
    needs_review = confidence < 0.78 or estimated_statements == 0

    return {
        "fund_name": fund_name,
        "client_name": sponsor_name,
        "regulatory_regime": best_regime,
        "fund_structure": fund_structure,
        "document_purpose": document_purpose,
        "accounting_standard": accounting_standard,
        "base_currency": base_currency,
        "publishing_mode": publishing_mode,
        "report_date": detected_date,
        "confidence": confidence,
        "needs_review": needs_review,
        "evidence": unique_evidence,
    }


@dataclass
class _ScannedFileUnit:
    item: UnpackedFileItem
    unit_name_hint: str
    pairing_key: str
    text_sample: str
    estimated_statements: int
    estimated_notes: int
    sheet_names: list[str] | None = None
    page_range: tuple[int, int] | None = None
    file_role: str = "FINANCIAL_REPORT"


def _scan_csv_units(item: UnpackedFileItem) -> list[_ScannedFileUnit]:
    """Scan a CSV file and auto-classify as TRIAL_BALANCE or HOLDINGS for live STP."""
    text = item.content.decode("utf-8-sig", errors="replace")
    reader = csv.reader(io.StringIO(text))
    rows = list(reader)
    headers = [str(c or "").strip() for c in (rows[0] if rows else [])]
    role = detect_tabular_role(headers, item.filename)
    if role == "FINANCIAL_REPORT":
        role = "TRIAL_BALANCE"
    sample_lines = [" ".join(headers)] + [" ".join(r[:6]) for r in rows[1:25]]
    hint = item.folder_hint or item.filename
    return [
        _ScannedFileUnit(
            item=item,
            unit_name_hint=hint,
            pairing_key=_pairing_key(hint),
            text_sample="\n".join(sample_lines),
            estimated_statements=3 if role == "TRIAL_BALANCE" else 1,
            estimated_notes=0,
            file_role=role,
        )
    ]


def _scan_excel_units(item: UnpackedFileItem) -> list[_ScannedFileUnit]:
    """Quick-scan an Excel workbook; automatically split if tabs belong to distinct funds."""
    wb = openpyxl.load_workbook(io.BytesIO(item.content), data_only=True, read_only=True)
    visible_sheets: list[tuple[str, str, bool, list[str]]] = []
    for sheet_name in wb.sheetnames:
        ws = wb[sheet_name]
        if getattr(ws, "sheet_state", "visible") != "visible":
            continue
        lines: list[str] = []
        first_headers: list[str] = []
        for r_idx, row in enumerate(
            ws.iter_rows(min_row=1, max_row=35, min_col=1, max_col=10, values_only=True)
        ):
            vals = [_clean_text(str(v)) for v in row if v is not None and str(v).strip()]
            if vals:
                if not first_headers and r_idx < 3:
                    first_headers = vals
                lines.append(" ".join(vals))
        sample = "\n".join(lines)
        is_note = any(k in sheet_name.lower() for k in ("note", "disclosure", "footnote", "narrative"))
        visible_sheets.append((sheet_name, sample, is_note, first_headers))
    wb.close()

    if not visible_sheets:
        return [
            _ScannedFileUnit(
                item=item,
                unit_name_hint=item.folder_hint or item.filename,
                pairing_key=_pairing_key(item.folder_hint or item.filename),
                text_sample="",
                estimated_statements=0,
                estimated_notes=0,
            )
        ]

    # Single-sheet raw TB / Holdings Excel workbooks route straight into STP!
    if len(visible_sheets) == 1:
        role = detect_tabular_role(visible_sheets[0][3], f"{item.filename} {visible_sheets[0][0]}")
        if role in ("TRIAL_BALANCE", "HOLDINGS"):
            hint = item.folder_hint or item.filename
            return [
                _ScannedFileUnit(
                    item=item,
                    unit_name_hint=hint,
                    pairing_key=_pairing_key(hint),
                    text_sample=f"{visible_sheets[0][0]}\n{visible_sheets[0][1]}",
                    estimated_statements=3 if role == "TRIAL_BALANCE" else 1,
                    estimated_notes=0,
                    file_role=role,
                )
            ]

    # Check if tabs encode distinct funds via "<Fund Name> - <Statement>" or "<Fund Name> | <Statement>"
    prefixed_groups: dict[str, list[tuple[str, str, bool, list[str]]]] = {}
    matched_count = 0
    for s_name, s_txt, is_note, hdrs in visible_sheets:
        m = _TAB_SPLIT_RE.match(s_name.strip())
        if m:
            prefix = m.group(1).strip()
            if not _STATEMENT_TAB_RE.match(prefix):
                prefixed_groups.setdefault(prefix, []).append((s_name, s_txt, is_note, hdrs))
                matched_count += 1

    if len(prefixed_groups) >= 2 and matched_count >= max(2, len(visible_sheets) // 2):
        units: list[_ScannedFileUnit] = []
        for prefix, grp in prefixed_groups.items():
            sheet_list = [g[0] for g in grp]
            txt = f"{prefix}\n" + "\n".join(g[1] for g in grp)
            est_notes = sum(1 for g in grp if g[2])
            est_stmts = sum(1 for g in grp if not g[2])
            units.append(
                _ScannedFileUnit(
                    item=item,
                    unit_name_hint=prefix,
                    pairing_key=_pairing_key(prefix),
                    text_sample=txt,
                    estimated_statements=est_stmts,
                    estimated_notes=est_notes,
                    sheet_names=sheet_list,
                )
            )
        return units

    # Single-fund workbook
    all_txt = "\n".join(f"{s[0]}\n{s[1]}" for s in visible_sheets)
    est_notes = sum(1 for s in visible_sheets if s[2])
    est_stmts = sum(1 for s in visible_sheets if not s[2])
    hint = item.folder_hint or item.filename
    return [
        _ScannedFileUnit(
            item=item,
            unit_name_hint=hint,
            pairing_key=_pairing_key(hint),
            text_sample=all_txt,
            estimated_statements=est_stmts,
            estimated_notes=est_notes,
        )
    ]


def _scan_docx_units(item: UnpackedFileItem) -> list[_ScannedFileUnit]:
    doc = DocxDocument(io.BytesIO(item.content))
    para_texts = [_clean_text(p.text) for p in doc.paragraphs[:120] if _clean_text(p.text)]
    note_hits = sum(
        1 for t in para_texts if re.match(r"^(?:note\s+\d+|section\s+\d+|\d+\.\s+[A-Z])", t, re.IGNORECASE)
    )
    table_count = len(doc.tables)
    hint = item.folder_hint or item.filename
    return [
        _ScannedFileUnit(
            item=item,
            unit_name_hint=hint,
            pairing_key=_pairing_key(hint),
            text_sample="\n".join(para_texts[:60]),
            estimated_statements=table_count,
            estimated_notes=max(note_hits, 1 if len(para_texts) >= 3 else 0),
        )
    ]


def _scan_pdf_units(item: UnpackedFileItem) -> list[_ScannedFileUnit]:
    """Quick-scan a PDF; automatically split if multiple distinct funds start separate Statement of Assets pages."""
    page_texts: list[str] = []
    with pdfplumber.open(io.BytesIO(item.content)) as pdf:
        total_pages = min(len(pdf.pages), 60)
        for p in pdf.pages[:total_pages]:
            page_texts.append(p.extract_text() or "")

    if not page_texts:
        hint = item.folder_hint or item.filename
        return [
            _ScannedFileUnit(
                item=item,
                unit_name_hint=hint,
                pairing_key=_pairing_key(hint),
                text_sample="",
                estimated_statements=0,
                estimated_notes=0,
            )
        ]

    # Detect multi-fund PDF boundaries: distinct fund headings appearing on pages with Statement of Assets / Balance Sheet
    fund_starts: list[tuple[int, str]] = []  # (1-indexed page, detected fund name)
    seen_names: set[str] = set()
    soa_re = re.compile(
        r"statement\s+of\s+assets|statement\s+of\s+financial\s+condition|balance\s+sheet",
        re.IGNORECASE,
    )
    for idx, ptxt in enumerate(page_texts, start=1):
        if not soa_re.search(ptxt):
            continue
        first_lines = [_clean_text(ln) for ln in ptxt.splitlines()[:10] if _clean_text(ln)]
        for ln in first_lines:
            if soa_re.search(ln):
                break
            m = _FUND_ENTITY_LINE_RE.search(ln)
            if m:
                cname = _clean_text(m.group(1))
                norm = cname.lower()
                if norm not in seen_names:
                    seen_names.add(norm)
                    fund_starts.append((idx, cname))
                break

    if len(fund_starts) >= 2:
        units: list[_ScannedFileUnit] = []
        for i, (start_pg, fname) in enumerate(fund_starts):
            end_pg = fund_starts[i + 1][0] - 1 if i + 1 < len(fund_starts) else len(page_texts)
            slice_txt = "\n".join(page_texts[start_pg - 1 : end_pg])
            est_stmts = len(
                re.findall(
                    r"statement\s+of\s+(?:assets|operations|changes|cash\s+flows|financial\s+condition)|schedule\s+of\s+investments|financial\s+highlights",
                    slice_txt,
                    re.IGNORECASE,
                )
            )
            est_notes = len(re.findall(r"(?:^|\n)\s*note\s+\d+", slice_txt, re.IGNORECASE))
            units.append(
                _ScannedFileUnit(
                    item=item,
                    unit_name_hint=fname,
                    pairing_key=_pairing_key(fname),
                    text_sample=slice_txt[:6000],
                    estimated_statements=max(est_stmts, 1),
                    estimated_notes=est_notes,
                    page_range=(start_pg, end_pg),
                )
            )
        return units

    full_txt = "\n".join(page_texts[:12])
    est_stmts = len(
        re.findall(
            r"statement\s+of\s+(?:assets|operations|changes|cash\s+flows|financial\s+condition)|schedule\s+of\s+investments|financial\s+highlights|balance\s+sheet",
            full_txt,
            re.IGNORECASE,
        )
    )
    est_notes = len(re.findall(r"(?:^|\n)\s*note\s+\d+", full_txt, re.IGNORECASE))
    hint = item.folder_hint or item.filename
    return [
        _ScannedFileUnit(
            item=item,
            unit_name_hint=hint,
            pairing_key=_pairing_key(hint),
            text_sample=full_txt[:8000],
            estimated_statements=max(est_stmts, 1 if "total assets" in full_txt.lower() else 0),
            estimated_notes=est_notes,
        )
    ]


def _detect_scale_from_text(text: str) -> str:
    lower = text.lower()
    if re.search(r"\bin\s+millions\b|\(\$\s*in\s+millions\)|000,000s", lower):
        return "MILLIONS"
    if re.search(r"\bin\s+thousands\b|\(\$\s*in\s+thousands\)|000s\)", lower):
        return "THOUSANDS"
    return "EXACT"


def inspect_uploaded_batch(
    raw_uploads: list[tuple[str, bytes]],
    *,
    default_client_name: str | None = None,
    default_report_date: date | None = None,
    default_publishing_mode: str | None = None,
) -> BulkInspectionResult:
    """Unpack, split multi-fund files, auto-pair complementary files (incl. raw TB/Holdings), and classify all funds."""
    unpacked, warnings = unpack_uploaded_files(raw_uploads)
    if not unpacked:
        return BulkInspectionResult(unpacked_files=[], detected_funds=[], warnings=warnings)

    units: list[_ScannedFileUnit] = []
    for item in unpacked:
        try:
            if item.format_label == "CSV":
                units.extend(_scan_csv_units(item))
            elif item.format_label == "EXCEL":
                units.extend(_scan_excel_units(item))
            elif item.format_label == "WORD":
                units.extend(_scan_docx_units(item))
            else:
                units.extend(_scan_pdf_units(item))
        except Exception as exc:
            warnings.append(f"Could not inspect '{item.filename}': {exc}")

    # Group complementary units (e.g. FundA_TB.csv + FundA_Holdings.csv + FundA_Notes.docx)
    groups: dict[str, list[_ScannedFileUnit]] = {}
    for u in units:
        detected_title = (
            _humanize_stem(u.unit_name_hint)
            if u.file_role in ("TRIAL_BALANCE", "HOLDINGS")
            else _extract_fund_name_from_text(u.text_sample, u.unit_name_hint)
        )
        # Prefer pairing by ZIP folder hint when present; else match filename pairing key or detected entity name
        if u.item.folder_hint and not u.sheet_names and not u.page_range:
            key = f"folder:{_pairing_key(u.item.folder_hint)}"
        else:
            name_key = _pairing_key(detected_title)
            file_key = u.pairing_key
            if file_key and file_key in groups:
                key = file_key
            elif name_key and name_key in groups:
                key = name_key
            else:
                key = file_key or name_key or uuid4().hex[:8]
        groups.setdefault(key, []).append(u)

    detected_funds: list[DetectedBulkFund] = []
    for grp_units in groups.values():
        # Prefer narrative/report units first when extracting fund name & regime signals
        sorted_units = sorted(
            grp_units, key=lambda x: 0 if x.file_role == "FINANCIAL_REPORT" else 1
        )
        combined_text = "\n\n".join(u.text_sample for u in sorted_units if u.text_sample)
        formats = sorted({u.item.format_label for u in grp_units})
        est_stmts = sum(u.estimated_statements for u in grp_units)
        est_notes = sum(u.estimated_notes for u in grp_units)
        primary_hint = sorted_units[0].unit_name_hint
        has_tb = any(u.file_role == "TRIAL_BALANCE" for u in grp_units)
        has_hd = any(u.file_role == "HOLDINGS" for u in grp_units)
        stp_ready = has_tb or has_hd
        unit_scale = _detect_scale_from_text(combined_text)

        classified = classify_fund_signals(
            text_sample=combined_text,
            name_hint=primary_hint,
            formats=formats,
            estimated_statements=max(est_stmts, 3 if has_tb else est_stmts),
            estimated_notes=est_notes,
            default_sponsor=default_client_name,
            default_report_date=default_report_date,
            default_publishing_mode=default_publishing_mode,
        )

        ev = list(classified["evidence"]) if isinstance(classified["evidence"], list) else []
        if has_tb:
            ev.insert(0, "Raw Trial Balance detected -> Live STP Statements + Workpapers")
        if has_hd:
            ev.insert(0 if not has_tb else 1, "Raw Holdings detected -> Dynamic Schedule of Investments")

        file_slices = [
            DetectedFileSlice(
                file_id=u.item.file_id,
                filename=u.item.filename,
                format_label=u.item.format_label,
                size_bytes=len(u.item.content),
                sheet_names=u.sheet_names,
                page_range=u.page_range,
                file_role=u.file_role,
            )
            for u in grp_units
        ]

        detected_funds.append(
            DetectedBulkFund(
                item_id=uuid4().hex[:10],
                fund_name=str(classified["fund_name"]),
                client_name=str(classified["client_name"]),
                regulatory_regime=str(classified["regulatory_regime"]),
                fund_structure=str(classified["fund_structure"]),
                document_purpose=str(classified["document_purpose"]),
                accounting_standard=str(classified["accounting_standard"]),
                base_currency=str(classified["base_currency"]),
                publishing_mode="FULL" if stp_ready else str(classified["publishing_mode"]),
                report_date=classified["report_date"] if isinstance(classified["report_date"], date) else None,
                confidence=max(float(classified["confidence"]), 0.85 if stp_ready else 0.0),
                needs_review=False if (stp_ready and float(classified["confidence"]) >= 0.72) else bool(classified["needs_review"]),
                evidence=ev[:4],
                source_formats=formats,
                estimated_statements=max(est_stmts, 4 if (has_tb and has_hd) else 3 if has_tb else est_stmts),
                estimated_notes=est_notes,
                files=file_slices,
                has_trial_balance=has_tb,
                has_holdings=has_hd,
                stp_ready=stp_ready,
                detected_unit_scale=unit_scale,
            )
        )

    return BulkInspectionResult(
        unpacked_files=unpacked,
        detected_funds=detected_funds,
        warnings=warnings,
    )
