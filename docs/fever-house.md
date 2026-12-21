# Fever House

End-state system blueprint for **Torrance**, the fund accounting, financial reporting, and regulatory filing automation platform for mid-market fund administrators.

This document defines the high-level architecture, core domains, modules, deployment modes, and cross-cutting foundations of Fever House. Detailed specifications and user-journey slices will build incrementally toward this map.

---

## The One-Line Idea

Compute every number once, preserve its complete lineage, and reuse it everywhere: in the close, in the regulatory filings, in the published reports, and in external feeds.

---

## System Architecture Overview

Torrance is a **Core Platform** with two first-class modules (**Beverley** and **Sidewinder**), an **Automated Onboarding** entry ramp, **Outbound Portals & Data Exchange**, and a **Cross-Cutting Governance Foundation**.

Crucially, **Sidewinder** consumes a decoupled **Publishing Data Contract**, allowing it to run either on top of Torrance Core, **standalone on Excel workbooks** (for complex or bespoke private funds), or in **hybrid mode**.

```mermaid
flowchart TD
    subgraph Onboarding["Automated Onboarding (PENDING → CONFIGURING → RECONCILING → LIVE)"]
        OB_SEC["SEC EDGAR Scraper (CIK, N-CEN, N-CSR, N-PORT, ADV)"]
        OB_DOC["Prior PDF + Excel Analyzer (COA Maps, Notes, Templates, Styles)"]
        OB_REC["Parallel Tie-Out Engine (Prove $0.00 Variance vs. Prior PDF)"]
        OB_SEC --> OB_REC
        OB_DOC --> OB_REC
    end

    subgraph Core["TORRANCE CORE PLATFORM"]
        INTAKE["Intake & Schema Hub (Connectors · Schema Registry · AI Mapping & Prep)"]
        DATA["6-Layer Data Foundation (raw → adj → ref → derived → fs / filing)"]
        CLOSE["Close, Controls & AI Ops (Workpapers · Exceptions · JEs · Cross-Checks · Footing · Approvals · AI)"]
        LIFE["Fund Lifecycle & Packaging (Status Model · Tiers · Standalone / Full / Hybrid SKUs · Billing)"]

        INTAKE --> DATA
        DATA <--> CLOSE
    end

    EXCEL["Versioned Excel Workbooks (Standalone / Bespoke Schedules)"]

    subgraph Modules["OUTPUT MODULES"]
        BEV["BEVERLEY — Regulatory Filing (N-PORT · N-CEN · N-MFP · N-CSR · PF · ADV · K-1)"]
        CONTRACT["Publishing Data Contract (Tables · Schedules · Chart Series · Monikers · Lineage)"]
        SW["SIDEWINDER — Publishing Engine + Page Editor (PDF · Word · HTML · XHTML · iXBRL · Blackline)"]
        DIST["Portals & Data Exchange (Client Portal · Auditor Portal · Outbound Feeds · Webhooks · SFTP)"]
    end

    subgraph Gov["CROSS-CUTTING PLATFORM FOUNDATION"]
        TEN["Multi-Tenancy & Entity Hierarchy (Admin → Client → Master → Feeder/Class)"]
        SEC["Identity (SSO/MFA) · RBAC · Assignment Rules"]
        AUD["End-to-End Lineage · Immutable Global Audit Log · SOC 1 Type II · Period Locking"]
    end

    Onboarding --> DATA
    Onboarding --> SW
    DATA --> BEV
    DATA --> CONTRACT
    EXCEL --> CONTRACT
    CONTRACT --> SW
    SW -->|"N-CSR / Shareholder Reports"| BEV
    DATA --> DIST
    SW --> DIST
```

---

## Deployment & Packaging Modes

Fever House supports three operating modes without duplicating templates, libraries, or publishing infrastructure:

| Mode | Data Source | Target Use Case |
|---|---|---|
| **Full Torrance** | Core Platform (`raw → derived → fs / filing`) | End-to-end automated close, financial statements, shareholder reports, and SEC filings (40-Act & Private Funds). |
| **Sidewinder Standalone** | Versioned Excel Workbooks → Publishing Data Contract | Complex private funds (PE, credit, fund-of-funds, bespoke waterfalls) with off-platform calculations that still need self-service publishing, Notes/Style libraries, charts, blacklines, and roll-forward. |
| **Hybrid Mode** | Core Platform + Excel Workbooks side-by-side | Funds using Torrance Core for standard statements (SOA, SOO, SOI) while attaching bespoke Excel schedules (e.g., carried interest waterfalls or LP capital allocations) into the same report package. |

