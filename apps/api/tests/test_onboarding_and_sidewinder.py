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
