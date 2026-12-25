"""Async repository layer and backend-selecting factories (MongoDB & SQLite WAL).

``settings.database_backend`` (``"mongodb" | "sqlite"``) selects the concrete
repository and job-store implementations at runtime.
"""

from __future__ import annotations

from typing import Any

from fastapi.params import Depends as DependsParam

from backend.repositories.analysis_repo import AnalysisRepo
from backend.repositories.chat_session_repo import ChatSessionRepo
from backend.repositories.collection_repo import CollectionRepo
from backend.repositories.sqlite.analysis_repo import SqliteAnalysisRepository
from backend.repositories.sqlite.chat_session_repo import SqliteChatSessionRepository
from backend.repositories.sqlite.collection_repo import SqliteCollectionRepository
from backend.repositories.sqlite.job_store import SqliteJobStore
from backend.repositories.sqlite.user_repo import SqliteUserRepository
from backend.repositories.user_repo import UserRepo


def _normalize_db(db: Any) -> Any:
    """Treat FastAPI ``Depends(...)`` sentinels from direct Python calls as ``None``."""
    if isinstance(db, DependsParam):
        return None
    return db


def _use_sqlite(db: Any) -> bool:
    from backend.config import get_settings

    db = _normalize_db(db)
    if db is not None:
        return False
    return get_settings().database_backend == "sqlite"


def get_analysis_repo(db: Any = None) -> AnalysisRepo | SqliteAnalysisRepository:
    from backend.config import get_settings

    db = _normalize_db(db)
    if _use_sqlite(db):
        return SqliteAnalysisRepository(db_path=get_settings().sqlite_db_path)
    if db is None:
        from backend.database import get_mongodb

        db = get_mongodb()
    return AnalysisRepo(db)


def get_user_repo(db: Any = None) -> UserRepo | SqliteUserRepository:
    from backend.config import get_settings

    db = _normalize_db(db)
    if _use_sqlite(db):
        return SqliteUserRepository(db_path=get_settings().sqlite_db_path)
    if db is None:
        from backend.database import get_mongodb

        db = get_mongodb()
    return UserRepo(db)


def get_collection_repo(db: Any = None) -> CollectionRepo | SqliteCollectionRepository:
    from backend.config import get_settings

    db = _normalize_db(db)
    if _use_sqlite(db):
        return SqliteCollectionRepository(db_path=get_settings().sqlite_db_path)
    if db is None:
        from backend.database import get_mongodb

        db = get_mongodb()
    return CollectionRepo(db)


def get_chat_session_repo(db: Any = None) -> ChatSessionRepo | SqliteChatSessionRepository:
    from backend.config import get_settings

    db = _normalize_db(db)
    if _use_sqlite(db):
        return SqliteChatSessionRepository(db_path=get_settings().sqlite_db_path)
    if db is None:
        from backend.database import get_mongodb

        db = get_mongodb()
    return ChatSessionRepo(db)


def get_job_store():
    from backend.services.job_store import get_job_store as _get_job_store

    return _get_job_store()


__all__ = [
    "AnalysisRepo",
    "ChatSessionRepo",
    "CollectionRepo",
    "UserRepo",
    "SqliteAnalysisRepository",
    "SqliteChatSessionRepository",
    "SqliteCollectionRepository",
    "SqliteUserRepository",
    "SqliteJobStore",
    "get_analysis_repo",
    "get_user_repo",
    "get_collection_repo",
    "get_chat_session_repo",
    "get_job_store",
]
