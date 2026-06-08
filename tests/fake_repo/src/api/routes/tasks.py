"""
Task CRUD route handlers.
"""

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session
from typing import List, Optional
from datetime import datetime

from src.models.task import Task, TaskCreate, TaskUpdate, TaskResponse
from src.models.user import User
from src.services.task_service import TaskService
from src.utils.database import get_db
from src.api.auth import get_current_user

router = APIRouter()


@router.get("/", response_model=List[TaskResponse])
async def list_tasks(
    project_id: Optional[int] = None,
    status: Optional[str] = Query(None, regex="^(pending|in_progress|done|archived)$"),
    label: Optional[str] = None,
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """List tasks with optional filters and pagination."""
    service = TaskService(db)
    tasks = service.get_tasks(
        user_id=current_user.id,
        project_id=project_id,
        status=status,
        label=label,
        skip=skip,
        limit=limit,
    )
    return tasks


@router.post("/", response_model=TaskResponse, status_code=201)
async def create_task(
    task_data: TaskCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Create a new task."""
    service = TaskService(db)

    if task_data.project_id:
        project = service.get_project(task_data.project_id)
        if not project or project.owner_id != current_user.id:
            raise HTTPException(status_code=404, detail="Project not found")

    task = service.create_task(task_data, owner_id=current_user.id)
    return task


@router.get("/{task_id}", response_model=TaskResponse)
async def get_task(
    task_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Get a specific task by ID."""
    service = TaskService(db)
    task = service.get_task(task_id)

    if not task:
        raise HTTPException(status_code=404, detail="Task not found")

    # FIXME: Should also check team membership, not just ownership
    if task.owner_id != current_user.id:
        raise HTTPException(status_code=403, detail="Not authorized")

    return task


@router.put("/{task_id}", response_model=TaskResponse)
async def update_task(
    task_id: int,
    task_data: TaskUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Update an existing task."""
    service = TaskService(db)
    task = service.get_task(task_id)

    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    if task.owner_id != current_user.id:
        raise HTTPException(status_code=403, detail="Not authorized")

    updated = service.update_task(task_id, task_data)
    return updated


@router.delete("/{task_id}", status_code=204)
async def delete_task(
    task_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Delete a task (soft delete)."""
    service = TaskService(db)
    task = service.get_task(task_id)

    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    if task.owner_id != current_user.id:
        raise HTTPException(status_code=403, detail="Not authorized")

    # TODO: Should this cascade to subtasks?
    service.delete_task(task_id)
