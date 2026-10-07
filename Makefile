.PHONY: help install up down logs test lint fmt types arch check clean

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

test:            ## Run the test suite (includes the architecture contracts)
	poetry run pytest -q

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
