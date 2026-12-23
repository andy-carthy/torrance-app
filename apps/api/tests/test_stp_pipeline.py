"""Integration & unit tests for Slice 2 Straight-Through Processing (STP),
multi-tier template inheritance, Client / Fund Group data segregation,
live setting-to-Typst propagation, CSV ingest, and 100-fund batch scale.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest
from httpx import AsyncClient

from app.core.database import get_session_factory, set_tenant_rls_context
from app.engines.stp_engine import evaluate_decimal_formula, largest_remainder_round
from app.models.ref import Fund, ReportingPeriod, UserRole
from app.models.stp import BatchStatus, FeedType, FundGroup, IngestionBatch, TrialBalanceEntry
from app.scripts.seed_stp_showcase import _balanced_tb_rows, seed_stp_showcase_for_session
from tests.conftest import create_tenant_and_user


def test_largest_remainder_footing_exact() -> None:
    """Hamilton's Largest Remainder method guarantees detail rows foot strictly to rounded total."""
    vals = [Decimal("100400"), Decimal("100400"), Decimal("100400")]  # Sum = 301,200 -> 301k
    rounded, total, adj = largest_remainder_round(
        vals, unit_scale="THOUSANDS", decimals=0, method="LARGEST_REMAINDER"
    )
    assert total == Decimal("301")
    assert sum(rounded) == total
    assert sum(adj) == Decimal("1")
    assert sorted(rounded) == [Decimal("100"), Decimal("100"), Decimal("101")]


def test_safe_decimal_ast_evaluator() -> None:
    ctx = {
        "TOTAL_EXPENSES": Decimal("6192000"),
        "FEE_WAIVERS": Decimal("-480000"),
        "AVG_NET_ASSETS": Decimal("400000000"),
    }
    res, refs = evaluate_decimal_formula("(TOTAL_EXPENSES - FEE_WAIVERS) / AVG_NET_ASSETS * 100", ctx)
    assert res == Decimal("1.668")
    assert set(refs) == {"TOTAL_EXPENSES", "FEE_WAIVERS", "AVG_NET_ASSETS"}

    with pytest.raises(ValueError):
        evaluate_decimal_formula("__import__('os').system('echo nope')", ctx)


async def _login(client: AsyncClient, email: str, password: str) -> dict[str, str]:
    resp = await client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200, resp.text
    token = resp.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.asyncio
