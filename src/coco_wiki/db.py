"""Database connection and session management."""

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import NullPool


class Base(DeclarativeBase):
    """SQLAlchemy declarative base."""
    pass


def normalize_dsn(dsn: str) -> str:
    """Normalise a Postgres DSN to use the psycopg3 driver.

    SQLAlchemy resolves the bare ``postgresql://`` scheme to psycopg2 by default,
    but this project pins ``psycopg[binary]>=3.x`` and does not install psycopg2.
    Rewrite ``postgresql://`` to ``postgresql+psycopg://`` so SQLAlchemy picks the
    installed driver. URLs that already specify a driver (e.g.
    ``postgresql+psycopg://`` or ``postgresql+asyncpg://``) are returned unchanged.
    """
    if dsn.startswith("postgresql://"):
        return "postgresql+psycopg://" + dsn[len("postgresql://"):]
    return dsn


def get_engine(dsn: str) -> Engine:
    """Create SQLAlchemy engine with pgvector support."""
    return create_engine(
        normalize_dsn(dsn),
        poolclass=NullPool,
        echo=False,
    )


def init_db(engine: Engine) -> None:
    """Initialize database: enable pgvector extension."""
    with engine.connect() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        conn.commit()


def get_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Create session factory."""
    return sessionmaker(bind=engine, expire_on_commit=False)
