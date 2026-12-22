"""Idempotent Slice 2 Real-World STP Showcase Seeder.

Seeds two completely segregated Client / Fund Groups inside tenant `pennywise-admin`:
  1. Meridian Credit Partners (MCP-PRIVATE) — 3 Private Credit LP funds sharing a
     custom Client-Group ASC 946 template (with 1 Fund-Level Override showcasing
     SYSTEM -> CLIENT_GROUP -> FUND_OVERRIDE inheritance).
  2. Vanguardia Registered Funds (VRF-1940ACT) — 2 SEC 1940 Act OEF/ETF funds sharing
     a custom Client-Group 1940 Act GAAP template (completely segregated from Meridian).

Every fund receives a balanced real-world Trial Balance, Schedule of Investments
Holdings, rich Footnotes containing live {{VAR_KEY}} monikers, and is materialized
straight-through via `run_stp_for_fund` into `fs.statements`, `derived.workpaper_results`,
`derived.cross_check_results`, and a live Typst-ready `sidewinder.documents` record.
"""

from __future__ import annotations

import asyncio
import hashlib
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import hash_password
from app.core.database import (
    dispose_engine,
    enable_system_rls_bypass,
    session_scope,
    set_tenant_rls_context,
)
from app.engines.stp_engine import (
    DEFAULT_FORMATTING,
    DEFAULT_MAPPING_RULES,
    DEFAULT_WORKPAPER_RULES,
    run_stp_for_fund,
)
from app.models.ref import (
    Fund,
    FundLifecycleStatus,
    PublishingMode,
    ReportingPeriod,
    Tenant,
    User,
    UserRole,
)
from app.models.sidewinder import SidewinderNote
from app.models.stp import (
    BatchStatus,
    FeedType,
    FundGroup,
    HoldingsEntry,
    IngestionBatch,
    ReportTemplate,
    TemplateScopeLevel,
    TrialBalanceEntry,
)

DEMO_PASSWORD = "torrance-dev-password"


