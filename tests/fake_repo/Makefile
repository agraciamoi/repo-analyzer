.PHONY: help install dev test lint format run clean docker-up docker-down migrate seed

help:  ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | sort | awk 'BEGIN {FS = ":.*?## "}; {printf "\033[36m%-20s\033[0m %s\n", $$1, $$2}'

install:  ## Install production dependencies
	pip install -r requirements.txt

dev:  ## Install all dependencies (prod + dev)
	pip install -r requirements.txt -r requirements-dev.txt
	pre-commit install

test:  ## Run test suite
	pytest --cov=src --cov-report=term-missing

test-fast:  ## Run tests excluding slow ones
	pytest -m "not slow" --tb=short

lint:  ## Run linter
	ruff check src/ tests/

format:  ## Format code
	ruff format src/ tests/

typecheck:  ## Run type checker
	mypy src/ --ignore-missing-imports

run:  ## Start development server
	uvicorn src.api.main:app --reload --port 8000

clean:  ## Remove build artifacts
	find . -type d -name __pycache__ -exec rm -rf {} +
	find . -type f -name "*.pyc" -delete
	rm -rf .pytest_cache .mypy_cache .ruff_cache htmlcov dist build *.egg-info

docker-up:  ## Start all services via Docker Compose
	docker compose up -d

docker-down:  ## Stop all services
	docker compose down

migrate:  ## Run database migrations
	python scripts/migrate.py

seed:  ## Seed database with sample data
	python scripts/migrate.py --seed

reset-db:  ## Reset and re-seed database
	python scripts/migrate.py --reset --seed
