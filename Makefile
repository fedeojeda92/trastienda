.PHONY: demo reset-demo test-whatsapp setup up up-all down migrate seed dev erp test test-unit lint format typecheck check eval

API = cd apps/api && set -a && . ../../.env && set +a && uv run
ERP = cd apps/erp-mcp && set -a && . ../../.env && set +a && uv run

setup:            ## Install dependencies and git hooks
	cd apps/api && uv sync
	cd apps/erp-mcp && uv sync
	uvx pre-commit install

up:               ## Start Postgres
	docker compose up -d --wait db

up-all:           ## Build and run everything in containers (db + erp + api)
	docker compose --profile all up -d --build --wait

demo:             ## Public demo from this machine: production images + Cloudflare tunnel
	./scripts/demo.sh

reset-demo:       ## Empty conversations, runs, approvals and audit (keeps companies and users); restart the ERPs
	docker compose exec -T db sh -c 'psql -U "$$POSTGRES_USER" -d "$$POSTGRES_DB" -c "TRUNCATE conversations, audit_events CASCADE;"'
	docker compose restart erp

down:             ## Stop containers
	docker compose --profile all down

migrate:          ## Apply database migrations
	$(API) alembic upgrade head

seed:             ## Load the two demo companies and their users
	$(API) python -m app.seed

erp:              ## Run the simulated ERPs (MCP) on :8100
	$(ERP) erp-mcp

dev:              ## Run the API with auto-reload on :8000
	$(API) uvicorn app.main:app --reload

test:             ## All tests (needs `make up`)
	$(ERP) pytest -q
	$(API) pytest -q

test-whatsapp:    ## WhatsApp adapter tests against a fake Meta (verbose, for demos)
	$(API) pytest -v tests/test_whatsapp.py tests/integration/test_whatsapp_webhook.py

test-unit:        ## Tests that need no database
	$(ERP) pytest -q
	$(API) pytest -q -m "not db"

lint:
	cd apps/erp-mcp && uv run ruff check . && uv run ruff format --check .
	cd apps/api && uv run ruff check . && uv run ruff format --check .

format:
	cd apps/erp-mcp && uv run ruff check --fix . && uv run ruff format .
	cd apps/api && uv run ruff check --fix . && uv run ruff format .

typecheck:
	cd apps/erp-mcp && uv run mypy
	cd apps/api && uv run mypy

check: lint typecheck test   ## Same as CI