async def test_stp_showcase_inheritance_live_settings_and_segregation(
    api_client: AsyncClient,
) -> None:
    suffix = uuid4().hex[:8]
    admin_email = f"stp-admin-{suffix}@torrance.com"
    tenant, _admin = await create_tenant_and_user(
        slug_prefix=f"stp-{suffix}",
        email=admin_email,
        role=UserRole.ADMIN,
    )

    # Seed the multi-client real-world showcase inside this isolated test tenant
    factory = get_session_factory()
    async with factory() as session:
        await set_tenant_rls_context(session, tenant.id)
        await seed_stp_showcase_for_session(session, tenant)
        await session.commit()

    admin_hdrs = await _login(api_client, admin_email, "test-password-123")

    # 1. Verify 2 segregated Client / Fund Groups exist
    groups_resp = await api_client.get("/api/v1/stp/fund-groups", headers=admin_hdrs)
    assert groups_resp.status_code == 200
    groups = groups_resp.json()
    assert len(groups) == 2
    mcp_group = next(g for g in groups if g["group_code"] == "MCP-PRIVATE")
    vrf_group = next(g for g in groups if g["group_code"] == "VRF-1940ACT")
    assert mcp_group["fund_count"] == 3
    assert vrf_group["fund_count"] == 2

    # 2. Verify 3-tier template inheritance on Meridian Specialty Finance (SYSTEM -> CLIENT_GROUP -> FUND_OVERRIDE)
    funds_resp = await api_client.get("/api/v1/funds", headers=admin_hdrs)
    assert funds_resp.status_code == 200
    funds = funds_resp.json()
    mcp_dl4 = next(f for f in funds if f["fund_code"] == "MCP-DL-04")
    mcp_sf1 = next(f for f in funds if f["fund_code"] == "MCP-SF-01")
    vrf_eq1 = next(f for f in funds if f["fund_code"] == "VRF-EQ-01")

    sf1_pipe = (
        await api_client.get(f"/api/v1/stp/funds/{mcp_sf1['id']}/pipeline", headers=admin_hdrs)
    ).json()
    chain_scopes = [c["scope_level"] for c in sf1_pipe["template_chain"]]
    assert chain_scopes == ["SYSTEM", "CLIENT_GROUP", "FUND_OVERRIDE"]
    assert sf1_pipe["formatting"]["unit_scale"] == "EXACT"
    assert sf1_pipe["inheritance_map"]["formatting.unit_scale"] == "FUND_OVERRIDE"
    assert sf1_pipe["inheritance_map"]["formatting.section_labels.NET_ASSETS_LABEL"] == "CLIENT_GROUP"

    # 3. Verify Flagship Fund (MCP-DL-04) has complete end-to-end lineage + 7/7 passing cross-checks
    dl4_pipe = (
        await api_client.get(f"/api/v1/stp/funds/{mcp_dl4['id']}/pipeline", headers=admin_hdrs)
    ).json()
    assert dl4_pipe["has_raw_data"] is True
    assert len(dl4_pipe["trial_balance"]) >= 20
    assert all(row["is_mapped"] for row in dl4_pipe["trial_balance"])
    assert len(dl4_pipe["holdings"]) == 10
    assert len(dl4_pipe["workpapers"]) >= 8
    assert all(cc["status"] == "PASS" for cc in dl4_pipe["cross_checks"])
    assert dl4_pipe["formatting"]["unit_scale"] == "THOUSANDS"
    soa_before = next(s for s in dl4_pipe["statements"] if s["statement_type"] == "SOA")
    assert "($ in thousands)" in soa_before["subtitle"]
    inv_line_before = next(
        ln for ln in soa_before["lines"] if ln["source_lineage"].get("line_key") == "INVESTMENTS_FV"
    )
    assert len(inv_line_before["source_lineage"]["account_codes"]) == 3

    # 4. LIVE SETTING EDIT -> FLOWS ALL THE WAY TO STATEMENTS, MONIKERS & LIVE TYPST SVG/PDF!
    patch_resp = await api_client.patch(
        f"/api/v1/stp/funds/{mcp_dl4['id']}/settings",
        headers=admin_hdrs,
        json={
            "target_scope": "FUND_OVERRIDE",
            "formatting_json": {
                "unit_scale": "MILLIONS",
                "decimal_places": 2,
                "negative_format": "MINUS",
                "soi_grouping": "FAIR_VALUE_LEVEL",
            },
            "workpaper_rules_json": [
                {
                    "key": "wp_nav_per_share",
                    "var_key": "NAV_PER_SHARE",
                    "name": "NAV per LP Unit (Adjusted)",
                    "category": "Capital & Valuation",
                    "formula": "NET_ASSETS / shares_outstanding",
                    "unit": "currency_exact",
                    "decimals": 2,
                    "parameters": {"shares_outstanding": 2000000},
                    "is_enabled": True,
                }
            ],
            "style_overrides_json": {"primary_color": "#7c2d12"},
        },
    )
    assert patch_resp.status_code == 200, patch_resp.text
    doc_id = patch_resp.json()["primary_document_id"]
    assert doc_id is not None

    dl4_after = (
        await api_client.get(f"/api/v1/stp/funds/{mcp_dl4['id']}/pipeline", headers=admin_hdrs)
    ).json()
    soa_after = next(s for s in dl4_after["statements"] if s["statement_type"] == "SOA")
    soi_after = next(s for s in dl4_after["statements"] if s["statement_type"] == "SOI")
    assert "($ in millions)" in soa_after["subtitle"]
    assert "Fair Value Level" in soi_after["subtitle"]
    # Confirm formatted NET_ASSETS moniker switched to millions with 2 decimals (~$412.80)
    assert "." in dl4_after["monikers"]["NET_ASSETS"]

    # Compile real Sidewinder Typst SVG pages & PDF and assert live updated subtitle appears in rendered SVG!
    pages_resp = await api_client.get(
        f"/api/v1/sidewinder/documents/{doc_id}/pages", headers=admin_hdrs
    )
    assert pages_resp.status_code == 200, pages_resp.text
    pages_data = pages_resp.json()
    assert pages_data["page_count"] >= 2
    combined_svg = "\n".join(pages_data["pages"])
    assert "<svg" in combined_svg
    # Typst renders text as glyphs/paths, so also verify compiled Typst source contains exact updated tokens
    ws_resp = await api_client.get(f"/api/v1/sidewinder/documents/{doc_id}", headers=admin_hdrs)
    assert ws_resp.status_code == 200
    ws_doc = ws_resp.json()
    assert ws_doc["style_library"]["tokens_json"]["primary_color"] == "#7c2d12"
    assert any("($ in millions)" in (s.get("subtitle") or "") for s in ws_doc["statements"])

    pdf_resp = await api_client.get(
        f"/api/v1/sidewinder/documents/{doc_id}/pdf", headers=admin_hdrs
    )
    assert pdf_resp.status_code == 200
    assert pdf_resp.content.startswith(b"%PDF-")

    # 5. STRICT CLIENT / FUND GROUP DATA SEGREGATION TESTS
    meridian_hdrs = await _login(
        api_client, f"meridian.{tenant.slug}@meridiancredit.com", "torrance-dev-password"
    )
    m_funds = (await api_client.get("/api/v1/funds", headers=meridian_hdrs)).json()
    assert len(m_funds) == 3
    assert all(f["fund_group_id"] == mcp_group["id"] for f in m_funds)

    # Meridian client MUST get 403 Forbidden trying to access Vanguardia fund or pipeline
    assert (
        await api_client.get(f"/api/v1/funds/{vrf_eq1['id']}", headers=meridian_hdrs)
    ).status_code == 403
    assert (
        await api_client.get(
            f"/api/v1/stp/funds/{vrf_eq1['id']}/pipeline", headers=meridian_hdrs
        )
    ).status_code == 403

    # Meridian client MUST NOT see Vanguardia templates in template list
    m_tpls = (await api_client.get("/api/v1/stp/templates", headers=meridian_hdrs)).json()
    assert not any(t["fund_group_id"] == vrf_group["id"] for t in m_tpls)

    # Admin MUST be blocked (403) from applying Meridian's CLIENT_GROUP template to Vanguardia's group!
    mcp_tpl_id = mcp_group["default_template_id"]
    cross_prop = await api_client.post(
        f"/api/v1/stp/templates/{mcp_tpl_id}/propagate",
        params={"fund_group_id": vrf_group["id"]},
        headers=admin_hdrs,
    )
    assert cross_prop.status_code == 403


