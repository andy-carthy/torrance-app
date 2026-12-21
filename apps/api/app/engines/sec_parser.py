"""Deterministic HTML / iXBRL / CSS parser for SEC N-CSR and Prospectus filings.

Extracts:
  1. Style Library tokens (fonts, colors, table chrome, margins) from filing CSS
  2. Canonical Financial Statements & Prospectus Schedules (exact Decimal amounts)
  3. Notes Library / Prospectus Narrative Sections with detected {{VAR_KEY}} monikers
  4. Dynamic Moniker dictionary ready for Sidewinder Canonical Document IR
"""

import re
import warnings
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

from bs4 import BeautifulSoup, Tag, XMLParsedAsHTMLWarning

from app.core.decimal import quantize_money
from app.models.fs import StatementRowType, StatementType
from app.models.raw import SecFilingCategory

warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)

HEX_COLOR_RE = re.compile(r"#([0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b")
FONT_FAMILY_RE = re.compile(r"font-family\s*:\s*([^;\"']+)", re.IGNORECASE)
NUMBER_RE = re.compile(r"^\(?\$?\s*-?[\d,]+(?:\.\d+)?\)?%?$")
PERCENT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*%")
DOLLAR_BIG_RE = re.compile(r"\$\s*([\d,]+(?:\.\d+)?)")

# Map common SEC filing CSS font stacks to fonts bundled with Typst / Linux containers.
SERIF_KEYWORDS = ("times", "georgia", "garamond", "cambria", "serif", "palatino")
MONO_KEYWORDS = ("courier", "consolas", "mono")

DEFAULT_STYLE_TOKENS: dict[str, Any] = {
    "font_family": "Liberation Sans",
    "heading_font": "Liberation Sans",
    "primary_color": "#0f172a",
    "accent_color": "#4f46e5",
    "text_color": "#1e293b",
    "muted_color": "#64748b",
    "table_header_bg": "#0f172a",
    "table_header_text": "#ffffff",
    "table_stripe_bg": "#f8fafc",
    "border_color": "#cbd5e1",
    "page_size": "us-letter",
    "margin_in": 0.75,
    "base_font_pt": 9.5,
}


@dataclass
class ExtractedLine:
    row_order: int
    row_type: StatementRowType
    indent_level: int
    label: str
    primary_amount: Decimal | None
    values: list[str]
    source_lineage: dict[str, Any] = field(default_factory=dict)


@dataclass
class ExtractedStatement:
    statement_type: StatementType
    title: str
    subtitle: str | None
    columns: list[str]
    lines: list[ExtractedLine]


@dataclass
class ExtractedNote:
    note_key: str
    title: str
    category: str
    body_template: str
    detected_monikers: list[str]


@dataclass
class ParsedSecFiling:
    style_tokens: dict[str, Any]
    statements: list[ExtractedStatement]
    notes: list[ExtractedNote]
    monikers: dict[str, str]
    detected_net_assets: Decimal | None
    detected_fund_type: str


def _clean_text(text: str) -> str:
    text = text.replace("\xa0", " ").replace("\u200b", "")
    return re.sub(r"\s+", " ", text).strip()


def _expand_hex(raw: str) -> str:
    h = raw.lstrip("#").lower()
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    return f"#{h}"


def _is_neutral_color(hex_color: str) -> bool:
    h = hex_color.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    # Skip pure white, near-white, or pure black
    if r > 235 and g > 235 and b > 235:
        return True
    if r < 18 and g < 18 and b < 18:
        return True
    return abs(r - g) < 12 and abs(g - b) < 12 and r > 160


