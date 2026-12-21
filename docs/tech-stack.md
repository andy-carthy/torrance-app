# Fever House — Tech Stack Framework & Architecture Blueprint

Implementation technology blueprint for building **Torrance** (Core Platform, **Beverley**, and **Sidewinder**) toward the [Fever House](./fever-house.md) end state.

---

## Guiding Engineering Principles

1. **Cheapest & Easiest to Ship First:** Minimize moving parts, paid SaaS dependencies, and infrastructure overhead so we can ship real user-journey slices fast.
2. **Cloud- & Vendor-Agnostic:** Everything runs in standard OCI containers (`Docker`), backed by open-source databases and standard protocols (SQL, S3, HTTP/OpenAPI, OpenTelemetry). Moving from a single VPS to AWS, GCP, or Azure requires config changes, not code rewrites.
3. **One Owner of the Database:** Even in a hybrid TypeScript + Python stack, exactly one runtime owns database schemas, migrations, and financial calculations to prevent model drift and double maintenance.
4. **Explicit Migration Seams:** Auth, Object Storage, Job Queues, AI Providers, and Document Renderers sit behind thin internal interfaces so MVP choices can be swapped for enterprise equivalents as Torrance scales.
5. **Exact Financial Arithmetic:** Never use IEEE-754 floating-point math (`number` / `float`) for monetary balances, shares, NAVs, or rounding. Every financial calculation uses exact fixed-point decimal arithmetic (`NUMERIC` in the database, `Decimal` in Python).

---

## System Topology (Containerized & Cloud-Agnostic)

```mermaid
flowchart LR
    BROWSER["Browser SPA (React 19 + TS + Vite + Sidewinder Page Editor)"]

    subgraph Containers["Cloud-Agnostic OCI Containers (Local Docker Compose / VPS / Cloud)"]
        API["Core API & BFF (Python · FastAPI · OpenAPI)"]
        COLLAB["Real-Time Co-Editing Sidecar (Node/TS · Yjs · Hocuspocus)"]
        WORKER["Async Workers (Close · Onboarding · AI · Publishing)"]
        TYPST["Typst + Chart Engine (Typst CLI · vl-convert · Arelle · python-docx)"]
    end

    subgraph Storage["Standard Open Data Services"]
        PG["PostgreSQL 16+ (raw, adj, ref, derived, fs, filing, audit + RLS + Lineage CTEs + Job Queue)"]
        S3["S3-Compatible Object Storage (RustFS local · R2/B2 MVP · S3/GCS later)"]
    end

    LLM["LLM Provider Gateway (LiteLLM Adapter)"]
    SEC["External Feeds & SEC EDGAR (API · SFTP · Webhooks)"]

    BROWSER <-->|"REST / OpenAPI + SSE"| API
    BROWSER <-->|"WebSockets (CRDT)"| COLLAB
    COLLAB <-->|"Persist Document IR Snapshots"| API
    API <--> PG
    API <--> S3
    API -->|"Enqueue Jobs (PG)"| WORKER
    WORKER <--> PG
    WORKER <--> S3
    WORKER --> TYPST
    WORKER <--> LLM
    WORKER <--> SEC
```

---

## Key Architectural Decisions

### 1. Hybrid Stack: TypeScript Frontend + Yjs Co-Editing Sidecar + Python Core Backend
- **TypeScript (`apps/web` + `apps/collab`):** Powers the React SPA, Sidewinder Real-Page Editor, and the dedicated **Node/TS Yjs WebSocket sidecar** (`Hocuspocus`) for real-time multi-user CRDT co-editing on Notes Library blocks and Sidewinder documents.
- **Python (`apps/api`):** Single owner of the database (PostgreSQL schemas & Alembic migrations), Core REST/OpenAPI endpoints, exact `Decimal` financial calculations, Excel/PDF/SEC parsing, XBRL/XML validation, charting, AI orchestration, and document rendering.
- **Clean Boundary:** The Yjs sidecar authenticates sessions and persists debounced CRDT document snapshots through the Python Core API (never duplicating financial ORM models or business logic). FastAPI auto-generates OpenAPI 3.1 schemas to produce typed TypeScript API clients/hooks for `apps/web`.