def _balanced_tb_rows(
    *,
    scale: Decimal,
    prior_mult: Decimal = Decimal("0.91"),
    is_private_credit: bool = True,
) -> list[dict[str, Any]]:
    """Generate a mathematically balanced, realistic institutional Trial Balance.

    Every Asset & Expense has positive (Debit) ending_balance; every Liability,
    Equity/Capital, Income, and Realized/Unrealized Gain has negative (Credit)
    ending_balance so SUM(ending_balance) == 0 and SUM(debit) == SUM(credit) exactly!
    """
    # Positive = Debit, Negative = Credit
    if is_private_credit:
        raw_items = [
            # Assets (1xxx)
            ("1110", "First Lien Senior Secured Term Loans, at FV", "Asset", Decimal("295420350.00")),
            ("1120", "Unitranche & Second Lien Debt, at FV", "Asset", Decimal("118340480.00")),
            ("1130", "Mezzanine & Equity Co-Investments, at FV", "Asset", Decimal("51485170.00")),
            ("1010", "Cash and Short-Term Money Market Sweep", "Asset", Decimal("14820420.00")),
            ("1210", "Interest Receivable on Portfolio Loans", "Asset", Decimal("6410230.00")),
            ("1310", "Deferred Financing Costs & Other Assets", "Asset", Decimal("1925350.00")),
            # Liabilities (2xxx) - Credits (negative)
            ("2010", "Revolving Senior Credit Facility Payable", "Liability", Decimal("-68500000.00")),
            ("2110", "Management Fee Payable to Adviser", "Liability", Decimal("-1548200.00")),
            ("2210", "Interest Payable & Accrued Audit/Admin Fees", "Liability", Decimal("-5548800.00")),
            # Capital / Equity (3xxx) - Credits (negative) for beginning capital & contributions; Debit (+) for distributions
            ("3010", "Partners' Capital, Beginning of Period", "Capital", Decimal("-368400000.00")),
            ("3110", "Limited Partner Capital Contributions", "Capital", Decimal("-34500000.00")),
            ("3210", "Distributions to Limited Partners", "Capital", Decimal("28200000.00")),
            # Investment Income (4xxx) - Credits (negative)
            ("4010", "Cash Interest Income on Senior Loans", "Income", Decimal("-34850400.00")),
            ("4020", "PIK Interest Income", "Income", Decimal("-4210600.00")),
            ("4210", "Loan Origination & Amendment Fee Income", "Income", Decimal("-2840000.00")),
            # Expenses (5xxx) - Debits (positive)
            ("5010", "Management Fee Expense (1.50% of Net Assets)", "Expense", Decimal("6192000.00")),
            ("5110", "Credit Facility Interest & Commitment Expense", "Expense", Decimal("4125000.00")),
            ("5210", "Fund Administration, Custody & Audit Fees", "Expense", Decimal("1185000.00")),
            ("5220", "Legal, Valuation & Tax Compliance Fees", "Expense", Decimal("640000.00")),
            ("5910", "Fee Waiver / Adviser Expense Reimbursement", "Expense", Decimal("-480000.00")),
            # Realized & Unrealized Gains (6xxx) - Credits (negative = gain)
            ("6010", "Net Realized Gain on Loan Payoffs", "Gains", Decimal("-4860000.00")),
            ("6110", "Net Change in Unrealized Appreciation", "Gains", Decimal("-3104000.00")),
        ]
    else:
        raw_items = [
            ("1110", "Common Stocks — Domestic Large Cap, at FV", "Asset", Decimal("892450600.00")),
            ("1120", "Common Stocks — International Developed, at FV", "Asset", Decimal("284310200.00")),
            ("1130", "U.S. Treasury Bills & Sovereign Bonds, at FV", "Asset", Decimal("88640200.00")),
            ("1010", "Cash Held at Custodian (State Street)", "Asset", Decimal("19850400.00")),
            ("1210", "Dividends & Interest Receivable", "Asset", Decimal("4120600.00")),
            ("1310", "Receivable for Capital Shares Sold", "Asset", Decimal("2480000.00")),
            ("2110", "Investment Advisory Fee Payable", "Liability", Decimal("-685000.00")),
            ("2210", "Payable for Investments Purchased & Accrued Exp.", "Liability", Decimal("-11167000.00")),
            ("3010", "Net Assets, Beginning of Period", "Capital", Decimal("-1145000000.00")),
            ("3110", "Proceeds from Shares Sold / Creations", "Capital", Decimal("-122500000.00")),
            ("3210", "Cost of Shares Redeemed & Distributions", "Capital", Decimal("88400000.00")),
            ("4010", "Interest Income — Treasury & Cash Sweep", "Income", Decimal("-4820000.00")),
            ("4110", "Dividend Income (Net of Foreign Tax)", "Income", Decimal("-24680000.00")),
            ("5010", "Investment Advisory Fees (0.65%)", "Expense", Decimal("7920000.00")),
            ("5210", "Custody, Transfer Agent, Audit & Legal", "Expense", Decimal("1680000.00")),
            ("5910", "Contractual Fee Waiver by Adviser", "Expense", Decimal("-640000.00")),
            ("6010", "Net Realized Gain on Investment Transactions", "Gains", Decimal("-38450000.00")),
            ("6110", "Net Change in Unrealized Appreciation", "Gains", Decimal("-42210000.00")),
        ]

    # Scale all items and adjust the last unrealized line so exact double-entry sum == 0.0000
    scaled = []
    running_sum = Decimal("0")
    for idx, (code, name, cat, base_amt) in enumerate(raw_items):
        amt = (base_amt * scale).quantize(Decimal("0.01"))
        if idx == len(raw_items) - 1:
            amt = -running_sum
        else:
            running_sum += amt
        prior = (amt * prior_mult).quantize(Decimal("0.01"))
        scaled.append((code, name, cat, amt, prior))

    # Re-balance prior column on last row too
    prior_sum = sum((r[4] for r in scaled[:-1]), Decimal("0"))
    last = scaled[-1]
    scaled[-1] = (last[0], last[1], last[2], last[3], -prior_sum)

    result = []
    for code, name, cat, amt, prior in scaled:
        result.append(
            {
                "account_code": code,
                "account_name": name,
                "account_category": cat,
                "debit": amt if amt > 0 else Decimal("0"),
                "credit": abs(amt) if amt < 0 else Decimal("0"),
                "ending_balance": amt,
                "prior_balance": prior,
            }
        )
    return result


