"""Deterministic HTML / CSS structural harvester for SEC N-CSR and Prospectus filings.

Operates purely on HTML / CSS structure (no iXBRL dependency):
  1. Fast full-filing Fund / Series discovery (handles multi-fund trusts up to 30MB+ without truncation)
  2. Style Library token extraction (fonts, brand colors, table chrome) from filing CSS
  3. Deep Item 7 GAAP Financial Statements & Prospectus Schedules (multi-row headers, units/scale,
     exact Decimal amounts, row hierarchy, and per-line lineage)
  4. Deep Structural Notes Library harvesting (lettered/numbered notes, floating-div normalization,
     running-header stripping, GAAP categorization, and {{VAR_KEY}} moniker detection)
"""

import html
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

# Structural anchors for full-filing N-CSR scanning (strict standalone headings, zero prose false positives)
SOA_TAG_RE = re.compile(
    r"<(?:div|p|h[1-6]|td|th|span|b|strong)[^>]*>\s*"
    r"((?:consolidated\s+)?statements?\s+of\s+assets\s+and\s+liabilities(?:\s*\(unaudited\))?)\s*</",
    re.IGNORECASE,
)
NOTES_HEADING_TAG_RE = re.compile(
    r"<(?:div|p|h[1-6]|td|th|span|b|strong)[^>]*>\s*"
    r"(notes\s+to\s+(?:consolidated\s+|condensed\s+|semi-annual\s+)?financial\s+statements)\s*</",
    re.IGNORECASE,
)
SHORT_MARKER_RE = re.compile(
    r"^(?:NOTE\s+[A-Z0-9]{1,3}\s*[—–\-.:]?|[A-Z]\.|\d{1,2}\.)$", re.IGNORECASE
)
TSR_COST_ANCHOR_RE = re.compile(
    r"What\s+were\s+(?:the|your)\s+Fund\s+costs", re.IGNORECASE
)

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
class DiscoveredTsrClass:
    """A single Share Class Tailored Shareholder Report (Item 1) discovered inside an N-1A N-CSR."""

    fund_name: str
    class_name: str
    ticker: str | None
    cost_per_10k: str | None
    expense_ratio: str | None
    start_offset: int
    end_offset: int


@dataclass
class DiscoveredFundSection:
    """A Fund / Series section discovered inside an SEC filing before full parsing."""

    index: int
    fund_name: str
    start_offset: int
    end_offset: int
    notes_start_offset: int | None
    notes_end_offset: int | None
    detected_statements: list[str]
    has_notes: bool
    is_combined_trust: bool = False
    share_classes: list[DiscoveredTsrClass] = field(default_factory=list)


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
    unit_scale: int = 1


@dataclass
class ExtractedNote:
    note_key: str
    title: str
    category: str
    body_template: str
    detected_monikers: list[str]


@dataclass
class ParsedTsrReport:
    """Harvested per-class Tailored Shareholder Report ready for Sidewinder TSR publishing."""

    fund_name: str
    class_name: str
    ticker: str | None
    report_period_label: str
    statements: list[ExtractedStatement]
    notes: list[ExtractedNote]
    monikers: dict[str, str]


@dataclass
class ParsedSecFiling:
    style_tokens: dict[str, Any]
    statements: list[ExtractedStatement]
    notes: list[ExtractedNote]
    monikers: dict[str, str]
    detected_net_assets: Decimal | None
    detected_fund_type: str
    selected_fund_name: str | None = None
    discovered_funds: list[DiscoveredFundSection] = field(default_factory=list)
    tsr_reports: list[ParsedTsrReport] = field(default_factory=list)


def _clean_text(text: str) -> str:
    text = html.unescape(text)
    text = text.replace("\xa0", " ").replace("\u200b", "").replace("\u2003", " ")
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"\(\s+", "(", text)
    text = re.sub(r"\s+([),.;:])", r"\1", text)
    if text.endswith(" <"):
        text = text[:-2].strip()
    return text


def _strip_tags(html_snippet: str) -> str:
    return _clean_text(re.sub(r"<[^>]+>", " ", html_snippet))


def _expand_hex(raw: str) -> str:
    h = raw.lstrip("#").lower()
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    return f"#{h}"


def _is_neutral_color(hex_color: str) -> bool:
    h = hex_color.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    if r > 235 and g > 235 and b > 235:
        return True
    if r < 18 and g < 18 and b < 18:
        return True
    return abs(r - g) < 12 and abs(g - b) < 12 and r > 160


def extract_style_tokens(raw_html: str) -> dict[str, Any]:
    tokens = dict(DEFAULT_STYLE_TOKENS)
    sample = raw_html[:250_000]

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
    if not cleaned or cleaned in {"—", "-", "--", "–", "N/A", "$", "%", "—%"}:
        return None
    # Strip footnote markers like "1,671,482,134 (a)" or trailing superscript letters
    cleaned = re.sub(r"\s*\([a-zA-Z]\)\s*$", "", cleaned).strip()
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


def _detect_unit_scale(text: str) -> tuple[int, str | None]:
    low = text.lower()
    if any(
        k in low
        for k in (
            "$000",
            "in thousands",
            "000s",
            "000's",
            "000’s",
            "thousands omitted",
        )
    ):
        return 1000, "($ in thousands)"
    if any(k in low for k in ("in millions", "$ millions", "millions omitted")):
        return 1_000_000, "($ in millions)"
    return 1, None


def _is_fund_name_candidate(text: str) -> bool:
    t = _clean_text(text)
    if not (5 <= len(t) <= 105):
        return False
    low = t.lower()
    banned = (
        "statement of",
        "statements of",
        "financial statements",
        "financial highlights",
        "schedule of",
        "portfolio of",
        "notes to",
        "unaudited",
        "item 7",
        "item 1",
        "contents",
        "table of contents",
        "neither the fund",
        "see accompanying",
        "six months ended",
        "year ended",
        "as of ",
        "securities loaned",
        "collateral",
        "total ",
    )
    if any(b in low for b in banned):
        return False
    keywords = (
        "fund",
        "etf",
        "trust",
        "index",
        "portfolio",
        "contrafund",
        "series",
        "shares",
        "market",
        "bond",
        "equity",
        "income",
        "growth",
        "value",
        "k6",
    )
    return any(k in low for k in keywords)


def _extract_fund_name_near(
    raw_html: str,
    anchor_pos: int,
    notes_start: int | None,
    entity_name: str,
) -> str | None:
    pre_html = raw_html[max(0, anchor_pos - 2_500) : anchor_pos]
    chunks = [
        _clean_text(c)
        for c in re.findall(r">([^<]{4,110})<", pre_html)
        if _clean_text(c)
    ]
    for cand in reversed(chunks[-18:]):
        if _is_fund_name_candidate(cand):
            return cand

    if notes_start is not None:
        note_intro = _strip_tags(raw_html[notes_start : notes_start + 5_000])
        m = re.search(
            r"([A-Z][A-Za-z0-9&'\-/\s]{3,85}?(?:Fund|ETF|Trust|Portfolio|Contrafund(?:\s+K6)?))"
            r"\s*(?:\([^)]{1,40}\))?\s+(?:is\s+(?:a\s+|registered|an\s+)|operates\s+as)",
            note_intro,
        )
        if m:
            cand = re.sub(r"^(?:NOTE\s+\d+\s*[—\-–.:]?\s*)?(?:ORGANIZATION\s*[:.\-—–]?\s*)", "", _clean_text(m.group(1)), flags=re.I).strip()
            if _is_fund_name_candidate(cand):
                return cand

    wider_pre = raw_html[max(0, anchor_pos - 160_000) : max(0, anchor_pos - 2_500)]
    for m in re.finditer(
        r">((?:Fidelity|Vanguard|iShares|SPDR|Schwab|T\.\s*Rowe|BlackRock|Invesco|PIMCO)"
        r"[^<]{2,75}(?:Fund|ETF|K6|Contrafund|Portfolio|Index))<",
        wider_pre,
    ):
        cand = _clean_text(m.group(1))
        if _is_fund_name_candidate(cand):
            return cand

    return None


