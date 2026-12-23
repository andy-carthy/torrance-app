"""SEC EDGAR public API client for automated fund discovery and filing retrieval.

Supports both N-CSR / N-CSRS (Shareholder Reports & Financial Statements)
and Prospectus filings (485BPOS, 485APOS, 497, 497K, N-1A, N-2).
"""

from dataclasses import dataclass
from datetime import date
from typing import Any

import httpx

from app.core.config import get_settings
from app.models.raw import SecFilingCategory

N_CSR_FORMS = {"N-CSR", "N-CSRS", "N-CSR/A", "N-CSRS/A"}
PROSPECTUS_FORMS = {"485BPOS", "485APOS", "497", "497K", "N-1A", "N-1A/A", "N-2", "N-2/A"}


@dataclass(frozen=True)
class SecFilingCandidate:
    accession_number: str
    form_type: str
    filing_category: SecFilingCategory
    filing_date: date | None
    report_date: date | None
    primary_document: str
    description: str
    source_url: str


@dataclass(frozen=True)
class SecEntityProfile:
    cik: str
    entity_name: str
    entity_type: str
    sic_description: str
    fiscal_year_end: str | None
    state_of_incorporation: str | None
    filings: list[SecFilingCandidate]
    registration_form: str = "UNKNOWN"


def detect_registration_form(recent_forms: list[str]) -> str:
    """Detect whether the registrant is an N-1A open-end filer, N-2 closed-end filer, or UIT."""
    upper_forms = {str(f).strip().upper() for f in recent_forms[:250]}
    if upper_forms & {"N-1A", "N-1A/A", "485BPOS", "485APOS", "497K", "N-MFP", "N-MFP2", "N-MFP3"}:
        return "N-1A"
    if upper_forms & {"N-2", "N-2/A", "486BPOS", "486APOS"}:
        return "N-2"
    if upper_forms & {"N-3", "N-4", "N-6"}:
        return "N-4"
    if upper_forms & {"S-6", "485BXT"}:
        return "S-6"
    return "UNKNOWN"


def describe_filing_purpose(form_type: str, registration_form: str) -> str:
    ft = form_type.strip().upper()
    filer_label = (
        "Form N-1A Open-End Filer"
        if registration_form == "N-1A"
        else "Form N-2 Closed-End Filer"
        if registration_form == "N-2"
        else "Unit Investment Trust (S-6)"
        if registration_form == "S-6"
        else "Registered Investment Company"
    )
    if ft in {"N-CSR", "N-CSR/A"}:
        return f"Annual Certified Shareholder Report ({ft}) · {filer_label}"
    if ft in {"N-CSRS", "N-CSRS/A"}:
        return f"Semi-Annual Certified Shareholder Report ({ft}) · {filer_label}"
    if ft in {"485BPOS", "485APOS", "N-1A", "N-1A/A", "N-2", "N-2/A"}:
        return f"Statutory Prospectus ({ft}) · {filer_label}"
    if ft in {"497", "497K"}:
        return f"Prospectus / Summary Prospectus Supplement ({ft}) · {filer_label}"
    return f"SEC Filing ({ft}) · {filer_label}"


def normalize_cik(raw_cik: str) -> str:
    digits = "".join(ch for ch in raw_cik if ch.isdigit())
    if not digits:
        raise ValueError("CIK must contain at least one digit")
    return digits.zfill(10)


def classify_form_category(form_type: str) -> SecFilingCategory | None:
    upper = form_type.strip().upper()
    if upper in N_CSR_FORMS:
        return SecFilingCategory.N_CSR
    if upper in PROSPECTUS_FORMS:
        return SecFilingCategory.PROSPECTUS
    return None


def _parse_iso_date(val: str | None) -> date | None:
    if not val or not val.strip():
        return None
    try:
        return date.fromisoformat(val.strip()[:10])
    except ValueError:
        return None


def build_edgar_archive_url(cik10: str, accession_number: str, primary_document: str) -> str:
    cik_num = str(int(cik10))
    acc_clean = accession_number.replace("-", "")
    return f"https://www.sec.gov/Archives/edgar/data/{cik_num}/{acc_clean}/{primary_document}"