def _holdings_for_fund(
    *,
    total_investments_fv: Decimal,
    is_private_credit: bool = True,
) -> list[dict[str, Any]]:
    """Build realistic holdings whose total market_value ties 100.00% to SOA Investments!"""
    if is_private_credit:
        template = [
            ("MCP-L01", "AXON1L", "Axon Industrial Logistics 1L Term Loan (SOFR+550, 2029)", "Senior Secured First Lien", "Industrials", "Level 3", Decimal("0.145"), Decimal("0.985")),
            ("MCP-L02", "VRTXH1", "Vertex Healthcare Systems 1L Term Loan (SOFR+575, 2029)", "Senior Secured First Lien", "Healthcare", "Level 3", Decimal("0.132"), Decimal("0.992")),
            ("MCP-L03", "CLDGR1", "CloudGrid Enterprise Software 1L ARR Loan (SOFR+600, 2028)", "Senior Secured First Lien", "Technology", "Level 3", Decimal("0.128"), Decimal("0.978")),
            ("MCP-L04", "MRDNF1", "Meridian Food Distribution 1L Term Loan (SOFR+525, 2030)", "Senior Secured First Lien", "Consumer Staples", "Level 3", Decimal("0.118"), Decimal("0.990")),
            ("MCP-L05", "NXTEN1", "NextGen Power & Grid Services 1L Loan (SOFR+550, 2029)", "Senior Secured First Lien", "Energy & Utilities", "Level 3", Decimal("0.112"), Decimal("0.980")),
            ("MCP-L06", "PRXUN2", "Praxis Cyber Defense Unitranche Facility (SOFR+675, 2029)", "Unitranche & Second Lien", "Technology", "Level 3", Decimal("0.105"), Decimal("0.972")),
            ("MCP-L07", "SOLMD2", "Solis Medical Devices 2L Term Loan (SOFR+725, 2028)", "Unitranche & Second Lien", "Healthcare", "Level 3", Decimal("0.088"), Decimal("0.965")),
            ("MCP-L08", "HRZFN2", "Horizon Specialty Insurance Senior Notes 8.75% (2028)", "Unitranche & Second Lien", "Financials", "Level 2", Decimal("0.062"), Decimal("0.995")),
            ("MCP-L09", "APXMZ3", "Apex Automated Warehousing Mezzanine Notes 11.5% (2030)", "Mezzanine & Equity Co-Invest", "Industrials", "Level 3", Decimal("0.065"), Decimal("0.940")),
            ("MCP-L10", "VRTXE3", "Vertex Healthcare Preferred Equity Co-Investment", "Mezzanine & Equity Co-Invest", "Healthcare", "Level 3", Decimal("0.045"), Decimal("0.860")),
        ]
    else:
        template = [
            ("594918104", "MSFT", "Microsoft Corporation", "Domestic Common Equity", "Technology", "Level 1", Decimal("0.140"), Decimal("0.740")),
            ("037833100", "AAPL", "Apple Inc.", "Domestic Common Equity", "Technology", "Level 1", Decimal("0.125"), Decimal("0.780")),
            ("67066G104", "NVDA", "NVIDIA Corporation", "Domestic Common Equity", "Technology", "Level 1", Decimal("0.115"), Decimal("0.620")),
            ("023135106", "AMZN", "Amazon.com, Inc.", "Domestic Common Equity", "Consumer Discretionary", "Level 1", Decimal("0.105"), Decimal("0.810")),
            ("46625H100", "JPM", "JPMorgan Chase & Co.", "Domestic Common Equity", "Financials", "Level 1", Decimal("0.095"), Decimal("0.840")),
            ("91324P102", "UNH", "UnitedHealth Group Incorporated", "Domestic Common Equity", "Healthcare", "Level 1", Decimal("0.085"), Decimal("0.880")),
            ("30231G102", "XOM", "Exxon Mobil Corporation", "Domestic Common Equity", "Energy", "Level 1", Decimal("0.075"), Decimal("0.890")),
            ("N07059210", "ASML", "ASML Holding N.V. (EUR)", "International Developed Equity", "Technology", "Level 1", Decimal("0.098"), Decimal("0.830")),
            ("H5833N103", "NOVN", "Novartis AG (CHF)", "International Developed Equity", "Healthcare", "Level 1", Decimal("0.092"), Decimal("0.870")),
            ("912828ZT0", "UST4.25", "U.S. Treasury Note 4.25% Due 05/15/2027", "U.S. Government Obligations", "Sovereign", "Level 2", Decimal("0.070"), Decimal("0.992")),
        ]

    rows = []
    allocated = Decimal("0")
    for idx, (sec_id, ticker, name, aclass, sector, lvl, weight, cost_ratio) in enumerate(template):
        if idx == len(template) - 1:
            mv = (total_investments_fv - allocated).quantize(Decimal("0.01"))
        else:
            mv = (total_investments_fv * weight).quantize(Decimal("0.01"))
            allocated += mv
        cost = (mv * cost_ratio).quantize(Decimal("0.01"))
        qty = (mv / Decimal("100")).quantize(Decimal("0.01"))
        rows.append(
            {
                "security_id": sec_id,
                "ticker": ticker,
                "security_name": name,
                "asset_class": aclass,
                "sector": sector,
                "fair_value_level": lvl,
                "quantity": qty,
                "cost_basis": cost,
                "market_value": mv,
            }
        )
    return rows


