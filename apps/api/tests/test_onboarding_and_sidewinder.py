from uuid import uuid4

from httpx import AsyncClient

from app.models.ref import UserRole
from tests.conftest import create_tenant_and_user

SAMPLE_NCSR_HTML = b"""<!DOCTYPE html>
<html>
<head>
<style>
  body { font-family: Georgia, serif; color: #1b2a4a; }
  h2 { color: #0b3d91; }
  th { background-color: #0b3d91; color: #ffffff; }
  .accent { color: #2b6cb0; }
</style>
</head>
<body>
  <h1>Overlook Global Equity Fund</h1>
  <h2>Statement of Assets and Liabilities</h2>
  <table>
    <tr><th>Account</th><th>December 31, 2024</th></tr>
    <tr><td>Assets</td><td></td></tr>
    <tr><td>Investments in securities, at value</td><td>$ 462,698,500</td></tr>
    <tr><td>Cash and cash equivalents</td><td>$ 20,088,465</td></tr>
    <tr><td>Total Assets</td><td>$ 482,786,965</td></tr>
    <tr><td>Liabilities</td><td></td></tr>
    <tr><td>Investment advisory fee payable</td><td>$ 590,000</td></tr>
    <tr><td>Total Liabilities</td><td>$ 590,000</td></tr>
    <tr><td>Net Assets</td><td>$ 482,196,965</td></tr>
  </table>

  <h2>Statement of Operations</h2>
  <table>
    <tr><th>Item</th><th>Year Ended Dec 31, 2024</th></tr>
    <tr><td>Investment Income</td><td>$ 6,458,420</td></tr>
    <tr><td>Advisory Fees</td><td>$ 3,200,000</td></tr>
    <tr><td>Total Expenses</td><td>$ 4,100,000</td></tr>
    <tr><td>Net Investment Income</td><td>$ 2,358,420</td></tr>
  </table>

  <h3>Note 1 - Organization and Significant Accounting Policies</h3>
  <p>Overlook Global Equity Fund is registered under the Investment Company Act of 1940 as a diversified, open-end management investment company. The financial statements are prepared in conformity with U.S. GAAP under ASC Topic 946.</p>

  <h3>Note 2 - Investment Advisory Fees</h3>
  <p>Overlook Capital Advisors receives an annual investment advisory fee at a rate of 0.65% of average daily net assets, accrued daily and paid monthly.</p>
</body>
</html>
"""

SAMPLE_PROSPECTUS_HTML = b"""<!DOCTYPE html>
<html>
<head>
<style>
  body { font-family: Arial, sans-serif; color: #1e293b; }
  h2 { color: #1e3a8a; }
  .highlight { color: #059669; }
</style>
</head>
<body>
  <h1>Overlook Index ETF</h1>
  <h2>Fees and Expenses of the Fund</h2>
  <table>
    <tr><th>Annual Fund Operating Expenses</th><th>Class A</th><th>Institutional</th></tr>
    <tr><td>Management Fees</td><td>0.35%</td><td>0.25%</td></tr>
    <tr><td>Other Expenses</td><td>0.10%</td><td>0.05%</td></tr>
    <tr><td>Total Annual Fund Operating Expenses</td><td>0.45%</td><td>0.30%</td></tr>
  </table>

  <h2>Example of Expenses</h2>
  <table>
    <tr><th>Share Class</th><th>1 Year</th><th>3 Years</th><th>5 Years</th><th>10 Years</th></tr>
    <tr><td>Class A</td><td>$46</td><td>$144</td><td>$252</td><td>$567</td></tr>
    <tr><td>Institutional</td><td>$31</td><td>$97</td><td>$169</td><td>$381</td></tr>
  </table>

  <h3>Investment Objective</h3>
  <p>Overlook Index ETF seeks to track the performance of a benchmark index that measures the investment return of large-capitalization U.S. equities.</p>

  <h3>Principal Investment Strategies</h3>
  <p>The Fund employs an indexing investment approach designed to track the performance of the S&amp;P 500 Index by investing substantially all of its assets in the stocks that make up the Index.</p>

  <h3>Principal Risks</h3>
  <p>Stock market risk is the chance that stock prices overall will decline. Market values of securities can fluctuate significantly over short or extended periods.</p>

  <h3>Investment Adviser</h3>
  <p>Overlook Capital Advisors serves as the investment adviser and receives a management fee of 0.35% of average daily net assets.</p>
</body>
</html>
"""


