# Configuration Reference

TaskFlow is configured via environment variables. Copy `.env.example` to `.env` and edit as needed.

## Core Settings

| Variable | Default | Description |
|----------|---------|-------------|
| `APP_VERSION` | `1.2.0` | Displayed in `/health` and OpenAPI docs |
| `ENVIRONMENT` | `development` | One of: `development`, `staging`, `production` |
| `DEBUG` | `true` | Enable debug mode and verbose logging |

## Database

| Variable | Default | Description |
|----------|---------|-------------|
| `DATABASE_URL` | `postgresql://...` | Full PostgreSQL connection string |

Supports PostgreSQL 14+ and SQLite (for development only).

## Authentication

| Variable | Default | Description |
|----------|---------|-------------|
| `JWT_SECRET` | `change-me...` | Secret key for JWT signing. **Must be changed in production.** |
| `JWT_ALGORITHM` | `HS256` | JWT algorithm |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | `30` | Token TTL in minutes |

## CORS

| Variable | Default | Description |
|----------|---------|-------------|
| `ALLOWED_ORIGINS` | `http://localhost:3000,...` | Comma-separated list of allowed CORS origins |

## Observability

| Variable | Default | Description |
|----------|---------|-------------|
| `SENTRY_DSN` | (empty) | Sentry error tracking DSN |
| `LOG_LEVEL` | `INFO` | Python logging level |

## Webhooks

| Variable | Default | Description |
|----------|---------|-------------|
| `WEBHOOK_SECRET` | (empty) | Secret for signing outbound webhook payloads |