Because Standalone funds share the same **Document Templates**, **Style Library**, and **Notes Library**, upgrading a fund from Sidewinder Standalone to Full Torrance or adding Beverley requires zero document rework.

---

## 1. Automated Onboarding

Onboarding is the automated front door to the fund lifecycle, turning historical artifacts into live Torrance configuration.

- **Multi-Source Discovery:**
  - **SEC EDGAR Pull:** Pulls CIK, Series/Class identifiers, prior N-CEN, N-CSR, N-PORT, Form ADV, and Prospectus filings to auto-populate entity structures (`ref`), filing calendars, prior-period financial statements, footnote structures, and historical iXBRL tags.
  - **PDF + Excel Analysis (or SEC + Excel):** Ingests prior-period published PDFs alongside prior Trial Balances, Holdings, and Excel working papers to infer:
    - Chart-of-Accounts (COA) to Financial Statement line-item roll-ups.
    - Schedule structures and column layouts.
    - Notes Library baseline text with candidate dynamic monikers (`{{VAR_KEY}}`) detected.
    - Sidewinder Style Library and Document Template scaffolding.
- **Parallel Reconciliation Gate (`RECONCILING`):** Before a fund transitions to `LIVE`, Torrance runs the prior period end-to-end and diffs generated statements against the prior published PDF to prove a **\$0.00 tie-out** (highlighting any unmapped accounts, rounding differences, or disclosure deltas).

---

## 2. Core Platform

### 2.1 Intake, Connectors & Schema Hub
Fund data enters through straight-through processing (STP) with zero manual re-keying, backed by managed ingestion tooling:
- **Connector Hub:** Direct APIs (custodians, prime brokers, pricing and FX feeds), scheduled SFTP transfers, inbound webhooks, and controlled manual file uploads.
- **Schema Registry:** Versioned, pre-certified canonical mappings for major custodians and fund administrators (State Street, BNY Mellon, J.P. Morgan, Northern Trust, Goldman Sachs, etc.).
- **AI Schema Mapping & Data Prep Studio:** Infers field mappings for new or drifted payloads, applies reusable data-prep transformations (normalize, split, merge, enhance, aggregate), and optionally promotes approved rules across all funds sharing a custodian feed.

### 2.2 Data Foundation
A six-layer, auditable data foundation where **`raw` is immutable** and every downstream artifact reads from a single computed source of truth:

| Layer | Purpose |
|---|---|
| `raw` | Immutable feed payloads as received (GL, Holdings, Capital Activity, Prices, FX, Counterparties, Derivatives, Tax, Transfer Agent, LPs, Real Estate, Operating Companies) + ingestion metadata. |
| `adj` | Governed **Adjustments & Overrides Overlay**: Maker-Checker Journal Entries, exception value overrides, and footing adjustments — keeping `raw` untouched while preserving full before/after audit history. |
| `ref` | Reference & master data: entity/feeder/share-class hierarchies, COA master, security master, FX/price references, governing economic terms (LPA/Prospectus fee & waterfall rules), and SEC taxonomies. |
| `derived` | **Single Source of Truth for Calculations:** Every workpaper formula, ratio, accrual, allocation, liquidity bucket, fair-value level roll-up, and regulatory metric computed once and exposed as named monikers (`{{VAR_KEY}}`). |
| `fs` | Canonical **Financial Statement & Schedule Outputs**: structured statement line items, multi-class columns, comparative prior-period snapshots, and rounded/footed schedules. |
| `filing` | Canonical **Regulatory Filing Outputs**: filing envelopes, structured form payloads, field-level traceability pointers, and validation states. |

**Prime Directive:** Any number appearing in more than one output (statements, schedules, footnotes, charts, regulatory filings, or external feeds) is computed **exactly once** in `derived` (from `raw` + `adj` + `ref`). Everything downstream reads from there.

