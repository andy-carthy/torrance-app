"""Sidewinder Publishing Engine — Canonical Document IR to Typst compiler.

Compiles a Sidewinder document (Style Library + Statements + Notes + Monikers)
into Typst markup, then renders:
  - Per-page SVG strings for the browser Real-Page Editor (what you see is what prints)
  - Pixel-identical print-ready PDF bytes from the exact same Typst pipeline
"""

import re
from dataclasses import dataclass
from typing import Any

import typst

MONIKER_RE = re.compile(r"\{\{([A-Z0-9_]+)\}\}")

# Escape every special Typst markup character so arbitrary SEC text never breaks compilation.
TYPST_ESCAPE_TABLE = str.maketrans(
    {
        "\\": "\\\\",
        "#": "\\#",
        "$": "\\$",
        "*": "\\*",
        "_": "\\_",
        "`": "\\`",
        "<": "\\<",
        ">": "\\>",
        "@": "\\@",
        "[": "\\[",
        "]": "\\]",
        "~": "\\~",
        "/": "\\/",
    }
)


def escape_typst(text: str) -> str:
    return text.translate(TYPST_ESCAPE_TABLE)


def resolve_monikers(template: str, monikers: dict[str, str]) -> str:
    def _replace(match: re.Match[str]) -> str:
        key = match.group(1)
        return monikers.get(key, match.group(0))

    return MONIKER_RE.sub(_replace, template)