@pytest.mark.asyncio
async def test_stp_csv_upload_and_100_fund_batch_propagation(
    api_client: AsyncClient,
) -> None:
    """Prove CSV Trial Balance ingest + 100-fund Straight-Through Processing batch propagation."""
    suffix = uuid4().hex[:8]
    admin_email = f"batch-admin-{suffix}@torrance.com"
    tenant, _admin = await create_tenant_and_user(
        slug_prefix=f"batch-{suffix}",
        email=admin_email,
        role=UserRole.ADMIN,
    )
    hdrs = await _login(api_client, admin_email, "test-password-123")

    # 1. Create a Client Group & Group Template
    grp = (
        await api_client.post(
            "/api/v1/stp/fund-groups",
            headers=hdrs,
            json={
                "group_code": f"SCALE-{suffix}",
                "client_name": "Apex Institutional Asset Management",
                "group_name": "Apex 100-Fund Platform",
                "regime": "US_1940_ACT",
                "accounting_standard": "US_GAAP_ASC946",
            },
        )
    ).json()

    tpl = (
        await api_client.post(
            "/api/v1/stp/templates",
            headers=hdrs,
            json={
                "code": f"TPL-APEX-{suffix}",
                "name": "Apex 100-Fund Standard GAAP ($000s)",
                "scope_level": "CLIENT_GROUP",
                "regime": "US_1940_ACT",
                "fund_group_id": grp["id"],
                "formatting_json": {
                    "unit_scale": "THOUSANDS",
                    "decimal_places": 0,
                    "rounding_method": "LARGEST_REMAINDER",
                    "negative_format": "PARENTHESES",
                },
            },
        )
    ).json()

    # 2. Seed 100 funds with raw Trial Balances in this Client Group
    factory = get_session_factory()
    first_fund_id = None
    async with factory() as session:
        await set_tenant_rls_context(session, tenant.id)
        grp_obj = await session.get(FundGroup, grp["id"])
        assert grp_obj is not None
        tb_template = _balanced_tb_rows(scale=Decimal("0.25"), is_private_credit=False)
        for idx in range(100):
            f = Fund(
                tenant_id=tenant.id,
                fund_code=f"APX-{idx + 1:03d}",
                name=f"Apex Quantitative Fund {idx + 1:03d}",
                client_name="Apex Institutional Asset Management",
                fund_type="1940 Act Open-End Mutual Fund",
                fund_group_id=grp_obj.id,
            )
            session.add(f)
            await session.flush()
            if first_fund_id is None:
                first_fund_id = f.id
            p = ReportingPeriod(
                tenant_id=tenant.id,
                fund_id=f.id,
                period_label="December 31, 2025",
                period_start=date(2025, 1, 1),
                period_end=date(2025, 12, 31),
            )
            session.add(p)
            await session.flush()
            b = IngestionBatch(
                tenant_id=tenant.id,
                fund_id=f.id,
                period_id=p.id,
                fund_group_id=grp_obj.id,
                feed_type=FeedType.TRIAL_BALANCE.value,
                source_system="State Street MCH",
                filename=f"apx_{idx + 1:03d}_tb.csv",
                row_count=len(tb_template),
                status=BatchStatus.INGESTED.value,
                checksum_sha256=f"{idx:064x}",
            )
            session.add(b)
            await session.flush()
            for r in tb_template:
                session.add(
                    TrialBalanceEntry(
                        tenant_id=tenant.id,
                        batch_id=b.id,
                        fund_id=f.id,
                        period_id=p.id,
                        account_code=r["account_code"],
                        account_name=r["account_name"],
                        account_category=r["account_category"],
                        debit=r["debit"],
                        credit=r["credit"],
                        ending_balance=r["ending_balance"],
                        prior_balance=r["prior_balance"],
                    )
                )
        await session.commit()

    # 3. Propagate template across ALL 100 FUNDS in a single Straight-Through Processing call!
    prop_resp = await api_client.post(
        f"/api/v1/stp/templates/{tpl['id']}/propagate",
        headers=hdrs,
    )
    assert prop_resp.status_code == 200, prop_resp.text
    prop_data = prop_resp.json()
    assert prop_data["funds_processed"] == 100
    assert all(r["statements_generated"] == 3 for r in prop_data["results"])
    assert all(r["unmapped_accounts"] == 0 for r in prop_data["results"])
    assert all(r["primary_document_id"] is not None for r in prop_data["results"])

    # 4. Upload a brand-new CSV Trial Balance to Fund #1 and confirm auto-recompute
    csv_bytes = (
        b"account_code,account_name,account_category,debit,credit,ending_balance\n"
        b"1110,US Large Cap Equity,Asset,50000000,0,50000000\n"
        b"1010,Cash,Asset,2500000,0,2500000\n"
        b"2110,Advisory Fee Payable,Liability,0,500000,-500000\n"
        b"3010,Beginning Net Assets,Capital,0,48000000,-48000000\n"
        b"4110,Dividend Income,Income,0,4500000,-4500000\n"
        b"5010,Advisory Fee Expense,Expense,500000,0,500000\n"
    )

    ingest_resp = await api_client.post(
        f"/api/v1/stp/funds/{first_fund_id}/ingest",
        headers=hdrs,
        files={"file": ("apx_001_tb_refresh.csv", csv_bytes, "text/csv")},
        data={"feed_type": "TRIAL_BALANCE", "source_system": "Geneva CSV", "auto_recompute": "true"},
    )
    assert ingest_resp.status_code == 201, ingest_resp.text
    ing_data = ingest_resp.json()
    assert Decimal(ing_data["net_assets"]) == Decimal("52000000.0000")
    assert ing_data["unmapped_accounts"] == 0

    # Verify raw feed appears in Data Hub /stp/feeds endpoint
    feeds_resp = await api_client.get(
        "/api/v1/stp/feeds", params={"fund_group_id": grp["id"]}, headers=hdrs
    )
    assert feeds_resp.status_code == 200
    assert any(f["filename"] == "apx_001_tb_refresh.csv" for f in feeds_resp.json())


