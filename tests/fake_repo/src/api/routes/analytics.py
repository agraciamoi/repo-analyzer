"""
Analytics and reporting endpoints.
"""

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session
from sqlalchemy import func, text
from datetime import datetime, timedelta
from typing import Optional

from src.utils.database import get_db
from src.api.auth import get_current_user
from src.models.user import User
from src.models.task import Task

router = APIRouter()


@router.get("/summary")
async def get_summary(
    days: int = Query(30, ge=1, le=365),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Get task summary for the last N days."""
    cutoff = datetime.utcnow() - timedelta(days=days)

    # WARNING: This query is not optimized for large datasets
    # See issue #51
    total = db.query(func.count(Task.id)).filter(
        Task.owner_id == current_user.id,
        Task.created_at >= cutoff,
    ).scalar()

    completed = db.query(func.count(Task.id)).filter(
        Task.owner_id == current_user.id,
        Task.status == "done",
        Task.updated_at >= cutoff,
    ).scalar()

    return {
        "period_days": days,
        "total_tasks": total,
        "completed_tasks": completed,
        "completion_rate": round(completed / total * 100, 1) if total > 0 else 0,
    }


@router.get("/velocity")
async def get_velocity(
    weeks: int = Query(4, ge=1, le=52),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Calculate task completion velocity per week."""
    # FIXME: Raw SQL — should be refactored to use ORM
    query = text("""
        SELECT 
            DATE_TRUNC('week', updated_at) as week_start,
            COUNT(*) as completed_count
        FROM tasks
        WHERE owner_id = :user_id
          AND status = 'done'
          AND updated_at >= NOW() - INTERVAL ':weeks weeks'
        GROUP BY week_start
        ORDER BY week_start DESC
    """)

    result = db.execute(query, {"user_id": current_user.id, "weeks": weeks})
    return [{"week": str(row[0]), "completed": row[1]} for row in result]