async def test_ncsr_onboarding_to_sidewinder_typst_svg_and_pdf(api_client: AsyncClient) -> None:
    suffix = uuid4().hex[:8]
    email = f"onboard-ncsr-{suffix}@torrance.com"
    await create_tenant_and_user(
        slug_prefix=f"ncsr-{suffix}", email=email, role=UserRole.ADMIN
    )
    token = (
        await api_client.post(
            "/api/v1/auth/login", json={"email": email, "password": "test-password-123"}
        )
    ).json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    # 1. Import N-CSR HTML filing
    resp = await api_client.post(
        "/api/v1/onboarding/sec/import-html",
        headers=headers,
        data={
            "cik": "0000881234",
            "entity_name": "Overlook Global Equity Fund",
            "form_type": "N-CSR",
            "filing_category": "N_CSR",
            "accession_number": f"0000881234-25-{suffix}",
            "report_date": "2024-12-31",
        },
        files={"file": ("ncsr.htm", SAMPLE_NCSR_HTML, "text/html")},
    )
    assert resp.status_code == 201
    summary = resp.json()
    assert summary["lifecycle_status"] == "CONFIGURING"
    assert summary["statement_count"] == 2
    assert summary["note_count"] >= 2
    assert summary["moniker_count"] >= 3
    doc_id = summary["document_id"]

    # 2. Fetch Sidewinder document workspace
    ws_resp = await api_client.get(f"/api/v1/sidewinder/documents/{doc_id}", headers=headers)
    assert ws_resp.status_code == 200
    ws = ws_resp.json()
    assert ws["document_type"] == "SHAREHOLDER_REPORT"
    assert ws["style_library"]["tokens_json"]["font_family"] == "Liberation Serif"
    assert ws["style_library"]["tokens_json"]["primary_color"] == "#0b3d91"
    assert ws["moniker_values"]["ADVISORY_FEE_RATE"] == "0.65%"
    assert ws["moniker_values"]["NET_ASSETS"] == "$482,196,965.00"

    # 3. Compile real SVG pages via Typst
    pages_resp = await api_client.get(
        f"/api/v1/sidewinder/documents/{doc_id}/pages", headers=headers
    )
    assert pages_resp.status_code == 200
    pages_body = pages_resp.json()
    assert pages_body["page_count"] >= 1
    assert "<svg" in pages_body["pages"][0]

    # 4. Download real print-ready PDF via Typst
    pdf_resp = await api_client.get(
        f"/api/v1/sidewinder/documents/{doc_id}/pdf", headers=headers
    )
    assert pdf_resp.status_code == 200
    assert pdf_resp.headers["content-type"] == "application/pdf"
    assert pdf_resp.content.startswith(b"%PDF-")
    assert len(pdf_resp.content) > 5000


