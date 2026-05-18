"""Pytest configuration and fixtures."""

import pytest
from pathlib import Path

@pytest.fixture
def fixtures_dir() -> Path:
    """Return path to test fixtures directory."""
    return Path(__file__).parent / "fixtures"

@pytest.fixture
def ts_fixtures(fixtures_dir: Path) -> Path:
    """Return path to TypeScript test fixtures."""
    return fixtures_dir / "code" / "ts"

@pytest.fixture
def js_fixtures(fixtures_dir: Path) -> Path:
    """Return path to JavaScript test fixtures."""
    return fixtures_dir / "code" / "js"

@pytest.fixture
def wiki_fixtures(fixtures_dir: Path) -> Path:
    """Return path to wiki test fixtures."""
    return fixtures_dir / "wiki"
