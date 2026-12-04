.DEFAULT_GOAL := help
PY ?= python

help:  ## list targets
	@grep -E '^[a-z-]+:.*##' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-12s %s\n", $$1, $$2}'

install:  ## install Python and web dependencies
	$(PY) -m pip install -e libs/pulsewatch_common pytest pytest-asyncio ruff alembic uvicorn fastapi "sqlalchemy>=2" "psycopg[binary]" httpx pydantic-settings
	cd apps/web && npm ci

db-up:  ## start a local PostgreSQL (docker)
	docker compose up -d postgres

init:  ## create databases and local .env.* files
	$(PY) scripts/dev.py init

migrate:  ## run migrations and create the per-service database roles
	$(PY) scripts/dev.py migrate

test:  ## run the whole test suite (needs PostgreSQL, see TEST_PG_URL)
	$(PY) -m pytest -q

lint:  ## lint and format check
	$(PY) -m ruff check . && $(PY) -m ruff format --check .

web:  ## build the web app
	cd apps/web && npm run build

assemble-main:  ## build the self-contained "main" deploy folder and verify it
	$(PY) scripts/assemble.py main && $(PY) scripts/verify_assembled.py main

assemble-checker:  ## build the self-contained "checker" deploy folder and verify it
	$(PY) scripts/assemble.py checker && $(PY) scripts/verify_assembled.py checker

.PHONY: help install db-up init migrate test lint web assemble-main assemble-checker