async def test_prospectus_import_live_edits_and_rls_isolation(api_client: AsyncClient) -> None:
    suffix = uuid4().hex[:8]
    email_a = f"pros-a-{suffix}@torrance.com"
    email_b = f"pros-b-{suffix}@torrance.com"
    await create_tenant_and_user(
        slug_prefix=f"pa-{suffix}", email=email_a, role=UserRole.ADMIN
    )
    await create_tenant_and_user(
        slug_prefix=f"pb-{suffix}", email=email_b, role=UserRole.ADMIN
    )

    token_a = (
        await api_client.post(
            "/api/v1/auth/login", json={"email": email_a, "password": "test-password-123"}
        )
    ).json()["access_token"]
    token_b = (
        await api_client.post(
            "/api/v1/auth/login", json={"email": email_b, "password": "test-password-123"}
        )
    ).json()["access_token"]
    headers_a = {"Authorization": f"Bearer {token_a}"}
    headers_b = {"Authorization": f"Bearer {token_b}"}

    # 1. Import Prospectus (485BPOS)
    resp = await api_client.post(
        "/api/v1/onboarding/sec/import-html",
        headers=headers_a,
        data={
            "cik": "0000991234",
            "entity_name": "Overlook Index ETF",
            "form_type": "485BPOS",
            "filing_category": "PROSPECTUS",
            "accession_number": f"0000991234-25-{suffix}",
            "report_date": "2025-01-31",
        },
        files={"file": ("prospectus.htm", SAMPLE_PROSPECTUS_HTML, "text/html")},
    )
    assert resp.status_code == 201
    doc_id = resp.json()["document_id"]
    style_id = resp.json()["style_library_id"]

    ws = (await api_client.get(f"/api/v1/sidewinder/documents/{doc_id}", headers=headers_a)).json()
    assert ws["document_type"] == "PROSPECTUS"
    stmt_types = {s["statement_type"] for s in ws["statements"]}
    assert "FEE_TABLE" in stmt_types
    assert "EXPENSE_EXAMPLE" in stmt_types
    assert len(ws["notes"]) >= 3

    # 2. Edit Style Library & Note & Monikers -> re-render Typst cleanly
    style_upd = await api_client.patch(
        f"/api/v1/sidewinder/styles/{style_id}",
        headers=headers_a,
        json={"tokens_json": {"primary_color": "#065f46", "base_font_pt": 10.0}},
    )
    assert style_upd.status_code == 200
    assert style_upd.json()["tokens_json"]["primary_color"] == "#065f46"

    note_id = ws["notes"][0]["id"]
    note_upd = await api_client.patch(
        f"/api/v1/sidewinder/notes/{note_id}",
        headers=headers_a,
        json={"body_template": "{{FUND_NAME}} tracks U.S. equities with fee {{ADVISORY_FEE_RATE}}."},
    )
    assert note_upd.status_code == 200

    pages_resp = await api_client.get(
        f"/api/v1/sidewinder/documents/{doc_id}/pages", headers=headers_a
    )
    assert pages_resp.status_code == 200
    assert pages_resp.json()["page_count"] >= 1

    # 3. Tenant B cannot access Tenant A's Sidewinder document (PostgreSQL RLS)
    rls_blocked = await api_client.get(
        f"/api/v1/sidewinder/documents/{doc_id}", headers=headers_b
    )
    assert rls_blocked.status_code == 404


async def test_change_password_flow(api_client: AsyncClient) -> None:
    suffix = uuid4().hex[:8]
    email = f"pwd-{suffix}@torrance.com"
    await create_tenant_and_user(
        slug_prefix=f"pwd-{suffix}", email=email, role=UserRole.ADMIN
    )

    token = (
        await api_client.post(
            "/api/v1/auth/login", json={"email": email, "password": "test-password-123"}
        )
    ).json()["access_token"]
    chg = await api_client.post(
        "/api/v1/auth/change-password",
        headers={"Authorization": f"Bearer {token}"},
        json={"current_password": "test-password-123", "new_password": "NewSecurePassword2026!"},
    )
    assert chg.status_code == 200

    old_fail = await api_client.post(
        "/api/v1/auth/login", json={"email": email, "password": "test-password-123"}
    )
    assert old_fail.status_code == 401

    new_ok = await api_client.post(
        "/api/v1/auth/login", json={"email": email, "password": "NewSecurePassword2026!"}
    )
    assert new_ok.status_code == 200


