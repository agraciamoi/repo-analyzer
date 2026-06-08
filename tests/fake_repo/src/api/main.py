"""
TaskFlow API — Main application entry point.
"""

from fastapi import FastAPI, HTTPException, Depends
from fastapi.middleware.cors import CORSMiddleware
from contextlib import asynccontextmanager
import logging

from src.api.routes import tasks, projects, analytics, auth
from src.api.middleware import RateLimitMiddleware, RequestLoggingMiddleware
from src.utils.config import settings
from src.utils.database import engine, Base

logger = logging.getLogger(__name__)

# BUG: This creates tables on every startup, should use migrations
Base.metadata.create_all(bind=engine)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan handler."""
    logger.info("Starting TaskFlow API v%s", settings.APP_VERSION)
    # TODO: Add startup health checks
    yield
    logger.info("Shutting down TaskFlow API")


app = FastAPI(
    title="TaskFlow API",
    description="A lightweight task management REST API",
    version=settings.APP_VERSION,
    lifespan=lifespan,
)

# Middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(RateLimitMiddleware, max_requests=100, window_seconds=60)
app.add_middleware(RequestLoggingMiddleware)

# Routes
app.include_router(auth.router, prefix="/api/v1/auth", tags=["Authentication"])
app.include_router(tasks.router, prefix="/api/v1/tasks", tags=["Tasks"])
app.include_router(projects.router, prefix="/api/v1/projects", tags=["Projects"])
app.include_router(analytics.router, prefix="/api/v1/analytics", tags=["Analytics"])


@app.get("/health")
async def health_check():
    return {"status": "healthy", "version": settings.APP_VERSION}


# HACK: Quick fix for demo — remove before production
@app.get("/api/v1/debug/reset")
async def debug_reset():
    """Reset database — FOR DEVELOPMENT ONLY."""
    if settings.ENVIRONMENT != "development":
        raise HTTPException(status_code=403, detail="Not allowed in production")
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    return {"status": "reset complete"}
