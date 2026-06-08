"""
Task service — business logic layer.
"""

from sqlalchemy.orm import Session
from typing import Optional, List
from datetime import datetime

from src.models.task import Task, TaskCreate, TaskUpdate


class TaskService:
    def __init__(self, db: Session):
        self.db = db

    def get_tasks(
        self,
        user_id: int,
        project_id: Optional[int] = None,
        status: Optional[str] = None,
        label: Optional[str] = None,
        skip: int = 0,
        limit: int = 50,
    ) -> List[Task]:
        query = self.db.query(Task).filter(Task.owner_id == user_id)

        if project_id:
            query = query.filter(Task.project_id == project_id)
        if status:
            query = query.filter(Task.status == status)
        # TODO: Add label filtering via join

        return query.offset(skip).limit(limit).all()

    def get_task(self, task_id: int) -> Optional[Task]:
        return self.db.query(Task).filter(Task.id == task_id).first()

    def create_task(self, task_data: TaskCreate, owner_id: int) -> Task:
        task = Task(
            title=task_data.title,
            description=task_data.description,
            status=task_data.status.value if task_data.status else "pending",
            priority=task_data.priority.value if task_data.priority else "medium",
            project_id=task_data.project_id,
            owner_id=owner_id,
            assignee_id=task_data.assignee_id,
            due_date=task_data.due_date,
        )
        self.db.add(task)
        self.db.commit()
        self.db.refresh(task)
        return task

    def update_task(self, task_id: int, task_data: TaskUpdate) -> Task:
        task = self.get_task(task_id)
        update_data = task_data.model_dump(exclude_unset=True)

        for field, value in update_data.items():
            if hasattr(value, "value"):  # Handle enums
                value = value.value
            setattr(task, field, value)

        task.updated_at = datetime.utcnow()
        self.db.commit()
        self.db.refresh(task)
        return task

    def delete_task(self, task_id: int) -> None:
        task = self.get_task(task_id)
        if task:
            # Soft delete — mark as archived
            task.status = "archived"
            task.updated_at = datetime.utcnow()
            self.db.commit()

    def get_overdue_tasks(self, user_id: int) -> List[Task]:
        """Get all overdue tasks that aren't completed."""
        now = datetime.utcnow()
        return (
            self.db.query(Task)
            .filter(
                Task.owner_id == user_id,
                Task.due_date < now,
                Task.status != "done",
                Task.status != "archived",
            )
            .all()
        )
