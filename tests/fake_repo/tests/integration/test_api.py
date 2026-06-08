"""
Integration tests for task API endpoints.
"""

import pytest
from fastapi.testclient import TestClient
from unittest.mock import patch, MagicMock
from datetime import datetime

from src.api.main import app


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def auth_headers():
    """Mock JWT token for authenticated requests."""
    return {"Authorization": "Bearer test-token-12345"}


@pytest.fixture(autouse=True)
def mock_auth():
    """Bypass authentication for integration tests."""
    mock_user = MagicMock()
    mock_user.id = 1
    mock_user.email = "test@example.com"
    mock_user.username = "testuser"

    with patch("src.api.routes.tasks.get_current_user", return_value=mock_user):
        with patch("src.api.routes.projects.get_current_user", return_value=mock_user):
            yield mock_user


class TestHealthCheck:
    def test_health_returns_200(self, client):
        response = client.get("/health")
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "healthy"
        assert "version" in data


class TestTaskEndpoints:
    @patch("src.api.routes.tasks.TaskService")
    def test_list_tasks_empty(self, mock_service_cls, client, auth_headers):
        mock_service_cls.return_value.get_tasks.return_value = []

        response = client.get("/api/v1/tasks", headers=auth_headers)
        assert response.status_code == 200
        assert response.json() == []

    @patch("src.api.routes.tasks.TaskService")
    def test_create_task_success(self, mock_service_cls, client, auth_headers):
        mock_task = MagicMock()
        mock_task.id = 1
        mock_task.title = "Test task"
        mock_task.description = None
        mock_task.status = "pending"
        mock_task.priority = "medium"
        mock_task.project_id = None
        mock_task.owner_id = 1
        mock_task.assignee_id = None
        mock_task.due_date = None
        mock_task.created_at = datetime(2024, 6, 1)
        mock_task.updated_at = datetime(2024, 6, 1)

        mock_service_cls.return_value.create_task.return_value = mock_task

        response = client.post(
            "/api/v1/tasks",
            json={"title": "Test task"},
            headers=auth_headers,
        )
        assert response.status_code == 201
        assert response.json()["title"] == "Test task"

    @patch("src.api.routes.tasks.TaskService")
    def test_create_task_empty_title(self, mock_service_cls, client, auth_headers):
        response = client.post(
            "/api/v1/tasks",
            json={"title": ""},
            headers=auth_headers,
        )
        assert response.status_code == 422

    @patch("src.api.routes.tasks.TaskService")
    def test_get_task_not_found(self, mock_service_cls, client, auth_headers):
        mock_service_cls.return_value.get_task.return_value = None

        response = client.get("/api/v1/tasks/999", headers=auth_headers)
        assert response.status_code == 404

    @patch("src.api.routes.tasks.TaskService")
    def test_delete_task_unauthorized(self, mock_service_cls, client, auth_headers):
        mock_task = MagicMock()
        mock_task.owner_id = 999  # Different user
        mock_service_cls.return_value.get_task.return_value = mock_task

        response = client.delete("/api/v1/tasks/1", headers=auth_headers)
        assert response.status_code == 403


class TestProjectEndpoints:
    @patch("src.api.routes.projects.ProjectService")
    def test_list_projects(self, mock_service_cls, client, auth_headers):
        mock_service_cls.return_value.get_projects.return_value = []

        response = client.get("/api/v1/projects", headers=auth_headers)
        assert response.status_code == 200


class TestDebugEndpoints:
    def test_debug_reset_blocked_in_production(self, client):
        with patch("src.api.main.settings") as mock_settings:
            mock_settings.ENVIRONMENT = "production"
            response = client.get("/api/v1/debug/reset")
            assert response.status_code == 403
