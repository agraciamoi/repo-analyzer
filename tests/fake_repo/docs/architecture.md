# Architecture

## Overview

TaskFlow follows a layered architecture pattern:

```
┌──────────────────────────┐
│     API Layer (FastAPI)   │  Routes, middleware, auth
├──────────────────────────┤
│    Service Layer          │  Business logic, validation
├──────────────────────────┤
│    Model Layer (SQLAlchemy)│  ORM models, schemas
├──────────────────────────┤
│    Database (PostgreSQL)  │  Persistent storage
└──────────────────────────┘
```

## Design Decisions

### ADR-001: FastAPI over Flask/Django
- **Decision**: Use FastAPI as the web framework
- **Rationale**: Built-in async support, automatic OpenAPI docs, Pydantic validation, good performance
- **Trade-offs**: Smaller ecosystem than Django, less "batteries included"

### ADR-002: Soft deletes
- **Decision**: Tasks are archived (soft deleted) instead of removed from DB
- **Rationale**: Enables undo, audit trails, and analytics on historical data
- **Trade-offs**: Queries must filter archived items, DB grows over time

### ADR-003: JWT-based auth
- **Decision**: Stateless JWT tokens for authentication
- **Rationale**: Simple, no session store needed, works well with API consumers
- **Trade-offs**: Token revocation requires additional infrastructure (not yet implemented)

### ADR-004: In-memory rate limiting
- **Decision**: Rate limiter stores counters in-process memory
- **Rationale**: Simple to implement, good enough for single-instance deployment
- **Trade-offs**: Doesn't work across multiple instances. Will migrate to Redis (#67).

## Future Considerations

- [ ] Move to Alembic for proper migration versioning
- [ ] Add Redis for caching and distributed rate limiting
- [ ] Implement event sourcing for task history
- [ ] Add GraphQL API alongside REST
