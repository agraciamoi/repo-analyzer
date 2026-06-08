"""
Advanced type patterns used throughout the codebase.

This module demonstrates generics, protocols, abstract base classes,
and dataclasses — all patterns the analyzer should handle correctly.
"""

from __future__ import annotations

import abc
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import (
    Any,
    Callable,
    Generic,
    Iterator,
    Literal,
    Optional,
    Protocol,
    TypeVar,
    runtime_checkable,
)


# ─────────────────────────────────────────────────────────────
# TypeVars and Generics
# ─────────────────────────────────────────────────────────────

T = TypeVar("T")
K = TypeVar("K", str, int)
V = TypeVar("V")


class Repository(Generic[T]):
    """Generic repository pattern for any entity type."""

    def __init__(self, entity_type: type[T]) -> None:
        self._entity_type = entity_type
        self._store: dict[int, T] = {}
        self._next_id: int = 1

    def add(self, entity: T) -> int:
        entity_id = self._next_id
        self._store[entity_id] = entity
        self._next_id += 1
        return entity_id

    def get(self, entity_id: int) -> Optional[T]:
        return self._store.get(entity_id)

    def list_all(self) -> list[T]:
        return list(self._store.values())

    def delete(self, entity_id: int) -> bool:
        return self._store.pop(entity_id, None) is not None

    def count(self) -> int:
        return len(self._store)


class KeyValueStore(Generic[K, V]):
    """Multi-param generic: key-value store with constrained key types."""

    def __init__(self) -> None:
        self._data: dict[K, V] = {}

    def set(self, key: K, value: V) -> None:
        self._data[key] = value

    def get(self, key: K, default: V | None = None) -> V | None:
        return self._data.get(key, default)


# ─────────────────────────────────────────────────────────────
# Protocols (structural subtyping)
# ─────────────────────────────────────────────────────────────


@runtime_checkable
class Serializable(Protocol):
    """Any object that can serialize itself to a dict."""

    def to_dict(self) -> dict[str, Any]: ...


@runtime_checkable
class Timestamped(Protocol):
    """Any object with created_at and updated_at."""

    created_at: datetime
    updated_at: datetime


class Identifiable(Protocol):
    """Objects with a unique ID."""

    @property
    def id(self) -> int: ...


# ─────────────────────────────────────────────────────────────
# Abstract Base Classes
# ─────────────────────────────────────────────────────────────


class BaseEntity(abc.ABC):
    """Abstract base for all domain entities."""

    @abc.abstractmethod
    def validate(self) -> bool:
        """Validate entity invariants."""
        ...

    @abc.abstractmethod
    def to_dict(self) -> dict[str, Any]:
        """Serialize to dictionary."""
        ...

    def __repr__(self) -> str:
        return f"<{self.__class__.__name__}>"


class Auditable(abc.ABC):
    """Mixin for entities that track creation/modification."""

    @abc.abstractmethod
    def get_audit_log(self) -> list[dict[str, Any]]:
        ...

    @abc.abstractmethod
    def record_change(self, field: str, old_value: Any, new_value: Any) -> None:
        ...


# ─────────────────────────────────────────────────────────────
# Dataclasses
# ─────────────────────────────────────────────────────────────


class Priority(Enum):
    LOW = 1
    MEDIUM = 2
    HIGH = 3
    CRITICAL = 4


@dataclass(frozen=True)
class TaskEvent:
    """Immutable event representing a task state change."""

    task_id: int
    event_type: str
    timestamp: datetime
    actor_id: int
    data: dict[str, Any] = field(default_factory=dict)

    def is_recent(self, hours: int = 24) -> bool:
        delta = datetime.utcnow() - self.timestamp
        return delta.total_seconds() < hours * 3600


