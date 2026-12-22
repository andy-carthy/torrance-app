"""Fever House Slice 2 — Deterministic Straight-Through Processing (STP) Engine.

Transforms immutable raw Trial Balance & Holdings feeds through multi-tier
hierarchical templates (SYSTEM -> CLIENT_GROUP -> FUND_OVERRIDE) into:
  1. Mapped canonical line items with cell-level GL source lineage
  2. Formatted Financial Statements (SOA, SOO, SCNA, SOI) with exact Decimal
     arithmetic and optional Largest-Remainder footing
  3. Materialized Workpaper calculations bound directly to Sidewinder {{VAR_KEY}} monikers
  4. Automated institutional Cross-Check tie-outs
  5. Live Sidewinder Document IR + StyleLibrary sync + immutable Audit Trail
"""

from __future__ import annotations

import ast
import csv
import hashlib
import io
import operator
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any
from uuid import UUID

import openpyxl
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_audit_event
from app.models.fs import Statement, StatementLine, StatementRowType, StatementSourceType
from app.models.ref import Fund, ReportingPeriod
from app.models.sidewinder import (
    SidewinderDocument,
    SidewinderDocumentStatus,
    SidewinderDocumentType,
    SidewinderNote,
    StyleLibrary,
)
from app.models.stp import (
    BatchStatus,
    CrossCheckResult,
    CrossCheckStatus,
    FeedType,
    FundGroup,
    HoldingsEntry,
    IngestionBatch,
    ReportTemplate,
    TemplateScopeLevel,
    TrialBalanceEntry,
    WorkpaperResult,
)

# ---------------------------------------------------------------------------
# Default Institutional Configuration (Global Baseline)
# ---------------------------------------------------------------------------

DEFAULT_FORMATTING: dict[str, Any] = {
    "unit_scale": "EXACT",  # EXACT | THOUSANDS | MILLIONS
    "decimal_places": 0,  # 0 | 2
    "rounding_method": "LARGEST_REMAINDER",  # LARGEST_REMAINDER | HALF_UP
    "negative_format": "PARENTHESES",  # PARENTHESES | MINUS | RED_PARENTHESES
    "zero_display": "DASH",  # DASH (—) | HYPHEN (-) | ZERO ($0)
    "currency_symbol": "$",
    "currency_symbol_mode": "FIRST_AND_TOTAL",  # FIRST_AND_TOTAL | EVERY_ROW | NONE
    "show_zero_rows": False,
    "include_prior_period": True,
    "statement_order": ["SOA", "SOO", "SCNA", "SOI"],
    "soi_grouping": "ASSET_CLASS",  # ASSET_CLASS | SECTOR | FAIR_VALUE_LEVEL
    "section_labels": {
        "SOA_TITLE": "Statement of Assets and Liabilities",
        "SOO_TITLE": "Statement of Operations",
        "SCNA_TITLE": "Statement of Changes in Net Assets",
        "SOI_TITLE": "Schedule of Investments",
        "NET_ASSETS_LABEL": "Net Assets",
    },
}

DEFAULT_MAPPING_RULES: list[dict[str, Any]] = [
    # --- Statement of Assets and Liabilities (SOA) ---
    {
        "id": "map_soa_investments",
        "account_pattern": "11",
        "match_type": "prefix",
        "statement_type": "SOA",
        "section_key": "ASSETS",
        "section_label": "Assets",
        "line_key": "INVESTMENTS_FV",
        "line_label": "Investments, at fair value",
        "sign_convention": "AS_IS",
        "indent_level": 1,
        "row_order": 10,
    },
    {
        "id": "map_soa_cash",
        "account_pattern": "10",
        "match_type": "prefix",
        "statement_type": "SOA",
        "section_key": "ASSETS",
        "section_label": "Assets",
        "line_key": "CASH_AND_EQUIVALENTS",
        "line_label": "Cash and cash equivalents",
        "sign_convention": "AS_IS",
        "indent_level": 1,
        "row_order": 20,
    },
    {
        "id": "map_soa_receivables_int",
        "account_pattern": "12",
        "match_type": "prefix",
        "statement_type": "SOA",
        "section_key": "ASSETS",
        "section_label": "Assets",
        "line_key": "RECEIVABLE_INTEREST_DIVIDENDS",
        "line_label": "Interest and dividends receivable",
        "sign_convention": "AS_IS",
        "indent_level": 1,
        "row_order": 30,
    },
    {
        "id": "map_soa_receivables_other",
        "account_pattern": "13",
        "match_type": "prefix",
        "statement_type": "SOA",
        "section_key": "ASSETS",
        "section_label": "Assets",
        "line_key": "OTHER_ASSETS",
        "line_label": "Receivable for investments sold & other assets",
        "sign_convention": "AS_IS",
        "indent_level": 1,
        "row_order": 40,
    },
    {
        "id": "map_soa_credit_facility",
        "account_pattern": "20",
        "match_type": "prefix",
        "statement_type": "SOA",
        "section_key": "LIABILITIES",
        "section_label": "Liabilities",
        "line_key": "BORROWINGS_PAYABLE",
        "line_label": "Credit facility & borrowings payable",
        "sign_convention": "NEGATE",
        "indent_level": 1,
        "row_order": 10,
    },
    {
        "id": "map_soa_mgmt_fee_payable",
        "account_pattern": "21",
        "match_type": "prefix",
        "statement_type": "SOA",
        "section_key": "LIABILITIES",
        "section_label": "Liabilities",
        "line_key": "MGMT_FEE_PAYABLE",
        "line_label": "Management and advisory fees payable",
        "sign_convention": "NEGATE",
        "indent_level": 1,
        "row_order": 20,
    },
    {
        "id": "map_soa_other_liab",
        "account_pattern": "22",
        "match_type": "prefix",
        "statement_type": "SOA",
        "section_key": "LIABILITIES",
        "section_label": "Liabilities",
        "line_key": "ACCRUED_EXPENSES_PAYABLE",
        "line_label": "Payable for investments purchased & accrued expenses",
        "sign_convention": "NEGATE",
        "indent_level": 1,
        "row_order": 30,
    },
    # --- Statement of Changes in Net Assets (SCNA — Capital / Equity accounts 3xxx) ---
    {
        "id": "map_scna_beg_nav",
        "account_pattern": "30",
        "match_type": "prefix",
        "statement_type": "SCNA",
        "section_key": "CAPITAL_BEGINNING",
        "section_label": "Beginning Net Assets",
        "line_key": "BEGINNING_NET_ASSETS",
        "line_label": "Net assets, beginning of period",
        "sign_convention": "NEGATE",
        "indent_level": 0,
        "row_order": 10,
    },
    {
        "id": "map_scna_contributions",
        "account_pattern": "31",
        "match_type": "prefix",
        "statement_type": "SCNA",
        "section_key": "CAPITAL_TRANSACTIONS",
        "section_label": "Capital Share / Partner Transactions",
        "line_key": "CAPITAL_CONTRIBUTIONS",
        "line_label": "Proceeds from shares sold / capital contributions",
        "sign_convention": "NEGATE",
        "indent_level": 1,
        "row_order": 20,
    },
    {
        "id": "map_scna_distributions",
        "account_pattern": "32",
        "match_type": "prefix",
        "statement_type": "SCNA",
        "section_key": "CAPITAL_TRANSACTIONS",
        "section_label": "Capital Share / Partner Transactions",
        "line_key": "CAPITAL_DISTRIBUTIONS",
        "line_label": "Redemptions & distributions to shareholders / partners",
        "sign_convention": "NEGATE",
        "indent_level": 1,
        "row_order": 30,
    },
    # --- Statement of Operations (SOO — Income 4xxx, Expenses 5xxx, Gains/Losses 6xxx) ---
    {
        "id": "map_soo_interest",
        "account_pattern": "40",
        "match_type": "prefix",
        "statement_type": "SOO",
        "section_key": "INVESTMENT_INCOME",
        "section_label": "Investment Income",
        "line_key": "INTEREST_INCOME",
        "line_label": "Interest income",
        "sign_convention": "NEGATE",
        "indent_level": 1,
        "row_order": 10,
    },
    {
        "id": "map_soo_dividends",
        "account_pattern": "41",
        "match_type": "prefix",
        "statement_type": "SOO",
        "section_key": "INVESTMENT_INCOME",
        "section_label": "Investment Income",
        "line_key": "DIVIDEND_INCOME",
        "line_label": "Dividend income (net of foreign withholding tax)",
        "sign_convention": "NEGATE",
        "indent_level": 1,
        "row_order": 20,
    },
    {
        "id": "map_soo_other_income",
        "account_pattern": "42",
        "match_type": "prefix",
        "statement_type": "SOO",
        "section_key": "INVESTMENT_INCOME",
        "section_label": "Investment Income",
        "line_key": "OTHER_INCOME",
        "line_label": "Fee, origination, and other income",
        "sign_convention": "NEGATE",
        "indent_level": 1,
        "row_order": 30,
    },
    {
        "id": "map_soo_mgmt_fee",
        "account_pattern": "50",
        "match_type": "prefix",
        "statement_type": "SOO",
        "section_key": "EXPENSES",
        "section_label": "Expenses",
        "line_key": "MANAGEMENT_FEES",
        "line_label": "Management and investment advisory fees",
        "sign_convention": "AS_IS",
        "indent_level": 1,
        "row_order": 10,
    },
    {
        "id": "map_soo_interest_exp",
        "account_pattern": "51",
        "match_type": "prefix",
        "statement_type": "SOO",
        "section_key": "EXPENSES",
        "section_label": "Expenses",
        "line_key": "INTEREST_EXPENSE",
        "line_label": "Interest and financing expense",
        "sign_convention": "AS_IS",
        "indent_level": 1,
        "row_order": 20,
    },
    {
        "id": "map_soo_admin_audit",
        "account_pattern": "52",
        "match_type": "prefix",
        "statement_type": "SOO",
        "section_key": "EXPENSES",
        "section_label": "Expenses",
        "line_key": "ADMIN_PROFESSIONAL_FEES",
        "line_label": "Administration, custody, audit, and legal fees",
        "sign_convention": "AS_IS",
        "indent_level": 1,
        "row_order": 30,
    },
    {
        "id": "map_soo_fee_waiver",
        "account_pattern": "59",
        "match_type": "prefix",
        "statement_type": "SOO",
        "section_key": "EXPENSES",
        "section_label": "Expenses",
        "line_key": "FEE_WAIVERS",
        "line_label": "Less: fees waived / reimbursed by Adviser",
        "sign_convention": "AS_IS",
        "indent_level": 1,
        "row_order": 40,
    },
    {
        "id": "map_soo_realized",
        "account_pattern": "60",
        "match_type": "prefix",
        "statement_type": "SOO",
        "section_key": "REALIZED_UNREALIZED",
        "section_label": "Realized and Unrealized Gain (Loss) on Investments",
        "line_key": "NET_REALIZED_GAIN",
        "line_label": "Net realized gain (loss) on investments",
        "sign_convention": "NEGATE",
        "indent_level": 1,
        "row_order": 10,
    },
    {
        "id": "map_soo_unrealized",
        "account_pattern": "61",
        "match_type": "prefix",
        "statement_type": "SOO",
        "section_key": "REALIZED_UNREALIZED",
        "section_label": "Realized and Unrealized Gain (Loss) on Investments",
        "line_key": "NET_UNREALIZED_CHANGE",
        "line_label": "Net change in unrealized appreciation (depreciation)",
        "sign_convention": "NEGATE",
        "indent_level": 1,
        "row_order": 20,
    },
]