def extract_style_tokens(raw_html: str) -> dict[str, Any]:
    tokens = dict(DEFAULT_STYLE_TOKENS)
    # Inspect the first 200KB for style declarations to keep parsing fast on huge filings.
    sample = raw_html[:200_000]

    fonts = FONT_FAMILY_RE.findall(sample)
    if fonts:
        first_font = fonts[0].lower()
        if any(k in first_font for k in SERIF_KEYWORDS):
            tokens["font_family"] = "Liberation Serif"
            tokens["heading_font"] = "Liberation Serif"
        elif any(k in first_font for k in MONO_KEYWORDS):
            tokens["font_family"] = "DejaVu Sans Mono"
            tokens["heading_font"] = "Liberation Sans"

    color_counts: dict[str, int] = {}
    for m in HEX_COLOR_RE.findall(sample):
        expanded = _expand_hex(m)
        if not _is_neutral_color(expanded):
            color_counts[expanded] = color_counts.get(expanded, 0) + 1

    ranked_colors = [c for c, _ in sorted(color_counts.items(), key=lambda kv: -kv[1])]
    if ranked_colors:
        tokens["primary_color"] = ranked_colors[0]
        tokens["table_header_bg"] = ranked_colors[0]
    if len(ranked_colors) > 1:
        tokens["accent_color"] = ranked_colors[1]

    return tokens


def _parse_decimal(raw: str) -> Decimal | None:
    cleaned = _clean_text(raw)
    if not cleaned or cleaned in {"—", "-", "--", "N/A", "$", "%"}:
        return None
    negative = cleaned.startswith("(") and cleaned.endswith(")")
    stripped = cleaned.strip("()$% \t").replace(",", "")
    if not stripped:
        return None
    try:
        val = Decimal(stripped)
        if negative and val > 0:
            val = -val
        return quantize_money(val)
    except InvalidOperation:
        return None


def _normalize_table_rows(table: Tag, max_rows: int = 45) -> list[list[str]]:
    """Extract and clean rows from an SEC HTML table, merging split '$'/'%'/'()' cells."""
    raw_rows: list[list[str]] = []
    for tr in table.find_all("tr")[: max_rows + 15]:
        cells = [_clean_text(td.get_text(" ", strip=True)) for td in tr.find_all(["th", "td"])]
        # Drop completely empty spacer cells while preserving meaningful columns
        merged: list[str] = []
        i = 0
        while i < len(cells):
            cell = cells[i]
            if not cell:
                i += 1
                continue
            # Merge standalone currency prefix "$" or "(" with the next numeric cell
            if cell in {"$", "(", "$("} and i + 1 < len(cells):
                nxt = cells[i + 1]
                if nxt:
                    merged.append(f"{cell}{nxt}")
                    i += 2
                    continue
            # Merge trailing "%" or ")" onto the preceding cell
            if cell in {"%", ")"} and merged:
                merged[-1] = f"{merged[-1]}{cell}"
                i += 1
                continue
            merged.append(cell)
            i += 1
        if merged:
            raw_rows.append(merged)
        if len(raw_rows) >= max_rows:
            break
    return raw_rows


def _find_preceding_heading(table: Tag) -> str:
    for prev in table.find_all_previous(["h1", "h2", "h3", "h4", "p", "div", "b", "strong"], limit=8):
        txt = _clean_text(prev.get_text(" ", strip=True))
        if 4 <= len(txt) <= 180 and not NUMBER_RE.match(txt):
            return txt
    return ""