def parse_submissions_payload(
    cik10: str,
    payload: dict[str, Any],
    category_filter: SecFilingCategory | None = None,
    limit: int = 25,
) -> SecEntityProfile:
    recent = payload.get("filings", {}).get("recent", {})
    forms = recent.get("form", [])
    accessions = recent.get("accessionNumber", [])
    filing_dates = recent.get("filingDate", [])
    report_dates = recent.get("reportDate", [])
    primary_docs = recent.get("primaryDocument", [])
    descriptions = recent.get("primaryDocDescription", [])

    reg_form = detect_registration_form(forms)

    candidates: list[SecFilingCandidate] = []
    for idx, form in enumerate(forms):
        cat = classify_form_category(str(form))
        if cat is None:
            continue
        if category_filter is not None and cat != category_filter:
            continue
        primary_doc = str(primary_docs[idx]) if idx < len(primary_docs) else ""
        if not primary_doc or not primary_doc.lower().endswith((".htm", ".html", ".xhtml")):
            continue
        accession = str(accessions[idx])
        candidates.append(
            SecFilingCandidate(
                accession_number=accession,
                form_type=str(form),
                filing_category=cat,
                filing_date=_parse_iso_date(
                    str(filing_dates[idx]) if idx < len(filing_dates) else None
                ),
                report_date=_parse_iso_date(
                    str(report_dates[idx]) if idx < len(report_dates) else None
                ),
                primary_document=primary_doc,
                description=str(descriptions[idx]) if idx < len(descriptions) else str(form),
                source_url=build_edgar_archive_url(cik10, accession, primary_doc),
            )
        )
        if len(candidates) >= limit:
            break

    return SecEntityProfile(
        cik=cik10,
        entity_name=str(payload.get("name") or f"SEC Registrant {cik10}"),
        entity_type=str(payload.get("entityType") or "investment_company"),
        sic_description=str(payload.get("sicDescription") or "Registered Investment Company"),
        fiscal_year_end=payload.get("fiscalYearEnd") or None,
        state_of_incorporation=payload.get("stateOfIncorporation") or None,
        filings=candidates,
        registration_form=reg_form,
    )


def pick_best_filing_candidate(
    filings: list[SecFilingCandidate],
    category: SecFilingCategory,
) -> SecFilingCandidate | None:
    if not filings:
        return None
    if category == SecFilingCategory.PROSPECTUS:
        preferred = [
            f
            for f in filings
            if f.form_type.upper() in {"485BPOS", "N-1A", "N-2", "485APOS"}
        ]
        if preferred:
            return preferred[0]
        return filings[0]
    # For N-CSR / N-CSRS, return the newest filing directly (whether N-CSR or N-CSRS)
    return filings[0]


class SecEdgarClient:
    """Async HTTP client for SEC EDGAR submissions and primary filing documents."""

    def __init__(self, user_agent: str | None = None, timeout: float = 30.0) -> None:
        settings = get_settings()
        self._headers = {
            "User-Agent": user_agent or settings.sec_edgar_user_agent,
            "Accept-Encoding": "gzip, deflate",
        }
        self._timeout = timeout

    async def lookup_entity(
        self,
        raw_cik: str,
        category_filter: SecFilingCategory | None = None,
    ) -> SecEntityProfile:
        cik10 = normalize_cik(raw_cik)
        url = f"https://data.sec.gov/submissions/CIK{cik10}.json"
        async with httpx.AsyncClient(
            headers=self._headers, timeout=self._timeout, follow_redirects=True
        ) as client:
            resp = await client.get(url)
            resp.raise_for_status()
            payload = resp.json()
        return parse_submissions_payload(cik10, payload, category_filter=category_filter)

    async def fetch_filing_bytes(
        self,
        cik10: str,
        accession_number: str,
        primary_document: str,
    ) -> tuple[bytes, str]:
        url = build_edgar_archive_url(cik10, accession_number, primary_document)
        async with httpx.AsyncClient(
            headers=self._headers, timeout=90.0, follow_redirects=True
        ) as client:
            resp = await client.get(url)
            resp.raise_for_status()
            return resp.content, url


CURATED_SAMPLE_CIKS = [
    {"cik": "0000842790", "name": "Invesco Investment Securities", "hint": "N-1A · 9 Funds & 52 Class TSRs"},
    {"cik": "0000036405", "name": "Vanguard Index Funds", "hint": "N-1A · 4 Funds & Class TSRs"},
    {"cik": "0000024238", "name": "Fidelity Contrafund", "hint": "N-1A · 4 Funds & Class TSRs"},
    {"cik": "0001100663", "name": "iShares Trust", "hint": "N-1A · Multi-ETF Trust"},
]