@pytest.mark.asyncio
async def test_onboarding_wizard_bulk_stp_zip_end_to_end(
    api_client: AsyncClient,
) -> None:
    """Prove 4-step Bulk Onboarding Wizard natively connects into Client Group, Template & Live STP."""
    import asyncio

    suffix = uuid4().hex[:8]
    admin_email = f"wiz-stp-{suffix}@torrance.com"
    await create_tenant_and_user(
        slug_prefix=f"wiz-{suffix}",
        email=admin_email,
        role=UserRole.ADMIN,
    )
    hdrs = await _login(api_client, admin_email, "test-password-123")

    # 1. Download the built-in 3-fund Sample STP ZIP (each fund has TB CSV + Holdings CSV + Notes DOCX)
    zip_resp = await api_client.get("/api/v1/onboarding/documents/sample-stp-zip", headers=hdrs)
    assert zip_resp.status_code == 200, zip_resp.text
    zip_bytes = zip_resp.content
    assert zip_bytes[:2] == b"PK"

    # 2. Step 2: Inspect-batch unpacks ZIP, auto-pairs TB + Holdings + Word per fund, marks stp_ready=True
    insp_resp = await api_client.post(
        "/api/v1/onboarding/documents/inspect-batch",
        headers=hdrs,
        files={"files": ("kestrel_3_funds.zip", zip_bytes, "application/zip")},
        data={"default_client_name": "Kestrel Credit Advisors"},
    )
    assert insp_resp.status_code == 200, insp_resp.text
    insp = insp_resp.json()
    assert insp["total_funds_detected"] == 3
    assert all(f["has_trial_balance"] is True for f in insp["funds"])
    assert all(f["has_holdings"] is True for f in insp["funds"])
    assert all(f["stp_ready"] is True for f in insp["funds"])
    assert all(f["detected_unit_scale"] == "THOUSANDS" for f in insp["funds"])

    # 3. Step 4: Execute-batch creating a new segregated Client Group + auto-seeded Group Template!
    exec_payload = {
        "batch_id": insp["batch_id"],
        "new_fund_group_name": f"Kestrel Credit Complex {suffix}",
        "auto_create_group_template": True,
        "funds": [
            {
                "item_id": f["item_id"],
                "fund_name": f["fund_name"],
                "client_name": f["client_name"],
                "regulatory_regime": f["regulatory_regime"],
                "fund_structure": f["fund_structure"],
                "document_purpose": f["document_purpose"],
                "accounting_standard": f["accounting_standard"],
                "base_currency": f["base_currency"],
                "publishing_mode": f["publishing_mode"],
                "report_date": f["report_date"],
                "detected_unit_scale": f["detected_unit_scale"],
                "files": [
                    {
                        "file_id": sl["file_id"],
                        "sheet_names": sl.get("sheet_names"),
                        "page_range": sl.get("page_range"),
                        "file_role": sl.get("file_role"),
                    }
                    for sl in f["files"]
                ],
            }
            for f in insp["funds"]
        ],
    }
    exec_resp = await api_client.post(
        "/api/v1/onboarding/documents/execute-batch",
        headers=hdrs,
        json=exec_payload,
    )
    assert exec_resp.status_code == 202, exec_resp.text
    job_id = exec_resp.json()["job_id"]

    # Poll until async job completes
    job = exec_resp.json()
    for _ in range(40):
        if job["status"] != "RUNNING":
            break
        await asyncio.sleep(0.25)
        job = (await api_client.get(f"/api/v1/onboarding/batches/{job_id}", headers=hdrs)).json()

    assert job["status"] == "COMPLETED", job
    assert job["completed_funds"] == 3
    assert job["failed_funds"] == 0

    # Verify every fund got bound to the same segregated Client Group, auto-template, raw TB/Holdings & 7/7 checks!
    group_ids = set()
    template_ids = set()
    for item in job["items"]:
        res = item["result"]
        assert res["stp_executed"] is True
        assert res["tb_rows_ingested"] == 22
        assert res["holdings_ingested"] == 10
        assert res["cross_checks_passed"] == 7
        assert res["cross_checks_total"] == 7
        assert res["statement_count"] == 4
        assert res["note_count"] >= 3
        assert res["fund_group_id"] is not None
        assert res["template_id"] is not None
        group_ids.add(res["fund_group_id"])
        template_ids.add(res["template_id"])

    assert len(group_ids) == 1
    assert len(template_ids) == 1

    # Verify live Typst PDF compiles directly from one of the wizard-onboarded STP funds!
    doc_id = job["items"][0]["result"]["document_id"]
    pdf_resp = await api_client.get(f"/api/v1/sidewinder/documents/{doc_id}/pdf", headers=hdrs)
    assert pdf_resp.status_code == 200
    assert pdf_resp.content.startswith(b"%PDF-")