def _classify_table(
    heading: str, rows: list[list[str]], category: SecFilingCategory
) -> tuple[StatementType, str] | None:
    sample_text = (heading + " " + " ".join(" ".join(r) for r in rows[:6])).lower()

    if category == SecFilingCategory.PROSPECTUS:
        if any(
            k in sample_text
            for k in (
                "annual fund operating expenses",
                "management fees",
                "shareholder fees",
                "total annual fund operating expenses",
            )
        ):
            return StatementType.FEE_TABLE, "Fees and Expenses of the Fund"
        if any(k in sample_text for k in ("1 year", "3 years", "5 years", "10 years")) and (
            "example" in sample_text or "$" in sample_text
        ):
            return StatementType.EXPENSE_EXAMPLE, "Expense Example"
        if any(
            k in sample_text
            for k in ("average annual total returns", "since inception", "return before taxes")
        ):
            return StatementType.PERFORMANCE_TABLE, "Average Annual Total Returns"
        if "financial highlights" in sample_text or "net asset value, beginning" in sample_text:
            return StatementType.FINANCIAL_HIGHLIGHTS, "Financial Highlights"
        return None

    # N-CSR / N-CSRS classification
    if "statement of assets and liabilities" in sample_text or (
        "total assets" in sample_text and "net assets" in sample_text
    ):
        return StatementType.SOA, "Statement of Assets and Liabilities"
    if "statement of operations" in sample_text or (
        "investment income" in sample_text and "total expenses" in sample_text
    ):
        return StatementType.SOO, "Statement of Operations"
    if "statement of changes in net assets" in sample_text or (
        "increase (decrease) in net assets" in sample_text
    ):
        return StatementType.SCNA, "Statement of Changes in Net Assets"
    if "financial highlights" in sample_text or "net asset value, beginning" in sample_text:
        return StatementType.FINANCIAL_HIGHLIGHTS, "Financial Highlights"
    if "schedule of investments" in sample_text or "portfolio of investments" in sample_text:
        return StatementType.SOI, "Schedule of Investments (Summary)"
    return None


def _classify_row_type(label: str, has_numeric: bool) -> StatementRowType:
    low = label.lower().strip()
    if not has_numeric and len(label) < 90:
        return StatementRowType.SECTION_HEADER
    if low.startswith(("total ", "net assets", "net increase", "net investment income")):
        return StatementRowType.TOTAL
    if "subtotal" in low or low.startswith("net "):
        return StatementRowType.SUBTOTAL
    return StatementRowType.LINE_ITEM


def _extract_statements(
    soup: BeautifulSoup,
    category: SecFilingCategory,
    form_type: str,
) -> tuple[list[ExtractedStatement], Decimal | None]:
    statements: list[ExtractedStatement] = []
    seen_types: set[StatementType] = set()
    detected_net_assets: Decimal | None = None

    tables = soup.find_all("table")
    fallback_count = 0
    for t_idx, table in enumerate(tables):
        if len(statements) >= 5:
            break
        rows = _normalize_table_rows(table, max_rows=35)
        if len(rows) < 3:
            continue

        # Require at least 2 numeric cells so layout tables are ignored.
        numeric_count = sum(
            1 for r in rows for cell in r[1:] if _parse_decimal(cell) is not None
        )
        if numeric_count < 2:
            continue

        heading = _find_preceding_heading(table)
        classified = _classify_table(heading, rows, category)
        if classified is None:
            if numeric_count >= 4 and fallback_count < 3 and len(statements) < 3:
                fallback_count += 1
                stmt_type = StatementType.OTHER
                canonical_title = heading[:120] if heading else f"Financial Schedule {fallback_count}"
            else:
                continue
        else:
            stmt_type, canonical_title = classified
            if stmt_type in seen_types:
                continue
            seen_types.add(stmt_type)

        # Determine consistent column width (cap at 5 columns for crisp PDF print layout)
        max_cols = min(max(len(r) for r in rows), 5)
        first_row = rows[0]
        first_has_nums = any(_parse_decimal(c) is not None for c in first_row[1:])
        if not first_has_nums and len(first_row) >= 2:
            columns = first_row[:max_cols]
            data_rows = rows[1:]
        else:
            columns = ["Line Item"] + [f"Col {i}" for i in range(1, max_cols)]
            data_rows = rows

        while len(columns) < max_cols:
            columns.append(f"Col {len(columns)}")

        lines: list[ExtractedLine] = []
        for r_idx, row in enumerate(data_rows[:30]):
            label = row[0][:480]
            val_cells = row[1 : max_cols]
            while len(val_cells) < max_cols - 1:
                val_cells.append("")

            primary_amt: Decimal | None = None
            for vc in val_cells:
                parsed = _parse_decimal(vc)
                if parsed is not None:
                    primary_amt = parsed
                    break

            row_type = _classify_row_type(label, primary_amt is not None)
            if (
                detected_net_assets is None
                and "net assets" in label.lower()
                and primary_amt is not None
                and primary_amt > Decimal("1000")
            ):
                detected_net_assets = primary_amt

            lines.append(
                ExtractedLine(
                    row_order=r_idx,
                    row_type=row_type,
                    indent_level=1 if row_type == StatementRowType.LINE_ITEM else 0,
                    label=label,
                    primary_amount=primary_amt,
                    values=val_cells,
                    source_lineage={
                        "sec_form": form_type,
                        "table_index": t_idx,
                        "row_index": r_idx,
                    },
                )
            )

        if lines:
            statements.append(
                ExtractedStatement(
                    statement_type=stmt_type,
                    title=canonical_title,
                    subtitle=heading if heading and heading.lower() != canonical_title.lower() else None,
                    columns=columns,
                    lines=lines,
                )
            )

    return statements, detected_net_assets