def _find_notes_headings(raw_html: str) -> list[int]:
    positions: list[int] = []
    for m in NOTES_HEADING_TAG_RE.finditer(raw_html):
        pos = m.start()
        before = raw_html[max(0, pos - 120) : pos].lower()
        if "<a " in before and "</a>" not in before:
            continue
        after_txt = _strip_tags(raw_html[m.end() : m.end() + 3500])
        if len(after_txt) < 120:
            continue
        # Skip Table of Contents rows (e.g. "Notes to Financial Statements | 47 | Approval of...")
        if re.match(r"^\d{1,3}\s+(?:Approval|Item\s+8|Report\s+of|Liquidity|Trustees|Tax)", after_txt, re.I):
            continue
        if re.match(r"^\d{1,3}\s+[A-Z]", after_txt) and "note 1" not in after_txt[:400].lower() and "significant accounting" not in after_txt[:600].lower():
            continue
        if positions and pos - positions[-1] < 15_000:
            continue
        positions.append(pos)
    return positions


def detect_filing_html_signals(raw_bytes: bytes) -> dict[str, Any]:
    """Detect Rule 30e-1 TSR presence and open-end (N-1A) vs closed-end (N-2) signals from HTML."""
    raw_html = raw_bytes.decode("utf-8", errors="ignore")
    item7_pos = raw_html.lower().find("item 7")
    head_zone = raw_html[: item7_pos if item7_pos > 10_000 else min(len(raw_html), 3_000_000)]
    tsr_count = len(TSR_COST_ANCHOR_RE.findall(head_zone))
    sample_low = raw_html[:250_000].lower()
    has_rule_30e1 = "rule 30e-1" in sample_low or tsr_count > 0
    is_closed_end = "closed-end" in sample_low and not has_rule_30e1
    inferred_reg = "N-1A" if (has_rule_30e1 or "open-end" in sample_low) else ("N-2" if is_closed_end else "UNKNOWN")
    return {
        "has_tsr_item1": tsr_count > 0,
        "tsr_class_count": tsr_count,
        "inferred_registration_form": inferred_reg,
    }


