# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [1.2.0] - 2024-06-10

### Added
- Analytics endpoint with task velocity tracking
- Webhook notification service for task events
- Rate limiting middleware
- Request logging middleware

### Changed
- Migrated Pydantic schemas to v2 syntax (`from_attributes` instead of `orm_mode`)
- Upgraded FastAPI to 0.111.0

### Fixed
- Pagination returning wrong `has_more` flag when at exact boundary
- Auth token expiry not respecting configured timeout

## [1.1.0] - 2024-05-15

### Added
- Label system with color support
- Task filtering by label, status, and priority
- Soft delete for tasks (archive instead of remove)

### Fixed
- CORS middleware not allowing credentials

## [1.0.0] - 2024-04-01

### Added
- Initial release
- Task and Project CRUD
- JWT authentication
- PostgreSQL support
- Docker Compose setup
- CI/CD pipeline with GitHub Actions