def _extract_notes_and_monikers(
    soup: BeautifulSoup,
    *,
    category: SecFilingCategory,
    entity_name: str,
    period_label: str,
    detected_net_assets: Decimal | None,
) -> tuple[list[ExtractedNote], dict[str, str]]:
    monikers: dict[str, str] = {
        "FUND_NAME": entity_name,
        "PERIOD_END": period_label,
    }
    if detected_net_assets is not None:
        monikers["NET_ASSETS"] = f"${detected_net_assets:,.2f}"

    if category == SecFilingCategory.PROSPECTUS:
        target_sections = [
            ("investment_objective", "Investment Objective", "Fund Summary", ("investment objective",)),
            ("principal_strategies", "Principal Investment Strategies", "Fund Summary", ("principal investment strateg",)),
            ("principal_risks", "Principal Risks", "Risk Disclosures", ("principal risks", "main risks")),
            ("management_adviser", "Investment Adviser & Fees", "Management", ("investment adviser", "management of the fund", "advisory fee")),
            ("purchase_sale", "Purchase and Sale of Fund Shares", "Shareholder Information", ("purchase and sale", "buying and selling")),
            ("tax_information", "Tax Information", "Shareholder Information", ("tax information", "distributions and taxes")),
        ]
    else:
        target_sections = [
            ("organization", "Note 1 — Organization & Basis of Presentation", "Significant Accounting Policies", ("organization", "basis of presentation", "significant accounting policies")),
            ("fair_value", "Note 2 — Security Valuation & Fair Value Hierarchy", "Fair Value Hierarchy", ("security valuation", "fair value", "valuation of investments")),
            ("advisory_fees", "Note 3 — Investment Advisory Fees & Related Parties", "Related Party Transactions", ("investment advisory", "management fee", "advisory agreement")),
            ("federal_taxes", "Note 4 — Federal Income Taxes & Distributions", "Tax Disclosures", ("federal income tax", "distributions to shareholders")),
            ("capital_shares", "Note 5 — Capital Share Transactions", "Capital Activity", ("capital share", "share transactions")),
            ("subsequent_events", "Note 6 — Subsequent Events", "Subsequent Events", ("subsequent events",)),
        ]

    # Collect clean non-table text blocks so we can match sections deterministically.
    paragraphs: list[str] = []
    for tag in soup.find_all(["h1", "h2", "h3", "h4", "p", "div"]):
        if tag.find_parent("table") is not None:
            continue
        # Avoid duplicating huge container divs that wrap many child paragraphs.
        if tag.name == "div" and tag.find(["p", "div", "table"]) is not None:
            continue
        txt = _clean_text(tag.get_text(" ", strip=True))
        if len(txt) >= 12:
            paragraphs.append(txt)
        if len(paragraphs) >= 1200:
            break

    notes: list[ExtractedNote] = []
    for key, title, cat, keywords in target_sections:
        matched_chunks: list[str] = []
        for idx, p in enumerate(paragraphs):
            low = p.lower()
            if len(p) <= 160 and any(kw in low for kw in keywords):
                # Grab the next 2–3 substantive paragraphs following the heading
                for nxt in paragraphs[idx + 1 : idx + 6]:
                    if len(nxt) >= 45:
                        matched_chunks.append(nxt)
                    if len(matched_chunks) >= 2:
                        break
                if matched_chunks:
                    break
            elif len(p) >= 80 and any(kw in low for kw in keywords):
                matched_chunks.append(p)
                break

        if not matched_chunks:
            continue

        body = "\n\n".join(matched_chunks)[:1400]
        used_monikers: list[str] = []

        # Inject dynamic {{FUND_NAME}} moniker if entity name appears
        if entity_name in body:
            body = body.replace(entity_name, "{{FUND_NAME}}")
            used_monikers.append("FUND_NAME")

        # Detect fee/expense percentages for dynamic moniker binding
        if key in {"advisory_fees", "management_adviser"}:
            pct_match = PERCENT_RE.search(body)
            if pct_match:
                rate_str = f"{pct_match.group(1)}%"
                monikers["ADVISORY_FEE_RATE"] = rate_str
                body = body.replace(pct_match.group(0), "{{ADVISORY_FEE_RATE}}", 1)
                used_monikers.append("ADVISORY_FEE_RATE")

        notes.append(
            ExtractedNote(
                note_key=key,
                title=title,
                category=cat,
                body_template=body,
                detected_monikers=used_monikers,
            )
        )

    # Guarantee at least baseline executive notes even if an SEC filing uses unusual markup
    if not notes:
        if category == SecFilingCategory.PROSPECTUS:
            notes.append(
                ExtractedNote(
                    note_key="prospectus_summary",
                    title="Fund Summary & Investment Objective",
                    category="Fund Summary",
                    body_template=(
                        "{{FUND_NAME}} prospectus imported from SEC EDGAR for period {{PERIOD_END}}. "
                        "Edit this section in the Sidewinder Notes Library to refine narrative disclosures."
                    ),
                    detected_monikers=["FUND_NAME", "PERIOD_END"],
                )
            )
        else:
            notes.append(
                ExtractedNote(
                    note_key="basis_of_presentation",
                    title="Note 1 — Basis of Presentation",
                    category="Significant Accounting Policies",
                    body_template=(
                        "{{FUND_NAME}} financial statements for the period ended {{PERIOD_END}} "
                        "have been prepared in accordance with U.S. GAAP (ASC Topic 946) "
                        "and imported from SEC EDGAR."
                    ),
                    detected_monikers=["FUND_NAME", "PERIOD_END"],
                )
            )

    return notes, monikers


