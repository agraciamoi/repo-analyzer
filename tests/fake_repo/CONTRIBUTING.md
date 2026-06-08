# Contributing to TaskFlow

Thanks for your interest in contributing! Here's how to get started.

## Development Setup

1. Fork and clone the repository
2. Create a virtual environment: `python -m venv venv && source venv/bin/activate`
3. Install dependencies: `pip install -r requirements.txt -r requirements-dev.txt`
4. Copy env: `cp .env.example .env`
5. Start Postgres: `docker compose up db -d`
6. Run migrations: `python scripts/migrate.py`
7. Run tests: `pytest`

## Code Style

- We use **ruff** for linting and formatting
- Run `ruff check .` and `ruff format .` before committing
- Type hints are required for all public functions

## Branching Strategy

- `main` — stable, production-ready
- `develop` — integration branch
- `feature/xxx` — feature branches off develop
- `fix/xxx` — bugfix branches

## Pull Request Process

1. Create a feature branch from `develop`
2. Write tests for new functionality
3. Ensure all tests pass and coverage doesn't drop
4. Update documentation if needed
5. Open a PR with a clear description
6. Request review from at least one maintainer

## Commit Messages

We follow [Conventional Commits](https://www.conventionalcommits.org/):

```
feat: add label filtering to task list
fix: correct pagination for large datasets
docs: update API endpoint table
test: add integration tests for auth flow
chore: upgrade FastAPI to 0.111
```

## Reporting Issues

Use the issue templates provided in `.github/ISSUE_TEMPLATE/`.