def _norm_fund_key(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", name.lower()).strip()


def discover_tsr_classes(raw_html: str) -> list[DiscoveredTsrClass]:
    """Discover every Share Class Tailored Shareholder Report (Item 1) inside an N-1A N-CSR."""
    item7_pos = raw_html.lower().find("item 7")
    item1_end = item7_pos if item7_pos > 10_000 else len(raw_html)
    item1 = raw_html[:item1_end]

    anchors = list(TSR_COST_ANCHOR_RE.finditer(item1))
    if not anchors:
        return []

    classes: list[DiscoveredTsrClass] = []
    for idx, m in enumerate(anchors):
        # Each TSR starts roughly 2–5KB before the "What were the Fund costs" heading
        prev_anchor = anchors[idx - 1].end() if idx > 0 else 0
        start_off = max(prev_anchor, m.start() - 5_500)
        next_start = anchors[idx + 1].start() - 5_500 if idx + 1 < len(anchors) else item1_end
        end_off = max(m.end() + 4_000, min(item1_end, next_start))

        # Inspect cost table & cover header inside this TSR slice
        header_txt = _strip_tags(item1[start_off : m.start()])
        cost_chunk = item1[m.start() : min(end_off, m.start() + 9_000)]
        cost_soup = BeautifulSoup(cost_chunk, "lxml")

        fund_name = ""
        class_name = ""
        cost_10k: str | None = None
        exp_ratio: str | None = None

        for tbl in cost_soup.find_all("table")[:3]:
            rows = _normalize_table_rows(tbl, max_rows=8)
            if len(rows) >= 2 and any("10,000" in c or "cost" in c.lower() for c in rows[0]):
                data_row = rows[1]
                fc_cell = data_row[0] if data_row else ""
                m_fc = re.match(r"^(.+?)\s*\(([^)]+)\)\s*$", fc_cell)
                if m_fc:
                    fund_name = _clean_text(m_fc.group(1))
                    class_name = _clean_text(m_fc.group(2))
                elif fc_cell:
                    fund_name = _clean_text(fc_cell)
                for cell in data_row[1:]:
                    if "$" in cell and cost_10k is None:
                        cost_10k = cell.replace("$ ", "$")
                    elif "%" in cell and exp_ratio is None:
                        exp_ratio = cell.replace(" %", "%")
                break

        # Extract Share Class and Ticker from TSR cover header (e.g. "Class A : ACCBX", "Admiral Shares | VFIAX", etc.)
        ticker: str | None = None
        m_cls_tick = re.search(
            r"((?:Invesco\s+Cash\s+Reserve|Class\s+[A-Z0-9]+(?:\s+Shares)?|Investor(?:\s+Class|\s+Shares)?|"
            r"Institutional(?:\s+Select|\s+Plus)?(?:\s+Class|\s+Shares)?|Admiral(?:\s+Shares)?|"
            r"ETF(?:\s+Shares)?|Advisor(?:\s+Class|\s+Shares)?|Retail(?:\s+Class|\s+Shares)?|"
            r"Service(?:\s+Class|\s+Shares)?|Select(?:\s+Class|\s+Shares)?))\s*[:|\-—]\s*([A-Z]{3,5})\b",
            header_txt,
        )
        if m_cls_tick:
            if not class_name:
                class_name = _clean_text(m_cls_tick.group(1))
            ticker = m_cls_tick.group(2).strip()
        else:
            m_tick = re.search(r"[:|]\s*([A-Z]{4,5})\b", header_txt[-1200:])
            if m_tick:
                ticker = m_tick.group(1).strip()
            else:
                m_tick5 = re.search(r"\b([A-Z]{4}X)\b", header_txt[-1200:])
                if m_tick5:
                    ticker = m_tick5.group(1).strip()

        if not fund_name:
            # Fallback: extract Fund name from "important information about <Fund Name> (the Fund)"
            m_about = re.search(
                r"important\s+information\s+about\s+([A-Z][A-Za-z0-9&'\-/\s]{3,90}?)\s*(?:\(|for\s+the\s+period)",
                header_txt,
                re.IGNORECASE,
            )
            if m_about:
                fund_name = _clean_text(m_about.group(1))

        if not class_name:
            class_name = "Single Class" if ticker else f"Class {idx + 1}"

        if fund_name:
            classes.append(
                DiscoveredTsrClass(
                    fund_name=fund_name,
                    class_name=class_name,
                    ticker=ticker,
                    cost_per_10k=cost_10k,
                    expense_ratio=exp_ratio,
                    start_offset=start_off,
                    end_offset=end_off,
                )
            )

    return classes


def _match_tsr_classes_to_fund(
    fund_name: str,
    all_tsrs: list[DiscoveredTsrClass],
) -> list[DiscoveredTsrClass]:
    if not all_tsrs:
        return []
    target_key = _norm_fund_key(fund_name)
    # 1. Exact normalized name match
    exact = [t for t in all_tsrs if _norm_fund_key(t.fund_name) == target_key]
    if exact:
        return exact
    # 2. Substring match (e.g. "500 Index Fund" inside "Vanguard 500 Index Fund")
    sub = [
        t
        for t in all_tsrs
        if target_key in _norm_fund_key(t.fund_name)
        or _norm_fund_key(t.fund_name) in target_key
    ]
    if sub:
        return sub
    return []


def parse_tsr_class_html(
    raw_html: str,
    tsr_class: DiscoveredTsrClass,
    *,
    period_label: str,
    form_type: str,
) -> ParsedTsrReport:
    """Harvest tables, narrative commentary, and monikers for a single Share Class TSR."""
    chunk = raw_html[tsr_class.start_offset : tsr_class.end_offset]
    soup = BeautifulSoup(chunk, "lxml")
    for junk in soup(["script", "style", "noscript"]):
        junk.decompose()

    monikers: dict[str, str] = {
        "FUND_NAME": tsr_class.fund_name,
        "SHARE_CLASS": tsr_class.class_name,
        "PERIOD_END": period_label,
    }
    if tsr_class.ticker:
        monikers["TICKER"] = tsr_class.ticker
    if tsr_class.cost_per_10k:
        monikers["COST_PER_10K"] = tsr_class.cost_per_10k
    if tsr_class.expense_ratio:
        monikers["EXPENSE_RATIO"] = tsr_class.expense_ratio

    statements: list[ExtractedStatement] = []
    seen_titles: set[str] = set()

    for t_idx, tbl in enumerate(soup.find_all("table")):
        rows = _normalize_table_rows(tbl, max_rows=20)
        if len(rows) < 2:
            continue
        flat = " ".join(" ".join(r) for r in rows).lower()
        # Skip 1-row footnote legends like ['*', 'Annualized.']
        if len(rows) == 1 or (len(rows) <= 2 and all(len(r[0]) <= 3 for r in rows)):
            continue

        if "10,000" in flat or "costs paid as a percentage" in flat:
            stmt_type = StatementType.FEE_TABLE
            title = "Fund Costs (Rule 30e-1)"
            subtitle = "Costs of a $10,000 Investment"
        elif "fund net assets" in flat or "portfolio turnover" in flat or "number of portfolio holdings" in flat:
            stmt_type = StatementType.FINANCIAL_HIGHLIGHTS
            title = "Key Fund Statistics"
            subtitle = f"As of {period_label}"
            for r in rows:
                lbl = r[0].lower()
                val = r[1] if len(r) > 1 else ""
                if "net assets" in lbl and val:
                    monikers["NET_ASSETS"] = val.replace("$ ", "$")
                elif "holdings" in lbl and val:
                    monikers["HOLDINGS_COUNT"] = val
                elif "turnover" in lbl and val:
                    monikers["TURNOVER_RATE"] = val.replace(" %", "%")
                elif "advisory fees" in lbl and val:
                    monikers["ADVISORY_FEES_PAID"] = val.replace("$ ", "$")
        elif "average annual total return" in flat or ("1 year" in flat and "5 year" in flat):
            stmt_type = StatementType.PERFORMANCE_TABLE
            title = "Average Annual Total Returns"
            subtitle = f"{tsr_class.class_name}" + (f" ({tsr_class.ticker})" if tsr_class.ticker else "")
        elif any("%" in c for r in rows for c in r[1:]) and len(rows) >= 3:
            stmt_type = StatementType.SOI
            title = "Portfolio Composition & Top Holdings"
            subtitle = "% of Net Assets / Total Investments"
        else:
            continue

        if title in seen_titles:
            continue
        seen_titles.add(title)

        max_cols = max(2, min(max(len(r) for r in rows), 5))
        has_header = any(
            k in " ".join(rows[0]).lower()
            for k in ("fund", "costs", "1 year", "5 year", "sector", "holding", "asset", "investment")
        ) and not any(_parse_decimal(c) is not None for c in rows[0][1:])

        if has_header:
            columns = list(rows[0][:max_cols])
            data_rows = rows[1:]
        elif stmt_type == StatementType.FINANCIAL_HIGHLIGHTS:
            columns = ["Statistic", "Value"]
            data_rows = rows
        elif stmt_type == StatementType.SOI:
            columns = ["Holding / Category", "% Weight"] if max_cols == 2 else ["Holding / Category"] + [f"Col {i}" for i in range(1, max_cols)]
            data_rows = rows
        else:
            columns = ["Metric", "Value"] if max_cols == 2 else ["Metric"] + [f"Col {i}" for i in range(1, max_cols)]
            data_rows = rows

        while len(columns) < max_cols:
            columns.append(f"Col {len(columns)}")

        lines: list[ExtractedLine] = []
        for r_idx, row in enumerate(data_rows[:15]):
            label = row[0][:300]
            val_cells = [c.replace("$ ", "$").replace(" %", "%") for c in row[1:max_cols]]
            while len(val_cells) < max_cols - 1:
                val_cells.append("")
            primary_amt = next((_parse_decimal(vc) for vc in val_cells if _parse_decimal(vc) is not None), None)
            lines.append(
                ExtractedLine(
                    row_order=r_idx,
                    row_type=_classify_row_type(label, primary_amt is not None),
                    indent_level=0,
                    label=label,
                    primary_amount=primary_amt,
                    values=val_cells,
                    source_lineage={
                        "sec_form": form_type,
                        "tsr_class": tsr_class.class_name,
                        "ticker": tsr_class.ticker,
                        "table_index": t_idx,
                        "row_index": r_idx,
                    },
                )
            )
        if lines:
            statements.append(
                ExtractedStatement(
                    statement_type=stmt_type,
                    title=title,
                    subtitle=subtitle,
                    columns=columns[:max_cols],
                    lines=lines,
                    unit_scale=1,
                )
            )

    # Extract concise TSR narrative notes (Report Overview, Performance Discussion, Additional Info)
    paragraphs: list[str] = []
    for tag in soup.find_all(["p", "div"]):
        if tag.find_parent("table") is not None:
            continue
        if tag.name == "div" and tag.find(["p", "div", "table"]) is not None:
            continue
        txt = _clean_text(tag.get_text(" ", strip=True))
        if len(txt) >= 35 and txt not in paragraphs:
            paragraphs.append(txt)

    notes: list[ExtractedNote] = []
    overview_paras = [p for p in paragraphs if "shareholder report" in p.lower() or "additional information" in p.lower()][:2]
    if overview_paras:
        body = "\n\n".join(overview_paras).replace(tsr_class.fund_name, "{{FUND_NAME}}")
        notes.append(
            ExtractedNote(
                note_key="tsr_overview",
                title="Shareholder Report Overview",
                category="TSR Overview",
                body_template=body[:1500],
                detected_monikers=["FUND_NAME", "SHARE_CLASS", "PERIOD_END"],
            )
        )
    else:
        notes.append(
            ExtractedNote(
                note_key="tsr_overview",
                title="Shareholder Report Overview",
                category="TSR Overview",
                body_template=(
                    "This Tailored Shareholder Report provides key cost, performance, and portfolio "
                    "statistics for {{FUND_NAME}} ({{SHARE_CLASS}}) for the period ended {{PERIOD_END}}."
                ),
                detected_monikers=["FUND_NAME", "SHARE_CLASS", "PERIOD_END"],
            )
        )

    perf_paras = [
        p
        for p in paragraphs
        if any(k in p.lower() for k in ("performance", "benchmark", "outperform", "underperform", "market", "return"))
        and p not in overview_paras
    ][:3]
    if perf_paras:
        body = "\n\n".join(perf_paras).replace(tsr_class.fund_name, "{{FUND_NAME}}")
        notes.append(
            ExtractedNote(
                note_key="tsr_performance",
                title="How Did the Fund Perform?",
                category="Performance Commentary",
                body_template=body[:1800],
                detected_monikers=["FUND_NAME"],
            )
        )

    change_paras = [
        p
        for p in paragraphs
        if any(k in p.lower() for k in ("material fund change", "householding", "deliver", "website", "toll-free", "contacting us"))
        and p not in overview_paras
        and p not in perf_paras
    ][:2]
    if change_paras:
        notes.append(
            ExtractedNote(
                note_key="tsr_additional_info",
                title="Availability of Additional Information",
                category="Shareholder Information",
                body_template="\n\n".join(change_paras)[:1200],
                detected_monikers=[],
            )
        )

    return ParsedTsrReport(
        fund_name=tsr_class.fund_name,
        class_name=tsr_class.class_name,
        ticker=tsr_class.ticker,
        report_period_label=period_label,
        statements=statements,
        notes=notes,
        monikers=monikers,
    )


def discover_filing_funds(
    raw_bytes: bytes,
    *,
    category: SecFilingCategory,
    entity_name: str,
) -> list[DiscoveredFundSection]:
    """Scan the full raw HTML filing quickly to discover all Fund / Series Item 7 sections and Item 1 TSR classes."""
    raw_html = raw_bytes.decode("utf-8", errors="ignore")
    total_len = len(raw_html)

    if category == SecFilingCategory.PROSPECTUS or total_len == 0:
        return [
            DiscoveredFundSection(
                index=0,
                fund_name=entity_name,
                start_offset=0,
                end_offset=min(total_len, 2_500_000),
                notes_start_offset=None,
                notes_end_offset=None,
                detected_statements=["PROSPECTUS"],
                has_notes=True,
                is_combined_trust=False,
            )
        ]

    all_tsrs = discover_tsr_classes(raw_html)

    # 1. Locate genuine standalone Statement of Assets and Liabilities headings backed by a table
    soa_anchors: list[tuple[int, str]] = []
    for m in SOA_TAG_RE.finditer(raw_html):
        txt = _clean_text(m.group(1))
        pos = m.start()
        before = raw_html[max(0, pos - 120) : pos].lower()
        if "<a " in before and "</a>" not in before:
            continue
        nearby = raw_html[max(0, pos - 600) : min(total_len, pos + 20_000)].lower()
        if "<table" not in nearby:
            continue
        min_gap = 95_000 if "statements of assets" in txt.lower() else 15_000
        if soa_anchors and pos - soa_anchors[-1][0] < min_gap:
            continue
        soa_anchors.append((pos, txt))

    notes_positions = _find_notes_headings(raw_html)

    if not soa_anchors:
        n_start = notes_positions[0] if notes_positions else None
        n_end = min(total_len, n_start + 250_000) if n_start is not None else None
        return [
            DiscoveredFundSection(
                index=0,
                fund_name=entity_name,
                start_offset=0,
                end_offset=min(total_len, 2_500_000),
                notes_start_offset=n_start,
                notes_end_offset=n_end,
                detected_statements=["OTHER"],
                has_notes=n_start is not None,
                is_combined_trust=False,
                share_classes=all_tsrs,
            )
        ]

    is_plural_combined = any("statements of assets" in txt.lower() for _, txt in soa_anchors)
    soa_anchors = soa_anchors[:25]
    sections: list[DiscoveredFundSection] = []

    for idx, (pos, _txt) in enumerate(soa_anchors):
        prev_bound = soa_anchors[idx - 1][0] + 20_000 if idx > 0 else 0
        start_off = max(prev_bound, pos - 110_000)

        next_soa = soa_anchors[idx + 1][0] if idx + 1 < len(soa_anchors) else total_len
        end_off = min(
            next_soa - 110_000 if idx + 1 < len(soa_anchors) else total_len,
            pos + 750_000,
        )
        if end_off <= pos + 30_000:
            end_off = min(next_soa, pos + 450_000)

        fund_notes_start: int | None = None
        for np in notes_positions:
            if pos < np < next_soa:
                fund_notes_start = np
                break
        if fund_notes_start is None and notes_positions:
            after_all = [np for np in notes_positions if np > pos]
            if after_all:
                fund_notes_start = after_all[0]

        fund_notes_end: int | None = None
        if fund_notes_start is not None:
            limit_end = next_soa if fund_notes_start < next_soa else total_len
            fund_notes_end = min(limit_end, fund_notes_start + 350_000)

        window_low = raw_html[start_off:end_off].lower()
        found_stmts: list[str] = ["SOA"]
        if "statement of operations" in window_low or "statements of operations" in window_low:
            found_stmts.append("SOO")
        if (
            "statement of changes in net assets" in window_low
            or "statements of changes in net assets" in window_low
        ):
            found_stmts.append("SCNA")
        if "financial highlights" in window_low:
            found_stmts.append("FINANCIAL_HIGHLIGHTS")
        if "schedule of investments" in window_low or "portfolio of investments" in window_low:
            found_stmts.append("SOI")

        detected_name = _extract_fund_name_near(raw_html, pos, fund_notes_start, entity_name)
        if not detected_name or (is_plural_combined and detected_name.lower() == entity_name.lower()):
            if is_plural_combined:
                detected_name = (
                    f"{entity_name} (Combined Statements — Group {idx + 1})"
                    if len(soa_anchors) > 1
                    else f"{entity_name} (Combined Trust Statements)"
                )
            elif len(soa_anchors) > 1:
                detected_name = f"{entity_name} — Fund {idx + 1}"
            else:
                detected_name = entity_name

        matched_classes = _match_tsr_classes_to_fund(detected_name, all_tsrs)

        sections.append(
            DiscoveredFundSection(
                index=idx,
                fund_name=detected_name,
                start_offset=start_off,
                end_offset=end_off,
                notes_start_offset=fund_notes_start,
                notes_end_offset=fund_notes_end,
                detected_statements=found_stmts,
                has_notes=fund_notes_start is not None,
                is_combined_trust=is_plural_combined,
                share_classes=matched_classes,
            )
        )

    return sections


def _normalize_table_rows(table: Tag, max_rows: int = 125) -> list[list[str]]:
    """Extract and clean rows from an SEC HTML table, merging split '$'/'%'/'()' cells."""
    raw_rows: list[list[str]] = []
    for tr in table.find_all("tr")[: max_rows + 25]:
        cells = [_clean_text(td.get_text(" ", strip=True)) for td in tr.find_all(["th", "td"])]
        merged: list[str] = []
        i = 0
        while i < len(cells):
            cell = cells[i]
            if not cell:
                i += 1
                continue
            if cell in {"$", "(", "$("} and i + 1 < len(cells):
                nxt = cells[i + 1]
                if nxt:
                    merged.append(f"{cell}{nxt}")
                    i += 2
                    continue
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


def _find_preceding_headings(table: Tag) -> list[str]:
    """Collect up to 3 short heading elements immediately above a table, stopping at prior tables."""
    headings: list[str] = []
    for prev in table.find_all_previous(
        ["table", "h1", "h2", "h3", "h4", "p", "div", "b", "strong"], limit=20
    ):
        if prev.name == "table":
            break
        if prev.find_parent("table") is not None:
            continue
        if prev.name == "div" and prev.find(["p", "div", "table"]) is not None:
            continue
        txt = _clean_text(prev.get_text(" ", strip=True))
        if not txt or NUMBER_RE.match(txt):
            continue
        if len(txt) > 130:
            if headings:
                break
            continue
        if len(txt) >= 4 and txt not in headings:
            headings.append(txt)
        if len(headings) >= 3:
            break
    headings.reverse()
    return headings


def _classify_table(
    headings: list[str], rows: list[list[str]], category: SecFilingCategory
) -> tuple[StatementType, str] | None:
    heading_text = " ".join(headings).lower()
    top3_text = " ".join(" ".join(r) for r in rows[:3]).lower()
    top6_text = " ".join(" ".join(r) for r in rows[:6]).lower()
    all_labels_text = " ".join(r[0] for r in rows if r).lower()
    title_zone = f"{heading_text} {top3_text}"
    sample_text = f"{heading_text} {top6_text}"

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
        if (
            "financial highlights" in sample_text
            or "net asset value, beginning" in all_labels_text
        ):
            return StatementType.FINANCIAL_HIGHLIGHTS, "Financial Highlights"
        return None

    # Ignore fair-value Level 1/2/3, Level 3 rollforward, and derivative summary footnote tables
    if "beginning balance" in top6_text and (
        "level 3" in sample_text or "transfers into" in all_labels_text or "amortization" in top6_text
    ):
        return None
    if "level 1" in top6_text and "level 2" in top6_text and "level 3" in top6_text:
        return None
    if "derivative financial instruments" in sample_text or "derivative assets and liabilities" in all_labels_text:
        return None

    # Pass 1: Explicit Statement Title Match (highest precision — avoids SCNA/FH matching SOO keywords)
    if "financial highlights" in title_zone or "selected per-share data" in title_zone:
        return StatementType.FINANCIAL_HIGHLIGHTS, "Financial Highlights"
    if (
        "statement of changes in net assets" in title_zone
        or "statements of changes in net assets" in title_zone
    ):
        return StatementType.SCNA, "Statement of Changes in Net Assets"
    if "statement of operations" in title_zone or "statements of operations" in title_zone:
        return StatementType.SOO, "Statement of Operations"
    if (
        "statement of assets and liabilities" in title_zone
        or "statements of assets and liabilities" in title_zone
    ):
        return StatementType.SOA, "Statement of Assets and Liabilities"

    # Pass 2: Body Row-Label Heuristics (order matters: FH -> SCNA -> SOA -> SOO -> SOI)
    if (
        "net asset value, beginning" in all_labels_text
        or ("total return" in all_labels_text and "portfolio turnover" in all_labels_text)
    ):
        return StatementType.FINANCIAL_HIGHLIGHTS, "Financial Highlights"
    if (
        "increase (decrease) in net assets" in all_labels_text
        or "increase in net assets" in all_labels_text
        or ("from operations" in all_labels_text and "distributions to shareholders" in all_labels_text)
    ):
        return StatementType.SCNA, "Statement of Changes in Net Assets"
    if (
        "total assets" in all_labels_text
        and "total liabilities" in all_labels_text
        and "net assets" in all_labels_text
    ):
        return StatementType.SOA, "Statement of Assets and Liabilities"
    if (
        ("investment income" in all_labels_text or "total income" in all_labels_text)
        and ("total expenses" in all_labels_text or "net investment income" in all_labels_text)
    ):
        return StatementType.SOO, "Statement of Operations"
    if (
        ("schedule of investments" in heading_text or "portfolio of investments" in heading_text)
        and "total investments" in all_labels_text
    ):
        return StatementType.SOI, "Schedule of Investments (Summary)"

    return None


def _classify_row_type(label: str, has_numeric: bool) -> StatementRowType:
    low = label.lower().strip()
    if not has_numeric and len(label) < 105:
        return StatementRowType.SECTION_HEADER
    if low.startswith(
        (
            "total assets",
            "total liabilities",
            "net assets",
            "total ",
            "net increase",
            "net decrease",
            "net investment income",
            "net realized",
            "net change in unrealized",
        )
    ):
        return StatementRowType.TOTAL
    if "subtotal" in low or low.startswith("net "):
        return StatementRowType.SUBTOTAL
    return StatementRowType.LINE_ITEM


def _split_headers_and_data(
    rows: list[list[str]], max_cols: int
) -> tuple[list[str], list[list[str]], str | None]:
    """Stitch multi-row table headers cleanly and extract inline title/unit subtitle rows."""
    subtitle_parts: list[str] = []
    idx = 0

    while idx < min(3, len(rows)) and len(rows[idx]) == 1:
        cell_txt = rows[idx][0]
        low0 = cell_txt.lower().rstrip(": .")
        if any(
            low0 == sec or low0.startswith(sec + " ")
            for sec in (
                "assets",
                "liabilities",
                "investment income",
                "expenses",
                "income",
                "operations",
                "distributions",
                "capital share",
                "net assets",
            )
        ):
            break
        if len(cell_txt) <= 130:
            subtitle_parts.append(cell_txt)
        idx += 1

    header_rows: list[list[str]] = []
    while idx < len(rows) and len(header_rows) < 3:
        row = rows[idx]
        if len(row) == 1:
            break
        has_money = any(
            _parse_decimal(c) is not None
            and not re.fullmatch(r"(?:19|20)\d{2}", c.strip())
            for c in row[1:]
        )
        if has_money:
            break
        header_rows.append(row)
        idx += 1

    data_rows = rows[idx:] if idx < len(rows) else rows

    if header_rows:
        if len(header_rows) == 1:
            hr0 = list(header_rows[0][:max_cols])
            # When the top-left label cell was empty and stripped (e.g. 3 ETF headers over 4-col table),
            # prepend "Line Item" so value column headers align over their numeric columns.
            if len(hr0) == max_cols - 1 and _detect_unit_scale(hr0[0])[0] == 1:
                cols = ["Line Item", *hr0]
            else:
                cols = hr0
                if _detect_unit_scale(cols[0])[0] > 1:
                    subtitle_parts.append(cols[0])
                    cols[0] = "Line Item"
        else:
            # Handle Financial Highlights pattern: Row 1 has span headers ("For a Share...", "Six Months Ended...", "Year Ended...")
            # and Row 2 has historical years ("2025", "2024", "2023", "2022", "2021")
            last_hr = header_rows[-1]
            year_cells = [c for c in last_hr if re.fullmatch(r"(?:19|20)\d{2}", c.strip())]
            if len(header_rows) == 2 and len(year_cells) >= 3 and len(header_rows[0]) <= 3:
                first_span = [
                    c for c in header_rows[0]
                    if "for a share" not in c.lower() and "year ended" not in c.lower() and "years ended" not in c.lower()
                ]
                current_col = first_span[0] if first_span else "Current Period"
                cols = ["Line Item", current_col, *year_cells][:max_cols]
            else:
                grid: list[list[str]] = []
                for hr in header_rows:
                    padded = list(hr[:max_cols])
                    if len(padded) < max_cols:
                        padded = [""] * (max_cols - len(padded)) + padded
                    grid.append(padded)
                cols = []
                for c_i in range(max_cols):
                    parts = [g[c_i] for g in grid if g[c_i]]
                    col_name = " ".join(parts).strip()
                    cols.append(col_name or ("Line Item" if c_i == 0 else f"Col {c_i}"))
                if _detect_unit_scale(cols[0])[0] > 1:
                    subtitle_parts.append(cols[0])
                    cols[0] = "Line Item"
    else:
        cols = ["Line Item", "Amount"] if max_cols == 2 else ["Line Item"] + [f"Col {i}" for i in range(1, max_cols)]

    while len(cols) < max_cols:
        cols.append("Amount" if (max_cols == 2 and len(cols) == 1) else f"Col {len(cols)}")

    if not cols[0] or cols[0].lower() in {"$", "%"}:
        cols[0] = "Line Item"
    elif re.search(
        r"net asset value|net investment income|beginning of period",
        cols[0],
        re.IGNORECASE,
    ):
        cols = ["Period / Share Class", *cols]

    subtitle = " · ".join(dict.fromkeys(subtitle_parts)) if subtitle_parts else None
    return cols[:max_cols], data_rows, subtitle


def _extract_statements(
    soup: BeautifulSoup,
    category: SecFilingCategory,
    form_type: str,
) -> tuple[list[ExtractedStatement], dict[str, Decimal]]:
    statements: list[ExtractedStatement] = []
    seen_types: dict[StatementType, int] = {}
    key_metrics: dict[str, Decimal] = {}

    tables = soup.find_all("table")
    fallback_candidates: list[tuple[int, list[str], list[list[str]]]] = []

    for t_idx, table in enumerate(tables):
        if len(statements) >= 7:
            break
        rows = _normalize_table_rows(table, max_rows=120)
        if len(rows) < 3:
            continue

        numeric_count = sum(
            1 for r in rows for cell in r[1:] if _parse_decimal(cell) is not None
        )
        if numeric_count < 2:
            continue

        headings = _find_preceding_headings(table)
        heading = " · ".join(headings)
        classified = _classify_table(headings, rows, category)
        if classified is None:
            if numeric_count >= 4 and len(fallback_candidates) < 3:
                fallback_candidates.append((t_idx, headings, rows))
            continue

        stmt_type, canonical_title = classified
        max_allowed = 2 if stmt_type == StatementType.FINANCIAL_HIGHLIGHTS else 1
        if seen_types.get(stmt_type, 0) >= max_allowed:
            continue
        seen_types[stmt_type] = seen_types.get(stmt_type, 0) + 1
        if stmt_type == StatementType.FINANCIAL_HIGHLIGHTS:
            cls_match = re.search(
                r"((?:Investor|Admiral|Institutional|ETF|Class\s+[A-Z0-9]+|Retail|Select)\s+Shares?)",
                heading + " " + " ".join(" ".join(r) for r in rows[:3]),
                re.IGNORECASE,
            )
            if cls_match:
                canonical_title = f"Financial Highlights — {cls_match.group(1).strip()}"
            elif seen_types[stmt_type] > 1:
                canonical_title = f"Financial Highlights ({seen_types[stmt_type]})"

        row_cap = 35 if stmt_type == StatementType.SOI else 115
        col_cap = 11 if stmt_type == StatementType.FINANCIAL_HIGHLIGHTS else 6

        col_counts = sorted(len(r) for r in rows[:40])
        p90_cols = col_counts[int(len(col_counts) * 0.9)] if col_counts else 2
        max_cols = max(2, min(p90_cols, col_cap))

        columns, data_rows, table_subtitle = _split_headers_and_data(rows, max_cols)
        if stmt_type == StatementType.FINANCIAL_HIGHLIGHTS:
            unit_scale, unit_label = 1, "Per share data & ratios"
        else:
            unit_scale, unit_label = _detect_unit_scale(
                heading + " " + (table_subtitle or "") + " " + " ".join(" ".join(r) for r in rows[:3])
            )

        # Build crisp subtitle from period/context headings + detected reporting scale
        sub_parts: list[str] = []
        for h in headings:
            if h.lower() != canonical_title.lower() and h not in sub_parts:
                sub_parts.append(h)
        if table_subtitle and table_subtitle.lower() != canonical_title.lower():
            if not any(table_subtitle.lower() in p.lower() for p in sub_parts):
                sub_parts.append(table_subtitle)
        if unit_label and not any(
            "thousand" in s.lower() or "$000" in s.lower() or "million" in s.lower()
            for s in sub_parts
        ):
            sub_parts.append(unit_label)
        subtitle = " · ".join(sub_parts)[:220] if sub_parts else None

        lines: list[ExtractedLine] = []
        for r_idx, row in enumerate(data_rows[:row_cap]):
            label = row[0][:480]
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
            low_lbl = label.lower()
            if primary_amt is not None:
                scaled_amt = quantize_money(primary_amt * Decimal(unit_scale))
                if (
                    stmt_type == StatementType.SOA
                    and "total assets" in low_lbl
                    and "TOTAL_ASSETS" not in key_metrics
                    and scaled_amt > Decimal("1000")
                ):
                    key_metrics["TOTAL_ASSETS"] = scaled_amt
                elif (
                    stmt_type == StatementType.SOA
                    and "total liabilities" in low_lbl
                    and "TOTAL_LIABILITIES" not in key_metrics
                ):
                    key_metrics["TOTAL_LIABILITIES"] = scaled_amt
                elif (
                    "net assets" in low_lbl
                    and "NET_ASSETS" not in key_metrics
                    and scaled_amt > Decimal("1000")
                ):
                    key_metrics["NET_ASSETS"] = scaled_amt
                elif (
                    stmt_type == StatementType.SOO
                    and "net investment income" in low_lbl
                    and "NET_INVESTMENT_INCOME" not in key_metrics
                ):
                    key_metrics["NET_INVESTMENT_INCOME"] = scaled_amt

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
                        "unit_scale": unit_scale,
                    },
                )
            )

        if lines:
            statements.append(
                ExtractedStatement(
                    statement_type=stmt_type,
                    title=canonical_title,
                    subtitle=subtitle,
                    columns=columns,
                    lines=lines,
                    unit_scale=unit_scale,
                )
            )

    # If no canonical GAAP/Prospectus statements were matched (e.g. a 497 supplement or pure TSR),
    # fall back cleanly to the top rich numeric schedules we saw.
    if not statements and fallback_candidates:
        for f_idx, (t_idx, headings, rows) in enumerate(fallback_candidates, start=1):
            heading = headings[-1] if headings else f"Financial Schedule {f_idx}"
            col_counts = sorted(len(r) for r in rows[:30])
            max_cols = max(2, min(col_counts[int(len(col_counts) * 0.9)], 5))
            columns, data_rows, table_subtitle = _split_headers_and_data(rows, max_cols)
            unit_scale, unit_label = _detect_unit_scale(heading + " " + (table_subtitle or ""))
            lines = []
            for r_idx, row in enumerate(data_rows[:35]):
                label = row[0][:480]
                val_cells = list(row[1:max_cols])
                while len(val_cells) < max_cols - 1:
                    val_cells.append("")
                primary_amt = next((_parse_decimal(vc) for vc in val_cells if _parse_decimal(vc) is not None), None)
                row_type = _classify_row_type(label, primary_amt is not None)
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
                            "unit_scale": unit_scale,
                        },
                    )
                )
            if lines:
                statements.append(
                    ExtractedStatement(
                        statement_type=StatementType.OTHER,
                        title=heading[:120],
                        subtitle=table_subtitle or unit_label,
                        columns=columns,
                        lines=lines,
                        unit_scale=unit_scale,
                    )
                )

    # Sort canonical GAAP statements into standard financial report order
    order_rank = {
        StatementType.SOA: 0,
        StatementType.SOO: 1,
        StatementType.SCNA: 2,
        StatementType.FINANCIAL_HIGHLIGHTS: 3,
        StatementType.SOI: 4,
        StatementType.FEE_TABLE: 0,
        StatementType.EXPENSE_EXAMPLE: 1,
        StatementType.PERFORMANCE_TABLE: 2,
        StatementType.OTHER: 9,
    }
    statements.sort(key=lambda s: order_rank.get(s.statement_type, 8))
    return statements, key_metrics


