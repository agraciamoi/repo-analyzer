"""
Custom exceptions for the TaskFlow application.

Exception hierarchy:
    TaskFlowError
    ├── AuthenticationError
    │   ├── InvalidTokenError
    │   └── TokenExpiredError
    ├── AuthorizationError
    ├── NotFoundError
    │   ├── TaskNotFoundError
    │   └── ProjectNotFoundError
    ├── ValidationError
    │   ├── InvalidStatusTransition
    │   └── DuplicateEntryError
    └── ExternalServiceError
        └── WebhookDeliveryError
"""

from typing import Any, Optional


class TaskFlowError(Exception):
    """Base exception for all TaskFlow errors."""

    def __init__(
        self,
        message: str = "An unexpected error occurred",
        *,
        code: Optional[str] = None,
        details: Optional[dict[str, Any]] = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code or "UNKNOWN_ERROR"
        self.details = details or {}

    def to_dict(self) -> dict[str, Any]:
        return {
            "error": self.code,
            "message": self.message,
            "details": self.details,
        }


# ─── Authentication ───


class AuthenticationError(TaskFlowError):
    """Raised when authentication fails."""

    def __init__(self, message: str = "Authentication failed", **kwargs):
        super().__init__(message, code="AUTH_ERROR", **kwargs)


class InvalidTokenError(AuthenticationError):
    """Raised when JWT token is malformed or invalid."""

    def __init__(self, reason: str = "Token is invalid"):
        super().__init__(f"Invalid token: {reason}", details={"reason": reason})
        self.code = "INVALID_TOKEN"


class TokenExpiredError(AuthenticationError):
    """Raised when JWT token has expired."""

    def __init__(self):
        super().__init__("Token has expired")
        self.code = "TOKEN_EXPIRED"


# ─── Authorization ───


class AuthorizationError(TaskFlowError):
    """Raised when user lacks permission for an action."""

    def __init__(
        self,
        action: str = "perform this action",
        resource: Optional[str] = None,
    ):
        msg = f"Not authorized to {action}"
        if resource:
            msg += f" on {resource}"
        super().__init__(msg, code="FORBIDDEN", details={"action": action})


# ─── Not Found ───


class NotFoundError(TaskFlowError):
    """Raised when a requested resource doesn't exist."""

    def __init__(self, resource: str, identifier: Any):
        super().__init__(
            f"{resource} with id '{identifier}' not found",
            code="NOT_FOUND",
            details={"resource": resource, "id": identifier},
        )


class TaskNotFoundError(NotFoundError):
    def __init__(self, task_id: int):
        super().__init__("Task", task_id)


class ProjectNotFoundError(NotFoundError):
    def __init__(self, project_id: int):
        super().__init__("Project", project_id)


# ─── Validation ───


class ValidationError(TaskFlowError):
    """Raised when input data is invalid."""

    def __init__(self, message: str = "Validation failed", **kwargs):
        super().__init__(message, code="VALIDATION_ERROR", **kwargs)


class InvalidStatusTransition(ValidationError):
    """Raised when task status change violates allowed transitions."""

    ALLOWED_TRANSITIONS = {
        "pending": {"in_progress", "archived"},
        "in_progress": {"done", "pending", "archived"},
        "done": {"archived", "pending"},
        "archived": {"pending"},
    }

    def __init__(self, current: str, requested: str):
        allowed = self.ALLOWED_TRANSITIONS.get(current, set())
        super().__init__(
            f"Cannot transition from '{current}' to '{requested}'. "
            f"Allowed: {allowed}",
            details={"current": current, "requested": requested, "allowed": list(allowed)},
        )


class DuplicateEntryError(ValidationError):
    """Raised when a unique constraint would be violated."""

    def __init__(self, field: str, value: Any):
        super().__init__(
            f"Duplicate value '{value}' for field '{field}'",
            details={"field": field, "value": value},
        )


# ─── External Services ───


class ExternalServiceError(TaskFlowError):
    """Raised when an external service call fails."""

    def __init__(self, service: str, message: str = "Service unavailable"):
        super().__init__(
            f"External service '{service}': {message}",
            code="EXTERNAL_ERROR",
            details={"service": service},
        )


class WebhookDeliveryError(ExternalServiceError):
    """Raised when webhook delivery fails after all retries."""

    def __init__(self, url: str, status_code: Optional[int] = None):
        details_msg = f"status={status_code}" if status_code else "connection failed"
        super().__init__("webhook", f"Delivery to {url} failed ({details_msg})")
        self.details["url"] = url
        self.details["status_code"] = status_code