def _notes_for_fund(fund_name: str, is_private_credit: bool) -> list[tuple[str, str, str, str]]:
    if is_private_credit:
        return [
            (
                "note_1_organization",
                "Note 1 — Organization & Basis of Presentation",
                "Organization",
                (
                    "{{FUND_NAME}} (the \"Partnership\") is a Delaware limited partnership advised by "
                    "{{CLIENT_NAME}}. The Partnership is an investment company under FASB ASC Topic 946 "
                    "and prepares its financial statements in accordance with U.S. GAAP {{UNIT_SCALE_LABEL}}.\n\n"
                    "As of {{PERIOD_END}}, total Partners' Capital was {{NET_ASSETS}}, supported by "
                    "{{TOTAL_INVESTMENTS}} in portfolio investments across {{HOLDINGS_COUNT}} credit positions. "
                    "Financial statement layout and rounding rules are governed by template {{TEMPLATE_NAME}}."
                ),
            ),
            (
                "note_2_fair_value",
                "Note 2 — Fair Value Measurements (ASC 820)",
                "Valuation",
                (
                    "Substantially all senior secured direct lending facilities are valued using independent "
                    "third-party valuation specialists employing discounted cash flow and market-yield models.\n\n"
                    "As of {{PERIOD_END}}, Level 3 investments represented {{LEVEL_3_PCT}} of total portfolio "
                    "fair value ({{TOTAL_INVESTMENTS}}). Net investment income for the period was "
                    "{{NET_INVESTMENT_INCOME}} ({{NII_RATIO}} of average Partners' Capital)."
                ),
            ),
            (
                "note_3_fees",
                "Note 3 — Management Fees, Expense Cap & Related Party Transactions",
                "Fees & Expenses",
                (
                    "Pursuant to the Limited Partnership Agreement, {{CLIENT_NAME}} receives a contractual "
                    "management fee of {{ADVISORY_FEE_RATE}} per annum. For the period ended {{PERIOD_END}}, "
                    "management fee expense totaled {{MANAGEMENT_FEE_EXPENSE}}.\n\n"
                    "The Partnership's Gross Expense Ratio was {{GROSS_EXPENSE_RATIO}} and its Net Expense Ratio "
                    "after adviser reimbursements was {{NET_EXPENSE_RATIO}} (subject to the {{EXPENSE_CAP_RATE}} "
                    "contractual cap). Net Asset Value per limited partner unit stood at {{NAV_PER_SHARE}}."
                ),
            ),
        ]
    return [
        (
            "note_1_organization",
            "Note 1 — Organization & Significant Accounting Policies",
            "Organization",
            (
                "{{FUND_NAME}} (the \"Fund\") is a diversified open-end series registered under the "
                "Investment Company Act of 1940 and advised by {{CLIENT_NAME}}. These financial statements "
                "are presented in accordance with U.S. GAAP {{UNIT_SCALE_LABEL}}.\n\n"
                "As of {{PERIOD_END}}, Total Net Assets were {{NET_ASSETS}} ({{NAV_PER_SHARE}} per share), "
                "with {{TOTAL_INVESTMENTS}} invested across {{HOLDINGS_COUNT}} securities under template "
                "{{TEMPLATE_NAME}}."
            ),
        ),
        (
            "note_2_advisory_expenses",
            "Note 2 — Investment Advisory Agreement & Operating Expenses",
            "Fees & Expenses",
            (
                "{{CLIENT_NAME}} serves as investment adviser at an annual rate of {{ADVISORY_FEE_RATE}} of "
                "average daily net assets. For the reporting period ended {{PERIOD_END}}, advisory fees "
                "totaled {{MANAGEMENT_FEE_EXPENSE}} and Net Investment Income was {{NET_INVESTMENT_INCOME}}.\n\n"
                "The Fund's Net Expense Ratio was {{NET_EXPENSE_RATIO}} (Gross Expense Ratio: "
                "{{GROSS_EXPENSE_RATIO}}), translating to a hypothetical cost of {{COST_PER_10K}} per "
                "$10,000 invested. Level 3 holdings represented {{LEVEL_3_PCT}} of portfolio fair value."
            ),
        ),
    ]


