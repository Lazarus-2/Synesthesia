"""Abstract base classes for database repositories and job state storage.

Vault refs:
  - Phase 2 Feature 10: Zero-Config Embedded SQLite WAL + DuckDB Mode
  - docs/research/02_system_architecture_distributed_processing.md (Section 4)
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any


class AnalysisRepository(ABC):
    """Abstract base repository for song analysis documents."""

    @abstractmethod
    async def get_by_id(self, analysis_id: str) -> dict[str, Any] | None:
        """Fetch an analysis record by its ID."""
        ...

    @abstractmethod
    async def save(self, analysis: dict[str, Any]) -> None:
        """Insert or replace an analysis record."""
        ...

    @abstractmethod
    async def list_by_user(
        self, user_id: str, limit: int = 50, offset: int = 0
    ) -> list[dict[str, Any]]:
        """List analysis records belonging to a user, paginated."""
        ...

    @abstractmethod
    async def count_by_user(self, user_id: str) -> int:
        """Count total analysis records belonging to a user."""
        ...

    @abstractmethod
    async def delete(self, analysis_id: str) -> bool:
        """Delete an analysis record by ID. Returns True if deleted, False if not found."""
        ...


class UserRepository(ABC):
    """Abstract base repository for user profiles."""

    @abstractmethod
    async def get_by_id(self, user_id: str) -> dict[str, Any] | None:
        """Fetch a user record by their ID."""
        ...

    @abstractmethod
    async def get_by_email(self, email: str) -> dict[str, Any] | None:
        """Fetch a user record by email address."""
        ...

    @abstractmethod
    async def save(self, user: dict[str, Any]) -> None:
        """Insert or update a user record."""
        ...


class JobStore(ABC):
    """Abstract base class for asynchronous job lifecycle state and progress."""

    @abstractmethod
    async def get_cached_response(self, job_id: str) -> dict[str, Any] | str | None:
        """Get cached finalized response for a job."""
        ...

    @abstractmethod
    async def cache_response(
        self, job_id: str, data: dict[str, Any] | str, ttl_s: int = 3600
    ) -> None:
        """Cache the finalized response for a job with a TTL."""
        ...

    @abstractmethod
    async def set_progress(self, job_id: str, progress: dict[str, Any]) -> None:
        """Record progress state and update heartbeat timestamp."""
        ...

    @abstractmethod
    async def get_progress(self, job_id: str) -> dict[str, Any] | None:
        """Fetch current progress payload for a job."""
        ...

    @abstractmethod
    async def is_stale(self, job_id: str, timeout_s: int = 600) -> bool:
        """Check if job heartbeat has expired."""
        ...