def _categorize_note(title: str, body: str) -> str:
    def _match(txt: str) -> str | None:
        if any(k in txt for k in ("trustee", "officer", "director", "board of trustees")):
            return "Governance & Trustees"
        if any(k in txt for k in ("tax", "unrealized appreciation", "regulated investment company")):
            return "Taxes & Distributions"
        if any(k in txt for k in ("organization", "basis of presentation", "registered under the investment company")):
            return "Organization"
        if any(k in txt for k in ("various inputs", "fair value", "level 1", "level 2", "valuation inputs")):
            return "Fair Value Measurements"
        if any(k in txt for k in ("significant accounting", "security valuation", "investment valuation")):
            return "Significant Accounting Policies"
        if any(k in txt for k in ("service agreement", "advisory", "management fee", "affiliate", "related part", "central fund")):
            return "Advisory Fees & Related Parties"
        if any(k in txt for k in ("securities lending", "security lending", "line of credit", "credit facilit", "interfund", "borrowing")):
            return "Securities Lending & Credit"
        if any(k in txt for k in ("derivative", "swap", "future", "option", "forward", "hedg")):
            return "Derivatives & Hedging"
        if any(k in txt for k in ("subsequent event", "management has determined that no events")):
            return "Subsequent Events"
        if any(k in txt for k in ("operating segment", "chief operating decision")):
            return "Operating Segments"
        if any(k in txt for k in ("capital share", "share transaction", "purchases and sales", "investment transaction", "purchases of investment")):
            return "Portfolio & Capital Activity"
        if any(k in txt for k in ("market disruption", "risk", "uncertaint", "concentration", "expense reduction")):
            return "Risks & Other Disclosures"
        return None

    return _match(title.lower()) or _match(body[:350].lower()) or "General Disclosures"


