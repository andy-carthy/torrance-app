# Torrance

Fund accounting, financial reporting, and regulatory filing automation platform for mid-market fund administrators.

- **End-State Blueprint:** [docs/fever-house.md](./docs/fever-house.md)
- **Tech Stack Framework:** [docs/tech-stack.md](./docs/tech-stack.md)

## Monorepo Layout

```text
├── apps/
│   ├── web/              # React 19 + TypeScript + Vite SPA
│   └── api/              # Python 3.12 + FastAPI + SQLAlchemy 2 + Alembic
├── packages/
│   └── api-client/       # Auto-generated TypeScript client from FastAPI OpenAPI
├── infra/
│   ├── docker-compose.yml
│   ├── postgres-init.sql
│   └── Dockerfiles/
└── docs/
    ├── fever-house.md
    └── tech-stack.md
```

## Quick Start (Local Development)

1. **Start local PostgreSQL 16 + S3-compatible object storage (RustFS):**
   ```bash
   docker compose -f infra/docker-compose.yml up -d postgres object-storage --wait
   ```
2. **Run database migrations & seed demo tenant/users/funds:**
   ```bash
   make migrate
   make seed
   ```
3. **Run the API and web app:**
   ```bash
   cd apps/api && uv run uvicorn app.main:app --reload
   npm run dev:web
   ```
4. **Regenerate typed TypeScript client after API schema changes:**
   ```bash
   make codegen
   ```
5. **Run verification checks:**
   ```bash
   make test-api
   npm run typecheck
   ```