### 2.3 Calculation, Statement & Footing Engines
- **Workpapers / Formula Engine (`→ derived`):** Versioned library of global and fund-overridable formulas (Expense Ratios, 30-Day SEC Yield, Total Return, Portfolio Turnover, Management/Performance Fee Accruals, Carried Interest, Share Class Allocations, ASC 820 Level 3 %, Liquidity Buckets, Counterparty Exposure, WAM). Every calculation publishes a live moniker consumable by Sidewinder and Beverley.
- **Tables & Statement Creation Engine (`raw`/`derived → fs`):** Declarative mapping engine linking COA accounts, holdings, capital activity, and workpapers to canonical financial statements and schedules:
  - Supports **fund-type polymorphism** across 40-Act funds (Mutual, ETF, Closed-End, Interval, Tender Offer, Money Market) and Private/Alternative funds (Hedge, Private Equity, Credit, Real Estate).
  - Generates core statements (SOA, SOO, SCNA / Partners' Capital, Cash Flows, Financial Highlights, SOI, Fair Value Hierarchy) plus custom supplemental schedules (Shadow NAV, Realized/Unrealized Gains, Capital Calls/Distributions, Portfolio Company Summaries).
- **Footing & Rounding Engine:** Deterministic rounding reconciliation (e.g., Largest Remainder Method) guaranteeing that rounded tables, subtotals, footnotes, charts, and filings tie to the dollar/basis point across every output, with every rounding adjustment logged.

### 2.4 Close Orchestration, Controls & Exception Management
- **Close Orchestration:** Runs each period-end close as a repeatable, observable sequence of stages (Ingest → Normalize → Compute → Reconcile → Triage → Review → Lock → Publish/File) with SLA tracking and bottleneck visibility.
- **Exception Triage & Override Governance:**
  - Single-fund and cross-fund exception queues clustered by root cause/code and ranked by materiality.
  - Structured resolutions (`corrected_source`, `override_value`, `exclude_report`, `defer_next`, `accept_as_is`, `acknowledged`), required justifications, threaded comments, and automatic adjustment JE generation where applicable.
- **Cross-Check & Economic Terms Engine:** Automated reconciliation rules verifying internal agreement (TB ↔ SOA ↔ SOO ↔ SOI ↔ Fair Value Table ↔ Capital Activity ↔ Filings) plus LPA/Prospectus fee and waterfall verification before sign-off.
- **Maker-Checker Approvals & Period Locking:**
  - Preparer → Controller approval waterfall for Journal Entries, Exceptions, Funds, and Filings.
  - Immutable **closed-period snapshots** ensuring comparative prior-period figures never drift, with an explicit amendment/restatement workflow when prior periods must be reopened.

### 2.5 AI & Autonomous Operations Layer
AI operates inside strict, auditable guardrails configured by Controllers:
- **Autonomous Resolution & Parameter Tuning:** Confidence thresholds, materiality tolerances (e.g., FX rounding thresholds), lookback windows, and per-exception-code eligibility controls.
- **Diagnostics & Assistance:** Automated Root Cause Analysis (RCA) with upstream cause chains, prior-period recurrence/spike detection, AI-drafted footnote updates, and natural-language querying across fund data.
- **AI Decision Log:** Every autonomous resolution, footing adjustment, and human-accepted AI suggestion is recorded with confidence score, rule reference, original value, corrected value, and actor for SOC 1 audit review.

### 2.6 Fund Lifecycle & Commercial Packaging
Each fund moves through a governed lifecycle status model:

`PENDING → CONFIGURING → RECONCILING → LIVE → SUSPENDED → OFFBOARDING`

- Billing events and entitlements key directly off status transitions and active modules.
- Pricing is tiered (**Basic**, **Plus**, **Premier**) with modular add-ons — including **Sidewinder Standalone**, **Core Close**, and **Beverley Filings**.

---

## 3. Modules

### 3.1 Beverley: Regulatory Filing
Builds, validates, and transmits SEC and tax regulatory filings from the `filing` layer (and integrates directly with Sidewinder outputs for shareholder-report filings):
- **Filing Family:** Form N-PORT, Form N-CEN, Form N-MFP, Form N-CSR / Tailored Shareholder Reports, Form PF, Form ADV, Schedule K-1, and Ad-Hoc filings (e.g., Form N-23c-2, amendments).
- **Filing Workspace:** Unified tracker and per-filing detail workspace covering Intake, Structured Preview (with override and lineage overlays), Rule Validation, Source Traceability, and Submission.
- **Validation & Taxonomy Engine:** Versioned, effective-dated SEC rule sets (schema, field, cross-field, attestation, and package checks) plus automated **regulatory/taxonomy change detection** flagging template or mapping impacts ahead of compliance deadlines.
- **Attestation & Transmission:** Sign-off locks, EDGAR XML / PFRD / iXBRL package generation, direct submission, and archived regulatory receipts/tracking numbers with payload hashes.

### 3.2 Sidewinder: Reports & Publishing
Sidewinder turns structured financial data and shared editorial assets into print-ready and machine-readable publications.

#### Publishing Data Contract (Core-Fed, Excel-Fed, or Hybrid)
- Sidewinder consumes a uniform contract of **tables/schedules**, **chart series**, and **monikers (`{{VAR_KEY}}`)**.
- **Versioned Excel Data Binding:** For standalone or hybrid private funds, users upload `.xlsx` workbooks per period and bind sheets, tables, named ranges, or cells directly to Sidewinder tables, charts, and prose variables. Re-uploading a workbook refreshes every linked element automatically, preserves cell-level lineage (`Model_Q4.xlsx › Waterfall!D28`), and feeds lightweight **document-level tie-out controls** and blackline diffs.

#### Publishing Engine
Transforms an editor payload into finished deliverables: **print-ready PDF, Word (.docx), HTML, XHTML, iXBRL, and blackline PDFs**.
- **Self-Service:** Operated directly by fund accounting and reporting teams without Torrance staff or specialist typesetting skills.
- **Technology-Agnostic:** Decoupled from any single rendering vendor or typesetting backend.
- **Shared Assets** (one edit propagates everywhere):

| Asset | Role |
|---|---|
| **Style Library** | Shared typography, color palettes, table styles, chart themes, headers/footers, and spacing rules. |
| **Notes Library** | Reusable accounting policy and disclosure notes with live dynamic-content monikers (`{{VAR_KEY}}`). |
| **Document Template** | Page master layouts, section order, margins, running heads, and print geometry. |
| **Output Profile** | Library-level rendering settings per target channel (print PDF, EDGAR HTML/iXBRL, Word review draft, blackline). |

*(Document-specific content remains scoped to that document.)*

#### Table Presentation Designer
Separates publication layout from accounting math: configures grouping, subtotals, indentation, currency/percentage formatting, comparative columns, footnote superscripts, inline iXBRL tags, and multi-page table header continuation rules on top of `fs` or Excel-bound datasets.

#### Dynamic Chart & Image Generation Service
- Generates print-grade charts and visual assets directly from `derived`/`fs` or Excel-bound series so chart figures never drift from tables or prose.
- Inherits brand colors, typography, and number formatting from the **Style Library** so charts render identically across the Page Editor, PDF, HTML, and Word.
- Supports standard fund visuals (Growth of \$10,000, Sector/Asset/Geographic Allocation, Credit/Maturity Buckets, Performance vs. Benchmark, Liquidity Profiles) and regenerates automatically on **roll-forward**.

#### Roll-Forward Engine
For recurring shareholder reports, financial statements, and prospectuses, batch roll-forward carries forward Notes Library text, moniker bindings, dates, table setups, chart definitions, and iXBRL tags from one period to the next across entire fund families.

#### Real-Page Editor
A true WYSIWYG page editor where the browser displays real pages rendered by the publishing engine and performs no independent page layout — **what you see is what prints**.

---

## 4. External Portals & Data Exchange

Beyond SEC filings and Sidewinder documents, Torrance serves external stakeholders and downstream systems from the same controlled data foundation:
- **Client / Board Portal:** Authenticated, read-only access for fund sponsors and boards to view NAV summaries, performance, and approved report packets.
- **External Auditor Portal:** Time-scoped, read-only access for audit firms (e.g., PwC, EY, Deloitte, KPMG) to inspect trial balances, financial statement drafts, exception resolution audit trails, and lineage — with every view and download logged.
- **Outbound Data Exchange:** Configurable bespoke file feeds, scheduled SFTP/API deliveries, and event webhooks pushing approved `derived`/`fs`/`filing` outputs to downstream investor portals, CRM/factsheet vendors, or client data warehouses.

---

## 5. Cross-Cutting Platform Foundations

Every module in Fever House rests on four non-negotiable enterprise controls:
1. **Multi-Tenancy & Entity Hierarchy:** Strict tenant isolation supporting Fund Administrator → Client / Investment Adviser → Management Co / Master Fund → Feeder / Series / Share Class hierarchies.
2. **Identity, RBAC & Assignment Rules:** Enterprise SSO, mandatory MFA, granular role-based permissions (Admin, Controller, Preparer, Auditor, Client), and automated routing/assignment rules based on fund type, client, exception code, or materiality.
3. **End-to-End Provenance & Data Lineage:** Every number in a published report, chart, footnote, or regulatory filing traces back through `fs`/`filing` → `derived` (formula + version) → `adj` (JE/override/footing) → `raw` (ingestion batch + row) or Excel workbook cell coordinate.
4. **Immutable Audit Trail & SOC 1 Type II Readiness:** Tamper-evident logging of all ingestions, schema changes, AI decisions, overrides, JEs, approvals, portal downloads, and transmissions, exportable as a complete SOC 1 Type II evidence package.

---

## Naming

Product and module names draw from the Stephen King universe: **Fever House** (end-state blueprint), **Torrance** (core platform), **Beverley** (regulatory filing), and **Sidewinder** (publishing engine & real-page editor).