def _infer_note_title(marker: str, remainder: str, body: str) -> str:
    """Create a clean human-readable Note title from a lettered/numbered heading."""
    rem = _clean_text(remainder)
    if ":" in rem and len(rem.split(":", 1)[0]) <= 65:
        heading_part = rem.split(":", 1)[0].strip(" .")
        return f"Note {marker} — {heading_part}"
    if 3 <= len(rem) <= 78 and not rem.endswith(","):
        return f"Note {marker} — {rem.rstrip('.')}"
    cat = _categorize_note("", rem + " " + body[:300])
    return f"Note {marker} — {cat}"


def _extract_structured_ncsr_notes(
    notes_html: str,
    *,
    fund_name: str,
    entity_name: str,
    monikers: dict[str, str],
) -> list[ExtractedNote]:
    """Parse real numbered/lettered Notes from the fund's Notes to Financial Statements section."""
    soup = BeautifulSoup(notes_html, "lxml")
    for junk in soup(["script", "style", "noscript"]):
        junk.decompose()

    # Stop markers where Notes to Financial Statements end (only matched on standalone headings)
    stop_phrases = (
        "report of independent registered public accounting",
        "item 8.",
        "item 8:",
        "board approval of investment advisory",
        "liquidity risk management program",
        "tax information (unaudited)",
        "trustees and officers",
        "statement of assets and liabilities",
        "schedule of investments",
    )

    raw_blocks: list[str] = []
    for tag in soup.find_all(["h1", "h2", "h3", "h4", "p", "div"]):
        if tag.find_parent("table") is not None:
            continue
        if tag.name == "div" and tag.find(["p", "div", "table"]) is not None:
            continue
        txt = _clean_text(tag.get_text(" ", strip=True))
        if not txt:
            continue
        low = txt.lower()
        if len(txt) <= 95 and any(sp in low for sp in stop_phrases) and len(raw_blocks) > 6:
            break
        if (
            txt.isdigit()
            or low in {"(unaudited)", "unaudited", "notes to financial statements", "notes to consolidated financial statements"}
            or low == fund_name.lower()
            or low == entity_name.lower()
            or low.startswith("see accompanying notes")
        ):
            continue
        raw_blocks.append(txt)
        if len(raw_blocks) >= 1_200:
            break

    # Merge standalone floating markers ("A.", "B.", "1.", "Note 1.") onto the next paragraph
    blocks: list[str] = []
    i = 0
    while i < len(raw_blocks):
        cur = raw_blocks[i]
        if SHORT_MARKER_RE.match(cur) and i + 1 < len(raw_blocks):
            blocks.append(f"{cur} {raw_blocks[i + 1]}")
            i += 2
            continue
        if len(cur) >= 8:
            blocks.append(cur)
        i += 1

    # Detect top-level Note style:
    #   - Explicit "NOTE 1—" / "Note 1." (Invesco / standard GAAP)
    #   - Lettered "A." / "B." (Vanguard)
    #   - Numbered "1. Organization." (Fidelity / iShares)
    explicit_note_re = re.compile(r"^NOTE\s+(\d{1,2})\s*[—–\-.:]?\s+([A-Z].+)$", re.IGNORECASE)
    letter_re = re.compile(r"^(?:Note\s+)?([A-H])\.\s+(.+)$")
    num_re = re.compile(r"^(?:Note\s+)?(\d{1,2})\.\s+([A-Z].+)$")

    explicit_hits = sum(1 for b in blocks if explicit_note_re.match(b))
    letter_hits = sum(1 for b in blocks if letter_re.match(b))
    number_hits = sum(1 for b in blocks if num_re.match(b))

    mode = (
        "explicit"
        if explicit_hits >= 2
        else "letters"
        if letter_hits >= 2
        else "numbers"
    )

    grouped: list[tuple[str, str, list[str]]] = []
    intro_paras: list[str] = []

    for b in blocks:
        if mode == "explicit":
            m_exp = explicit_note_re.match(b)
            if m_exp:
                marker, rem = m_exp.group(1), m_exp.group(2)
                body_init = [] if len(rem) <= 85 and ":" not in rem else [rem]
                grouped.append((marker, rem, body_init))
                continue
        elif mode == "letters":
            m_let = letter_re.match(b)
            if m_let:
                marker, rem = m_let.group(1), m_let.group(2)
                grouped.append((marker, rem, [rem]))
                continue
        else:
            m_num = num_re.match(b)
            if m_num:
                marker, rem = m_num.group(1), m_num.group(2)
                body_init = [] if len(rem) <= 80 and ":" not in rem else [rem]
                grouped.append((marker, rem, body_init))
                continue

        if grouped:
            grouped[-1][2].append(b)
        else:
            intro_paras.append(b)

    if mode == "letters" and len(grouped) < 2 and number_hits >= 2:
        grouped = []
        for b in blocks:
            m_num = num_re.match(b)
            if m_num:
                marker, rem = m_num.group(1), m_num.group(2)
                body_init = [] if len(rem) <= 80 and ":" not in rem else [rem]
                grouped.append((marker, rem, body_init))
            elif grouped:
                grouped[-1][2].append(b)

    notes: list[ExtractedNote] = []
    seen_keys: set[str] = set()

    if intro_paras and not grouped:
        grouped.append(("1", "Organization & Significant Accounting Policies", intro_paras))

    for idx, (marker, rem, paras) in enumerate(grouped[:14]):
        clean_paras = [p for p in paras if len(p) >= 20]
        if not clean_paras:
            continue
        body = "\n\n".join(clean_paras)[:3_400]
        title = _infer_note_title(marker, rem, body)
        category = _categorize_note(title, body)
        key = f"note_{marker.lower()}"
        if key in seen_keys:
            key = f"note_{marker.lower()}_{idx}"
        seen_keys.add(key)

        used_monikers: list[str] = []
        if fund_name and len(fund_name) >= 5 and fund_name in body:
            body = body.replace(fund_name, "{{FUND_NAME}}")
            used_monikers.append("FUND_NAME")
        if entity_name and len(entity_name) >= 5 and entity_name != fund_name and entity_name in body:
            monikers.setdefault("TRUST_NAME", entity_name)
            body = body.replace(entity_name, "{{TRUST_NAME}}")
            used_monikers.append("TRUST_NAME")
        period_val = monikers.get("PERIOD_END")
        if period_val and period_val in body:
            body = body.replace(period_val, "{{PERIOD_END}}")
            used_monikers.append("PERIOD_END")

        if category == "Advisory Fees & Related Parties" and "ADVISORY_FEE_RATE" not in monikers:
            pct_match = PERCENT_RE.search(body)
            if pct_match:
                monikers["ADVISORY_FEE_RATE"] = f"{pct_match.group(1)}%"
                body = body.replace(pct_match.group(0), "{{ADVISORY_FEE_RATE}}", 1)
                used_monikers.append("ADVISORY_FEE_RATE")

        notes.append(
            ExtractedNote(
                note_key=key,
                title=title[:140],
                category=category,
                body_template=body,
                detected_monikers=used_monikers,
            )
        )

    return notes


