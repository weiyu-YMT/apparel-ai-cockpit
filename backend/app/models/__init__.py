"""SQLAlchemy 2.0 ORM DeclarativeBase (22-table models land in DEV-002)."""

from __future__ import annotations

from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """Shared declarative base for all 22 PostgreSQL 16 domain models."""