def parse_sec_filing_html(
    raw_bytes: bytes,
    *,
    category: SecFilingCategory,
    form_type: str,
    entity_name: str,
    period_label: str,
) -> ParsedSecFiling:
    # Decode safely and cap huge filings (e.g. 20MB multi-fund N-CSRs) to first 2.5MB for fast parsing.
    raw_html = raw_bytes[:2_500_000].decode("utf-8", errors="ignore")
    style_tokens = extract_style_tokens(raw_html)

    soup = BeautifulSoup(raw_html, "lxml")
    for junk in soup(["script", "style", "noscript"]):
        junk.decompose()

    statements, detected_net_assets = _extract_statements(soup, category, form_type)
    notes, monikers = _extract_notes_and_monikers(
        soup,
        category=category,
        entity_name=entity_name,
        period_label=period_label,
        detected_net_assets=detected_net_assets,
    )

    # Infer fund type heuristically from entity name / text
    name_low = entity_name.lower()
    if "etf" in name_low or "spdr" in name_low or "ishares" in name_low:
        fund_type = "ETF"
    elif "money market" in name_low or "treasury" in name_low:
        fund_type = "Money Market"
    elif "closed-end" in name_low or form_type.upper().startswith("N-2"):
        fund_type = "Closed-End Fund"
    elif "interval" in name_low:
        fund_type = "Interval Fund"
    else:
        fund_type = "Mutual Fund"

    return ParsedSecFiling(
        style_tokens=style_tokens,
        statements=statements,
        notes=notes,
        monikers=monikers,
        detected_net_assets=detected_net_assets,
        detected_fund_type=fund_type,
    )