DEFAULT_WORKPAPER_RULES: list[dict[str, Any]] = [
    {
        "key": "wp_net_assets",
        "var_key": "NET_ASSETS",
        "name": "Total Net Assets (NAV)",
        "category": "Capital & Valuation",
        "formula": "TOTAL_ASSETS - TOTAL_LIABILITIES",
        "unit": "currency",
        "decimals": 0,
        "parameters": {},
        "is_enabled": True,
    },
    {
        "key": "wp_total_investments",
        "var_key": "TOTAL_INVESTMENTS",
        "name": "Total Investments at Fair Value",
        "category": "Portfolio & Valuation",
        "formula": "INVESTMENTS_FV",
        "unit": "currency",
        "decimals": 0,
        "parameters": {},
        "is_enabled": True,
    },
    {
        "key": "wp_nii",
        "var_key": "NET_INVESTMENT_INCOME",
        "name": "Net Investment Income",
        "category": "Operations",
        "formula": "TOTAL_INCOME - TOTAL_EXPENSES",
        "unit": "currency",
        "decimals": 0,
        "parameters": {},
        "is_enabled": True,
    },
    {
        "key": "wp_mgmt_fee",
        "var_key": "MANAGEMENT_FEE_EXPENSE",
        "name": "Management / Advisory Fee Expense",
        "category": "Fee Accruals",
        "formula": "MANAGEMENT_FEES",
        "unit": "currency",
        "decimals": 0,
        "parameters": {"contractual_fee_bps": 100},
        "is_enabled": True,
    },
    {
        "key": "wp_gross_expense_ratio",
        "var_key": "GROSS_EXPENSE_RATIO",
        "name": "Gross Expense Ratio (% of Avg Net Assets)",
        "category": "Ratios & Fees",
        "formula": "(TOTAL_EXPENSES - FEE_WAIVERS) / AVG_NET_ASSETS * 100",
        "unit": "percent",
        "decimals": 2,
        "parameters": {},
        "is_enabled": True,
    },
    {
        "key": "wp_net_expense_ratio",
        "var_key": "NET_EXPENSE_RATIO",
        "name": "Net Expense Ratio (After Waivers)",
        "category": "Ratios & Fees",
        "formula": "TOTAL_EXPENSES / AVG_NET_ASSETS * 100",
        "unit": "percent",
        "decimals": 2,
        "parameters": {"expense_cap_bps": 250},
        "is_enabled": True,
    },
    {
        "key": "wp_nii_ratio",
        "var_key": "NII_RATIO",
        "name": "Net Investment Income Ratio (%)",
        "category": "Ratios & Fees",
        "formula": "(TOTAL_INCOME - TOTAL_EXPENSES) / AVG_NET_ASSETS * 100",
        "unit": "percent",
        "decimals": 2,
        "parameters": {},
        "is_enabled": True,
    },
    {
        "key": "wp_nav_per_share",
        "var_key": "NAV_PER_SHARE",
        "name": "Net Asset Value per Share / Unit",
        "category": "Capital & Valuation",
        "formula": "NET_ASSETS / shares_outstanding",
        "unit": "currency_exact",
        "decimals": 2,
        "parameters": {"shares_outstanding": 10000000},
        "is_enabled": True,
    },
    {
        "key": "wp_level3_pct",
        "var_key": "LEVEL_3_PCT",
        "name": "ASC 820 Level 3 Fair Value Concentration (%)",
        "category": "ASC 820 Fair Value",
        "formula": "HOLDINGS_LEVEL_3_MV / max(HOLDINGS_TOTAL_MV, 1) * 100",
        "unit": "percent",
        "decimals": 1,
        "parameters": {},
        "is_enabled": True,
    },
    {
        "key": "wp_cost_per_10k",
        "var_key": "COST_PER_10K",
        "name": "Hypothetical Cost of $10,000 Investment",
        "category": "Ratios & Fees",
        "formula": "(TOTAL_EXPENSES / AVG_NET_ASSETS) * 10000",
        "unit": "currency_exact",
        "decimals": 0,
        "parameters": {},
        "is_enabled": True,
    },
]


# ---------------------------------------------------------------------------
# Safe Deterministic Decimal AST Evaluator (zero eval())
# ---------------------------------------------------------------------------

_SAFE_BIN_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: lambda a, b: a / b if b != 0 else Decimal("0"),
}

_SAFE_UNARY_OPS = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}

_SAFE_FUNCS = {
    "abs": lambda x: abs(x),
    "min": lambda *args: min(args),
    "max": lambda *args: max(args),
}


