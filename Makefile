.PHONY: help install up down logs test test-db migrate migration history lint fmt types arch check clean

help:            ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) \
		| awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-10s\033[0m %s\n", $$1, $$2}'

install:         ## Install dependencies
	poetry install

up:              ## Start the stack (Postgres + API)
	docker compose up --build -d
	@echo "API:      http://localhost:$${API_HOST_PORT:-8080}/health"
	@echo "Postgres: localhost:$${POSTGRES_HOST_PORT:-5433}"

down:            ## Stop the stack
	docker compose down

logs:            ## Follow API logs
	docker compose logs -f api

test:            ## Run the test suite (db tests skip without a database)
	poetry run pytest -q

test-db:         ## Start Postgres, migrate, then run everything
	docker compose up -d postgres
	@until docker compose exec -T postgres pg_isready -U postgres >/dev/null 2>&1; do sleep 1; done
	DATABASE_URL=postgresql://postgres:postgres@localhost:$${POSTGRES_HOST_PORT:-5433}/deciguard \
		poetry run alembic upgrade head
	DATABASE_URL=postgresql://postgres:postgres@localhost:$${POSTGRES_HOST_PORT:-5433}/deciguard \
		poetry run pytest -q

migrate:         ## Apply migrations to head
	poetry run alembic upgrade head

migration:       ## Create a new empty migration: make migration M="add x"
	poetry run alembic revision -m "$(M)"

history:         ## Show migration history
	poetry run alembic history --verbose

lint:            ## Lint
	poetry run ruff check .

fmt:             ## Format
	poetry run ruff format .
	poetry run ruff check --fix .

types:           ## Type-check
	poetry run mypy

arch:            ## Check the architectural import contracts
	poetry run lint-imports

check: lint types arch test   ## Everything CI runs

clean:
	rm -rf .pytest_cache .mypy_cache .ruff_cache
	find . -type d -name __pycache__ -prune -exec rm -rf {} +