@dataclass
class TaskFilter:
    """Mutable filter criteria for task queries."""

    status: Optional[str] = None
    priority: Optional[Priority] = None
    project_id: Optional[int] = None
    assignee_id: Optional[int] = None
    label: Optional[str] = None
    created_after: Optional[datetime] = None
    created_before: Optional[datetime] = None
    search_query: Optional[str] = None
    include_archived: bool = False

    def is_empty(self) -> bool:
        """Check if no filters are set."""
        return all(
            getattr(self, f.name) in (None, False, "")
            for f in self.__dataclass_fields__.values()
            if f.name != "include_archived"
        )

    def to_query_params(self) -> dict[str, str]:
        """Convert to URL query parameters."""
        params = {}
        for f_name in self.__dataclass_fields__:
            value = getattr(self, f_name)
            if value is not None and value is not False:
                if isinstance(value, datetime):
                    params[f_name] = value.isoformat()
                elif isinstance(value, Enum):
                    params[f_name] = value.name.lower()
                else:
                    params[f_name] = str(value)
        return params


# ─────────────────────────────────────────────────────────────
# Multiple inheritance + diamond problem
# ─────────────────────────────────────────────────────────────


class DomainTask(BaseEntity, Auditable):
    """
    Full domain task entity combining BaseEntity and Auditable.
    Demonstrates multiple inheritance / diamond pattern.
    """

    def __init__(
        self,
        title: str,
        *,
        priority: Priority = Priority.MEDIUM,
        project_id: Optional[int] = None,
    ) -> None:
        self._title = title
        self._priority = priority
        self._project_id = project_id
        self._audit_log: list[dict[str, Any]] = []
        self._created_at = datetime.utcnow()

    @property
    def title(self) -> str:
        return self._title

    @title.setter
    def title(self, value: str) -> None:
        self.record_change("title", self._title, value)
        self._title = value

    def validate(self) -> bool:
        return bool(self._title and len(self._title) <= 255)

    def to_dict(self) -> dict[str, Any]:
        return {
            "title": self._title,
            "priority": self._priority.name,
            "project_id": self._project_id,
            "created_at": self._created_at.isoformat(),
        }

    def get_audit_log(self) -> list[dict[str, Any]]:
        return self._audit_log.copy()

    def record_change(self, field_name: str, old_value: Any, new_value: Any) -> None:
        self._audit_log.append({
            "field": field_name,
            "old": old_value,
            "new": new_value,
            "at": datetime.utcnow().isoformat(),
        })


# ─────────────────────────────────────────────────────────────
# Higher-order functions and callbacks
# ─────────────────────────────────────────────────────────────

EventHandler = Callable[[TaskEvent], None]


class EventBus:
    """Simple pub/sub for domain events."""

    def __init__(self) -> None:
        self._handlers: dict[str, list[EventHandler]] = {}

    def subscribe(self, event_type: str, handler: EventHandler) -> None:
        self._handlers.setdefault(event_type, []).append(handler)

    def publish(self, event: TaskEvent) -> None:
        for handler in self._handlers.get(event.event_type, []):
            handler(event)

    def clear(self) -> None:
        self._handlers.clear()


# ─────────────────────────────────────────────────────────────
# Iterator pattern
# ─────────────────────────────────────────────────────────────


class TaskBatchIterator:
    """Iterate over tasks in fixed-size batches."""

    def __init__(self, tasks: list[Any], batch_size: int = 100) -> None:
        self._tasks = tasks
        self._batch_size = batch_size
        self._index = 0

    def __iter__(self) -> Iterator[list[Any]]:
        return self

    def __next__(self) -> list[Any]:
        if self._index >= len(self._tasks):
            raise StopIteration
        batch = self._tasks[self._index : self._index + self._batch_size]
        self._index += self._batch_size
        return batch


# ─────────────────────────────────────────────────────────────
# Type aliases and Literal types
# ─────────────────────────────────────────────────────────────

TaskID = int
UserID = int
StatusLiteral = Literal["pending", "in_progress", "done", "archived"]


def change_status(task_id: TaskID, new_status: StatusLiteral, *, actor: UserID) -> bool:
    """Change task status with type-safe status values."""
    # Placeholder implementation
    return True
