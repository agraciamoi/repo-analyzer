#!/usr/bin/env python3
"""
Database migration runner.

Usage:
    python scripts/migrate.py          # Run pending migrations
    python scripts/migrate.py --seed   # Run migrations + seed data
    python scripts/migrate.py --reset  # Drop all tables and recreate
"""

import sys
import argparse
import logging
from datetime import datetime, timedelta
from random import choice, randint

# Add parent dir to path
sys.path.insert(0, ".")

from src.utils.database import engine, Base, SessionLocal
from src.models.task import Task
from src.models.user import User
from src.models.project import Project
from src.models.label import Label

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


def run_migrations():
    """Create all tables."""
    logger.info("Running migrations...")
    Base.metadata.create_all(bind=engine)
    logger.info("Migrations complete.")


def seed_data():
    """Insert sample data for development."""
    logger.info("Seeding database...")
    db = SessionLocal()

    try:
        # Create demo user
        user = User(
            email="demo@taskflow.dev",
            username="demo",
            hashed_password="$2b$12$placeholder_hash_for_demo_only",
        )
        db.add(user)
        db.flush()

        # Create projects
        projects = []
        for name in ["Backend API", "Frontend App", "DevOps", "Documentation"]:
            p = Project(name=name, description=f"The {name} project", owner_id=user.id)
            db.add(p)
            projects.append(p)
        db.flush()

        # Create labels
        labels_data = [
            ("bug", "#ef4444"),
            ("feature", "#3b82f6"),
            ("improvement", "#f59e0b"),
            ("documentation", "#10b981"),
            ("urgent", "#dc2626"),
        ]
        for name, color in labels_data:
            db.add(Label(name=name, color=color))
        db.flush()

        # Create sample tasks
        statuses = ["pending", "in_progress", "done", "archived"]
        priorities = ["low", "medium", "high", "critical"]
        titles = [
            "Fix login redirect loop",
            "Add dark mode support",
            "Optimize database queries",
            "Write API documentation",
            "Set up monitoring alerts",
            "Implement webhook retries",
            "Add rate limiting to API",
            "Create onboarding flow",
            "Fix pagination edge case",
            "Upgrade Python to 3.12",
            "Add export to CSV feature",
            "Review security audit results",
            "Refactor auth middleware",
            "Add task search endpoint",
            "Set up staging environment",
        ]

        for i, title in enumerate(titles):
            task = Task(
                title=title,
                description=f"Details for: {title}",
                status=choice(statuses),
                priority=choice(priorities),
                project_id=choice(projects).id,
                owner_id=user.id,
                due_date=datetime.utcnow() + timedelta(days=randint(-5, 30)),
            )
            db.add(task)

        db.commit()
        logger.info("Seeded %d tasks, %d projects, %d labels", len(titles), len(projects), len(labels_data))

    except Exception as e:
        db.rollback()
        logger.error("Seeding failed: %s", e)
        raise
    finally:
        db.close()


def reset_database():
    """Drop and recreate all tables."""
    logger.warning("Resetting database — all data will be lost!")
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    logger.info("Database reset complete.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="TaskFlow DB migrations")
    parser.add_argument("--seed", action="store_true", help="Seed sample data")
    parser.add_argument("--reset", action="store_true", help="Reset database")
    args = parser.parse_args()

    if args.reset:
        reset_database()

    run_migrations()

    if args.seed:
        seed_data()