### 2. Sidewinder Publishing Engine Tech Stack
Every Sidewinder document is stored as a **Canonical Document Intermediate Representation (IR)** in JSON (combining Document Template, Style Library tokens, Notes Library blocks with `{{VAR_KEY}}` monikers, Table bindings, Chart bindings, and iXBRL tag metadata), compiled through pluggable per-format renderers:

| Target Output | Renderer | Role |
|---|---|---|
| **Real-Page Editor Previews** | **Typst** (`--format svg` / `png`) | Sub-second per-page compilation; browser displays exact rendered pages with zero independent browser pagination. |
| **Print-Ready PDF** | **Typst** (`--format pdf`) | Pixel-identical print output with Style Library typography, running headers/footers, and repeating table headers. |
| **Blackline PDF** | **IR Diff Engine → Typst** | Structural diff between two document/period IR snapshots rendered through Typst with red strikethrough / blue insertion markup. |
| **HTML / XHTML / iXBRL** | **Python (`Jinja2` + `lxml`) + `Arelle`** | Emits SEC-compliant inline XBRL (`ix:nonFraction`, `ix:nonNumeric`, contexts/units) using the same `derived`/`fs` data and Style Library CSS, validated by Arelle. |
| **Word (`.docx`)** | **`python-docx`** (from IR) | Generates editable Word review drafts for auditors, legal counsel, and board commentary. |

---

## Layer-by-Layer Technology Stack

### 1. Frontend & Real-Page Editor (`apps/web`)
| Concern | Technology | Rationale |
|---|---|---|
| Framework & Build | **React 19 + TypeScript + Vite** | Already established in the prototype; incremental upgrade, no rewrite. |
| Routing | **TanStack Router** (or React Router) | Replaces `App.tsx` `view` state string with real URLs, deep links (e.g., `/funds/:id/exceptions/:excId`), and route-level code splitting. |
| Server State & API Client | **TanStack Query + `openapi-typescript`** | Eliminates `App.tsx` prop drilling; auto-generates typed API calls from FastAPI OpenAPI specs. |
| Styling | **Tailwind CSS** (bridging from [tokens.ts](../src/theme/tokens.ts)) | Gradual migration from inline styles to maintainable, token-backed utility classes without a big-bang redesign. |
| Data Grids | **TanStack Table** | Handles large Trial Balances, Holdings, Capital Activity, and inline editing with sorting, filtering, grouping, and virtualization. |
| Real-Page Editor & Co-Editing | **React + Yjs + TipTap/ProseMirror + Typst SVG Page Viewport** | Real-time multi-user CRDT editing synced over WebSockets alongside exact Typst-rendered page previews and structured Table/Chart/Moniker inspectors. |

### 2. Backend, Collaboration & Orchestration (`apps/api` & `apps/collab`)
| Concern | Technology | Rationale |
|---|---|---|
| Core API Framework | **Python 3.12+ · FastAPI · Pydantic v2** | Fast, strongly typed, async-ready, automatic OpenAPI 3.1 docs & TS client generation. |
| Real-Time Co-Editing Server | **Node.js + TypeScript · Yjs (`Hocuspocus`)** | Lightweight WebSocket CRDT server handling presence, cursors, and conflict-free multi-user editing for Sidewinder; persists snapshots via Core API. |
| Financial Math & Formulas | **Python `Decimal` + DAG Formula Evaluator** | Exact precision; dependency graph computes every `derived` metric once and tracks lineage. |
| Background Jobs & Close Orchestration | **PostgreSQL-backed Queue (`Procrastinate` or `pgqueuer`)** | Runs close pipelines, onboarding parses, AI jobs, and Sidewinder renders using **Postgres itself** — zero Redis/RabbitMQ broker to run or pay for initially. |
| Real-Time Status Streaming | **Server-Sent Events (SSE)** | Streams close progress, AI resolutions, and Typst page render completions over standard HTTP. |