async def seed_stp_showcase_for_session(session: AsyncSession, tenant: Tenant) -> None:
    """Idempotently seed the multi-client STP showcase into an active tenant-scoped session."""
    # 1. Seed 2 Global SYSTEM Templates
    sys_1940 = (
        await session.execute(
            select(ReportTemplate).where(ReportTemplate.code == "SYS-1940ACT-GAAP")
        )
    ).scalar_one_or_none()
    if sys_1940 is None:
        sys_1940 = ReportTemplate(
            tenant_id=tenant.id,
            code="SYS-1940ACT-GAAP",
            name="Global Standard · 1940 Act OEF/ETF GAAP",
            description="System-wide baseline template for SEC-registered open-end mutual funds and ETFs under ASC 946 & Reg S-X.",
            scope_level=TemplateScopeLevel.SYSTEM.value,
            regime="US_1940_ACT",
            formatting_json=dict(DEFAULT_FORMATTING),
            mapping_rules_json=list(DEFAULT_MAPPING_RULES),
            workpaper_rules_json=list(DEFAULT_WORKPAPER_RULES),
            style_overrides_json={
                "primary_color": "#0f172a",
                "accent_color": "#2563eb",
                "table_header_bg": "#0f172a",
            },
        )
        session.add(sys_1940)
        await session.flush()

    sys_priv = (
        await session.execute(
            select(ReportTemplate).where(ReportTemplate.code == "SYS-PRIVATE-ASC946")
        )
    ).scalar_one_or_none()
    if sys_priv is None:
        priv_fmt = dict(DEFAULT_FORMATTING)
        priv_fmt["unit_scale"] = "THOUSANDS"
        priv_fmt["section_labels"] = {
            "SOA_TITLE": "Statement of Assets, Liabilities and Partners' Capital",
            "SOO_TITLE": "Statement of Operations",
            "SCNA_TITLE": "Statement of Changes in Partners' Capital",
            "SOI_TITLE": "Consolidated Schedule of Investments",
            "NET_ASSETS_LABEL": "Partners' Capital",
        }
        sys_priv = ReportTemplate(
            tenant_id=tenant.id,
            code="SYS-PRIVATE-ASC946",
            name="Global Standard · Private Fund LP (ASC 946)",
            description="System-wide baseline template for Private Credit, PE, and Hedge Fund Limited Partnerships.",
            scope_level=TemplateScopeLevel.SYSTEM.value,
            regime="PRIVATE_EXEMPT",
            formatting_json=priv_fmt,
            mapping_rules_json=list(DEFAULT_MAPPING_RULES),
            workpaper_rules_json=list(DEFAULT_WORKPAPER_RULES),
            style_overrides_json={
                "primary_color": "#1e293b",
                "accent_color": "#4f46e5",
                "table_header_bg": "#1e293b",
            },
        )
        session.add(sys_priv)
        await session.flush()

    # 2. Seed Client Group 1: Meridian Credit Partners (Segregated Private Credit Group)
    mcp_group = (
        await session.execute(select(FundGroup).where(FundGroup.group_code == "MCP-PRIVATE"))
    ).scalar_one_or_none()
    if mcp_group is None:
        mcp_group = FundGroup(
            tenant_id=tenant.id,
            group_code="MCP-PRIVATE",
            client_name="Meridian Credit Partners",
            group_name="Meridian Private Credit Complex",
            regime="PRIVATE_EXEMPT",
            accounting_standard="US_GAAP_ASC946",
            isolation_namespace="grp://meridian-credit-partners",
        )
        session.add(mcp_group)
        await session.flush()

    mcp_tpl = (
        await session.execute(
            select(ReportTemplate).where(ReportTemplate.code == "GRP-MCP-CREDIT-LP")
        )
    ).scalar_one_or_none()
    if mcp_tpl is None:
        mcp_tpl = ReportTemplate(
            tenant_id=tenant.id,
            code="GRP-MCP-CREDIT-LP",
            name="Meridian Credit · Private Direct Lending LP",
            description="Client-segregated template for Meridian Credit Partners LP funds: ($ in thousands), Sector-grouped SOI, Partners' Capital labels, 150 bps fee workpaper.",
            scope_level=TemplateScopeLevel.CLIENT_GROUP.value,
            regime="PRIVATE_EXEMPT",
            parent_template_id=sys_priv.id,
            fund_group_id=mcp_group.id,
            formatting_json={
                "unit_scale": "THOUSANDS",
                "decimal_places": 0,
                "rounding_method": "LARGEST_REMAINDER",
                "negative_format": "PARENTHESES",
                "soi_grouping": "SECTOR",
                "section_labels": {
                    "SOA_TITLE": "Statement of Assets, Liabilities and Partners' Capital",
                    "SCNA_TITLE": "Statement of Changes in Partners' Capital",
                    "NET_ASSETS_LABEL": "Partners' Capital",
                },
            },
            mapping_rules_json=[],
            workpaper_rules_json=[
                {
                    "key": "wp_mgmt_fee",
                    "var_key": "MANAGEMENT_FEE_EXPENSE",
                    "name": "Management Fee Expense (150 bps)",
                    "category": "Fee Accruals",
                    "formula": "MANAGEMENT_FEES",
                    "unit": "currency",
                    "decimals": 0,
                    "parameters": {"contractual_fee_bps": 150},
                    "is_enabled": True,
                },
                {
                    "key": "wp_net_expense_ratio",
                    "var_key": "NET_EXPENSE_RATIO",
                    "name": "Net Expense Ratio (vs. 325 bps Cap)",
                    "category": "Ratios & Fees",
                    "formula": "TOTAL_EXPENSES / AVG_NET_ASSETS * 100",
                    "unit": "percent",
                    "decimals": 2,
                    "parameters": {"expense_cap_bps": 325},
                    "is_enabled": True,
                },
                {
                    "key": "wp_nav_per_share",
                    "var_key": "NAV_PER_SHARE",
                    "name": "NAV per Limited Partner Unit",
                    "category": "Capital & Valuation",
                    "formula": "NET_ASSETS / shares_outstanding",
                    "unit": "currency_exact",
                    "decimals": 2,
                    "parameters": {"shares_outstanding": 4000000},
                    "is_enabled": True,
                },
            ],
            style_overrides_json={
                "primary_color": "#0f2942",
                "accent_color": "#b45309",
                "table_header_bg": "#0f2942",
                "table_stripe_bg": "#f8fafc",
            },
        )
        session.add(mcp_tpl)
        await session.flush()
    mcp_group.default_template_id = mcp_tpl.id

    # 3. Seed Client Group 2: Vanguardia Registered Funds (Segregated 1940 Act Group)
    vrf_group = (
        await session.execute(select(FundGroup).where(FundGroup.group_code == "VRF-1940ACT"))
    ).scalar_one_or_none()
    if vrf_group is None:
        vrf_group = FundGroup(
            tenant_id=tenant.id,
            group_code="VRF-1940ACT",
            client_name="Vanguardia Registered Funds",
            group_name="Vanguardia 1940 Act Trust",
            regime="US_1940_ACT",
            accounting_standard="US_GAAP_ASC946",
            isolation_namespace="grp://vanguardia-registered-funds",
        )
        session.add(vrf_group)
        await session.flush()

    vrf_tpl = (
        await session.execute(
            select(ReportTemplate).where(ReportTemplate.code == "GRP-VRF-1940-GAAP")
        )
    ).scalar_one_or_none()
    if vrf_tpl is None:
        vrf_tpl = ReportTemplate(
            tenant_id=tenant.id,
            code="GRP-VRF-1940-GAAP",
            name="Vanguardia · 1940 Act Registered GAAP",
            description="Client-segregated template for Vanguardia Registered Funds: Exact dollars, Asset Class SOI, 65 bps advisory fee & 95 bps expense cap.",
            scope_level=TemplateScopeLevel.CLIENT_GROUP.value,
            regime="US_1940_ACT",
            parent_template_id=sys_1940.id,
            fund_group_id=vrf_group.id,
            formatting_json={
                "unit_scale": "EXACT",
                "decimal_places": 0,
                "rounding_method": "LARGEST_REMAINDER",
                "negative_format": "PARENTHESES",
                "soi_grouping": "ASSET_CLASS",
            },
            mapping_rules_json=[],
            workpaper_rules_json=[
                {
                    "key": "wp_mgmt_fee",
                    "var_key": "MANAGEMENT_FEE_EXPENSE",
                    "name": "Investment Advisory Fee Expense (65 bps)",
                    "category": "Fee Accruals",
                    "formula": "MANAGEMENT_FEES",
                    "unit": "currency",
                    "decimals": 0,
                    "parameters": {"contractual_fee_bps": 65},
                    "is_enabled": True,
                },
                {
                    "key": "wp_net_expense_ratio",
                    "var_key": "NET_EXPENSE_RATIO",
                    "name": "Net Expense Ratio (vs. 95 bps Cap)",
                    "category": "Ratios & Fees",
                    "formula": "TOTAL_EXPENSES / AVG_NET_ASSETS * 100",
                    "unit": "percent",
                    "decimals": 2,
                    "parameters": {"expense_cap_bps": 95},
                    "is_enabled": True,
                },
                {
                    "key": "wp_nav_per_share",
                    "var_key": "NAV_PER_SHARE",
                    "name": "Net Asset Value per Share",
                    "category": "Capital & Valuation",
                    "formula": "NET_ASSETS / shares_outstanding",
                    "unit": "currency_exact",
                    "decimals": 2,
                    "parameters": {"shares_outstanding": 25000000},
                    "is_enabled": True,
                },
            ],
            style_overrides_json={
                "primary_color": "#064e3b",
                "accent_color": "#0d9488",
                "table_header_bg": "#064e3b",
                "table_stripe_bg": "#f0fdf4",
            },
        )
        session.add(vrf_tpl)
        await session.flush()
    vrf_group.default_template_id = vrf_tpl.id

    # 4. Seed 5 Real-World Funds Across Both Segregated Client Groups
    funds_spec = [
        ("MCP-DL-04", "Meridian Direct Lending Fund IV, L.P.", "Meridian Credit Partners", "Private Credit LP", mcp_group, Decimal("1.00"), True, False),
        ("MCP-OC-02", "Meridian Opportunistic Credit Fund II, L.P.", "Meridian Credit Partners", "Private Credit LP", mcp_group, Decimal("0.64"), True, False),
        ("MCP-SF-01", "Meridian Specialty Finance Co-Invest, L.P.", "Meridian Credit Partners", "Private Credit Co-Invest", mcp_group, Decimal("0.38"), True, True),
        ("VRF-EQ-01", "Vanguardia Core Equity ETF", "Vanguardia Registered Funds", "1940 Act ETF", vrf_group, Decimal("1.00"), False, False),
        ("VRF-IG-02", "Vanguardia Investment Grade Bond Fund", "Vanguardia Registered Funds", "1940 Act Open-End Mutual Fund", vrf_group, Decimal("0.55"), False, False),
    ]

    for code, name, client, ftype, grp, scale, is_priv, has_fund_override in funds_spec:
        fund = (
            await session.execute(select(Fund).where(Fund.fund_code == code))
        ).scalar_one_or_none()
        if fund is None:
            fund = Fund(
                tenant_id=tenant.id,
                fund_code=code,
                name=name,
                client_name=client,
                series=grp.group_name,
                fund_type=ftype,
                lifecycle_status=FundLifecycleStatus.LIVE.value,
                publishing_mode=PublishingMode.FULL.value,
                base_currency="USD",
                fund_group_id=grp.id,
            )
            session.add(fund)
            await session.flush()
        else:
            fund.fund_group_id = grp.id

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
                tenant_id=tenant.id,
                fund_id=fund.id,
                period_label="December 31, 2025",
                period_start=date(2025, 1, 1),
                period_end=date(2025, 12, 31),
            )
            session.add(period)
            await session.flush()

        # Optional Fund-Level Override on MCP-SF-01 to demonstrate 3-tier inheritance!
        if has_fund_override and fund.template_override_id is None:
            ov_code = f"OV-{code}"
            ov = (
                await session.execute(select(ReportTemplate).where(ReportTemplate.code == ov_code))
            ).scalar_one_or_none()
            if ov is None:
                ov = ReportTemplate(
                    tenant_id=tenant.id,
                    code=ov_code,
                    name=f"{name} · Fund Override",
                    description="Fund-specific override: Exact dollars ($), Fair Value Level SOI grouping, 100 bps co-invest fee.",
                    scope_level=TemplateScopeLevel.FUND_OVERRIDE.value,
                    regime="PRIVATE_EXEMPT",
                    parent_template_id=mcp_tpl.id,
                    fund_group_id=mcp_group.id,
                    fund_id=fund.id,
                    formatting_json={
                        "unit_scale": "EXACT",
                        "soi_grouping": "FAIR_VALUE_LEVEL",
                    },
                    workpaper_rules_json=[
                        {
                            "key": "wp_mgmt_fee",
                            "var_key": "MANAGEMENT_FEE_EXPENSE",
                            "name": "Co-Invest Management Fee (100 bps)",
                            "category": "Fee Accruals",
                            "formula": "MANAGEMENT_FEES",
                            "unit": "currency",
                            "decimals": 0,
                            "parameters": {"contractual_fee_bps": 100},
                            "is_enabled": True,
                        }
                    ],
                )
                session.add(ov)
                await session.flush()
            fund.template_override_id = ov.id

        # Seed Raw Trial Balance + Holdings if not already seeded
        existing_batch = (
            await session.execute(
                select(IngestionBatch)
                .where(IngestionBatch.fund_id == fund.id)
                .limit(1)
            )
        ).scalar_one_or_none()

        if existing_batch is None:
            tb_data = _balanced_tb_rows(scale=scale, is_private_credit=is_priv)
            tb_batch = IngestionBatch(
                tenant_id=tenant.id,
                fund_id=fund.id,
                period_id=period.id,
                fund_group_id=grp.id,
                feed_type=FeedType.TRIAL_BALANCE.value,
                source_system="Advent Geneva GL" if is_priv else "State Street MCH GL",
                filename=f"{code.lower()}_trial_balance_2025Q4.xlsx",
                row_count=len(tb_data),
                status=BatchStatus.INGESTED.value,
                checksum_sha256=hashlib.sha256(f"tb:{code}:2025".encode()).hexdigest(),
            )
            session.add(tb_batch)
            await session.flush()

            total_inv = Decimal("0")
            for row in tb_data:
                if row["account_code"].startswith("11"):
                    total_inv += row["ending_balance"]
                session.add(
                    TrialBalanceEntry(
                        tenant_id=tenant.id,
                        batch_id=tb_batch.id,
                        fund_id=fund.id,
                        period_id=period.id,
                        account_code=row["account_code"],
                        account_name=row["account_name"],
                        account_category=row["account_category"],
                        currency="USD",
                        debit=row["debit"],
                        credit=row["credit"],
                        ending_balance=row["ending_balance"],
                        prior_balance=row["prior_balance"],
                        source_system=tb_batch.source_system,
                    )
                )

            hd_data = _holdings_for_fund(total_investments_fv=total_inv, is_private_credit=is_priv)
            hd_batch = IngestionBatch(
                tenant_id=tenant.id,
                fund_id=fund.id,
                period_id=period.id,
                fund_group_id=grp.id,
                feed_type=FeedType.HOLDINGS.value,
                source_system="Wall Street Office Loans" if is_priv else "State Street Custody",
                filename=f"{code.lower()}_holdings_2025Q4.csv",
                row_count=len(hd_data),
                status=BatchStatus.INGESTED.value,
                checksum_sha256=hashlib.sha256(f"hd:{code}:2025".encode()).hexdigest(),
            )
            session.add(hd_batch)
            await session.flush()

            for h in hd_data:
                session.add(
                    HoldingsEntry(
                        tenant_id=tenant.id,
                        batch_id=hd_batch.id,
                        fund_id=fund.id,
                        period_id=period.id,
                        security_id=h["security_id"],
                        ticker=h["ticker"],
                        security_name=h["security_name"],
                        asset_class=h["asset_class"],
                        sector=h["sector"],
                        country="United States",
                        currency="USD",
                        fair_value_level=h["fair_value_level"],
                        quantity=h["quantity"],
                        cost_basis=h["cost_basis"],
                        market_value=h["market_value"],
                    )
                )

            # Seed Footnotes containing live {{VAR_KEY}} monikers
            for idx, (nkey, ntitle, ncat, nbody) in enumerate(_notes_for_fund(name, is_priv)):
                session.add(
                    SidewinderNote(
                        tenant_id=tenant.id,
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

            # Execute real STP straight-through!
            await run_stp_for_fund(
                session,
                fund=fund,
                period_id=period.id,
                trigger_reason="stp.seed_showcase",
            )

    # 5. Seed Two Segregated Client Users (prove strict Client/Group Data Isolation)
    is_default_tenant = tenant.slug == "pennywise-admin"
    meridian_email = (
        "meridian.client@meridiancredit.com"
        if is_default_tenant
        else f"meridian.{tenant.slug}@meridiancredit.com"
    )
    vanguardia_email = (
        "vanguardia.client@vanguardiafunds.com"
        if is_default_tenant
        else f"vanguardia.{tenant.slug}@vanguardiafunds.com"
    )
    segregated_users: list[tuple[str, str, UUID]] = [
        (meridian_email, "Elena Rostova (Meridian Credit)", mcp_group.id),
        (vanguardia_email, "Marcus Vance (Vanguardia Funds)", vrf_group.id),
    ]
    for email, full_name, allowed_gid in segregated_users:
        existing_u = (
            await session.execute(select(User).where(User.email == email))
        ).scalar_one_or_none()
        if existing_u is None:
            session.add(
                User(
                    tenant_id=tenant.id,
                    email=email,
                    full_name=full_name,
                    role=UserRole.CLIENT.value,
                    password_hash=hash_password(DEMO_PASSWORD),
                    allowed_fund_group_ids_json=[str(allowed_gid)],
                )
            )
        else:
            existing_u.allowed_fund_group_ids_json = [str(allowed_gid)]


async def main() -> None:
    async with session_scope() as session:
        await enable_system_rls_bypass(session)
        tenant = (
            await session.execute(select(Tenant).where(Tenant.slug == "pennywise-admin"))
        ).scalar_one_or_none()
        if tenant is None:
            raise RuntimeError("Run app.scripts.seed first to initialize pennywise-admin tenant")
        await set_tenant_rls_context(session, tenant.id)
        await seed_stp_showcase_for_session(session, tenant)
    await dispose_engine()
    print("STP real-world showcase seeded successfully.")


if __name__ == "__main__":
    asyncio.run(main())