def _extract_keyword_notes(
    soup: BeautifulSoup,
    *,
    category: SecFilingCategory,
    fund_name: str,
    period_label: str,
    monikers: dict[str, str],
) -> list[ExtractedNote]:
    """Keyword-driven narrative harvester for Prospectuses and non-standard N-CSRs."""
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
            ("organization", "Note 1 — Organization & Basis of Presentation", "Organization", ("organization", "basis of presentation", "significant accounting policies")),
            ("fair_value", "Note 2 — Security Valuation & Fair Value Hierarchy", "Significant Accounting Policies & Valuation", ("security valuation", "fair value", "valuation of investments")),
            ("advisory_fees", "Note 3 — Investment Advisory Fees & Related Parties", "Advisory Fees & Related Parties", ("investment advisory", "management fee", "advisory agreement")),
            ("federal_taxes", "Note 4 — Federal Income Taxes & Distributions", "Taxes & Distributions", ("federal income tax", "distributions to shareholders")),
            ("capital_shares", "Note 5 — Capital Share Transactions", "Portfolio & Capital Activity", ("capital share", "share transactions")),
            ("subsequent_events", "Note 6 — Subsequent Events", "Subsequent Events", ("subsequent events",)),
        ]

    paragraphs: list[str] = []
    for tag in soup.find_all(["h1", "h2", "h3", "h4", "p", "div"]):
        if tag.find_parent("table") is not None:
            continue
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
                for nxt in paragraphs[idx + 1 : idx + 6]:
                    if len(nxt) >= 45:
                        matched_chunks.append(nxt)
                    if len(matched_chunks) >= 3:
                        break
                if matched_chunks:
                    break
            elif len(p) >= 80 and any(kw in low for kw in keywords):
                matched_chunks.append(p)
                break

        if not matched_chunks:
            continue

        body = "\n\n".join(matched_chunks)[:2_000]
        used_monikers: list[str] = []
        if fund_name in body:
            body = body.replace(fund_name, "{{FUND_NAME}}")
            used_monikers.append("FUND_NAME")
        if key in {"advisory_fees", "management_adviser"}:
            pct_match = PERCENT_RE.search(body)
            if pct_match:
                monikers["ADVISORY_FEE_RATE"] = f"{pct_match.group(1)}%"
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
                    category="Organization",
                    body_template=(
                        "{{FUND_NAME}} financial statements for the period ended {{PERIOD_END}} "
                        "have been prepared in accordance with U.S. GAAP (ASC Topic 946) "
                        "and imported from SEC EDGAR."
                    ),
                    detected_monikers=["FUND_NAME", "PERIOD_END"],
                )
            )

    return notes


