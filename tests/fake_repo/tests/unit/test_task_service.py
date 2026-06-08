"""
Unit tests for TaskService.
"""

import pytest
from unittest.mock import MagicMock, patch
from datetime import datetime, timedelta

from src.services.task_service import TaskService
from src.models.task import Task, TaskCreate, TaskUpdate, TaskStatus, TaskPriority


@pytest.fixture
def mock_db():
    return MagicMock()


@pytest.fixture
def service(mock_db):
    return TaskService(mock_db)


class TestGetTasks:
    def test_returns_all_user_tasks(self, service, mock_db):
        mock_tasks = [
            Task(id=1, title="Task 1", owner_id=1, status="pending"),
            Task(id=2, title="Task 2", owner_id=1, status="done"),
        ]
        mock_db.query.return_value.filter.return_value.offset.return_value.limit.return_value.all.return_value = mock_tasks

        result = service.get_tasks(user_id=1)
        assert len(result) == 2

    def test_filters_by_status(self, service, mock_db):
        mock_db.query.return_value.filter.return_value.filter.return_value.offset.return_value.limit.return_value.all.return_value = []

        result = service.get_tasks(user_id=1, status="done")
        assert result == []

    def test_pagination(self, service, mock_db):
        service.get_tasks(user_id=1, skip=10, limit=5)
        # Verify offset and limit were called
        mock_db.query.return_value.filter.return_value.offset.assert_called_with(10)


class TestCreateTask:
    def test_creates_task_with_defaults(self, service, mock_db):
        task_data = TaskCreate(title="New task")

        result = service.create_task(task_data, owner_id=1)

        mock_db.add.assert_called_once()
        mock_db.commit.assert_called_once()

    def test_creates_task_with_all_fields(self, service, mock_db):
        due = datetime.utcnow() + timedelta(days=7)
        task_data = TaskCreate(
            title="Full task",
            description="A detailed description",
            status=TaskStatus.IN_PROGRESS,
            priority=TaskPriority.HIGH,
            project_id=5,
            assignee_id=2,
            due_date=due,
        )

        service.create_task(task_data, owner_id=1)
        mock_db.add.assert_called_once()


class TestUpdateTask:
    def test_updates_specific_fields(self, service, mock_db):
        existing = Task(id=1, title="Old title", status="pending", owner_id=1)
        mock_db.query.return_value.filter.return_value.first.return_value = existing

        update_data = TaskUpdate(title="New title")
        service.update_task(1, update_data)

        assert existing.title == "New title"
        mock_db.commit.assert_called()

    def test_updates_timestamp(self, service, mock_db):
        existing = Task(id=1, title="Task", status="pending", owner_id=1)
        existing.updated_at = datetime(2024, 1, 1)
        mock_db.query.return_value.filter.return_value.first.return_value = existing

        service.update_task(1, TaskUpdate(status=TaskStatus.DONE))

        assert existing.updated_at > datetime(2024, 1, 1)


class TestDeleteTask:
    def test_soft_deletes_task(self, service, mock_db):
        existing = Task(id=1, title="Task", status="pending", owner_id=1)
        mock_db.query.return_value.filter.return_value.first.return_value = existing

        service.delete_task(1)

        assert existing.status == "archived"
        mock_db.commit.assert_called()

    def test_delete_nonexistent_task(self, service, mock_db):
        mock_db.query.return_value.filter.return_value.first.return_value = None
        # Should not raise
        service.delete_task(999)


class TestGetOverdueTasks:
    def test_returns_overdue_pending_tasks(self, service, mock_db):
        overdue = Task(
            id=1,
            title="Overdue",
            status="pending",
            owner_id=1,
            due_date=datetime.utcnow() - timedelta(days=1),
        )
        mock_db.query.return_value.filter.return_value.all.return_value = [overdue]

        result = service.get_overdue_tasks(user_id=1)
        assert len(result) == 1