### 3. Data Foundation & Storage
| Concern | Technology | Rationale |
|---|---|---|
| Primary Database | **PostgreSQL 16+** | Open-source gold standard; ACID transactions & exact `NUMERIC` precision for financial ledgers; native schemas map 1:1 to Fever House layers (`raw`, `adj`, `ref`, `derived`, `fs`, `filing`, `audit`); Row-Level Security (RLS) enforces strict multi-tenant isolation. |
| Lineage, Entity & Formula Graphs | **PostgreSQL Edge Tables + Recursive CTEs** | Models provenance (`raw → adj → derived → fs/filing`), Master/Feeder hierarchies, and formula DAGs inside the same ACID database with sub-millisecond bounded traversals (and zero dual-write drift). |
| ORM & Migrations | **SQLAlchemy 2.0 + Alembic** | Mature schema management, versioned migrations, and clean multi-schema support. |
| Object / Blob Storage | **S3-Compatible Storage** (`RustFS` locally; **Cloudflare R2** or **Backblaze B2** in MVP) | Stores raw feed files, versioned Excel workbooks, prior PDFs, rendered charts, PDFs/Word/iXBRL outputs, and SEC receipts. Standard S3 API means trivial migration to AWS S3 / GCS. |

### 4. Domain Engines (Onboarding, Excel, Charts, Beverley, AI)
| Domain | Technology | Rationale |
|---|---|---|
| **Automated Onboarding (SEC + PDF + Excel)** | **SEC EDGAR Public API** (`httpx`) + **Docling / PyMuPDF + `pdfplumber`** + **`openpyxl`** | Free SEC filing retrieval; deterministic PDF table/layout extraction; full Excel sheet, formula, and named-range parsing. |
| **Standalone / Hybrid Excel Binding** | **`openpyxl` + Versioned Workbook Manifest** | Parses sheets, tables, named ranges, and cell coordinates (`Workbook.xlsx › Sheet!Cell`) into the Publishing Data Contract with cell-level lineage. |
| **Dynamic Chart Generation** | **Vega-Lite (`altair` + `vl-convert`)** | Declarative JSON chart specs themed by Style Library tokens, compiled by Rust-backed `vl-convert` to crisp SVG/PNG in milliseconds with no headless browser required. Embeds directly into Typst, HTML, and Word. |
| **Beverley Regulatory Engine** | **Python + `lxml` + XSD Validation + `Arelle`** | Industry-standard open-source XML schema and XBRL/iXBRL validation for Form N-PORT, N-CEN, N-MFP, N-CSR, Form PF, Form ADV, and K-1. Effective-dated rule packs stored as versioned modules. |
| **AI / LLM Gateway** | **Thin `LLMClient` adapter (or `LiteLLM`)** | Provider-agnostic structured JSON outputs for schema mapping, PDF onboarding extraction, RCA diagnostics, footnote drafting, and NLQ. Start with the lowest-cost high-accuracy API (or local Ollama for dev); swap providers via config without touching domain code. |

### 5. Security, Auth, Audit & Observability
| Concern | Technology | Migration Seam |
|---|---|---|
| **Auth & MFA (MVP)** | **Built-in Postgres Auth** (Argon2id password hashing + HTTP-only secure sessions/JWT + TOTP MFA) + Tenant RBAC tables | Wrapped behind an `AuthProvider` interface — plug in **WorkOS / Auth0 / Okta / Entra ID** (SAML/OIDC Enterprise SSO) later without altering RBAC or tenant isolation. |
| **Audit & SOC 1 Trail** | **Append-only Postgres `audit` schema** with cryptographic hash chaining | Built in from Slice 1; tamper-evident record of ingestions, overrides, JEs, AI decisions, approvals, and downloads. |
| **Observability** | **OpenTelemetry + Structured JSON Logging** | Zero vendor lock-in; console/local logs now, ship to Grafana/Loki, Datadog, or CloudWatch later. |