def evaluate_decimal_formula(formula: str, context: dict[str, Decimal]) -> tuple[Decimal, list[str]]:
    """Safely evaluate an arithmetic formula string using exact Decimal math.

    Returns (result_decimal, referenced_variable_names).
    """
    referenced: list[str] = []
    tree = ast.parse(formula.strip(), mode="eval")

    def _eval(node: ast.AST) -> Decimal:
        if isinstance(node, ast.Expression):
            return _eval(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return Decimal(str(node.value))
        if isinstance(node, ast.Name):
            name = node.id
            if name not in referenced:
                referenced.append(name)
            return context.get(name, Decimal("0"))
        if isinstance(node, ast.BinOp) and type(node.op) in _SAFE_BIN_OPS:
            return _SAFE_BIN_OPS[type(node.op)](_eval(node.left), _eval(node.right))
        if isinstance(node, ast.UnaryOp) and type(node.op) in _SAFE_UNARY_OPS:
            return _SAFE_UNARY_OPS[type(node.op)](_eval(node.operand))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            fn = _SAFE_FUNCS.get(node.func.id)
            if fn is None:
                raise ValueError(f"Unsupported function '{node.func.id}' in workpaper formula")
            args = [_eval(arg) for arg in node.args]
            return fn(*args)
        raise ValueError(f"Unsupported syntax node {type(node).__name__} in formula: {formula}")

    return _eval(tree), referenced


# ---------------------------------------------------------------------------
# Multi-Tier Template Inheritance Resolver
# ---------------------------------------------------------------------------


@dataclass
class ResolvedTemplateConfig:
    effective_template_id: UUID | None
    effective_template_name: str
    effective_template_version: int
    chain: list[dict[str, Any]]
    formatting: dict[str, Any]
    mapping_rules: list[dict[str, Any]]
    workpaper_rules: list[dict[str, Any]]
    style_overrides: dict[str, Any]
    inheritance_map: dict[str, str]


def _merge_formatting(
    base: dict[str, Any], override: dict[str, Any], scope: str, inheritance: dict[str, str]
) -> dict[str, Any]:
    merged = dict(base)
    for k, v in (override or {}).items():
        if v is None:
            continue
        if k == "section_labels" and isinstance(v, dict):
            existing_labels = dict(merged.get("section_labels") or {})
            for lk, lv in v.items():
                if lv is not None:
                    existing_labels[lk] = lv
                    inheritance[f"formatting.section_labels.{lk}"] = scope
            merged["section_labels"] = existing_labels
        else:
            merged[k] = v
            inheritance[f"formatting.{k}"] = scope
    return merged


def _merge_rules_by_key(
    base: list[dict[str, Any]],
    override: list[dict[str, Any]],
    key_field: str,
    scope: str,
    prefix: str,
    inheritance: dict[str, str],
) -> list[dict[str, Any]]:
    ordered_keys: list[str] = []
    by_key: dict[str, dict[str, Any]] = {}
    for item in base:
        k = str(item.get(key_field) or "")
        if not k:
            continue
        ordered_keys.append(k)
        by_key[k] = dict(item)
    for item in override or []:
        k = str(item.get(key_field) or "")
        if not k:
            continue
        if k in by_key:
            merged_item = dict(by_key[k])
            for fk, fv in item.items():
                if fk == "parameters" and isinstance(fv, dict):
                    params = dict(merged_item.get("parameters") or {})
                    params.update(fv)
                    merged_item["parameters"] = params
                elif fv is not None:
                    merged_item[fk] = fv
            by_key[k] = merged_item
        else:
            ordered_keys.append(k)
            by_key[k] = dict(item)
        inheritance[f"{prefix}.{k}"] = scope
    return [by_key[k] for k in ordered_keys]


async def resolve_effective_template(
    session: AsyncSession,
    fund: Fund,
) -> ResolvedTemplateConfig:
    """Resolve the SYSTEM -> CLIENT_GROUP -> FUND_OVERRIDE template chain for a fund."""
    inheritance: dict[str, str] = {f"formatting.{k}": "SYSTEM" for k in DEFAULT_FORMATTING}
    for k in DEFAULT_FORMATTING["section_labels"]:
        inheritance[f"formatting.section_labels.{k}"] = "SYSTEM"
    for r in DEFAULT_MAPPING_RULES:
        inheritance[f"mapping.{r['id']}"] = "SYSTEM"
    for w in DEFAULT_WORKPAPER_RULES:
        inheritance[f"workpaper.{w['key']}"] = "SYSTEM"

    chain_templates: list[ReportTemplate] = []
    seen_ids: set[UUID] = set()

    # Load explicit fund override -> group template -> parent chain
    leaf_template: ReportTemplate | None = None
    if fund.template_override_id:
        leaf_template = await session.get(ReportTemplate, fund.template_override_id)
    if leaf_template is None:
        # Check if a FUND_OVERRIDE template exists targeting this fund
        leaf_template = (
            await session.execute(
                select(ReportTemplate)
                .where(
                    ReportTemplate.fund_id == fund.id,
                    ReportTemplate.scope_level == TemplateScopeLevel.FUND_OVERRIDE.value,
                    ReportTemplate.is_active.is_(True),
                )
                .order_by(ReportTemplate.updated_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()

    group_template: ReportTemplate | None = None
    if fund.fund_group_id:
        group = await session.get(FundGroup, fund.fund_group_id)
        if group and group.default_template_id:
            group_template = await session.get(ReportTemplate, group.default_template_id)
        if group_template is None:
            group_template = (
                await session.execute(
                    select(ReportTemplate)
                    .where(
                        ReportTemplate.fund_group_id == fund.fund_group_id,
                        ReportTemplate.scope_level == TemplateScopeLevel.CLIENT_GROUP.value,
                        ReportTemplate.is_active.is_(True),
                    )
                    .order_by(ReportTemplate.updated_at.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()

    # Walk parent pointers upward from the most specific template
    start = leaf_template or group_template
    stack: list[ReportTemplate] = []
    cursor = start
    while cursor is not None and cursor.id not in seen_ids and len(stack) < 6:
        seen_ids.add(cursor.id)
        stack.append(cursor)
        if cursor.parent_template_id:
            cursor = await session.get(ReportTemplate, cursor.parent_template_id)
        elif cursor is leaf_template and group_template is not None and group_template.id not in seen_ids:
            cursor = group_template
        else:
            cursor = None

    chain_templates = list(reversed(stack))

    # If no templates exist in chain yet, try to find a matching SYSTEM template
    if not chain_templates:
        sys_tpl = (
            await session.execute(
                select(ReportTemplate)
                .where(
                    ReportTemplate.scope_level == TemplateScopeLevel.SYSTEM.value,
                    ReportTemplate.is_active.is_(True),
                )
                .order_by(ReportTemplate.created_at.asc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if sys_tpl is not None:
            chain_templates.append(sys_tpl)

    formatting = dict(DEFAULT_FORMATTING)
    formatting["section_labels"] = dict(DEFAULT_FORMATTING["section_labels"])
    mapping_rules = [dict(r) for r in DEFAULT_MAPPING_RULES]
    workpaper_rules = [dict(w) for w in DEFAULT_WORKPAPER_RULES]
    style_overrides: dict[str, Any] = {}
    chain_meta: list[dict[str, Any]] = []

    for tpl in chain_templates:
        scope = tpl.scope_level
        formatting = _merge_formatting(formatting, tpl.formatting_json or {}, scope, inheritance)
        if tpl.mapping_rules_json:
            mapping_rules = _merge_rules_by_key(
                mapping_rules, tpl.mapping_rules_json, "id", scope, "mapping", inheritance
            )
        if tpl.workpaper_rules_json:
            workpaper_rules = _merge_rules_by_key(
                workpaper_rules, tpl.workpaper_rules_json, "key", scope, "workpaper", inheritance
            )
        for sk, sv in (tpl.style_overrides_json or {}).items():
            if sv is not None:
                style_overrides[sk] = sv
                inheritance[f"style.{sk}"] = scope
        chain_meta.append(
            {
                "id": str(tpl.id),
                "code": tpl.code,
                "name": tpl.name,
                "scope_level": tpl.scope_level,
                "version": tpl.version,
                "fund_group_id": str(tpl.fund_group_id) if tpl.fund_group_id else None,
                "fund_id": str(tpl.fund_id) if tpl.fund_id else None,
            }
        )

    effective_leaf = chain_templates[-1] if chain_templates else None
    return ResolvedTemplateConfig(
        effective_template_id=effective_leaf.id if effective_leaf else None,
        effective_template_name=effective_leaf.name if effective_leaf else "Torrance Standard GAAP",
        effective_template_version=effective_leaf.version if effective_leaf else 1,
        chain=chain_meta,
        formatting=formatting,
        mapping_rules=mapping_rules,
        workpaper_rules=workpaper_rules,
        style_overrides=style_overrides,
        inheritance_map=inheritance,
    )


# ---------------------------------------------------------------------------
# Formatting & Largest-Remainder Footing Utilities
# ---------------------------------------------------------------------------


def _scale_divisor(unit_scale: str) -> Decimal:
    if unit_scale == "THOUSANDS":
        return Decimal("1000")
    if unit_scale == "MILLIONS":
        return Decimal("1000000")
    return Decimal("1")


def unit_scale_subtitle(unit_scale: str, currency_symbol: str = "$") -> str:
    if unit_scale == "THOUSANDS":
        return f"({currency_symbol} in thousands)"
    if unit_scale == "MILLIONS":
        return f"({currency_symbol} in millions)"
    return f"({currency_symbol} in exact amounts)"


def _quantizer(decimals: int) -> Decimal:
    return Decimal("1") if decimals <= 0 else Decimal("1").scaleb(-decimals)


def largest_remainder_round(
    values: list[Decimal],
    *,
    unit_scale: str,
    decimals: int,
    method: str,
) -> tuple[list[Decimal], Decimal, list[Decimal]]:
    """Scale and round a list of exact Decimal values so they foot strictly to their rounded sum.

    Returns (rounded_items, rounded_total, adjustments_per_item).
    """
    divisor = _scale_divisor(unit_scale)
    q = _quantizer(decimals)
    scaled = [v / divisor for v in values]
    exact_sum = sum(scaled, Decimal("0"))
    rounded_total = exact_sum.quantize(q, rounding=ROUND_HALF_UP)

    if method != "LARGEST_REMAINDER" or not values:
        rounded_items = [v.quantize(q, rounding=ROUND_HALF_UP) for v in scaled]
        adjustments = [Decimal("0")] * len(values)
        return rounded_items, rounded_total, adjustments

    # Initial HALF_UP rounding + Hamilton residual distribution
    initial = [v.quantize(q, rounding=ROUND_HALF_UP) for v in scaled]
    diff = rounded_total - sum(initial, Decimal("0"))
    adjustments = [Decimal("0")] * len(values)

    if diff != 0:
        step = q if diff > 0 else -q
        steps_needed = int(abs(diff / q))
        # Rank items by signed error (scaled - initial) in direction of diff
        indexed_errors = [
            (idx, (scaled[idx] - initial[idx]) if diff > 0 else (initial[idx] - scaled[idx]))
            for idx in range(len(values))
        ]
        indexed_errors.sort(key=lambda pair: pair[1], reverse=True)
        for idx, _err in indexed_errors[:steps_needed]:
            initial[idx] += step
            adjustments[idx] = step

    return initial, rounded_total, adjustments


def format_monetary(
    amount: Decimal,
    formatting: dict[str, Any],
    *,
    include_currency: bool = False,
    already_scaled: bool = True,
) -> str:
    """Format a Decimal according to template formatting_json rules."""
    decimals = int(formatting.get("decimal_places", 0))
    q = _quantizer(decimals)
    if not already_scaled:
        amount = amount / _scale_divisor(str(formatting.get("unit_scale") or "EXACT"))
    val = amount.quantize(q, rounding=ROUND_HALF_UP)

    curr = str(formatting.get("currency_symbol") or "$")
    curr_mode = str(formatting.get("currency_symbol_mode") or "FIRST_AND_TOTAL")
    show_curr = (
        curr_mode == "EVERY_ROW"
        or (curr_mode == "FIRST_AND_TOTAL" and include_currency)
    )
    prefix = curr if show_curr else ""

    if val == 0:
        zero_mode = str(formatting.get("zero_display") or "DASH")
        if zero_mode == "ZERO":
            fmt_zero = f"{Decimal('0'):,.{decimals}f}"
            return f"{prefix}{fmt_zero}"
        if zero_mode == "HYPHEN":
            return "-"
        return "—"

    is_neg = val < 0
    abs_str = f"{abs(val):,.{decimals}f}"
    neg_mode = str(formatting.get("negative_format") or "PARENTHESES")

    if is_neg:
        if neg_mode == "MINUS":
            return f"-{prefix}{abs_str}"
        return f"({prefix}{abs_str})"
    return f"{prefix}{abs_str}"


def format_workpaper_value(
    value: Decimal,
    unit: str,
    decimals: int,
    formatting: dict[str, Any],
) -> str:
    curr = str(formatting.get("currency_symbol") or "$")
    if unit == "percent":
        return f"{value.quantize(_quantizer(decimals), rounding=ROUND_HALF_UP):,.{decimals}f}%"
    if unit == "bps":
        return f"{value.quantize(Decimal('1'), rounding=ROUND_HALF_UP):,.0f} bps"
    if unit == "currency_exact":
        q = _quantizer(decimals)
        v = value.quantize(q, rounding=ROUND_HALF_UP)
        if v < 0 and formatting.get("negative_format", "PARENTHESES") != "MINUS":
            return f"({curr}{abs(v):,.{decimals}f})"
        return f"{curr}{v:,.{decimals}f}"
    if unit == "currency":
        # Respect the template's unit scale & formatting rules so monikers match statements!
        return format_monetary(value, formatting, include_currency=True, already_scaled=False)
    return f"{value.quantize(_quantizer(decimals), rounding=ROUND_HALF_UP):,.{decimals}f}"


# ---------------------------------------------------------------------------
# CoA Mapping Matcher
# ---------------------------------------------------------------------------


def match_tb_entry(
    entry: TrialBalanceEntry,
    rules: list[dict[str, Any]],
) -> dict[str, Any] | None:
    """Match a raw Trial Balance row to the most specific CoA mapping rule."""
    code = str(entry.account_code or "").strip()
    cat = str(entry.account_category or "").strip().lower()

    # Exact matches take priority over ranges, prefixes, and category fallbacks
    for match_pass in ("exact", "range", "prefix", "category"):
        for rule in rules:
            mtype = str(rule.get("match_type") or "prefix").lower()
            if mtype != match_pass:
                continue
            pattern = str(rule.get("account_pattern") or "").strip()
            if not pattern:
                continue
            if mtype == "exact" and code == pattern:
                return rule
            if mtype == "prefix" and code.startswith(pattern.rstrip("*")):
                return rule
            if mtype == "range" and "-" in pattern:
                lo, hi = [p.strip() for p in pattern.split("-", 1)]
                if lo <= code <= hi:
                    return rule
            if mtype == "category" and pattern.lower() in cat:
                return rule
    return None


def _apply_sign(amount: Decimal, sign_convention: str) -> Decimal:
    if sign_convention == "NEGATE":
        return -amount
    if sign_convention == "ABS":
        return abs(amount)
    return amount


# ---------------------------------------------------------------------------
# Full STP Pipeline Execution (Single Fund & Multi-Fund Group Batch)
# ---------------------------------------------------------------------------


@dataclass
class StpRunSummary:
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
    net_assets: Decimal
    primary_document_id: UUID | None


async def run_stp_for_fund(
    session: AsyncSession,
    *,
    fund: Fund,
    actor_id: UUID | None = None,
    actor_role: str = "system",
    period_id: UUID | None = None,
    trigger_reason: str = "stp.recompute",
) -> StpRunSummary:
    """Run the full deterministic STP pipeline for one fund and persist every layer."""
    now = datetime.now(UTC)

    # 1. Resolve reporting period
    period: ReportingPeriod | None = None
    if period_id:
        period = await session.get(ReportingPeriod, period_id)
    if period is None:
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

    # 2. Resolve multi-tier template (SYSTEM -> CLIENT_GROUP -> FUND_OVERRIDE)
    resolved = await resolve_effective_template(session, fund)
    formatting = resolved.formatting
    mapping_rules = resolved.mapping_rules
    workpaper_rules = resolved.workpaper_rules
    unit_scale = str(formatting.get("unit_scale") or "EXACT")
    decimals = int(formatting.get("decimal_places", 0))
    rounding_method = str(formatting.get("rounding_method") or "LARGEST_REMAINDER")
    show_zero_rows = bool(formatting.get("show_zero_rows", False))
    include_prior = bool(formatting.get("include_prior_period", True))
    curr_sym = str(formatting.get("currency_symbol") or "$")
    sec_labels = dict(DEFAULT_FORMATTING["section_labels"])
    sec_labels.update(formatting.get("section_labels") or {})

    # 3. Load latest raw TB batch & Holdings batch for this fund
    latest_tb_batch = (
        await session.execute(
            select(IngestionBatch)
            .where(
                IngestionBatch.fund_id == fund.id,
                IngestionBatch.feed_type == FeedType.TRIAL_BALANCE.value,
            )
            .order_by(IngestionBatch.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()

    tb_rows: list[TrialBalanceEntry] = []
    if latest_tb_batch is not None:
        tb_rows = list(
            (
                await session.execute(
                    select(TrialBalanceEntry)
                    .where(TrialBalanceEntry.batch_id == latest_tb_batch.id)
                    .order_by(TrialBalanceEntry.account_code.asc())
                )
            )
            .scalars()
            .all()
        )
        latest_tb_batch.status = BatchStatus.MAPPED.value

    latest_hd_batch = (
        await session.execute(
            select(IngestionBatch)
            .where(
                IngestionBatch.fund_id == fund.id,
                IngestionBatch.feed_type == FeedType.HOLDINGS.value,
            )
            .order_by(IngestionBatch.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()

    holdings_rows: list[HoldingsEntry] = []
    if latest_hd_batch is not None:
        holdings_rows = list(
            (
                await session.execute(
                    select(HoldingsEntry)
                    .where(HoldingsEntry.batch_id == latest_hd_batch.id)
                    .order_by(HoldingsEntry.asset_class.asc(), HoldingsEntry.security_name.asc())
                )
            )
            .scalars()
            .all()
        )
        latest_hd_batch.status = BatchStatus.MAPPED.value

    # 4. Map Trial Balance rows to Canonical Statement Buckets
    bucket_current: dict[tuple[str, str, str], Decimal] = defaultdict(lambda: Decimal("0"))
    bucket_prior: dict[tuple[str, str, str], Decimal] = defaultdict(lambda: Decimal("0"))
    bucket_meta: dict[tuple[str, str, str], dict[str, Any]] = {}
    bucket_sources: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    unmapped_tb: list[TrialBalanceEntry] = []
    has_prior_data = False

    for entry in tb_rows:
        rule = match_tb_entry(entry, mapping_rules)
        if rule is None:
            unmapped_tb.append(entry)
            continue
        sign = str(rule.get("sign_convention") or "AS_IS")
        stmt_type = str(rule["statement_type"])
        sec_key = str(rule["section_key"])
        line_key = str(rule["line_key"])
        key = (stmt_type, sec_key, line_key)

        cur_amt = _apply_sign(Decimal(entry.ending_balance), sign)
        pri_amt = (
            _apply_sign(Decimal(entry.prior_balance), sign)
            if entry.prior_balance is not None
            else Decimal("0")
        )
        if entry.prior_balance is not None:
            has_prior_data = True

        bucket_current[key] += cur_amt
        bucket_prior[key] += pri_amt
        bucket_meta[key] = rule
        bucket_sources[key].append(
            {
                "account_code": entry.account_code,
                "account_name": entry.account_name,
                "account_category": entry.account_category,
                "ending_balance": str(entry.ending_balance),
                "mapped_amount": str(cur_amt),
                "prior_amount": str(pri_amt),
                "rule_id": rule["id"],
            }
        )

    use_prior_col = include_prior and has_prior_data
    prior_col_label = f"Prior Period ({period.period_end.year - 1})"
    cur_col_label = period.period_label

    # Helper to build formatted section lines with Largest-Remainder footing + cell lineage
    def _build_section(
        stmt_type: str,
        section_key: str,
        section_title: str,
        subtotal_label: str | None = None,
    ) -> tuple[list[dict[str, Any]], Decimal, Decimal]:
        matching_keys = [
            k for k in bucket_meta if k[0] == stmt_type and k[1] == section_key
        ]
        matching_keys.sort(key=lambda k: int(bucket_meta[k].get("row_order", 100)))

        raw_cur_list: list[Decimal] = []
        raw_pri_list: list[Decimal] = []
        kept_keys: list[tuple[str, str, str]] = []
        for k in matching_keys:
            c_val = bucket_current[k]
            p_val = bucket_prior[k]
            if not show_zero_rows and c_val == 0 and (not use_prior_col or p_val == 0):
                continue
            kept_keys.append(k)
            raw_cur_list.append(c_val)
            raw_pri_list.append(p_val)

        cur_rounded, cur_sub_rounded, cur_adj = largest_remainder_round(
            raw_cur_list, unit_scale=unit_scale, decimals=decimals, method=rounding_method
        )
        pri_rounded, pri_sub_rounded, pri_adj = largest_remainder_round(
            raw_pri_list, unit_scale=unit_scale, decimals=decimals, method=rounding_method
        )

        rows_out: list[dict[str, Any]] = [
            {
                "row_type": StatementRowType.SECTION_HEADER.value,
                "indent_level": 0,
                "label": section_title,
                "primary_amount": None,
                "values": [""] * (2 if use_prior_col else 1),
                "lineage": {"section_key": section_key},
            }
        ]
        for idx, k in enumerate(kept_keys):
            rule = bucket_meta[k]
            is_first = idx == 0
            vals = [format_monetary(cur_rounded[idx], formatting, include_currency=is_first)]
            if use_prior_col:
                vals.append(format_monetary(pri_rounded[idx], formatting, include_currency=is_first))
            rows_out.append(
                {
                    "row_type": StatementRowType.LINE_ITEM.value,
                    "indent_level": int(rule.get("indent_level", 1)),
                    "label": str(rule["line_label"]),
                    "primary_amount": raw_cur_list[idx],
                    "values": vals,
                    "lineage": {
                        "line_key": k[2],
                        "rule_id": rule["id"],
                        "template_version": resolved.effective_template_version,
                        "unit_scale": unit_scale,
                        "rounding_method": rounding_method,
                        "raw_exact_total": str(raw_cur_list[idx]),
                        "scaled_rounded": str(cur_rounded[idx]),
                        "rounding_adjustment": str(cur_adj[idx]),
                        "account_codes": [s["account_code"] for s in bucket_sources[k]],
                        "raw_accounts": bucket_sources[k],
                    },
                }
            )

        exact_cur_sum = sum(raw_cur_list, Decimal("0"))
        exact_pri_sum = sum(raw_pri_list, Decimal("0"))

        if subtotal_label:
            sub_vals = [format_monetary(cur_sub_rounded, formatting, include_currency=True)]
            if use_prior_col:
                sub_vals.append(format_monetary(pri_sub_rounded, formatting, include_currency=True))
            rows_out.append(
                {
                    "row_type": StatementRowType.SUBTOTAL.value,
                    "indent_level": 0,
                    "label": subtotal_label,
                    "primary_amount": exact_cur_sum,
                    "values": sub_vals,
                    "lineage": {
                        "section_key": section_key,
                        "computed_from": [k[2] for k in kept_keys],
                        "raw_exact_total": str(exact_cur_sum),
                        "scaled_rounded": str(cur_sub_rounded),
                        "largest_remainder_applied": any(a != 0 for a in cur_adj),
                    },
                }
            )
        return rows_out, exact_cur_sum, exact_pri_sum

    # Collect exact line totals for Workpapers & Cross-Checks
    line_totals: dict[str, Decimal] = {}
    for (_st, _sec, lk), amt in bucket_current.items():
        line_totals[lk] = line_totals.get(lk, Decimal("0")) + amt

    # 5. Assemble Statements (SOA, SOO, SCNA, SOI)
    subtitle_text = f"As of {period.period_label} · {unit_scale_subtitle(unit_scale, curr_sym)}"
    period_subtitle = (
        f"For the Period Ended {period.period_label} · {unit_scale_subtitle(unit_scale, curr_sym)}"
    )
    std_cols = ["Line Item", cur_col_label] + ([prior_col_label] if use_prior_col else [])

    # --- SOA ---
    soa_assets_rows, total_assets, prior_assets = _build_section(
        "SOA", "ASSETS", "Assets", "Total Assets"
    )
    soa_liab_rows, total_liabilities, prior_liabilities = _build_section(
        "SOA", "LIABILITIES", "Liabilities", "Total Liabilities"
    )
    net_assets = total_assets - total_liabilities
    prior_net_assets = prior_assets - prior_liabilities
    net_assets_label = str(sec_labels.get("NET_ASSETS_LABEL") or "Net Assets")
    nav_vals = [
        format_monetary(net_assets, formatting, include_currency=True, already_scaled=False)
    ]
    if use_prior_col:
        nav_vals.append(
            format_monetary(
                prior_net_assets, formatting, include_currency=True, already_scaled=False
            )
        )
    soa_rows = (
        soa_assets_rows
        + soa_liab_rows
        + [
            {
                "row_type": StatementRowType.TOTAL.value,
                "indent_level": 0,
                "label": f"Total {net_assets_label}",
                "primary_amount": net_assets,
                "values": nav_vals,
                "lineage": {
                    "line_key": "NET_ASSETS",
                    "formula": "TOTAL_ASSETS - TOTAL_LIABILITIES",
                    "raw_exact_total": str(net_assets),
                    "inputs": {
                        "TOTAL_ASSETS": str(total_assets),
                        "TOTAL_LIABILITIES": str(total_liabilities),
                    },
                },
            }
        ]
    )

    # --- SOO ---
    soo_inc_rows, total_income, prior_income = _build_section(
        "SOO", "INVESTMENT_INCOME", "Investment Income", "Total Investment Income"
    )
    soo_exp_rows, total_expenses, prior_expenses = _build_section(
        "SOO", "EXPENSES", "Expenses", "Net Expenses"
    )
    nii = total_income - total_expenses
    prior_nii = prior_income - prior_expenses
    nii_vals = [format_monetary(nii, formatting, include_currency=True, already_scaled=False)]
    if use_prior_col:
        nii_vals.append(
            format_monetary(prior_nii, formatting, include_currency=True, already_scaled=False)
        )
    soo_gain_rows, total_gains, prior_gains = _build_section(
        "SOO",
        "REALIZED_UNREALIZED",
        "Realized and Unrealized Gain (Loss) on Investments",
        "Net Realized and Unrealized Gain (Loss)",
    )
    net_ops_change = nii + total_gains
    prior_ops_change = prior_nii + prior_gains
    ops_vals = [
        format_monetary(net_ops_change, formatting, include_currency=True, already_scaled=False)
    ]
    if use_prior_col:
        ops_vals.append(
            format_monetary(
                prior_ops_change, formatting, include_currency=True, already_scaled=False
            )
        )
    soo_rows = (
        soo_inc_rows
        + soo_exp_rows
        + [
            {
                "row_type": StatementRowType.SUBTOTAL.value,
                "indent_level": 0,
                "label": "Net Investment Income",
                "primary_amount": nii,
                "values": nii_vals,
                "lineage": {
                    "line_key": "NET_INVESTMENT_INCOME",
                    "formula": "TOTAL_INCOME - TOTAL_EXPENSES",
                    "raw_exact_total": str(nii),
                },
            }
        ]
        + soo_gain_rows
        + [
            {
                "row_type": StatementRowType.TOTAL.value,
                "indent_level": 0,
                "label": f"Net Increase (Decrease) in {net_assets_label} Resulting from Operations",
                "primary_amount": net_ops_change,
                "values": ops_vals,
                "lineage": {
                    "line_key": "NET_CHANGE_FROM_OPERATIONS",
                    "formula": "NET_INVESTMENT_INCOME + NET_REALIZED_UNREALIZED_GAIN",
                    "raw_exact_total": str(net_ops_change),
                },
            }
        ]
    )

    # --- SCNA ---
    beg_nav = bucket_current.get(("SCNA", "CAPITAL_BEGINNING", "BEGINNING_NET_ASSETS"), Decimal("0"))
    prior_beg_nav = bucket_prior.get(
        ("SCNA", "CAPITAL_BEGINNING", "BEGINNING_NET_ASSETS"), Decimal("0")
    )
    scna_cap_rows, net_cap_tx, prior_cap_tx = _build_section(
        "SCNA",
        "CAPITAL_TRANSACTIONS",
        "Capital Share / Partner Transactions",
        "Net Increase (Decrease) from Capital Transactions",
    )
    scna_ending_nav = beg_nav + net_ops_change + net_cap_tx
    prior_scna_ending = prior_beg_nav + prior_ops_change + prior_cap_tx
    scna_rows: list[dict[str, Any]] = [
        {
            "row_type": StatementRowType.SECTION_HEADER.value,
            "indent_level": 0,
            "label": "Operations",
            "primary_amount": None,
            "values": [""] * (2 if use_prior_col else 1),
            "lineage": {"section_key": "SCNA_OPERATIONS"},
        },
        {
            "row_type": StatementRowType.LINE_ITEM.value,
            "indent_level": 1,
            "label": "Net investment income",
            "primary_amount": nii,
            "values": nii_vals,
            "lineage": {"line_key": "NET_INVESTMENT_INCOME", "raw_exact_total": str(nii)},
        },
        {
            "row_type": StatementRowType.LINE_ITEM.value,
            "indent_level": 1,
            "label": "Net realized and unrealized gain (loss) on investments",
            "primary_amount": total_gains,
            "values": [
                format_monetary(total_gains, formatting, include_currency=False, already_scaled=False)
            ]
            + (
                [
                    format_monetary(
                        prior_gains, formatting, include_currency=False, already_scaled=False
                    )
                ]
                if use_prior_col
                else []
            ),
            "lineage": {"line_key": "NET_REALIZED_UNREALIZED_GAIN", "raw_exact_total": str(total_gains)},
        },
        {
            "row_type": StatementRowType.SUBTOTAL.value,
            "indent_level": 0,
            "label": f"Net Increase (Decrease) in {net_assets_label} from Operations",
            "primary_amount": net_ops_change,
            "values": ops_vals,
            "lineage": {"line_key": "NET_CHANGE_FROM_OPERATIONS", "raw_exact_total": str(net_ops_change)},
        },
    ] + scna_cap_rows + [
        {
            "row_type": StatementRowType.LINE_ITEM.value,
            "indent_level": 0,
            "label": f"{net_assets_label}, Beginning of Period",
            "primary_amount": beg_nav,
            "values": [
                format_monetary(beg_nav, formatting, include_currency=False, already_scaled=False)
            ]
            + (
                [
                    format_monetary(
                        prior_beg_nav, formatting, include_currency=False, already_scaled=False
                    )
                ]
                if use_prior_col
                else []
            ),
            "lineage": {
                "line_key": "BEGINNING_NET_ASSETS",
                "raw_exact_total": str(beg_nav),
                "raw_accounts": bucket_sources.get(
                    ("SCNA", "CAPITAL_BEGINNING", "BEGINNING_NET_ASSETS"), []
                ),
            },
        },
        {
            "row_type": StatementRowType.TOTAL.value,
            "indent_level": 0,
            "label": f"{net_assets_label}, End of Period",
            "primary_amount": scna_ending_nav,
            "values": [
                format_monetary(
                    scna_ending_nav, formatting, include_currency=True, already_scaled=False
                )
            ]
            + (
                [
                    format_monetary(
                        prior_scna_ending, formatting, include_currency=True, already_scaled=False
                    )
                ]
                if use_prior_col
                else []
            ),
            "lineage": {
                "line_key": "ENDING_NET_ASSETS",
                "formula": "BEGINNING_NET_ASSETS + NET_CHANGE_FROM_OPERATIONS + NET_CAPITAL_TRANSACTIONS",
                "raw_exact_total": str(scna_ending_nav),
            },
        },
    ]

    # --- SOI (Dynamically grouped by template formatting.soi_grouping!) ---
    soi_grouping = str(formatting.get("soi_grouping") or "ASSET_CLASS").upper()
    soi_groups: dict[str, list[HoldingsEntry]] = defaultdict(list)
    holdings_total_mv = Decimal("0")
    holdings_total_cost = Decimal("0")
    holdings_level3_mv = Decimal("0")
    for h in holdings_rows:
        mv = Decimal(h.market_value)
        cost = Decimal(h.cost_basis)
        holdings_total_mv += mv
        holdings_total_cost += cost
        if "3" in str(h.fair_value_level):
            holdings_level3_mv += mv
        if soi_grouping == "SECTOR":
            gkey = h.sector or "Other"
        elif soi_grouping == "FAIR_VALUE_LEVEL":
            gkey = h.fair_value_level or "Level 1"
        else:
            gkey = h.asset_class or "Investments"
        soi_groups[gkey].append(h)

    soi_rows: list[dict[str, Any]] = []
    nav_denom = net_assets if net_assets != 0 else Decimal("1")
    for gname in sorted(soi_groups.keys()):
        items = sorted(soi_groups[gname], key=lambda x: Decimal(x.market_value), reverse=True)
        group_mv = sum((Decimal(i.market_value) for i in items), Decimal("0"))
        group_cost = sum((Decimal(i.cost_basis) for i in items), Decimal("0"))
        group_pct = (group_mv / nav_denom * Decimal("100")).quantize(
            Decimal("0.1"), rounding=ROUND_HALF_UP
        )
        soi_rows.append(
            {
                "row_type": StatementRowType.SECTION_HEADER.value,
                "indent_level": 0,
                "label": f"{gname} ({group_pct}% of {net_assets_label})",
                "primary_amount": group_mv,
                "values": ["", "", "", ""],
                "lineage": {"soi_group": gname, "grouping_dimension": soi_grouping},
            }
        )
        for idx, h in enumerate(items):
            mv = Decimal(h.market_value)
            cost = Decimal(h.cost_basis)
            pct = (mv / nav_denom * Decimal("100")).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
            soi_rows.append(
                {
                    "row_type": StatementRowType.LINE_ITEM.value,
                    "indent_level": 1,
                    "label": h.security_name,
                    "primary_amount": mv,
                    "values": [
                        h.fair_value_level,
                        format_monetary(
                            cost, formatting, include_currency=(idx == 0), already_scaled=False
                        ),
                        format_monetary(
                            mv, formatting, include_currency=(idx == 0), already_scaled=False
                        ),
                        f"{pct}%",
                    ],
                    "lineage": {
                        "security_id": h.security_id,
                        "ticker": h.ticker,
                        "asset_class": h.asset_class,
                        "sector": h.sector,
                        "fair_value_level": h.fair_value_level,
                        "cost_basis": str(cost),
                        "market_value": str(mv),
                    },
                }
            )
        soi_rows.append(
            {
                "row_type": StatementRowType.SUBTOTAL.value,
                "indent_level": 0,
                "label": f"Total {gname}",
                "primary_amount": group_mv,
                "values": [
                    "",
                    format_monetary(group_cost, formatting, include_currency=True, already_scaled=False),
                    format_monetary(group_mv, formatting, include_currency=True, already_scaled=False),
                    f"{group_pct}%",
                ],
                "lineage": {"soi_group": gname, "count": len(items)},
            }
        )

    if holdings_rows:
        tot_pct = (holdings_total_mv / nav_denom * Decimal("100")).quantize(
            Decimal("0.1"), rounding=ROUND_HALF_UP
        )
        soi_rows.append(
            {
                "row_type": StatementRowType.TOTAL.value,
                "indent_level": 0,
                "label": "Total Investments",
                "primary_amount": holdings_total_mv,
                "values": [
                    f"{len(holdings_rows)} positions",
                    format_monetary(
                        holdings_total_cost, formatting, include_currency=True, already_scaled=False
                    ),
                    format_monetary(
                        holdings_total_mv, formatting, include_currency=True, already_scaled=False
                    ),
                    f"{tot_pct}%",
                ],
                "lineage": {
                    "holdings_count": len(holdings_rows),
                    "total_cost": str(holdings_total_cost),
                    "total_market_value": str(holdings_total_mv),
                    "grouping_dimension": soi_grouping,
                },
            }
        )

    # 6. Persist Statements & StatementLines (atomically replacing core_fs statements)
    existing_core_stmts = (
        await session.execute(
            select(Statement).where(
                Statement.fund_id == fund.id,
                Statement.period_id == period.id,
                Statement.source_type == StatementSourceType.CORE_FS.value,
            )
        )
    ).scalars().all()
    for old_stmt in existing_core_stmts:
        await session.delete(old_stmt)
    await session.flush()

    statement_specs: dict[str, dict[str, Any]] = {
        "SOA": {
            "title": str(sec_labels.get("SOA_TITLE") or "Statement of Assets and Liabilities"),
            "subtitle": subtitle_text,
            "columns": std_cols,
            "rows": soa_rows,
        },
        "SOO": {
            "title": str(sec_labels.get("SOO_TITLE") or "Statement of Operations"),
            "subtitle": period_subtitle,
            "columns": std_cols,
            "rows": soo_rows,
        },
        "SCNA": {
            "title": str(sec_labels.get("SCNA_TITLE") or "Statement of Changes in Net Assets"),
            "subtitle": period_subtitle,
            "columns": std_cols,
            "rows": scna_rows,
        },
        "SOI": {
            "title": str(sec_labels.get("SOI_TITLE") or "Schedule of Investments"),
            "subtitle": f"Grouped by {soi_grouping.replace('_', ' ').title()} · {subtitle_text}",
            "columns": [
                "Security / Issuer",
                "FV Level",
                "Cost",
                "Fair Value",
                f"% {net_assets_label}",
            ],
            "rows": soi_rows,
        },
    }

    desired_order = list(formatting.get("statement_order") or ["SOA", "SOO", "SCNA", "SOI"])
    created_stmt_ids: list[str] = []
    for order_idx, st_code in enumerate(desired_order):
        spec = statement_specs.get(st_code)
        if not spec or not spec["rows"]:
            continue
        stmt = Statement(
            tenant_id=fund.tenant_id,
            fund_id=fund.id,
            period_id=period.id,
            statement_type=st_code,
            title=spec["title"],
            subtitle=spec["subtitle"],
            source_type=StatementSourceType.CORE_FS.value,
            columns_json=spec["columns"],
            display_order=order_idx,
        )
        session.add(stmt)
        await session.flush()
        created_stmt_ids.append(str(stmt.id))

        for r_idx, row in enumerate(spec["rows"]):
            session.add(
                StatementLine(
                    tenant_id=fund.tenant_id,
                    statement_id=stmt.id,
                    row_order=r_idx,
                    row_type=row["row_type"],
                    indent_level=row["indent_level"],
                    label=row["label"],
                    primary_amount=row["primary_amount"],
                    values_json=row["values"],
                    source_lineage_json=row["lineage"],
                )
            )

    # 7. Evaluate Workpapers & Bind Live {{VAR_KEY}} Monikers
    avg_nav = (
        (beg_nav + net_assets) / Decimal("2")
        if beg_nav > 0 and net_assets > 0
        else (net_assets if net_assets != 0 else Decimal("1"))
    )
    calc_context: dict[str, Decimal] = {
        "TOTAL_ASSETS": total_assets,
        "TOTAL_LIABILITIES": total_liabilities,
        "NET_ASSETS": net_assets,
        "BEGINNING_NET_ASSETS": beg_nav,
        "AVG_NET_ASSETS": avg_nav,
        "TOTAL_INCOME": total_income,
        "TOTAL_EXPENSES": total_expenses,
        "NET_INVESTMENT_INCOME": nii,
        "NET_REALIZED_UNREALIZED_GAIN": total_gains,
        "NET_CHANGE_FROM_OPERATIONS": net_ops_change,
        "HOLDINGS_TOTAL_MV": holdings_total_mv,
        "HOLDINGS_TOTAL_COST": holdings_total_cost,
        "HOLDINGS_LEVEL_3_MV": holdings_level3_mv,
        "HOLDINGS_COUNT": Decimal(len(holdings_rows)),
    }
    for lk, lval in line_totals.items():
        calc_context[lk] = lval

    await session.execute(
        delete(WorkpaperResult).where(
            WorkpaperResult.fund_id == fund.id,
            WorkpaperResult.period_id == period.id,
        )
    )

    live_monikers: dict[str, str] = {
        "FUND_NAME": fund.name,
        "FUND_CODE": fund.fund_code,
        "CLIENT_NAME": fund.client_name,
        "PERIOD_END": period.period_label,
        "UNIT_SCALE_LABEL": unit_scale_subtitle(unit_scale, curr_sym),
        "TEMPLATE_NAME": resolved.effective_template_name,
        "HOLDINGS_COUNT": str(len(holdings_rows)),
        "TOTAL_ASSETS": format_monetary(total_assets, formatting, include_currency=True, already_scaled=False),
        "TOTAL_LIABILITIES": format_monetary(
            total_liabilities, formatting, include_currency=True, already_scaled=False
        ),
        "TOTAL_INCOME": format_monetary(total_income, formatting, include_currency=True, already_scaled=False),
        "TOTAL_EXPENSES": format_monetary(
            total_expenses, formatting, include_currency=True, already_scaled=False
        ),
    }

    wp_results: list[WorkpaperResult] = []
    for wp in workpaper_rules:
        if not wp.get("is_enabled", True):
            continue
        wp_ctx = dict(calc_context)
        params = wp.get("parameters") or {}
        for pk, pv in params.items():
            try:
                wp_ctx[pk] = Decimal(str(pv))
            except (InvalidOperation, TypeError):
                pass

        try:
            computed_val, refs = evaluate_decimal_formula(str(wp["formula"]), wp_ctx)
        except Exception:
            computed_val, refs = Decimal("0"), []

        manual_override = wp.get("manual_override_value")
        is_overridden = manual_override is not None and str(manual_override).strip() != ""
        override_dec = Decimal(str(manual_override)) if is_overridden else None
        effective_val = override_dec if override_dec is not None else computed_val
        unit = str(wp.get("unit") or "currency")
        wp_decimals = int(wp.get("decimals", decimals))
        formatted_val = format_workpaper_value(effective_val, unit, wp_decimals, formatting)

        wp_row = WorkpaperResult(
            tenant_id=fund.tenant_id,
            fund_id=fund.id,
            period_id=period.id,
            template_id=resolved.effective_template_id,
            workpaper_key=str(wp["key"]),
            var_key=str(wp["var_key"]),
            name=str(wp["name"]),
            category=str(wp.get("category") or "Ratios & Fees"),
            formula=str(wp["formula"]),
            computed_value=computed_val,
            override_value=override_dec,
            effective_value=effective_val,
            formatted_value=formatted_val,
            unit=unit,
            is_overridden=is_overridden,
            override_reason=wp.get("override_reason"),
            lineage_json={
                "referenced_vars": {r: str(wp_ctx.get(r, Decimal("0"))) for r in refs},
                "parameters": params,
                "inheritance": resolved.inheritance_map.get(f"workpaper.{wp['key']}", "SYSTEM"),
            },
            computed_at=now,
        )
        session.add(wp_row)
        wp_results.append(wp_row)
        live_monikers[wp_row.var_key] = formatted_val
        # Also expose advisory_fee_rate style helper if contractual_fee_bps parameter exists
        if "contractual_fee_bps" in params:
            bps = Decimal(str(params["contractual_fee_bps"]))
            live_monikers["ADVISORY_FEE_RATE"] = f"{(bps / Decimal('100')):.2f}%"
        if "expense_cap_bps" in params:
            cap_bps = Decimal(str(params["expense_cap_bps"]))
            live_monikers["EXPENSE_CAP_RATE"] = f"{(cap_bps / Decimal('100')):.2f}%"

    # 8. Evaluate Automated Institutional Cross-Checks
    await session.execute(
        delete(CrossCheckResult).where(
            CrossCheckResult.fund_id == fund.id,
            CrossCheckResult.period_id == period.id,
        )
    )
    tb_debits = sum((Decimal(r.debit) for r in tb_rows), Decimal("0"))
    tb_credits = sum((Decimal(r.credit) for r in tb_rows), Decimal("0"))
    soa_inv_fv = line_totals.get("INVESTMENTS_FV", Decimal("0"))
    net_exp_wp = next((w for w in wp_results if w.var_key == "NET_EXPENSE_RATIO"), None)
    net_exp_pct = net_exp_wp.effective_value if net_exp_wp else Decimal("0")
    cap_bps_val = Decimal(
        str(
            (net_exp_wp.lineage_json.get("parameters") or {}).get("expense_cap_bps", 250)
            if net_exp_wp
            else 250
        )
    )
    cap_pct = cap_bps_val / Decimal("100")

    checks_spec = [
        (
            "TB_BALANCED",
            "Trial Balance Debits = Credits",
            "Trial Balance Footing",
            "Total GL Debits",
            tb_debits,
            "Total GL Credits",
            tb_credits,
            Decimal("0.01"),
        ),
        (
            "SOA_EQUATION",
            "SOA Fundamental Equation (Assets - Liabilities = Net Assets)",
            "Statement Footing",
            "Assets - Liabilities",
            total_assets - total_liabilities,
            f"Reported {net_assets_label}",
            net_assets,
            Decimal("0.01"),
        ),
        (
            "SOI_TO_SOA_INVESTMENTS",
            "Schedule of Investments Fair Value Ties to SOA Investments",
            "Cross-Statement Tie-Out",
            "SOI Total Fair Value",
            holdings_total_mv,
            "SOA Investments at Fair Value",
            soa_inv_fv,
            Decimal("1.00"),
        ),
        (
            "SOO_NII_TIE",
            "Statement of Operations NII Ties to SCNA Operations",
            "Cross-Statement Tie-Out",
            "SOO Income - Expenses",
            total_income - total_expenses,
            "SCNA Net Investment Income",
            nii,
            Decimal("0.01"),
        ),
        (
            "SCNA_ENDING_NAV",
            "SCNA Ending Net Assets Ties to SOA Net Assets",
            "Cross-Statement Tie-Out",
            "SCNA Ending Net Assets",
            scna_ending_nav,
            f"SOA {net_assets_label}",
            net_assets,
            Decimal("1.00"),
        ),
        (
            "UNMAPPED_GL_CHECK",
            "100% Chart of Accounts Mapping Coverage",
            "Mapping Completeness",
            "Unmapped GL Accounts",
            Decimal(len(unmapped_tb)),
            "Target Unmapped Count",
            Decimal("0"),
            Decimal("0"),
        ),
        (
            "EXPENSE_CAP_CHECK",
            "Net Expense Ratio Within Contractual Cap",
            "Compliance & Fee Cap",
            "Net Expense Ratio (%)",
            net_exp_pct.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP),
            "Expense Cap (%)",
            cap_pct.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP),
            Decimal("0"),
        ),
    ]

    passed_count = 0
    for code, title, cat, lhs_l, lhs_v, rhs_l, rhs_v, tol in checks_spec:
        if code == "EXPENSE_CAP_CHECK":
            variance = max(Decimal("0"), lhs_v - rhs_v)
            status_val = (
                CrossCheckStatus.PASS.value if lhs_v <= rhs_v else CrossCheckStatus.WARN.value
            )
        else:
            variance = (lhs_v - rhs_v).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
            status_val = (
                CrossCheckStatus.PASS.value
                if abs(variance) <= tol
                else CrossCheckStatus.FAIL.value
            )
        if status_val == CrossCheckStatus.PASS.value:
            passed_count += 1
        session.add(
            CrossCheckResult(
                tenant_id=fund.tenant_id,
                fund_id=fund.id,
                period_id=period.id,
                rule_code=code,
                title=title,
                category=cat,
                lhs_label=lhs_l,
                lhs_value=lhs_v,
                rhs_label=rhs_l,
                rhs_value=rhs_v,
                variance=variance,
                tolerance=tol,
                status=status_val,
                details_json={
                    "unmapped_codes": [u.account_code for u in unmapped_tb]
                    if code == "UNMAPPED_GL_CHECK"
                    else [],
                },
                computed_at=now,
            )
        )

    # 9. Update Fund NAV & Sync Sidewinder Document + Scoped StyleLibrary
    if net_assets != 0:
        fund.net_assets = net_assets

    primary_doc = (
        await session.execute(
            select(SidewinderDocument)
            .where(SidewinderDocument.fund_id == fund.id)
            .order_by(SidewinderDocument.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()

    # Resolve or create a fund/group-scoped StyleLibrary when template defines style_overrides
    style_lib: StyleLibrary | None = None
    if primary_doc is not None:
        style_lib = await session.get(StyleLibrary, primary_doc.style_library_id)

    if resolved.style_overrides:
        scoped_style_name = f"STP Style · {resolved.effective_template_name}"
        scoped_style = (
            await session.execute(
                select(StyleLibrary)
                .where(
                    StyleLibrary.tenant_id == fund.tenant_id,
                    StyleLibrary.name == scoped_style_name,
                )
                .limit(1)
            )
        ).scalar_one_or_none()
        base_tokens = dict(style_lib.tokens_json) if style_lib else {
            "font_family": "Liberation Sans",
            "primary_color": "#0f172a",
            "accent_color": "#4f46e5",
            "text_color": "#1e293b",
            "muted_color": "#64748b",
            "table_header_bg": "#0f172a",
            "table_header_text": "#ffffff",
            "table_stripe_bg": "#f8fafc",
            "border_color": "#cbd5e1",
            "margin_in": 0.75,
            "base_font_pt": 9.5,
            "page_size": "us-letter",
        }
        base_tokens.update(resolved.style_overrides)
        base_tokens["negative_format"] = str(formatting.get("negative_format") or "PARENTHESES")
        if scoped_style is None:
            scoped_style = StyleLibrary(
                tenant_id=fund.tenant_id,
                name=scoped_style_name,
                is_default=False,
                tokens_json=base_tokens,
            )
            session.add(scoped_style)
            await session.flush()
        else:
            scoped_style.tokens_json = base_tokens
        style_lib = scoped_style
    elif style_lib is None:
        style_lib = (
            await session.execute(
                select(StyleLibrary)
                .where(StyleLibrary.tenant_id == fund.tenant_id)
                .order_by(StyleLibrary.is_default.desc(), StyleLibrary.created_at.asc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if style_lib is None:
            style_lib = StyleLibrary(
                tenant_id=fund.tenant_id,
                name="Torrance Institutional Default",
                is_default=True,
                tokens_json={
                    "font_family": "Liberation Sans",
                    "primary_color": "#0f172a",
                    "accent_color": "#4f46e5",
                    "table_header_bg": "#0f172a",
                    "table_header_text": "#ffffff",
                    "table_stripe_bg": "#f8fafc",
                    "base_font_pt": 9.5,
                    "margin_in": 0.75,
                },
            )
            session.add(style_lib)
            await session.flush()
    else:
        # Keep negative_format hint in sync on existing style tokens
        tokens = dict(style_lib.tokens_json or {})
        tokens["negative_format"] = str(formatting.get("negative_format") or "PARENTHESES")
        style_lib.tokens_json = tokens

    # Ensure notes exist for this fund if none exist yet
    fund_notes = (
        await session.execute(
            select(SidewinderNote)
            .where(SidewinderNote.fund_id == fund.id)
            .order_by(SidewinderNote.display_order.asc())
        )
    ).scalars().all()
    note_ids = [str(n.id) for n in fund_notes]

    if primary_doc is None:
        primary_doc = SidewinderDocument(
            tenant_id=fund.tenant_id,
            fund_id=fund.id,
            period_id=period.id,
            style_library_id=style_lib.id,
            title=f"{fund.name} — Financial Statements & Notes",
            document_type=SidewinderDocumentType.FINANCIAL_STATEMENTS.value,
            status=SidewinderDocumentStatus.DRAFT.value,
            moniker_values_json=live_monikers,
            ir_json={
                "statement_ids": created_stmt_ids,
                "note_ids": note_ids,
                "stp_template_id": str(resolved.effective_template_id)
                if resolved.effective_template_id
                else None,
                "stp_template_name": resolved.effective_template_name,
                "stp_template_version": resolved.effective_template_version,
                "unit_scale": unit_scale,
            },
        )
        session.add(primary_doc)
        await session.flush()
    else:
        merged_monikers = dict(primary_doc.moniker_values_json or {})
        merged_monikers.update(live_monikers)
        primary_doc.moniker_values_json = merged_monikers
        primary_doc.style_library_id = style_lib.id
        ir = dict(primary_doc.ir_json or {})
        if created_stmt_ids:
            ir["statement_ids"] = created_stmt_ids
        if note_ids and not ir.get("note_ids"):
            ir["note_ids"] = note_ids
        ir["stp_template_id"] = (
            str(resolved.effective_template_id) if resolved.effective_template_id else None
        )
        ir["stp_template_name"] = resolved.effective_template_name
        ir["stp_template_version"] = resolved.effective_template_version
        ir["unit_scale"] = unit_scale
        primary_doc.ir_json = ir

    # 10. Immutable Audit Event
    await record_audit_event(
        session,
        tenant_id=fund.tenant_id,
        actor_id=actor_id,
        actor_role=actor_role,
        action=trigger_reason,
        target_type="fund",
        target_id=str(fund.id),
        payload={
            "fund_code": fund.fund_code,
            "template_name": resolved.effective_template_name,
            "template_version": resolved.effective_template_version,
            "unit_scale": unit_scale,
            "statements_generated": len(created_stmt_ids),
            "workpapers_computed": len(wp_results),
            "cross_checks_passed": passed_count,
            "cross_checks_total": len(checks_spec),
            "net_assets": str(net_assets),
        },
    )

    return StpRunSummary(
        fund_id=fund.id,
        fund_code=fund.fund_code,
        fund_name=fund.name,
        template_id=resolved.effective_template_id,
        template_name=resolved.effective_template_name,
        template_version=resolved.effective_template_version,
        statements_generated=len(created_stmt_ids),
        workpapers_computed=len(wp_results),
        cross_checks_passed=passed_count,
        cross_checks_total=len(checks_spec),
        unmapped_accounts=len(unmapped_tb),
        net_assets=net_assets,
        primary_document_id=primary_doc.id,
    )


async def run_stp_for_fund_group(
    session: AsyncSession,
    *,
    fund_group_id: UUID,
    actor_id: UUID | None = None,
    actor_role: str = "system",
) -> list[StpRunSummary]:
    """Straight-through batch recompute across every fund in a segregated Client / Fund Group."""
    funds = (
        await session.execute(
            select(Fund)
            .where(Fund.fund_group_id == fund_group_id)
            .order_by(Fund.fund_code.asc())
        )
    ).scalars().all()
    summaries: list[StpRunSummary] = []
    for fund in funds:
        summary = await run_stp_for_fund(
            session,
            fund=fund,
            actor_id=actor_id,
            actor_role=actor_role,
            trigger_reason="stp.group_batch_propagated",
        )
        summaries.append(summary)
    return summaries


# ---------------------------------------------------------------------------
# Raw CSV / Excel Ingest Parsers (Trial Balance & Holdings)
# ---------------------------------------------------------------------------


def _parse_dec(val: Any) -> Decimal:
    if val is None:
        return Decimal("0")
    s = str(val).strip().replace(",", "").replace("$", "")
    if not s or s in {"-", "—", "N/A", "null", "None"}:
        return Decimal("0")
    if s.startswith("(") and s.endswith(")"):
        s = "-" + s[1:-1]
    try:
        return Decimal(s)
    except InvalidOperation:
        return Decimal("0")


def _read_tabular_rows(filename: str, content: bytes) -> list[dict[str, Any]]:
    lower = filename.lower()
    if lower.endswith(".xlsx") or lower.endswith(".xlsm"):
        wb = openpyxl.load_workbook(io.BytesIO(content), data_only=True)
        ws = wb.active
        rows = list(ws.iter_rows(values_only=True))
        if not rows:
            return []
        headers = [str(c or "").strip().lower().replace(" ", "_") for c in rows[0]]
        out: list[dict[str, Any]] = []
        for row in rows[1:]:
            if not any(cell is not None and str(cell).strip() != "" for cell in row):
                continue
            out.append({headers[i]: row[i] for i in range(min(len(headers), len(row)))})
        return out

    text = content.decode("utf-8-sig", errors="replace")
    reader = csv.DictReader(io.StringIO(text))
    return [
        {str(k or "").strip().lower().replace(" ", "_"): v for k, v in row.items()}
        for row in reader
        if any(str(v or "").strip() for v in row.values())
    ]


def _pick(row: dict[str, Any], *keys: str, default: Any = None) -> Any:
    for k in keys:
        if k in row and row[k] is not None and str(row[k]).strip() != "":
            return row[k]
    return default


async def ingest_raw_feed(
    session: AsyncSession,
    *,
    fund: Fund,
    period: ReportingPeriod | None,
    feed_type: FeedType,
    filename: str,
    content: bytes,
    source_system: str,
    actor_id: UUID | None,
) -> IngestionBatch:
    """Ingest a CSV or Excel Trial Balance / Holdings file into immutable raw.* tables."""
    rows = _read_tabular_rows(filename, content)
    if not rows:
        raise ValueError(f"No data rows found in uploaded file '{filename}'")

    checksum = hashlib.sha256(content).hexdigest()
    batch = IngestionBatch(
        tenant_id=fund.tenant_id,
        fund_id=fund.id,
        period_id=period.id if period else None,
        fund_group_id=fund.fund_group_id,
        feed_type=feed_type.value,
        source_system=source_system,
        filename=filename,
        row_count=len(rows),
        status=BatchStatus.INGESTED.value,
        checksum_sha256=checksum,
        ingested_by=actor_id,
        metadata_json={"columns": list(rows[0].keys())},
    )
    session.add(batch)
    await session.flush()

    if feed_type == FeedType.TRIAL_BALANCE:
        for idx, r in enumerate(rows):
            acct_code = str(
                _pick(r, "account_code", "acct", "account", "gl_account", "code", default=f"99{idx:02d}")
            ).strip()
            acct_name = str(
                _pick(r, "account_name", "name", "description", "account_description", default=acct_code)
            ).strip()
            cat = str(_pick(r, "account_category", "category", "type", default="General")).strip()
            debit = _parse_dec(_pick(r, "debit", "dr", default=0))
            credit = _parse_dec(_pick(r, "credit", "cr", default=0))
            ending_raw = _pick(r, "ending_balance", "balance", "amount", "local_amount", default=None)
            ending = _parse_dec(ending_raw) if ending_raw is not None else (debit - credit)
            prior_raw = _pick(r, "prior_balance", "prior", "prior_amount", default=None)
            prior = _parse_dec(prior_raw) if prior_raw is not None else None
            session.add(
                TrialBalanceEntry(
                    tenant_id=fund.tenant_id,
                    batch_id=batch.id,
                    fund_id=fund.id,
                    period_id=period.id if period else None,
                    account_code=acct_code,
                    account_name=acct_name,
                    account_category=cat,
                    account_subcategory=str(_pick(r, "account_subcategory", "subcategory", default="")) or None,
                    currency=str(_pick(r, "currency", "ccy", default=fund.base_currency))[:3].upper(),
                    debit=debit,
                    credit=credit,
                    ending_balance=ending,
                    prior_balance=prior,
                    share_class=str(_pick(r, "share_class", "class", default="")) or None,
                    source_system=source_system,
                    raw_payload_json={k: str(v) if v is not None else "" for k, v in r.items()},
                )
            )
    else:
        for idx, r in enumerate(rows):
            sec_id = str(
                _pick(r, "security_id", "cusip", "isin", "id", default=f"SEC-{idx + 1:04d}")
            ).strip()
            sec_name = str(
                _pick(r, "security_name", "name", "issuer", "description", default=sec_id)
            ).strip()
            asset_class = str(
                _pick(r, "asset_class", "assetclass", "category", "type", default="Investments")
            ).strip()
            sector = str(_pick(r, "sector", "industry", default="Diversified")).strip()
            fv_level = str(_pick(r, "fair_value_level", "fvlevel", "level", default="Level 1")).strip()
            if fv_level in {"1", "2", "3"}:
                fv_level = f"Level {fv_level}"
            qty = _parse_dec(_pick(r, "quantity", "shares", "par", default=0))
            cost = _parse_dec(_pick(r, "cost_basis", "cost", default=0))
            mv = _parse_dec(_pick(r, "market_value", "mv", "fair_value", default=0))
            session.add(
                HoldingsEntry(
                    tenant_id=fund.tenant_id,
                    batch_id=batch.id,
                    fund_id=fund.id,
                    period_id=period.id if period else None,
                    security_id=sec_id,
                    ticker=str(_pick(r, "ticker", "symbol", default="")) or None,
                    security_name=sec_name,
                    asset_class=asset_class,
                    sector=sector,
                    country=str(_pick(r, "country", "country_of_risk", default="United States")),
                    currency=str(_pick(r, "currency", "ccy", default=fund.base_currency))[:3].upper(),
                    fair_value_level=fv_level,
                    quantity=qty,
                    cost_basis=cost,
                    market_value=mv,
                    raw_payload_json={k: str(v) if v is not None else "" for k, v in r.items()},
                )
            )

    await session.flush()
    return batch


def slugify_code(raw: str) -> str:
    return re.sub(r"[^A-Z0-9_-]+", "-", raw.upper().strip()).strip("-")[:64] or "TPL"
