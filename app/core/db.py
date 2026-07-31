"""Accès base de données (SQLAlchemy 2.x).

Production : Lakebase (Postgres managé Databricks), schéma dédié `inventaire`.
Local/tests : SQLite. Le modèle est strictement identique dans les deux cas.
"""
from __future__ import annotations

from collections.abc import Iterator

from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.core.config import get_settings


class Base(DeclarativeBase):
    pass


_engine = None
_SessionLocal: sessionmaker | None = None


def get_engine():
    global _engine
    if _engine is None:
        settings = get_settings()
        url = settings.database_url
        kwargs: dict = {"pool_pre_ping": True, "future": True}
        if url.startswith("sqlite"):
            kwargs["connect_args"] = {"check_same_thread": False}
        else:
            # Toutes les tables applicatives vivent dans un schéma dédié.
            kwargs.update({
                "pool_size": 5,
                "max_overflow": 5,
                "connect_args": {"options": f"-csearch_path={settings.pg_schema},public"},
            })
        _engine = create_engine(url, **kwargs)
        if url.startswith("sqlite"):
            @event.listens_for(_engine, "connect")
            def _fk_on(dbapi_conn, _):  # pragma: no cover - trivial
                dbapi_conn.execute("PRAGMA foreign_keys=ON")
    return _engine


def init_db() -> None:
    """Crée le schéma et les tables si nécessaire (idempotent)."""
    from app.models import orm  # noqa: F401 - enregistre les modèles

    settings = get_settings()
    engine = get_engine()
    if not settings.database_url.startswith("sqlite"):
        with engine.begin() as conn:
            conn.execute(text(f'CREATE SCHEMA IF NOT EXISTS "{settings.pg_schema}"'))
    Base.metadata.create_all(engine)
    from app.services.seeds import seed_reference_data

    with session_scope() as db:
        seed_reference_data(db)


def get_sessionmaker() -> sessionmaker:
    global _SessionLocal
    if _SessionLocal is None:
        _SessionLocal = sessionmaker(bind=get_engine(), expire_on_commit=False, future=True)
    return _SessionLocal


def get_db() -> Iterator[Session]:
    """Dépendance FastAPI."""
    db = get_sessionmaker()()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


class session_scope:
    """Contexte transactionnel utilisable hors FastAPI (jobs, scripts, tests)."""

    def __enter__(self) -> Session:
        self.db = get_sessionmaker()()
        return self.db

    def __exit__(self, exc_type, *_):
        try:
            if exc_type is None:
                self.db.commit()
            else:
                self.db.rollback()
        finally:
            self.db.close()
        return False


def reset_for_tests() -> None:
    """Réinitialise le moteur (utilisé par la suite de tests)."""
    global _engine, _SessionLocal
    if _engine is not None:
        _engine.dispose()
    _engine = None
    _SessionLocal = None
    get_settings.cache_clear()