### 6. Hosting, CI/CD & Cost Profile

| Environment | Setup | Estimated Monthly Cost |
|---|---|---|
| **Local Development** | `docker-compose.yml` (`web`, `api`, `collab`, `worker`, `postgres`, `minio`) | \$0 |
| **MVP / Early Production** | Single cloud-agnostic container host (e.g., **Hetzner / DigitalOcean / Railway / Render / Fly.io**) + Managed Postgres + **Cloudflare R2** (\$0 egress) + **GitHub Actions** CI | **~\$25–\$75 / month** |
| **Growth / Enterprise (SOC 1)** | Same Docker images deployed to **AWS (ECS/EKS + RDS + S3)**, **GCP (Cloud Run/GKE + Cloud SQL + GCS)**, or **Azure**, plus Enterprise SSO (WorkOS/Okta) and dedicated worker autoscaling | Scales on demand; zero app rewrite |

---

## Repository Structure (Target Monorepo Layout)

Keeping frontend, collaboration sidecar, and backend in a single monorepo simplifies atomic user-journey slices, shared OpenAPI codegen, and single-command local spin-up:

```text
torrance-app/
├── docs/
│   ├── fever-house.md          # End-state functional blueprint (tech-agnostic)
│   └── tech-stack.md           # This tech stack & architecture blueprint
├── apps/
│   ├── web/                    # React 19 + TS + Vite frontend (migrated from root src/)
│   ├── collab/                 # Node/TS Yjs (Hocuspocus) real-time co-editing sidecar
│   └── api/                    # Python FastAPI app + Alembic migrations + workers
│       ├── app/
│       │   ├── core/           # Config, DB, AuthProvider seam, Storage seam, LLM seam
│       │   ├── domains/        # intake, data, close, exceptions, journals, workpapers,
│       │   │                   # statements, onboarding, beverley, sidewinder, portals
│       │   ├── engines/        # formula_dag, footing, excel_binder, typst_renderer,
│       │   │                   # ixbrl_renderer, docx_renderer, chart_renderer
│       │   └── workers/        # Async job handlers (close, onboarding, publishing)
│       └── migrations/         # Alembic versioned Postgres schemas
├── infra/
│   ├── docker-compose.yml      # Full local stack (web, api, collab, worker, postgres, minio)
│   └── Dockerfiles/            # Production OCI images
└── packages/
    └── api-client/             # Auto-generated TS client & types from FastAPI OpenAPI
```

*(We can restructure into `apps/web`, `apps/collab`, and `apps/api` cleanly as part of Slice 1 without breaking the existing prototype.)*

---

## Summary of Migration Seams

Every MVP cost-saving choice is isolated behind an interface so future migration is configuration + adapter swap rather than a rewrite:

| Component | MVP Choice | Enterprise Upgrade Path |
|---|---|---|
| Hosting | Single VPS / PaaS + Docker Compose | AWS ECS/EKS, GCP Cloud Run/GKE, or Azure |
| Database | Container or entry Managed Postgres | RDS / Cloud SQL Multi-AZ with encrypted PITR (plus Apache AGE or read-only graph projection if ever needed) |
| Object Storage | Cloudflare R2 / RustFS (S3 API) | AWS S3 / GCS with KMS customer-managed keys |
| Job Queue | Postgres-backed queue (`Procrastinate`) | Temporal or Redis/SQS-backed workers |
| Real-Time Co-Editing | Single Yjs (`Hocuspocus`) container | Multi-instance Hocuspocus scaled via Redis pub/sub |
| Auth / SSO | Built-in Argon2 + TOTP MFA | WorkOS / Okta / Entra ID (SAML & OIDC SSO) |
| AI Models | Low-cost hosted LLM via adapter | Enterprise VPC-hosted Bedrock / Vertex / Azure OpenAI |
| Publishing | Typst + Jinja2/Arelle + `python-docx` | Horizontal worker pool; swappable per-format renderers |