async def test_multifund_deep_ncsr_harvest_beyond_2500kb(api_client: AsyncClient) -> None:
    """Verify full-document multi-fund discovery, >2.5MB offset slicing, unit scaling, and lettered Notes."""
    suffix = uuid4().hex[:8]
    email = f"multifund-{suffix}@torrance.com"
    await create_tenant_and_user(
        slug_prefix=f"mf-{suffix}", email=email, role=UserRole.ADMIN
    )
    token = (
        await api_client.post(
            "/api/v1/auth/login", json={"email": email, "password": "test-password-123"}
        )
    ).json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    # Simulate a realistic multi-megabyte TSR + Schedule of Investments prelude (> 2.6MB before Item 7!)
    big_prelude = ("<!-- tsr-and-soi-padding -->" * 100_000).encode("utf-8")
    multi_fund_html = (
        b"<!DOCTYPE html><html><head><style>body{font-family:Arial;color:#005a32;}</style></head><body>"
        + big_prelude
        + b"""
        <div>Alpha 500 Index Fund</div>
        <div>Statement of Assets and Liabilities</div>
        <div>As of June 30, 2026</div>
        <table>
          <tr><td>($000s, except shares and per-share amounts)</td><td>Amount</td></tr>
          <tr><td>Assets</td><td></td></tr>
          <tr><td>Total Assets</td><td>100,000</td></tr>
          <tr><td>Total Liabilities</td><td>2,000</td></tr>
          <tr><td>Net Assets</td><td>98,000</td></tr>
        </table>
        <div>Notes to Financial Statements</div>
        <div><div style="float:left">A.</div><div style="float:left">Alpha 500 Index Fund follows U.S. GAAP significant accounting policies.</div></div>
        <div><div style="float:left">B.</div><div style="float:left">Advisory fee is 0.05% of net assets.</div></div>
        """
        + (b"<!-- fund-gap -->" * 2000)
        + b"""
        <div>Beta Growth Index Fund</div>
        <div>Statement of Assets and Liabilities</div>
        <div>As of June 30, 2026</div>
        <table>
          <tr><td>($000s, except shares and per-share amounts)</td><td>Amount</td></tr>
          <tr><td>Assets</td><td></td></tr>
          <tr><td>Investments in Securities</td><td>250,500</td></tr>
          <tr><td>Total Assets</td><td>255,000</td></tr>
          <tr><td>Total Liabilities</td><td>5,000</td></tr>
          <tr><td>Net Assets</td><td>250,000</td></tr>
        </table>
        <div>Statement of Operations</div>
        <table>
          <tr><td>Six Months Ended June 30, 2026 ($000)</td><td>Amount</td></tr>
          <tr><td>Investment Income</td><td></td></tr>
          <tr><td>Dividends</td><td>4,200</td></tr>
          <tr><td>Total Expenses</td><td>200</td></tr>
          <tr><td>Net Investment Income</td><td>4,000</td></tr>
        </table>
        <div>Statement of Changes in Net Assets</div>
        <table>
          <tr><td>Line Item</td><td>Six Months Ended June 30, 2026</td><td>Year Ended December 31, 2025</td></tr>
          <tr><td>Net Investment Income</td><td>4,000</td><td>7,500</td></tr>
          <tr><td>Increase (Decrease) in Net Assets</td><td>12,000</td><td>24,000</td></tr>
        </table>
        <div>Financial Highlights</div>
        <table>
          <tr><td>For a Share Outstanding</td><td>Six Months Ended June 30, 2026</td><td>Year Ended December 31,</td></tr>
          <tr><td>2025</td><td>2024</td><td>2023</td></tr>
          <tr><td>Net Asset Value, Beginning of Period</td><td>$100.00</td><td>$92.00</td><td>$85.00</td><td>$78.00</td></tr>
          <tr><td>Net Asset Value, End of Period</td><td>$108.50</td><td>$100.00</td><td>$92.00</td><td>$85.00</td></tr>
          <tr><td>Total Return</td><td>8.50%</td><td>9.10%</td><td>8.24%</td><td>8.97%</td></tr>
        </table>
        <div>Notes to Financial Statements</div>
        <div><div style="float:left">A.</div><div style="float:left">Beta Growth Index Fund prepares financial statements in conformity with U.S. GAAP significant accounting policies.</div></div>
        <div><div style="float:left">B.</div><div style="float:left">The adviser provides investment advisory services under a Funds' Service Agreement at 0.12% per annum.</div></div>
        <div><div style="float:left">C.</div><div style="float:left">Management has determined that no subsequent events occurred requiring adjustment.</div></div>
        </body></html>
        """
    )

    resp = await api_client.post(
        "/api/v1/onboarding/sec/import-html",
        headers=headers,
        data={
            "cik": "0000777888",
            "entity_name": "Multi-Fund Index Trust",
            "form_type": "N-CSRS",
            "filing_category": "N_CSR",
            "accession_number": f"0000777888-26-{suffix}",
            "report_date": "2026-06-30",
            "fund_section_index": "1",
        },
        files={"file": ("multifund.htm", multi_fund_html, "text/html")},
    )
    assert resp.status_code == 201
    summary = resp.json()
    assert summary["fund_name"] == "Beta Growth Index Fund"
    assert summary["fund_code"].endswith("-F2")
    assert summary["statement_count"] == 4
    assert summary["note_count"] == 3

    doc_id = summary["document_id"]
    ws = (await api_client.get(f"/api/v1/sidewinder/documents/{doc_id}", headers=headers)).json()
    stmt_types = [s["statement_type"] for s in ws["statements"]]
    assert stmt_types == ["SOA", "SOO", "SCNA", "FINANCIAL_HIGHLIGHTS"]
    # ($000s) scale multiplied cleanly into exact dollar monikers
    assert ws["moniker_values"]["NET_ASSETS"] == "$250,000,000.00"
    assert ws["moniker_values"]["TOTAL_ASSETS"] == "$255,000,000.00"
    assert ws["moniker_values"]["NET_INVESTMENT_INCOME"] == "$4,000,000.00"
    assert ws["moniker_values"]["ADVISORY_FEE_RATE"] == "0.12%"
    assert ws["statements"][0]["columns_json"] == ["Line Item", "Amount"]

    pages_resp = await api_client.get(
        f"/api/v1/sidewinder/documents/{doc_id}/pages", headers=headers
    )
    assert pages_resp.status_code == 200
    assert pages_resp.json()["page_count"] >= 1