def parse_sec_filing_html(
    raw_bytes: bytes,
    *,
    category: SecFilingCategory,
    form_type: str,
    entity_name: str,
    period_label: str,
    fund_section_index: int = 0,
    build_tsr: bool = False,
    discovered: list[DiscoveredFundSection] | None = None,
) -> ParsedSecFiling:
    """Harvest Style Library, full Item 7 GAAP statements, Notes Library, Monikers, and per-class TSRs."""
    raw_html = raw_bytes.decode("utf-8", errors="ignore")
    style_tokens = extract_style_tokens(raw_html)

    if discovered is None:
        discovered = discover_filing_funds(raw_bytes, category=category, entity_name=entity_name)
    chosen = discovered[fund_section_index] if 0 <= fund_section_index < len(discovered) else discovered[0]
    effective_fund_name = chosen.fund_name or entity_name

    # Parse ONLY the selected fund's Item 7 statements window (fast & untruncated even in 28MB trusts!)
    stmt_html = raw_html[chosen.start_offset : chosen.end_offset]
    stmt_soup = BeautifulSoup(stmt_html, "lxml")
    for junk in stmt_soup(["script", "style", "noscript"]):
        junk.decompose()

    statements, key_metrics = _extract_statements(stmt_soup, category, form_type)

    monikers: dict[str, str] = {
        "FUND_NAME": effective_fund_name,
        "PERIOD_END": period_label,
    }
    if entity_name and entity_name != effective_fund_name:
        monikers["TRUST_NAME"] = entity_name
    if "NET_ASSETS" in key_metrics:
        monikers["NET_ASSETS"] = f"${key_metrics['NET_ASSETS']:,.2f}"
    if "TOTAL_ASSETS" in key_metrics:
        monikers["TOTAL_ASSETS"] = f"${key_metrics['TOTAL_ASSETS']:,.2f}"
    if "NET_INVESTMENT_INCOME" in key_metrics:
        monikers["NET_INVESTMENT_INCOME"] = f"${key_metrics['NET_INVESTMENT_INCOME']:,.2f}"

    # Harvest Notes: prefer structural Notes to Financial Statements parser for N-CSRs
    notes: list[ExtractedNote] = []
    if (
        category == SecFilingCategory.N_CSR
        and chosen.notes_start_offset is not None
        and chosen.notes_end_offset is not None
    ):
        notes_html = raw_html[chosen.notes_start_offset : chosen.notes_end_offset]
        notes = _extract_structured_ncsr_notes(
            notes_html,
            fund_name=effective_fund_name,
            entity_name=entity_name,
            monikers=monikers,
        )

    if not notes:
        notes = _extract_keyword_notes(
            stmt_soup,
            category=category,
            fund_name=effective_fund_name,
            period_label=period_label,
            monikers=monikers,
        )

    # Build per-class Tailored Shareholder Reports (TSRs) for N-1A N-CSR filings
    tsr_reports: list[ParsedTsrReport] = []
    if build_tsr and category == SecFilingCategory.N_CSR and chosen.share_classes:
        for tsr_cls in chosen.share_classes:
            tsr_reports.append(
                parse_tsr_class_html(
                    raw_html,
                    tsr_cls,
                    period_label=period_label,
                    form_type=form_type,
                )
            )

    name_low = effective_fund_name.lower()
    if "etf" in name_low or "spdr" in name_low or "ishares" in name_low:
        fund_type = "ETF"
    elif "money market" in name_low or "money portfolio" in name_low or "treasury" in name_low:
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
        detected_net_assets=key_metrics.get("NET_ASSETS"),
        detected_fund_type=fund_type,
        selected_fund_name=effective_fund_name,
        discovered_funds=discovered,
        tsr_reports=tsr_reports,
    )
