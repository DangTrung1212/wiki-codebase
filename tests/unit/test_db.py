"""Test database connection and models."""

import pytest
from sqlalchemy import text
from coco_wiki.db import get_engine, init_db


def test_engine_creation():
    """Test that engine can be created with valid DSN."""
    dsn = "postgresql://test:test@localhost:5432/test"
    engine = get_engine(dsn)
    assert engine is not None


def test_init_db_creates_extension():
    """Test that init_db enables pgvector extension."""
    # This will be integration test once we have docker-compose
    pass
