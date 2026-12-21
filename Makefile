.PHONY: up down migrate seed test-api build-web codegen lint

up:
	docker compose -f infra/docker-compose.yml up -d

down:
	docker compose -f infra/docker-compose.yml down

migrate:
	cd apps/api && uv run alembic upgrade head

seed:
	cd apps/api && uv run python -m app.scripts.seed

test-api:
	cd apps/api && uv run pytest -v

codegen:
	cd apps/api && uv run python -m app.scripts.export_openapi ../../packages/api-client/openapi.json
	npm run codegen:api

build-web:
	npm run build:web

lint:
	cd apps/api && uv run ruff check app tests
	npm run lint:web