def _safe_hex(value: Any, fallback: str) -> str:
    if isinstance(value, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", value.strip()):
        return value.strip()
    return fallback


def _safe_float(value: Any, fallback: float, lo: float, hi: float) -> float:
    try:
        v = float(value)
        return max(lo, min(hi, v))
    except (TypeError, ValueError):
        return fallback


@dataclass
class RenderStatementInput:
    title: str
    subtitle: str | None
    statement_type: str
    columns: list[str]
    lines: list[dict[str, Any]]


@dataclass
class RenderNoteInput:
    title: str
    category: str
    body_template: str


def build_typst_source(
    *,
    title: str,
    document_type: str,
    fund_name: str,
    period_label: str,
    sec_form: str | None,
    style_tokens: dict[str, Any],
    monikers: dict[str, str],
    statements: list[RenderStatementInput],
    notes: list[RenderNoteInput],
) -> str:
    font_family = str(style_tokens.get("font_family") or "Liberation Sans").replace('"', "")
    primary_color = _safe_hex(style_tokens.get("primary_color"), "#0f172a")
    accent_color = _safe_hex(style_tokens.get("accent_color"), "#4f46e5")
    text_color = _safe_hex(style_tokens.get("text_color"), "#1e293b")
    muted_color = _safe_hex(style_tokens.get("muted_color"), "#64748b")
    table_header_bg = _safe_hex(style_tokens.get("table_header_bg"), primary_color)
    table_header_text = _safe_hex(style_tokens.get("table_header_text"), "#ffffff")
    table_stripe_bg = _safe_hex(style_tokens.get("table_stripe_bg"), "#f8fafc")
    border_color = _safe_hex(style_tokens.get("border_color"), "#cbd5e1")
    margin_in = _safe_float(style_tokens.get("margin_in"), 0.75, 0.4, 1.5)
    base_font_pt = _safe_float(style_tokens.get("base_font_pt"), 9.5, 7.5, 13.0)
    page_size = "a4" if style_tokens.get("page_size") == "a4" else "us-letter"

    is_tsr = document_type == "TSR"
    doc_badge = (
        "TAILORED SHAREHOLDER REPORT · RULE 30e-1"
        if is_tsr
        else "STATUTORY PROSPECTUS"
        if document_type == "PROSPECTUS"
        else "CERTIFIED SHAREHOLDER REPORT · ITEM 7"
        if document_type == "SHAREHOLDER_REPORT"
        else "FINANCIAL STATEMENTS"
    )
    source_tag = f"Source: SEC Form {sec_form}" if sec_form else "Source: Torrance Core"
    share_class_tag = monikers.get("SHARE_CLASS")
    ticker_tag = monikers.get("TICKER")
    tsr_class_line = (
        f"{share_class_tag} · Ticker: {ticker_tag}"
        if (share_class_tag and ticker_tag)
        else share_class_tag
        if share_class_tag
        else None
    )

    lines_out: list[str] = [
        f'#set page(paper: "{page_size}", margin: (x: {margin_in}in, y: {margin_in}in),',
        f'  header: context {{ if counter(page).get().first() > 1 {{ grid(columns: (1fr, auto), text(size: 7.5pt, fill: rgb("{muted_color}"))[{escape_typst(fund_name)}], text(size: 7.5pt, fill: rgb("{muted_color}"))[{escape_typst(period_label)}]) }} }},',
        f'  footer: context {{ line(length: 100%, stroke: 0.5pt + rgb("{border_color}")) \n v(3pt) \n grid(columns: (1fr, auto), text(size: 7.5pt, fill: rgb("{muted_color}"))[Published by Torrance Sidewinder · {escape_typst(source_tag)}], text(size: 7.5pt, fill: rgb("{muted_color}"))[Page #counter(page).display("1 of 1", both: true)]) }}',
        ")",
        f'#set text(font: ("{font_family}", "Liberation Sans", "DejaVu Sans"), size: {base_font_pt}pt, fill: rgb("{text_color}"))',
        "#set par(justify: true, leading: 0.62em)",
        "",
        # Cover / Executive Header Banner
        f'#block(width: 100%, fill: rgb("{primary_color}"), inset: 18pt, radius: 4pt)[',
        f'  #text(size: 8pt, weight: "bold", tracking: 1.5pt, fill: rgb("#e2e8f0"))[{escape_typst(doc_badge)}]',
        "  #v(4pt)",
        f'  #text(size: 17pt, weight: "bold", fill: white)[{escape_typst(fund_name)}]',
        "  #v(3pt)",
        (
            f'  #text(size: 10.5pt, weight: "bold", fill: rgb("#ffffff"))[{escape_typst(tsr_class_line)}] #h(8pt) #text(size: 9.5pt, fill: rgb("#e2e8f0"))[· {escape_typst(period_label)}]'
            if (is_tsr and tsr_class_line)
            else f'  #text(size: 10pt, fill: rgb("#f1f5f9"))[{escape_typst(title)} · {escape_typst(period_label)}]'
        ),
        "]",
        "#v(10pt)",
    ]

    # Key Monikers / Highlights Strip (prioritize TSR class metrics for TSR documents)
    if monikers:
        if is_tsr:
            priority_keys = ["COST_PER_10K", "EXPENSE_RATIO", "NET_EXPENSE_RATIO", "NET_ASSETS", "HOLDINGS_COUNT", "TURNOVER_RATE", "TICKER"]
            ordered = [(k, monikers[k]) for k in priority_keys if k in monikers][:4]
            items = ordered or list(monikers.items())[:4]
        else:
            priority_keys = ["NET_ASSETS", "TOTAL_INVESTMENTS", "NET_INVESTMENT_INCOME", "NET_EXPENSE_RATIO", "TOTAL_ASSETS", "ADVISORY_FEE_RATE", "PERIOD_END"]
            ordered = [(k, monikers[k]) for k in priority_keys if k in monikers][:4]
            items = ordered or list(monikers.items())[:4]
        cols_spec = ", ".join("1fr" for _ in items)
        lines_out.append(f"#grid(columns: ({cols_spec}), gutter: 8pt,")
        for k, v in items:
            pretty_k = escape_typst(k.replace("_", " ").title())
            pretty_v = escape_typst(str(v))
            lines_out.append(
                f'  box(width: 100%, fill: rgb("{table_stripe_bg}"), stroke: 0.6pt + rgb("{border_color}"), radius: 3pt, inset: 8pt)['
                f'#text(size: 7pt, weight: "bold", fill: rgb("{muted_color}"))[{pretty_k}] \\ '
                f'#v(2pt) #text(size: 9pt, weight: "bold", fill: rgb("{primary_color}"))[{pretty_v}]],'
            )
        lines_out.append(")")
        lines_out.append("#v(12pt)")

    red_negatives = str(style_tokens.get("negative_format") or "") == "RED_PARENTHESES"

    # Financial Statements / Prospectus / TSR Tables
    for s_idx, stmt in enumerate(statements):
        if s_idx > 0:
            lines_out.append("#v(12pt)" if is_tsr else "#v(14pt)")
        lines_out.append(
            f'#block(sticky: true, breakable: false)[#text(size: 11.5pt, weight: "bold", fill: rgb("{primary_color}"))[{escape_typst(stmt.title)}]'
        )
        if stmt.subtitle:
            lines_out.append(
                f' \\ #text(size: 7.8pt, style: "italic", fill: rgb("{muted_color}"))[{escape_typst(stmt.subtitle)}]'
            )
        lines_out.append(
            f' #v(3pt) #line(length: 100%, stroke: 1.2pt + rgb("{accent_color}"))]'
        )
        lines_out.append("#v(4pt)")

        col_count = max(len(stmt.columns), 2)
        is_wide = col_count >= 5
        tbl_font_pt = 7.2 if col_count >= 6 else (7.8 if is_wide else 8.4)
        hdr_font_pt = 7.0 if col_count >= 6 else 7.8
        inset_expr = "(x: 4pt, y: 3.5pt)" if is_wide else "(x: 6pt, y: 4.2pt)"
        label_fr = "2.1fr" if col_count >= 6 else "2.5fr"
        col_widths = ", ".join([label_fr] + ["1fr"] * (col_count - 1))
        col_align = ", ".join(["left"] + ["right"] * (col_count - 1))

        lines_out.append(
            f"#table(columns: ({col_widths}), align: ({col_align}), inset: {inset_expr}, "
            f'stroke: (x: none, y: 0.35pt + rgb("{border_color}")),'
        )
        hdr_cells = ", ".join(
            f'table.cell(fill: rgb("{table_header_bg}"))[#text(size: {hdr_font_pt}pt, weight: "bold", fill: rgb("{table_header_text}"))[{escape_typst(c)}]]'
            for c in stmt.columns[:col_count]
        )
        lines_out.append(f"  table.header({hdr_cells}),")

        for r_idx, line in enumerate(stmt.lines):
            row_type = str(line.get("row_type") or "line_item")
            label = str(line.get("label") or "")
            vals = list(line.get("values") or [])
            while len(vals) < col_count - 1:
                vals.append("")
            vals = vals[: col_count - 1]

            if row_type == "section_header":
                lines_out.append(
                    f'  table.cell(colspan: {col_count}, fill: rgb("{table_stripe_bg}"))'
                    f'[#text(size: {tbl_font_pt}pt, weight: "bold", fill: rgb("{primary_color}"))[{escape_typst(label)}]],'
                )
                continue

            is_total = row_type == "total"
            is_subtotal = row_type == "subtotal"
            fill_expr = (
                f'fill: rgb("{table_stripe_bg}")'
                if (is_total or (r_idx % 2 == 1 and not is_subtotal))
                else "fill: none"
            )
            stroke_expr = (
                f', stroke: (top: 0.75pt + rgb("{primary_color}"), bottom: 1.5pt + rgb("{primary_color}"), x: none)'
                if is_total
                else f', stroke: (top: 0.6pt + rgb("{border_color}"), bottom: 0.6pt + rgb("{border_color}"), x: none)'
                if is_subtotal
                else ""
            )
            weight_expr = 'weight: "bold"' if (is_total or is_subtotal) else 'weight: "regular"'
            color_expr = f', fill: rgb("{primary_color}")' if is_total else ""
            lvl = int(line.get("indent_level") or 0)
            indent_prefix = f"#h({min(lvl, 4) * 8}pt)" if (lvl > 0 and not is_total and not is_subtotal) else ""

            row_cells = [
                f"table.cell({fill_expr}{stroke_expr})[{indent_prefix}#text(size: {tbl_font_pt}pt, {weight_expr}{color_expr})[{escape_typst(label)}]]"
            ]
            for val in vals:
                val_str = str(val)
                val_color = (
                    ', fill: rgb("#b91c1c")'
                    if (red_negatives and val_str.startswith("(") and val_str.endswith(")"))
                    else color_expr
                )
                row_cells.append(
                    f"table.cell({fill_expr}{stroke_expr})[#text(size: {tbl_font_pt}pt, {weight_expr}{val_color})[{escape_typst(val_str)}]]"
                )
            lines_out.append("  " + ", ".join(row_cells) + ",")

        lines_out.append(")")

    # Notes Library / Narrative Disclosures
    if notes:
        if statements and not is_tsr:
            lines_out.append("#pagebreak(weak: true)")
        elif statements and is_tsr:
            lines_out.append("#v(12pt)")
        section_banner = (
            "Shareholder Information & Commentary"
            if is_tsr
            else "Prospectus Disclosures & Fund Information"
            if document_type == "PROSPECTUS"
            else "Notes to Financial Statements"
        )
        lines_out.append(
            f'#block(sticky: true, breakable: false)[#text(size: 13pt, weight: "bold", fill: rgb("{primary_color}"))[{escape_typst(section_banner)}]'
            f' #v(2pt) #line(length: 100%, stroke: 1.2pt + rgb("{primary_color}"))]'
        )
        lines_out.append("#v(8pt)")

        for note in notes:
            resolved_body = resolve_monikers(note.body_template, monikers)
            lines_out.append(
                f'#block(sticky: true, breakable: false)[#text(size: 10pt, weight: "bold", fill: rgb("{primary_color}"))[{escape_typst(note.title)}]'
                f' #h(6pt) #text(size: 7.5pt, fill: rgb("{muted_color}"))[{escape_typst(note.category)}]]'
            )
            lines_out.append("#v(3pt)")
            for para in resolved_body.split("\n\n"):
                clean_p = para.strip()
                if clean_p:
                    lines_out.append(f"{escape_typst(clean_p)}\n")
            lines_out.append("#v(6pt)")

    return "\n".join(lines_out)


def compile_typst_to_svg_pages(typst_source: str) -> list[str]:
    result = typst.compile(typst_source.encode("utf-8"), format="svg")
    if isinstance(result, list):
        return [page.decode("utf-8") if isinstance(page, bytes) else str(page) for page in result]
    return [result.decode("utf-8") if isinstance(result, bytes) else str(result)]


def compile_typst_to_pdf(typst_source: str) -> bytes:
    result = typst.compile(typst_source.encode("utf-8"), format="pdf")
    if isinstance(result, bytes):
        return result
    raise RuntimeError("Unexpected non-bytes PDF output from Typst compiler")