async def test_n1a_per_class_tsr_harvest_and_delete(api_client: AsyncClient) -> None:
    """Verify N-1A N-CSR builds a dedicated Sidewinder TSR per share class + NOTE 1— parsing + DELETE."""
    suffix = uuid4().hex[:8]
    email = f"tsr-{suffix}@torrance.com"
    await create_tenant_and_user(slug_prefix=f"tsr-{suffix}", email=email, role=UserRole.ADMIN)
    token = (
        await api_client.post(
            "/api/v1/auth/login", json={"email": email, "password": "test-password-123"}
        )
    ).json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    n1a_html = (
        "<!DOCTYPE html><html><head><style>body{font-family:Arial;color:#001f5b;}</style></head><body>"
        """
        <div>Item 1. Reports to Stockholders. Rule 30e-1 open-end report.</div>
        <div>Invesco Sample Bond Fund</div>
        <div>Class A : SBFAX</div>
        <div>SEMI-ANNUAL SHAREHOLDER REPORT | August 31, 2026</div>
        <p>This semi-annual shareholder report contains important information about Invesco Sample Bond Fund for the period ended August 31, 2026.</p>
        <h3>What were the Fund costs for the last six months?</h3>
        <table>
          <tr><th>Fund (Class)</th><th>Costs of a $10,000 investment</th><th>Costs paid as a percentage of a $10,000 investment</th></tr>
          <tr><td>Invesco Sample Bond Fund (Class A)</td><td>$35</td><td>0.70%</td></tr>
        </table>
        <table>
          <tr><td>Fund net assets</td><td>$1,250,000,000</td></tr>
          <tr><td>Total number of portfolio holdings</td><td>412</td></tr>
          <tr><td>Portfolio turnover rate</td><td>85%</td></tr>
        </table>
        """
        + ("<!-- tsr-sep -->" * 400)
        + """
        <div>Invesco Sample Bond Fund</div>
        <div>Class R6 : SBFRX</div>
        <div>SEMI-ANNUAL SHAREHOLDER REPORT | August 31, 2026</div>
        <p>This semi-annual shareholder report contains important information about Invesco Sample Bond Fund for the period ended August 31, 2026.</p>
        <h3>What were the Fund costs for the last six months?</h3>
        <table>
          <tr><th>Fund (Class)</th><th>Costs of a $10,000 investment</th><th>Costs paid as a percentage of a $10,000 investment</th></tr>
          <tr><td>Invesco Sample Bond Fund (Class R6)</td><td>$18</td><td>0.36%</td></tr>
        </table>
        <table>
          <tr><td>Fund net assets</td><td>$1,250,000,000</td></tr>
          <tr><td>Total number of portfolio holdings</td><td>412</td></tr>
          <tr><td>Portfolio turnover rate</td><td>85%</td></tr>
        </table>
        """
        + ("<!-- item7-sep -->" * 600)
        + """
        <div>Item 7. Financial Statements and Financial Highlights</div>
        <div>Invesco Sample Bond Fund</div>
        <div>Statement of Assets and Liabilities</div>
        <table>
          <tr><td>Line Item</td><td>Amount</td></tr>
          <tr><td>Total Assets</td><td>1,260,000,000</td></tr>
          <tr><td>Total Liabilities</td><td>10,000,000</td></tr>
          <tr><td>Net Assets</td><td>1,250,000,000</td></tr>
        </table>
        <div>Notes to Financial Statements</div>
        <div>NOTE 1—</div><div>Significant Accounting Policies</div>
        <p>Invesco Sample Bond Fund is a series of Invesco Sample Trust registered under the Investment Company Act of 1940 for the period ended August 31, 2026.</p>
        <div>NOTE 2—</div><div>Advisory Fees and Affiliates</div>
        <p>The investment adviser receives an annual advisory fee of 0.27% of average daily net assets.</p>
        </body></html>
        """
    ).encode("utf-8")

    resp = await api_client.post(
        "/api/v1/onboarding/sec/import-html",
        headers=headers,
        data={
            "cik": "0000842790",
            "entity_name": "Invesco Sample Trust",
            "form_type": "N-CSRS",
            "filing_category": "N_CSR",
            "accession_number": f"0000842790-26-{suffix}",
            "report_date": "2026-08-31",
            "build_tsr_per_class": "true",
        },
        files={"file": ("invesco_tsr.htm", n1a_html, "text/html")},
    )
    assert resp.status_code == 201
    summary = resp.json()
    assert summary["fund_name"] == "Invesco Sample Bond Fund"
    assert summary["note_count"] == 2
    assert len(summary["tsr_documents"]) == 2
    assert {t["ticker"] for t in summary["tsr_documents"]} == {"SBFAX", "SBFRX"}

    # Verify TSR renders cleanly via Typst with class-specific monikers
    tsr_doc_id = summary["tsr_documents"][0]["document_id"]
    tsr_ws = (await api_client.get(f"/api/v1/sidewinder/documents/{tsr_doc_id}", headers=headers)).json()
    assert tsr_ws["document_type"] == "TSR"
    assert tsr_ws["share_class"] in {"Class A", "Class R6"}
    assert "COST_PER_10K" in tsr_ws["moniker_values"]

    tsr_pages = await api_client.get(
        f"/api/v1/sidewinder/documents/{tsr_doc_id}/pages", headers=headers
    )
    assert tsr_pages.status_code == 200
    assert tsr_pages.json()["page_count"] >= 1
    assert "<svg" in tsr_pages.json()["pages"][0]

    # Verify enriched GET /funds and GET /funds/{fund_id}/workspace before deleting TSR
    fund_id = summary["fund_id"]
    funds_list = (await api_client.get("/api/v1/funds", headers=headers)).json()
    assert len(funds_list) == 1
    f_item = funds_list[0]
    assert f_item["id"] == fund_id
    assert f_item["cik"] == "0000842790"
    assert f_item["sec_form"] == "N-CSRS"
    assert f_item["registration_form"] == "N-1A"
    assert f_item["latest_period_label"] == "August 31, 2026"
    assert f_item["statement_count"] >= 1
    assert f_item["note_count"] == 2
    assert f_item["tsr_count"] == 2
    assert f_item["document_count"] == 3
    assert f_item["primary_document_id"] == summary["document_id"]
    assert {sc["ticker"] for sc in f_item["share_classes"]} == {"SBFAX", "SBFRX"}

    fund_ws_resp = await api_client.get(f"/api/v1/funds/{fund_id}/workspace", headers=headers)
    assert fund_ws_resp.status_code == 200
    fund_ws = fund_ws_resp.json()
    assert fund_ws["fund"]["id"] == fund_id
    assert len(fund_ws["periods"]) == 1
    assert fund_ws["primary_document"]["id"] == summary["document_id"]
    assert len(fund_ws["primary_document"]["statements"]) >= 1
    assert len(fund_ws["primary_document"]["notes"]) == 2
    assert len(fund_ws["documents"]) == 3

    # Verify DELETE removes the TSR document cleanly
    del_resp = await api_client.delete(
        f"/api/v1/sidewinder/documents/{tsr_doc_id}", headers=headers
    )
    assert del_resp.status_code == 204
    gone_resp = await api_client.get(
        f"/api/v1/sidewinder/documents/{tsr_doc_id}", headers=headers
    )
    assert gone_resp.status_code == 404

    # Verify DELETE /funds/{fund_id} cleans up fund and all dependent statements/notes/documents
    del_fund_resp = await api_client.delete(f"/api/v1/funds/{fund_id}", headers=headers)
    assert del_fund_resp.status_code == 204
    assert (await api_client.get(f"/api/v1/funds/{fund_id}", headers=headers)).status_code == 404
    assert (await api_client.get("/api/v1/funds", headers=headers)).json() == []
