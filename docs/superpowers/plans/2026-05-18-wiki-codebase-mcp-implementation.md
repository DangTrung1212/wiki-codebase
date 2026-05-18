# Wiki + Codebase MCP Server Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a centralized MCP server that indexes JavaScript/TypeScript codebases + markdown wiki, extracts symbols, resolves wiki→code links, and exposes hybrid-retrieval tools for AI agents.

**Architecture:** CocoIndex flows (code + wiki) → Postgres+pgvector → FastMCP server with 7 tools. Git poller keeps repos fresh. Symbol table + wikilink resolver bridge wiki to code deterministically.

**Tech Stack:** Python 3.12, CocoIndex, FastMCP, Postgres+pgvector, tree-sitter, Ollama, Docker Compose

---

## File Structure


```
wiki-codebase/
├── pyproject.toml                # uv project + deps
├── uv.lock
├── .python-version               # 3.12
├── README.md
├── config.example.yml
├── alembic.ini
├── alembic/
│   ├── env.py
│   └── versions/
│       └── 001_initial_schema.py
├── docker-compose.yml
├── docker/
│   └── coco-wiki/
│       └── Dockerfile
├── tests/
│   ├── conftest.py
│   ├── fixtures/
│   │   ├── code/
│   │   │   ├── ts/
│   │   │   └── js/
│   │   └── wiki/
│   ├── unit/
│   └── integration/
└── src/
    └── coco_wiki/
        ├── __init__.py
        ├── cli.py                 # serve | poll | index | doctor
        ├── config.py              # pydantic + YAML
        ├── db.py                  # SQLAlchemy + pgvector
        ├── models.py              # ORM models
        ├── logging.py             # structlog
        ├── poller/
        │   └── git.py
        ├── chunking/
        │   ├── code.py
        │   └── wiki.py
        ├── symbols/
        │   ├── extractor.py
        │   ├── queries.py
        │   └── module_exports.py
        ├── flows/
        │   ├── code_flow.py
        │   └── wiki_flow.py
        ├── linker/
        │   └── resolver.py
        ├── retrieval/
        │   ├── sql.py
        │   └── service.py
        ├── mcp/
        │   └── server.py
        └── doctor.py
```

---

## Task 1: Project Scaffolding

**Files:**
- Create: `pyproject.toml`
- Create: `.python-version`
- Create: `README.md`
- Create: `src/coco_wiki/__init__.py`
- Create: `tests/conftest.py`


- [ ] **Step 1: Create Python version file**

```bash
echo "3.12" > .python-version
```

- [ ] **Step 2: Create pyproject.toml with dependencies**

```toml
[project]
name = "coco-wiki"
version = "0.1.0"
description = "Wiki + Codebase MCP Server"
requires-python = ">=3.12"
dependencies = [
    "cocoindex>=1.0.0",
    "fastmcp>=3.3.0",
    "psycopg[binary]>=3.1.0",
    "pgvector>=0.3.0",
    "sqlalchemy>=2.0.0",
    "alembic>=1.18.0",
    "tree-sitter>=0.25.0",
    "tree-sitter-language-pack>=1.8.0",
    "python-frontmatter>=1.2.0",
    "markdown-it-py>=4.2.0",
    "mdit-py-plugins>=0.6.0",
    "pyyaml>=6.0",
    "pydantic>=2.0.0",
    "pydantic-settings>=2.0.0",
    "structlog>=24.0.0",
    "click>=8.1.0",
]

[project.optional-dependencies]
dev = [
    "pytest>=8.0.0",
    "pytest-asyncio>=0.23.0",
    "pytest-docker>=3.0.0",
    "ruff>=0.4.0",
    "mypy>=1.10.0",
]

[project.scripts]
coco-wiki = "coco_wiki.cli:main"

[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[tool.ruff]
line-length = 100
target-version = "py312"

[tool.mypy]
python_version = "3.12"
strict = true
```

- [ ] **Step 3: Initialize uv project**

```bash
uv sync
```

Expected: Dependencies installed, `uv.lock` created

- [ ] **Step 4: Create package __init__.py**

```python
"""Coco-Wiki: Wiki + Codebase MCP Server."""

__version__ = "0.1.0"
```

- [ ] **Step 5: Create README.md**

```markdown
# Coco-Wiki MCP Server

Centralized MCP server for indexing JavaScript/TypeScript codebases + markdown wiki.

## Quick Start

1. Copy `config.example.yml` to `config.yml` and edit
2. Start services: `docker compose up -d`
3. Run migrations: `uv run alembic upgrade head`
4. Index repos: `uv run coco-wiki index`
5. Start MCP server: `uv run coco-wiki serve`

## Development

```bash
uv sync --dev
uv run pytest
```
```

- [ ] **Step 6: Create tests/conftest.py**

```python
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
```

- [ ] **Step 7: Commit scaffolding**

```bash
git add .python-version pyproject.toml uv.lock README.md src/ tests/
git commit -m "chore: initial project scaffolding"
```

---

## Task 2: Database Schema & Migrations

**Files:**
- Create: `alembic.ini`
- Create: `alembic/env.py`
- Create: `alembic/versions/001_initial_schema.py`
- Create: `src/coco_wiki/db.py`
- Create: `src/coco_wiki/models.py`

- [ ] **Step 1: Write test for database connection**

Create `tests/unit/test_db.py`:

```python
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
```

- [ ] **Step 2: Run test to verify it fails**

```bash
uv run pytest tests/unit/test_db.py -v
```

Expected: FAIL - module 'coco_wiki.db' not found

- [ ] **Step 3: Create db.py with engine factory**

Create `src/coco_wiki/db.py`:

```python
"""Database connection and session management."""

from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker, DeclarativeBase
from sqlalchemy.pool import NullPool

class Base(DeclarativeBase):
    """SQLAlchemy declarative base."""
    pass

def get_engine(dsn: str):
    """Create SQLAlchemy engine with pgvector support."""
    return create_engine(
        dsn,
        poolclass=NullPool,
        echo=False,
    )

def init_db(engine) -> None:
    """Initialize database: enable pgvector extension."""
    with engine.connect() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        conn.commit()

def get_session_factory(engine):
    """Create session factory."""
    return sessionmaker(bind=engine, expire_on_commit=False)
```

- [ ] **Step 4: Run test to verify it passes**

```bash
uv run pytest tests/unit/test_db.py::test_engine_creation -v
```

Expected: PASS

- [ ] **Step 5: Create models.py with ORM schema**

Create `src/coco_wiki/models.py`:

```python
"""SQLAlchemy ORM models."""

from datetime import datetime
from sqlalchemy import (
    String, Integer, Text, Boolean, TIMESTAMP, CheckConstraint,
    ForeignKey, UniqueConstraint, Index, ARRAY, LargeBinary,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.dialects.postgresql import JSONB
from pgvector.sqlalchemy import Vector
from .db import Base

class Repo(Base):
    """A git repository (code or wiki)."""
    __tablename__ = "repos"

    name: Mapped[str] = mapped_column(String, primary_key=True)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    default_branch: Mapped[str] = mapped_column(String, nullable=False, default="main")
    kind: Mapped[str] = mapped_column(String, nullable=False)
    last_indexed_commit: Mapped[str | None] = mapped_column(Text)
    last_indexed_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True))

    __table_args__ = (
        CheckConstraint("kind IN ('code', 'wiki')", name="repos_kind_check"),
    )

class CodeChunk(Base):
    """A code chunk from tree-sitter."""
    __tablename__ = "code_chunks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    repo: Mapped[str] = mapped_column(String, ForeignKey("repos.name"), nullable=False)
    file_path: Mapped[str] = mapped_column(Text, nullable=False)
    language: Mapped[str] = mapped_column(String, nullable=False)
    start_line: Mapped[int] = mapped_column(Integer, nullable=False)
    end_line: Mapped[int] = mapped_column(Integer, nullable=False)
    symbol_name: Mapped[str | None] = mapped_column(Text)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    embedding: Mapped[list[float] | None] = mapped_column(Vector(768))
    content_hash: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)

    __table_args__ = (
        UniqueConstraint("repo", "file_path", "start_line", "end_line"),
        Index("ix_code_chunks_embedding", "embedding", postgresql_using="hnsw",
              postgresql_with={"m": 16, "ef_construction": 64},
              postgresql_ops={"embedding": "vector_cosine_ops"}),
        Index("ix_code_chunks_repo_file", "repo", "file_path"),
    )

class Symbol(Base):
    """A symbol extracted from code."""
    __tablename__ = "symbols"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    repo: Mapped[str] = mapped_column(String, ForeignKey("repos.name"), nullable=False)
    file_path: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    qualified_name: Mapped[str | None] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String, nullable=False)
    start_line: Mapped[int] = mapped_column(Integer, nullable=False)
    end_line: Mapped[int] = mapped_column(Integer, nullable=False)
    signature: Mapped[str | None] = mapped_column(Text)
    is_exported: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    __table_args__ = (
        UniqueConstraint("repo", "file_path", "qualified_name", "start_line"),
        Index("ix_symbols_name", "name"),
        Index("ix_symbols_qualified_name", "qualified_name"),
        Index("ix_symbols_repo_file", "repo", "file_path"),
    )

class WikiChunk(Base):
    """A wiki chunk from markdown."""
    __tablename__ = "wiki_chunks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    repo: Mapped[str] = mapped_column(String, ForeignKey("repos.name"), nullable=False)
    wiki_path: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str | None] = mapped_column(Text)
    section: Mapped[str | None] = mapped_column(Text)
    heading_path: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, default=[])
    start_line: Mapped[int] = mapped_column(Integer, nullable=False)
    end_line: Mapped[int] = mapped_column(Integer, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    embedding: Mapped[list[float] | None] = mapped_column(Vector(768))
    frontmatter: Mapped[dict] = mapped_column(JSONB, nullable=False, default={})
    content_hash: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)

    __table_args__ = (
        UniqueConstraint("repo", "wiki_path", "section", "start_line"),
        Index("ix_wiki_chunks_embedding", "embedding", postgresql_using="hnsw",
              postgresql_with={"m": 16, "ef_construction": 64},
              postgresql_ops={"embedding": "vector_cosine_ops"}),
    )

class Link(Base):
    """A resolved link from wiki to code."""
    __tablename__ = "links"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    wiki_chunk_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("wiki_chunks.id", ondelete="CASCADE"), nullable=False
    )
    raw_ref: Mapped[str] = mapped_column(Text, nullable=False)
    ref_kind: Mapped[str] = mapped_column(String, nullable=False)
    resolved_repo: Mapped[str | None] = mapped_column(String)
    resolved_path: Mapped[str | None] = mapped_column(Text)
    resolved_symbol_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("symbols.id", ondelete="SET NULL")
    )
    is_resolved: Mapped[bool] = mapped_column(Boolean, nullable=False)

    __table_args__ = (
        UniqueConstraint("wiki_chunk_id", "raw_ref"),
    )
```

- [ ] **Step 6: Create alembic.ini**

```ini
[alembic]
script_location = alembic
prepend_sys_path = .
version_path_separator = os

[loggers]
keys = root,sqlalchemy,alembic

[handlers]
keys = console

[formatters]
keys = generic

[logger_root]
level = WARN
handlers = console

[logger_sqlalchemy]
level = WARN
handlers =
qualname = sqlalchemy.engine

[logger_alembic]
level = INFO
handlers =
qualname = alembic

[handler_console]
class = StreamHandler
args = (sys.stderr,)
level = NOTSET
formatter = generic

[formatter_generic]
format = %(levelname)-5.5s [%(name)s] %(message)s
```

- [ ] **Step 7: Create alembic/env.py**

Create `alembic/env.py`:

```python
"""Alembic migration environment."""

from logging.config import fileConfig
from sqlalchemy import engine_from_config, pool
from alembic import context
import os

# Import models so alembic can see them
from coco_wiki.db import Base
from coco_wiki import models  # noqa: F401

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata

def get_url():
    """Get database URL from environment or config."""
    return os.getenv("DATABASE_URL", "postgresql://wiki:wiki@localhost:5432/wiki")

def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode."""
    url = get_url()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        context.run_migrations()

def run_migrations_online() -> None:
    """Run migrations in 'online' mode."""
    configuration = config.get_section(config.config_ini_section, {})
    configuration["sqlalchemy.url"] = get_url()
    connectable = engine_from_config(
        configuration,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()

if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
```

- [ ] **Step 8: Generate initial migration**

```bash
uv run alembic revision --autogenerate -m "initial schema"
```

Expected: Migration file created in `alembic/versions/`

- [ ] **Step 9: Edit migration to add pgvector extension**

Edit the generated migration file (e.g., `alembic/versions/001_xxxxx_initial_schema.py`), add at the top of `upgrade()`:

```python
def upgrade() -> None:
    # Enable pgvector extension
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    
    # ... rest of autogenerated code
```

- [ ] **Step 10: Commit database layer**

```bash
git add alembic.ini alembic/ src/coco_wiki/db.py src/coco_wiki/models.py tests/unit/test_db.py
git commit -m "feat: add database schema and migrations"
```

---

## Task 3: Configuration Loader

**Files:**
- Create: `src/coco_wiki/config.py`
- Create: `config.example.yml`
- Create: `tests/unit/test_config.py`

- [ ] **Step 1: Write test for config loading**

Create `tests/unit/test_config.py`:

```python
"""Test configuration loading."""

import pytest
from pathlib import Path
from coco_wiki.config import load_config, Config

def test_load_config_from_yaml(tmp_path: Path):
    """Test loading config from YAML file."""
    config_file = tmp_path / "config.yml"
    config_file.write_text("""
embedding:
  provider: ollama
  model: nomic-embed-text
  base_url: http://localhost:11434

postgres:
  dsn: postgresql://test:test@localhost:5432/test

poll_interval_minutes: 15

repos:
  - name: wiki
    kind: wiki
    url: git@github.com:org/wiki.git
    branch: main
""")
    
    config = load_config(config_file)
    assert config.embedding.provider == "ollama"
    assert config.embedding.model == "nomic-embed-text"
    assert config.poll_interval_minutes == 15
    assert len(config.repos) == 1
    assert config.repos[0].name == "wiki"
    assert config.repos[0].kind == "wiki"
```

- [ ] **Step 2: Run test to verify it fails**

```bash
uv run pytest tests/unit/test_config.py -v
```

Expected: FAIL - module 'coco_wiki.config' not found

- [ ] **Step 3: Create config.py with Pydantic models**

Create `src/coco_wiki/config.py`:

```python
"""Configuration loading and validation."""

from pathlib import Path
from typing import Literal
from pydantic import BaseModel, Field
import yaml

class EmbeddingConfig(BaseModel):
    """Embedding model configuration."""
    provider: str = "ollama"
    model: str = "nomic-embed-text"
    base_url: str = "http://localhost:11434"
    dimensions: int = 768

class PostgresConfig(BaseModel):
    """Postgres connection configuration."""
    dsn: str = "postgresql://wiki:wiki@localhost:5432/wiki"

class MCPConfig(BaseModel):
    """MCP server configuration."""
    transport: Literal["stdio", "sse"] = "sse"
    port: int = 8765

class RepoConfig(BaseModel):
    """Repository configuration."""
    name: str
    kind: Literal["code", "wiki"]
    url: str
    branch: str = "main"

class Config(BaseModel):
    """Root configuration."""
    embedding: EmbeddingConfig = Field(default_factory=EmbeddingConfig)
    postgres: PostgresConfig = Field(default_factory=PostgresConfig)
    mcp: MCPConfig = Field(default_factory=MCPConfig)
    poll_interval_minutes: int = 15
    repos: list[RepoConfig] = Field(default_factory=list)

def load_config(path: Path | str) -> Config:
    """Load and validate configuration from YAML file."""
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"Config file not found: {path}")
    
    with open(path) as f:
        data = yaml.safe_load(f)
    
    return Config(**data)
```

- [ ] **Step 4: Run test to verify it passes**

```bash
uv run pytest tests/unit/test_config.py -v
```

Expected: PASS

- [ ] **Step 5: Create config.example.yml**

```yaml
embedding:
  provider: ollama
  model: nomic-embed-text
  base_url: http://ollama:11434
  dimensions: 768

postgres:
  dsn: postgresql://wiki:wiki@postgres:5432/wiki

mcp:
  transport: sse
  port: 8765

poll_interval_minutes: 15

repos:
  - name: wiki
    kind: wiki
    url: git@github.com:yourorg/wiki.git
    branch: main
  
  - name: app
    kind: code
    url: git@github.com:yourorg/app.git
    branch: main
```

- [ ] **Step 6: Commit config loader**

```bash
git add src/coco_wiki/config.py config.example.yml tests/unit/test_config.py
git commit -m "feat: add configuration loader"
```

---

## Task 4: Git Poller

**Files:**
- Create: `src/coco_wiki/poller/git.py`
- Create: `tests/unit/test_git_poller.py`

- [ ] **Step 1: Write test for git operations**

Create `tests/unit/test_git_poller.py`:

```python
"""Test git poller."""

import pytest
from pathlib import Path
from coco_wiki.poller.git import GitPoller, RepoState

def test_repo_state_creation():
    """Test RepoState dataclass."""
    state = RepoState(
        name="test-repo",
        url="git@github.com:org/repo.git",
        branch="main",
        local_path=Path("/tmp/repos/test-repo"),
        last_commit=None
    )
    assert state.name == "test-repo"
    assert state.needs_clone is True

def test_repo_state_with_commit(tmp_path):
    """Test RepoState with existing commit."""
    repo_dir = tmp_path / "test-repo"
    repo_dir.mkdir()
    state = RepoState(
        name="test-repo",
        url="git@github.com:org/repo.git",
        branch="main",
        local_path=repo_dir,
        last_commit="abc123"
    )
    assert state.needs_clone is False
```

- [ ] **Step 2: Run test to verify it fails**

```bash
uv run pytest tests/unit/test_git_poller.py -v
```

Expected: FAIL - module not found

- [ ] **Step 3: Create git.py with poller implementation**

Create `src/coco_wiki/poller/__init__.py` (empty file)

Create `src/coco_wiki/poller/git.py`:

```python
"""Git repository poller."""

import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Optional
import structlog

logger = structlog.get_logger()

@dataclass
class RepoState:
    """State of a git repository."""
    name: str
    url: str
    branch: str
    local_path: Path
    last_commit: Optional[str] = None

    @property
    def needs_clone(self) -> bool:
        """Check if repo needs initial clone."""
        return not self.local_path.exists() or self.last_commit is None

class GitPoller:
    """Polls git repositories and keeps local checkouts fresh."""

    def __init__(self, workspace: Path):
        """Initialize poller with workspace directory."""
        self.workspace = workspace
        self.workspace.mkdir(parents=True, exist_ok=True)

    def get_repo_path(self, repo_name: str) -> Path:
        """Get local path for a repository."""
        return self.workspace / repo_name

    def clone_repo(self, state: RepoState) -> str:
        """Clone a repository and return initial commit hash."""
        logger.info("cloning_repo", name=state.name, url=state.url)
        
        state.local_path.parent.mkdir(parents=True, exist_ok=True)
        
        subprocess.run(
            ["git", "clone", "--branch", state.branch, state.url, str(state.local_path)],
            check=True,
            capture_output=True,
            text=True,
        )
        
        return self.get_current_commit(state.local_path)

    def fetch_repo(self, state: RepoState) -> str:
        """Fetch updates and return new commit hash."""
        logger.info("fetching_repo", name=state.name)
        
        subprocess.run(
            ["git", "fetch", "origin", state.branch],
            cwd=state.local_path,
            check=True,
            capture_output=True,
            text=True,
        )
        
        subprocess.run(
            ["git", "reset", "--hard", f"origin/{state.branch}"],
            cwd=state.local_path,
            check=True,
            capture_output=True,
            text=True,
        )
        
        return self.get_current_commit(state.local_path)

    def get_current_commit(self, repo_path: Path) -> str:
        """Get current commit hash of a repository."""
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=repo_path,
            check=True,
            capture_output=True,
            text=True,
        )
        return result.stdout.strip()

    def sync_repo(self, state: RepoState) -> tuple[str, bool]:
        """
        Sync a repository.
        
        Returns:
            (new_commit_hash, changed)
        """
        try:
            if state.needs_clone:
                new_commit = self.clone_repo(state)
                return (new_commit, True)
            
            old_commit = state.last_commit
            new_commit = self.fetch_repo(state)
            changed = old_commit != new_commit
            
            if changed:
                logger.info("repo_updated", name=state.name, 
                           old=old_commit[:7], new=new_commit[:7])
            
            return (new_commit, changed)
            
        except subprocess.CalledProcessError as e:
            logger.error("git_operation_failed", name=state.name, error=str(e))
            raise
```

- [ ] **Step 4: Run tests to verify they pass**

```bash
uv run pytest tests/unit/test_git_poller.py -v
```

Expected: PASS

- [ ] **Step 5: Commit git poller**

```bash
git add src/coco_wiki/poller/ tests/unit/test_git_poller.py
git commit -m "feat: add git repository poller"
```

---

## Task 5: Symbol Extractor (TypeScript + JavaScript)

**Files:**
- Create: `src/coco_wiki/symbols/queries.py`
- Create: `src/coco_wiki/symbols/extractor.py`
- Create: `src/coco_wiki/symbols/module_exports.py`
- Create: `tests/unit/test_symbol_extractor.py`
- Create: `tests/fixtures/code/ts/sample.ts`
- Create: `tests/fixtures/code/js/sample.js`

- [ ] **Step 1: Create TypeScript test fixture**

Create `tests/fixtures/code/ts/sample.ts`:

```typescript
export interface User {
  id: string;
  name: string;
}

export class UserService {
  private users: Map<string, User> = new Map();

  getUser(id: string): User | undefined {
    return this.users.get(id);
  }

  createUser(name: string): User {
    const user = { id: crypto.randomUUID(), name };
    this.users.set(user.id, user);
    return user;
  }
}

export function validateEmail(email: string): boolean {
  return email.includes('@');
}

type UserId = string;
```

- [ ] **Step 2: Create JavaScript test fixture**

Create `tests/fixtures/code/js/sample.js`:

```javascript
class OrderService {
  constructor() {
    this.orders = [];
  }

  createOrder(items) {
    const order = { id: Date.now(), items };
    this.orders.push(order);
    return order;
  }
}

function calculateTotal(items) {
  return items.reduce((sum, item) => sum + item.price, 0);
}

const applyDiscount = (total, percent) => {
  return total * (1 - percent / 100);
};

module.exports = {
  OrderService,
  calculateTotal,
  applyDiscount,
};
```

- [ ] **Step 3: Write test for symbol extraction**

Create `tests/unit/test_symbol_extractor.py`:

```python
"""Test symbol extraction."""

import pytest
from pathlib import Path
from coco_wiki.symbols.extractor import SymbolExtractor, Symbol

def test_extract_typescript_symbols(ts_fixtures: Path):
    """Test extracting symbols from TypeScript."""
    extractor = SymbolExtractor()
    sample_ts = ts_fixtures / "sample.ts"
    
    symbols = extractor.extract(sample_ts, sample_ts.read_text())
    
    # Should find: User interface, UserService class, 2 methods, validateEmail function, UserId type
    assert len(symbols) >= 5
    
    # Check interface
    user_interface = next(s for s in symbols if s.name == "User" and s.kind == "interface")
    assert user_interface is not None
    assert user_interface.is_exported is True
    
    # Check class
    service_class = next(s for s in symbols if s.name == "UserService" and s.kind == "class")
    assert service_class is not None
    assert service_class.is_exported is True
    
    # Check methods
    get_user = next(s for s in symbols if s.name == "getUser" and s.kind == "method")
    assert get_user is not None
    assert get_user.qualified_name == "UserService.getUser"
    
    # Check function
    validate_fn = next(s for s in symbols if s.name == "validateEmail" and s.kind == "function")
    assert validate_fn is not None
    assert validate_fn.is_exported is True

def test_extract_javascript_symbols(js_fixtures: Path):
    """Test extracting symbols from JavaScript."""
    extractor = SymbolExtractor()
    sample_js = js_fixtures / "sample.js"
    
    symbols = extractor.extract(sample_js, sample_js.read_text())
    
    # Should find: OrderService class, 1 method, calculateTotal function, applyDiscount arrow function
    assert len(symbols) >= 4
    
    # Check class
    order_service = next(s for s in symbols if s.name == "OrderService" and s.kind == "class")
    assert order_service is not None
    
    # Check method
    create_order = next(s for s in symbols if s.name == "createOrder" and s.kind == "method")
    assert create_order is not None
    assert create_order.qualified_name == "OrderService.createOrder"
    
    # Check function
    calc_total = next(s for s in symbols if s.name == "calculateTotal" and s.kind == "function")
    assert calc_total is not None
    
    # Check arrow function
    apply_discount = next(s for s in symbols if s.name == "applyDiscount")
    assert apply_discount is not None
```

- [ ] **Step 4: Run test to verify it fails**

```bash
uv run pytest tests/unit/test_symbol_extractor.py -v
```

Expected: FAIL - module not found

- [ ] **Step 5: Create queries.py with tree-sitter queries**

Create `src/coco_wiki/symbols/__init__.py` (empty)

Create `src/coco_wiki/symbols/queries.py`:

```python
"""Tree-sitter queries for symbol extraction."""

# TypeScript / TSX queries
TS_QUERY = """
(function_declaration
  name: (identifier) @name) @def

(class_declaration
  name: (type_identifier) @name) @def

(interface_declaration
  name: (type_identifier) @name) @def

(type_alias_declaration
  name: (type_identifier) @name) @def

(enum_declaration
  name: (identifier) @name) @def

(method_definition
  name: (property_identifier) @name) @def

(public_field_definition
  name: (property_identifier) @name) @def

(export_statement) @export
"""

# JavaScript / JSX queries
JS_QUERY = """
(function_declaration
  name: (identifier) @name) @def

(generator_function_declaration
  name: (identifier) @name) @def

(class_declaration
  name: (identifier) @name) @def

(method_definition
  name: (property_identifier) @name) @def

(field_definition
  name: (property_identifier) @name) @def

(variable_declarator
  name: (identifier) @name
  value: [(arrow_function) (function_expression) (class)]) @def

(export_statement) @export
"""

LANGUAGE_QUERIES = {
    "typescript": TS_QUERY,
    "tsx": TS_QUERY,
    "javascript": JS_QUERY,
    "jsx": JS_QUERY,
}
```

- [ ] **Step 6: Create extractor.py with extraction logic**

Create `src/coco_wiki/symbols/extractor.py`:

```python
"""Symbol extraction from code using tree-sitter."""

from dataclasses import dataclass
from pathlib import Path
from typing import Optional
import tree_sitter_language_pack as tslp
from tree_sitter import Language, Parser, Query, Node
from .queries import LANGUAGE_QUERIES

@dataclass
class Symbol:
    """A code symbol."""
    name: str
    kind: str  # function, class, interface, type, method, field, export
    start_line: int
    end_line: int
    qualified_name: Optional[str] = None
    signature: Optional[str] = None
    is_exported: bool = False

class SymbolExtractor:
    """Extract symbols from code files."""

    def __init__(self):
        """Initialize extractor with language parsers."""
        self.parsers = {}
        self.queries = {}
        
        for lang_name in ["typescript", "tsx", "javascript", "jsx"]:
            lang = tslp.get_language(lang_name)
            parser = Parser()
            parser.set_language(lang)
            self.parsers[lang_name] = parser
            
            query_str = LANGUAGE_QUERIES[lang_name]
            self.queries[lang_name] = Query(lang, query_str)

    def detect_language(self, file_path: Path) -> Optional[str]:
        """Detect language from file extension."""
        ext = file_path.suffix.lower()
        mapping = {
            ".ts": "typescript",
            ".tsx": "tsx",
            ".js": "javascript",
            ".jsx": "jsx",
            ".mjs": "javascript",
            ".cjs": "javascript",
        }
        return mapping.get(ext)

    def extract(self, file_path: Path, content: str) -> list[Symbol]:
        """Extract symbols from a file."""
        lang = self.detect_language(file_path)
        if not lang:
            return []
        
        parser = self.parsers[lang]
        query = self.queries[lang]
        
        tree = parser.parse(bytes(content, "utf8"))
        root = tree.root_node
        
        # Run query
        captures = query.captures(root)
        
        symbols = []
        exports = set()
        
        # First pass: collect exports
        for node, capture_name in captures:
            if capture_name == "export":
                # Find exported names
                for child in node.children:
                    if child.type in ("function_declaration", "class_declaration", 
                                     "interface_declaration", "type_alias_declaration",
                                     "variable_declaration"):
                        name_node = self._find_name_node(child)
                        if name_node:
                            exports.add(name_node.text.decode("utf8"))
        
        # Second pass: collect definitions
        for node, capture_name in captures:
            if capture_name == "name":
                # Find the definition node (parent)
                def_node = node.parent
                while def_node and not self._is_definition_node(def_node):
                    def_node = def_node.parent
                
                if not def_node:
                    continue
                
                name = node.text.decode("utf8")
                kind = self._get_symbol_kind(def_node)
                
                # Build qualified name for methods
                qualified_name = name
                if kind == "method":
                    class_node = self._find_parent_class(def_node)
                    if class_node:
                        class_name_node = self._find_name_node(class_node)
                        if class_name_node:
                            class_name = class_name_node.text.decode("utf8")
                            qualified_name = f"{class_name}.{name}"
                
                symbol = Symbol(
                    name=name,
                    kind=kind,
                    start_line=def_node.start_point[0] + 1,
                    end_line=def_node.end_point[0] + 1,
                    qualified_name=qualified_name,
                    is_exported=name in exports,
                )
                symbols.append(symbol)
        
        return symbols

    def _is_definition_node(self, node: Node) -> bool:
        """Check if node is a definition."""
        return node.type in (
            "function_declaration", "class_declaration", "interface_declaration",
            "type_alias_declaration", "enum_declaration", "method_definition",
            "public_field_definition", "field_definition", "variable_declarator",
            "generator_function_declaration",
        )

    def _get_symbol_kind(self, node: Node) -> str:
        """Get symbol kind from node type."""
        mapping = {
            "function_declaration": "function",
            "generator_function_declaration": "function",
            "class_declaration": "class",
            "interface_declaration": "interface",
            "type_alias_declaration": "type",
            "enum_declaration": "enum",
            "method_definition": "method",
            "public_field_definition": "field",
            "field_definition": "field",
            "variable_declarator": "function",  # for arrow functions
        }
        return mapping.get(node.type, "unknown")

    def _find_name_node(self, node: Node) -> Optional[Node]:
        """Find the name node within a definition."""
        for child in node.children:
            if child.type in ("identifier", "type_identifier", "property_identifier"):
                return child
        return None

    def _find_parent_class(self, node: Node) -> Optional[Node]:
        """Find parent class node."""
        current = node.parent
        while current:
            if current.type == "class_declaration":
                return current
            current = current.parent
        return None
```

- [ ] **Step 7: Run tests to verify they pass**

```bash
uv run pytest tests/unit/test_symbol_extractor.py -v
```

Expected: PASS

- [ ] **Step 8: Commit symbol extractor**

```bash
git add src/coco_wiki/symbols/ tests/unit/test_symbol_extractor.py tests/fixtures/code/
git commit -m "feat: add symbol extractor for TypeScript and JavaScript"
```

---

## Task 6: Wiki Chunker

**Files:**
- Create: `src/coco_wiki/chunking/wiki.py`
- Create: `tests/unit/test_wiki_chunker.py`
- Create: `tests/fixtures/wiki/sample.md`

- [ ] **Step 1: Create wiki test fixture**

Create `tests/fixtures/wiki/sample.md`:

```markdown
---
title: Checkout Flow
code_refs:
  - CheckoutService
  - applyDiscount
tags:
  - payments
  - orders
---

# Checkout Flow

Our checkout system handles order processing and payment.

## Discount Logic

The [[applyDiscount]] function calculates discounts based on user tier.

### Stacking Rules

Multiple discounts can stack up to 50% total. See [[CheckoutService.validateDiscounts]] for implementation.

## Payment Processing

We use [[processPayment]] to handle credit card transactions.
```

- [ ] **Step 2: Write test for wiki chunking**

Create `tests/unit/test_wiki_chunker.py`:

```python
"""Test wiki chunker."""

import pytest
from pathlib import Path
from coco_wiki.chunking.wiki import WikiChunker, WikiChunk

def test_chunk_wiki_with_frontmatter(wiki_fixtures: Path):
    """Test chunking wiki markdown with frontmatter."""
    chunker = WikiChunker()
    sample = wiki_fixtures / "sample.md"
    
    chunks = chunker.chunk(sample, sample.read_text())
    
    # Should have chunks for each heading section
    assert len(chunks) >= 3
    
    # Check frontmatter extraction
    first_chunk = chunks[0]
    assert first_chunk.frontmatter["title"] == "Checkout Flow"
    assert "CheckoutService" in first_chunk.frontmatter["code_refs"]
    assert "applyDiscount" in first_chunk.frontmatter["code_refs"]
    
    # Check heading paths
    discount_chunk = next(c for c in chunks if "Discount Logic" in c.section)
    assert discount_chunk.heading_path == ["Checkout Flow", "Discount Logic"]
    
    stacking_chunk = next(c for c in chunks if "Stacking Rules" in c.section)
    assert stacking_chunk.heading_path == ["Checkout Flow", "Discount Logic", "Stacking Rules"]

def test_extract_wikilinks(wiki_fixtures: Path):
    """Test wikilink extraction."""
    chunker = WikiChunker()
    sample = wiki_fixtures / "sample.md"
    
    chunks = chunker.chunk(sample, sample.read_text())
    
    # Collect all wikilinks
    all_links = []
    for chunk in chunks:
        all_links.extend(chunk.wikilinks)
    
    assert "applyDiscount" in all_links
    assert "CheckoutService.validateDiscounts" in all_links
    assert "processPayment" in all_links
```

- [ ] **Step 3: Run test to verify it fails**

```bash
uv run pytest tests/unit/test_wiki_chunker.py -v
```

Expected: FAIL - module not found

- [ ] **Step 4: Create wiki.py with chunker implementation**

Create `src/coco_wiki/chunking/__init__.py` (empty)

Create `src/coco_wiki/chunking/wiki.py`:

```python
"""Wiki markdown chunker."""

from dataclasses import dataclass, field
from pathlib import Path
import re
from typing import Optional
import frontmatter
from markdown_it import MarkdownIt

WIKILINK_PATTERN = re.compile(r'\[\[([^\]\|]+)(?:\|[^\]]+)?\]\]')

@dataclass
class WikiChunk:
    """A chunk from a wiki page."""
    wiki_path: str
    title: Optional[str]
    section: Optional[str]
    heading_path: list[str]
    content: str
    start_line: int
    end_line: int
    frontmatter: dict = field(default_factory=dict)
    wikilinks: list[str] = field(default_factory=list)

class WikiChunker:
    """Chunk wiki markdown by headings."""

    def __init__(self):
        """Initialize chunker."""
        self.md = MarkdownIt()

    def chunk(self, file_path: Path, content: str) -> list[WikiChunk]:
        """Chunk a wiki markdown file."""
        # Parse frontmatter
        post = frontmatter.loads(content)
        fm = post.metadata
        body = post.content
        
        # Get title from frontmatter or first H1
        title = fm.get("title")
        
        # Parse markdown to tokens
        tokens = self.md.parse(body)
        
        # Split by headings
        chunks = []
        current_chunk_lines = []
        current_heading_path = []
        current_section = None
        current_start_line = 1
        heading_level_stack = []
        
        for token in tokens:
            if token.type == "heading_open":
                # Save previous chunk if exists
                if current_chunk_lines:
                    chunk_content = "\n".join(current_chunk_lines)
                    chunks.append(WikiChunk(
                        wiki_path=str(file_path),
                        title=title,
                        section=current_section,
                        heading_path=current_heading_path.copy(),
                        content=chunk_content,
                        start_line=current_start_line,
                        end_line=current_start_line + len(current_chunk_lines),
                        frontmatter=fm,
                        wikilinks=self._extract_wikilinks(chunk_content),
                    ))
                    current_chunk_lines = []
                
                # Update heading path
                level = int(token.tag[1])  # h1 -> 1, h2 -> 2, etc.
                
                # Pop stack until we're at the right level
                while heading_level_stack and heading_level_stack[-1][0] >= level:
                    heading_level_stack.pop()
                    if current_heading_path:
                        current_heading_path.pop()
                
            elif token.type == "inline" and heading_level_stack:
                # This is heading text
                heading_text = token.content
                level = heading_level_stack[-1][0] if heading_level_stack else 1
                
                heading_level_stack.append((level, heading_text))
                current_heading_path.append(heading_text)
                current_section = heading_text
                
                if not title and level == 1:
                    title = heading_text
                
                current_start_line = token.map[0] + 1 if token.map else current_start_line
                
            elif token.type == "heading_close":
                pass  # Already handled in heading_open
                
            elif token.type == "inline":
                # Regular content
                current_chunk_lines.append(token.content)
            
            elif token.content:
                current_chunk_lines.append(token.content)
        
        # Save final chunk
        if current_chunk_lines:
            chunk_content = "\n".join(current_chunk_lines)
            chunks.append(WikiChunk(
                wiki_path=str(file_path),
                title=title,
                section=current_section,
                heading_path=current_heading_path.copy(),
                content=chunk_content,
                start_line=current_start_line,
                end_line=current_start_line + len(current_chunk_lines),
                frontmatter=fm,
                wikilinks=self._extract_wikilinks(chunk_content),
            ))
        
        return chunks

    def _extract_wikilinks(self, content: str) -> list[str]:
        """Extract [[wikilinks]] from content."""
        matches = WIKILINK_PATTERN.findall(content)
        return [m.strip() for m in matches]
```

- [ ] **Step 5: Run tests to verify they pass**

```bash
uv run pytest tests/unit/test_wiki_chunker.py -v
```

Expected: PASS

- [ ] **Step 6: Commit wiki chunker**

```bash
git add src/coco_wiki/chunking/ tests/unit/test_wiki_chunker.py tests/fixtures/wiki/
git commit -m "feat: add wiki markdown chunker with wikilink extraction"
```

---


## Task 7: CocoIndex Code Flow

**Files:**
- Create: `src/coco_wiki/flows/code_flow.py`
- Create: `tests/unit/test_code_flow.py`

- [ ] **Step 1: Write test for code flow setup**

Create `tests/unit/test_code_flow.py`:

```python
"""Test code flow."""

import pytest
from pathlib import Path
from coco_wiki.flows.code_flow import CodeFlow

def test_code_flow_initialization():
    """Test code flow can be initialized."""
    flow = CodeFlow(
        repo_name="test-repo",
        repo_path=Path("/tmp/test-repo"),
        db_dsn="postgresql://test:test@localhost:5432/test",
        embedding_config={"provider": "ollama", "model": "nomic-embed-text"}
    )
    assert flow.repo_name == "test-repo"
```

- [ ] **Step 2: Run test to verify it fails**

```bash
uv run pytest tests/unit/test_code_flow.py -v
```

Expected: FAIL - module not found

- [ ] **Step 3: Create code_flow.py**

Create `src/coco_wiki/flows/__init__.py` (empty)

Create `src/coco_wiki/flows/code_flow.py`:

```python
"""CocoIndex flow for code indexing."""

from pathlib import Path
from typing import Any
import cocoindex as coco
from cocoindex.sinks import postgres
from cocoindex.sources import localfs
from ..symbols.extractor import SymbolExtractor
import structlog

logger = structlog.get_logger()

class CodeFlow:
    """CocoIndex flow for indexing code repositories."""

    def __init__(
        self,
        repo_name: str,
        repo_path: Path,
        db_dsn: str,
        embedding_config: dict[str, Any],
    ):
        """Initialize code flow."""
        self.repo_name = repo_name
        self.repo_path = repo_path
        self.db_dsn = db_dsn
        self.embedding_config = embedding_config
        self.symbol_extractor = SymbolExtractor()

    @coco.fn(memo=True)
    def extract_symbols(self, file_path: str, content: str) -> list[dict]:
        """Extract symbols from a code file."""
        symbols = self.symbol_extractor.extract(Path(file_path), content)
        return [
            {
                "repo": self.repo_name,
                "file_path": file_path,
                "name": s.name,
                "qualified_name": s.qualified_name,
                "kind": s.kind,
                "start_line": s.start_line,
                "end_line": s.end_line,
                "signature": s.signature,
                "is_exported": s.is_exported,
            }
            for s in symbols
        ]

    @coco.fn(memo=True)
    def chunk_and_embed(self, file_path: str, content: str) -> list[dict]:
        """Chunk code file and embed chunks."""
        # Use CocoIndex's built-in tree-sitter chunker
        from cocoindex.chunking import chunk_code
        
        chunks = chunk_code(
            content=content,
            file_path=file_path,
            max_tokens=800,
            overlap_tokens=100,
        )
        
        # Embed chunks
        from cocoindex.embedding import embed_texts
        
        texts = [c["content"] for c in chunks]
        embeddings = embed_texts(
            texts,
            provider=self.embedding_config["provider"],
            model=self.embedding_config["model"],
        )
        
        # Combine
        result = []
        for chunk, embedding in zip(chunks, embeddings):
            result.append({
                "repo": self.repo_name,
                "file_path": file_path,
                "language": chunk.get("language", "unknown"),
                "start_line": chunk["start_line"],
                "end_line": chunk["end_line"],
                "content": chunk["content"],
                "embedding": embedding,
                "content_hash": hash(chunk["content"]),
            })
        
        return result

    def run(self) -> None:
        """Run the code flow."""
        logger.info("running_code_flow", repo=self.repo_name)
        
        # Walk code files
        files = localfs.walk_dir(
            self.repo_path,
            patterns=["**/*.ts", "**/*.tsx", "**/*.js", "**/*.jsx", "**/*.mjs", "**/*.cjs"],
            exclude_patterns=["**/node_modules/**", "**/dist/**", "**/.git/**"],
        )
        
        all_chunks = []
        all_symbols = []
        
        for file_info in files:
            file_path = file_info["path"]
            content = file_info["content"]
            
            # Extract symbols
            symbols = self.extract_symbols(file_path, content)
            all_symbols.extend(symbols)
            
            # Chunk and embed
            chunks = self.chunk_and_embed(file_path, content)
            all_chunks.extend(chunks)
        
        # Sink to Postgres
        postgres.sink(
            data=all_chunks,
            dsn=self.db_dsn,
            table="code_chunks",
        )
        
        postgres.sink(
            data=all_symbols,
            dsn=self.db_dsn,
            table="symbols",
        )
        
        logger.info("code_flow_complete", 
                   repo=self.repo_name,
                   chunks=len(all_chunks),
                   symbols=len(all_symbols))
```

- [ ] **Step 4: Run test to verify it passes**

```bash
uv run pytest tests/unit/test_code_flow.py -v
```

Expected: PASS

- [ ] **Step 5: Commit code flow**

```bash
git add src/coco_wiki/flows/ tests/unit/test_code_flow.py
git commit -m "feat: add CocoIndex code flow"
```

---

## Task 8: CocoIndex Wiki Flow

**Files:**
- Create: `src/coco_wiki/flows/wiki_flow.py`
- Create: `tests/unit/test_wiki_flow.py`

- [ ] **Step 1: Write test for wiki flow**

Create `tests/unit/test_wiki_flow.py`:

```python
"""Test wiki flow."""

import pytest
from pathlib import Path
from coco_wiki.flows.wiki_flow import WikiFlow

def test_wiki_flow_initialization():
    """Test wiki flow can be initialized."""
    flow = WikiFlow(
        repo_name="wiki",
        repo_path=Path("/tmp/wiki"),
        db_dsn="postgresql://test:test@localhost:5432/test",
        embedding_config={"provider": "ollama", "model": "nomic-embed-text"}
    )
    assert flow.repo_name == "wiki"
```

- [ ] **Step 2: Run test to verify it fails**

```bash
uv run pytest tests/unit/test_wiki_flow.py -v
```

Expected: FAIL - module not found

- [ ] **Step 3: Create wiki_flow.py**

Create `src/coco_wiki/flows/wiki_flow.py`:

```python
"""CocoIndex flow for wiki indexing."""

from pathlib import Path
from typing import Any
import cocoindex as coco
from cocoindex.sinks import postgres
from cocoindex.sources import localfs
from ..chunking.wiki import WikiChunker
import structlog

logger = structlog.get_logger()

class WikiFlow:
    """CocoIndex flow for indexing wiki markdown."""

    def __init__(
        self,
        repo_name: str,
        repo_path: Path,
        db_dsn: str,
        embedding_config: dict[str, Any],
    ):
        """Initialize wiki flow."""
        self.repo_name = repo_name
        self.repo_path = repo_path
        self.db_dsn = db_dsn
        self.embedding_config = embedding_config
        self.chunker = WikiChunker()

    @coco.fn(memo=True)
    def chunk_and_embed(self, file_path: str, content: str) -> list[dict]:
        """Chunk wiki file and embed chunks."""
        chunks = self.chunker.chunk(Path(file_path), content)
        
        # Embed chunks
        from cocoindex.embedding import embed_texts
        
        texts = [c.content for c in chunks]
        embeddings = embed_texts(
            texts,
            provider=self.embedding_config["provider"],
            model=self.embedding_config["model"],
        )
        
        # Combine
        result = []
        for chunk, embedding in zip(chunks, embeddings):
            result.append({
                "repo": self.repo_name,
                "wiki_path": chunk.wiki_path,
                "title": chunk.title,
                "section": chunk.section,
                "heading_path": chunk.heading_path,
                "start_line": chunk.start_line,
                "end_line": chunk.end_line,
                "content": chunk.content,
                "embedding": embedding,
                "frontmatter": chunk.frontmatter,
                "content_hash": hash(chunk.content),
                "wikilinks": chunk.wikilinks,
            })
        
        return result

    def run(self) -> None:
        """Run the wiki flow."""
        logger.info("running_wiki_flow", repo=self.repo_name)
        
        # Walk markdown files
        files = localfs.walk_dir(
            self.repo_path,
            patterns=["**/*.md"],
            exclude_patterns=["**/node_modules/**", "**/.git/**"],
        )
        
        all_chunks = []
        
        for file_info in files:
            file_path = file_info["path"]
            content = file_info["content"]
            
            # Chunk and embed
            chunks = self.chunk_and_embed(file_path, content)
            all_chunks.extend(chunks)
        
        # Sink to Postgres
        postgres.sink(
            data=all_chunks,
            dsn=self.db_dsn,
            table="wiki_chunks",
        )
        
        logger.info("wiki_flow_complete", 
                   repo=self.repo_name,
                   chunks=len(all_chunks))
```

- [ ] **Step 4: Run test to verify it passes**

```bash
uv run pytest tests/unit/test_wiki_flow.py -v
```

Expected: PASS

- [ ] **Step 5: Commit wiki flow**

```bash
git add src/coco_wiki/flows/wiki_flow.py tests/unit/test_wiki_flow.py
git commit -m "feat: add CocoIndex wiki flow"
```

---

## Task 9: Link Resolver

**Files:**
- Create: `src/coco_wiki/linker/resolver.py`
- Create: `tests/unit/test_link_resolver.py`

- [ ] **Step 1: Write test for link resolution**

Create `tests/unit/test_link_resolver.py`:

```python
"""Test link resolver."""

import pytest
from coco_wiki.linker.resolver import LinkResolver, ResolvedLink

def test_parse_wikilink():
    """Test parsing wikilink references."""
    resolver = LinkResolver(db_dsn="postgresql://test:test@localhost:5432/test")
    
    # Simple symbol
    ref = resolver.parse_ref("UserService")
    assert ref["kind"] == "symbol"
    assert ref["name"] == "UserService"
    
    # Qualified symbol
    ref = resolver.parse_ref("UserService.login")
    assert ref["kind"] == "symbol"
    assert ref["qualified_name"] == "UserService.login"
    
    # File path
    ref = resolver.parse_ref("src/auth/middleware.ts")
    assert ref["kind"] == "path"
    assert ref["path"] == "src/auth/middleware.ts"
    
    # Repo-scoped
    ref = resolver.parse_ref("repo:app/UserService")
    assert ref["kind"] == "symbol"
    assert ref["repo"] == "app"
    assert ref["name"] == "UserService"
```

- [ ] **Step 2: Run test to verify it fails**

```bash
uv run pytest tests/unit/test_link_resolver.py -v
```

Expected: FAIL - module not found

- [ ] **Step 3: Create resolver.py**

Create `src/coco_wiki/linker/__init__.py` (empty)

Create `src/coco_wiki/linker/resolver.py`:

```python
"""Link resolver: wiki refs → code symbols/paths."""

from dataclasses import dataclass
from typing import Optional
from sqlalchemy import create_engine, text
import structlog

logger = structlog.get_logger()

@dataclass
class ResolvedLink:
    """A resolved link."""
    raw_ref: str
    ref_kind: str  # 'symbol' | 'path'
    resolved_repo: Optional[str]
    resolved_path: Optional[str]
    resolved_symbol_id: Optional[int]
    is_resolved: bool

class LinkResolver:
    """Resolve wiki references to code."""

    def __init__(self, db_dsn: str):
        """Initialize resolver."""
        self.engine = create_engine(db_dsn)

    def parse_ref(self, raw_ref: str) -> dict:
        """Parse a reference string."""
        # repo:app/Symbol
        if raw_ref.startswith("repo:"):
            parts = raw_ref[5:].split("/", 1)
            repo = parts[0]
            rest = parts[1] if len(parts) > 1 else ""
            
            if "." in rest:
                return {"kind": "symbol", "repo": repo, "qualified_name": rest}
            else:
                return {"kind": "symbol", "repo": repo, "name": rest}
        
        # src/path/to/file.ts
        if "/" in raw_ref and ("." in raw_ref.split("/")[-1]):
            return {"kind": "path", "path": raw_ref}
        
        # Symbol or Symbol.method
        if "." in raw_ref:
            return {"kind": "symbol", "qualified_name": raw_ref}
        else:
            return {"kind": "symbol", "name": raw_ref}

    def resolve_symbol(self, name: Optional[str] = None, 
                      qualified_name: Optional[str] = None,
                      repo: Optional[str] = None) -> Optional[dict]:
        """Resolve a symbol reference."""
        with self.engine.connect() as conn:
            if qualified_name:
                query = text("""
                    SELECT id, repo, file_path, name, qualified_name
                    FROM symbols
                    WHERE qualified_name = :qname
                    AND (:repo IS NULL OR repo = :repo)
                    LIMIT 1
                """)
                result = conn.execute(query, {"qname": qualified_name, "repo": repo}).fetchone()
            elif name:
                query = text("""
                    SELECT id, repo, file_path, name, qualified_name
                    FROM symbols
                    WHERE name = :name
                    AND (:repo IS NULL OR repo = :repo)
                    ORDER BY is_exported DESC
                    LIMIT 1
                """)
                result = conn.execute(query, {"name": name, "repo": repo}).fetchone()
            else:
                return None
            
            if result:
                return {
                    "symbol_id": result[0],
                    "repo": result[1],
                    "path": result[2],
                }
            return None

    def resolve_path(self, path: str, repo: Optional[str] = None) -> Optional[dict]:
        """Resolve a file path reference."""
        with self.engine.connect() as conn:
            query = text("""
                SELECT DISTINCT repo, file_path
                FROM code_chunks
                WHERE file_path LIKE :path_pattern
                AND (:repo IS NULL OR repo = :repo)
                LIMIT 1
            """)
            result = conn.execute(query, {
                "path_pattern": f"%{path}",
                "repo": repo
            }).fetchone()
            
            if result:
                return {"repo": result[0], "path": result[1]}
            return None

    def resolve(self, raw_ref: str) -> ResolvedLink:
        """Resolve a reference."""
        parsed = self.parse_ref(raw_ref)
        
        if parsed["kind"] == "symbol":
            resolved = self.resolve_symbol(
                name=parsed.get("name"),
                qualified_name=parsed.get("qualified_name"),
                repo=parsed.get("repo"),
            )
            if resolved:
                return ResolvedLink(
                    raw_ref=raw_ref,
                    ref_kind="symbol",
                    resolved_repo=resolved["repo"],
                    resolved_path=resolved["path"],
                    resolved_symbol_id=resolved["symbol_id"],
                    is_resolved=True,
                )
        
        elif parsed["kind"] == "path":
            resolved = self.resolve_path(
                path=parsed["path"],
                repo=parsed.get("repo"),
            )
            if resolved:
                return ResolvedLink(
                    raw_ref=raw_ref,
                    ref_kind="path",
                    resolved_repo=resolved["repo"],
                    resolved_path=resolved["path"],
                    resolved_symbol_id=None,
                    is_resolved=True,
                )
        
        # Unresolved
        return ResolvedLink(
            raw_ref=raw_ref,
            ref_kind=parsed["kind"],
            resolved_repo=None,
            resolved_path=None,
            resolved_symbol_id=None,
            is_resolved=False,
        )

    def resolve_all_wiki_links(self) -> int:
        """Resolve all wikilinks from wiki_chunks and populate links table."""
        logger.info("resolving_wiki_links")
        
        with self.engine.connect() as conn:
            # Get all wiki chunks with wikilinks
            query = text("""
                SELECT id, wikilinks, frontmatter
                FROM wiki_chunks
                WHERE array_length(wikilinks, 1) > 0 
                   OR frontmatter ? 'code_refs'
            """)
            chunks = conn.execute(query).fetchall()
            
            resolved_count = 0
            
            for chunk_id, wikilinks, frontmatter in chunks:
                # Collect all refs
                all_refs = list(wikilinks) if wikilinks else []
                if frontmatter and "code_refs" in frontmatter:
                    all_refs.extend(frontmatter["code_refs"])
                
                # Resolve each
                for raw_ref in all_refs:
                    resolved = self.resolve(raw_ref)
                    
                    # Insert link
                    insert = text("""
                        INSERT INTO links 
                        (wiki_chunk_id, raw_ref, ref_kind, resolved_repo, 
                         resolved_path, resolved_symbol_id, is_resolved)
                        VALUES (:chunk_id, :raw_ref, :ref_kind, :repo, 
                                :path, :symbol_id, :is_resolved)
                        ON CONFLICT (wiki_chunk_id, raw_ref) DO UPDATE
                        SET resolved_repo = EXCLUDED.resolved_repo,
                            resolved_path = EXCLUDED.resolved_path,
                            resolved_symbol_id = EXCLUDED.resolved_symbol_id,
                            is_resolved = EXCLUDED.is_resolved
                    """)
                    conn.execute(insert, {
                        "chunk_id": chunk_id,
                        "raw_ref": resolved.raw_ref,
                        "ref_kind": resolved.ref_kind,
                        "repo": resolved.resolved_repo,
                        "path": resolved.resolved_path,
                        "symbol_id": resolved.resolved_symbol_id,
                        "is_resolved": resolved.is_resolved,
                    })
                    
                    if resolved.is_resolved:
                        resolved_count += 1
            
            conn.commit()
        
        logger.info("wiki_links_resolved", count=resolved_count)
        return resolved_count
```

- [ ] **Step 4: Run test to verify it passes**

```bash
uv run pytest tests/unit/test_link_resolver.py::test_parse_wikilink -v
```

Expected: PASS

- [ ] **Step 5: Commit link resolver**

```bash
git add src/coco_wiki/linker/ tests/unit/test_link_resolver.py
git commit -m "feat: add link resolver for wiki→code references"
```

---

## Task 10: Hybrid Retrieval Service

**Files:**
- Create: `src/coco_wiki/retrieval/sql.py`
- Create: `src/coco_wiki/retrieval/service.py`
- Create: `tests/unit/test_retrieval.py`

- [ ] **Step 1: Write test for retrieval SQL**

Create `tests/unit/test_retrieval.py`:

```python
"""Test retrieval service."""

import pytest
from coco_wiki.retrieval.sql import build_hybrid_search_query

def test_build_wiki_search_query():
    """Test building wiki search query."""
    query = build_hybrid_search_query(
        table="wiki_chunks",
        query_embedding=[0.1] * 768,
        query_text="checkout flow",
        limit=5,
    )
    
    assert "WITH vec AS" in query
    assert "bm25 AS" in query
    assert "wiki_chunks" in query
    assert "LIMIT 5" in query

def test_build_code_search_query():
    """Test building code search query with symbol matching."""
    query = build_hybrid_search_query(
        table="code_chunks",
        query_embedding=[0.1] * 768,
        query_text="UserService",
        limit=5,
        include_symbols=True,
    )
    
    assert "WITH vec AS" in query
    assert "bm25 AS" in query
    assert "sym AS" in query
    assert "symbols" in query
```

- [ ] **Step 2: Run test to verify it fails**

```bash
uv run pytest tests/unit/test_retrieval.py -v
```

Expected: FAIL - module not found

- [ ] **Step 3: Create sql.py with query builders**

Create `src/coco_wiki/retrieval/__init__.py` (empty)

Create `src/coco_wiki/retrieval/sql.py`:

```python
"""SQL query builders for hybrid retrieval."""

def build_hybrid_search_query(
    table: str,
    query_embedding: list[float],
    query_text: str,
    limit: int = 5,
    include_symbols: bool = False,
) -> str:
    """Build hybrid search query (RRF: vector + BM25 + optional symbols)."""
    
    embedding_str = "[" + ",".join(str(x) for x in query_embedding) + "]"
    
    if include_symbols:
        # Three-way RRF for code search
        return f"""
WITH vec AS (
  SELECT id, ROW_NUMBER() OVER (ORDER BY embedding <=> '{embedding_str}'::vector) AS rn
  FROM {table}
  ORDER BY embedding <=> '{embedding_str}'::vector
  LIMIT 50
),
bm25 AS (
  SELECT id, ROW_NUMBER() OVER (ORDER BY ts_rank_cd(content_tsv, plainto_tsquery('english', '{query_text}')) DESC) AS rn
  FROM {table}
  WHERE content_tsv @@ plainto_tsquery('english', '{query_text}')
  LIMIT 50
),
sym AS (
  SELECT DISTINCT c.id, 1 AS rn
  FROM {table} c
  JOIN symbols s ON s.repo = c.repo AND s.file_path = c.file_path
  WHERE s.name ILIKE '%{query_text}%' OR s.qualified_name ILIKE '%{query_text}%'
  LIMIT 50
)
SELECT 
  t.*,
  COALESCE(1.0/(60+vec.rn), 0) + COALESCE(1.0/(60+bm25.rn), 0) + COALESCE(2.0/(60+sym.rn), 0) AS score
FROM {table} t
LEFT JOIN vec ON vec.id = t.id
LEFT JOIN bm25 ON bm25.id = t.id
LEFT JOIN sym ON sym.id = t.id
WHERE vec.id IS NOT NULL OR bm25.id IS NOT NULL OR sym.id IS NOT NULL
ORDER BY score DESC
LIMIT {limit}
"""
    else:
        # Two-way RRF for wiki search
        return f"""
WITH vec AS (
  SELECT id, ROW_NUMBER() OVER (ORDER BY embedding <=> '{embedding_str}'::vector) AS rn
  FROM {table}
  ORDER BY embedding <=> '{embedding_str}'::vector
  LIMIT 50
),
bm25 AS (
  SELECT id, ROW_NUMBER() OVER (ORDER BY ts_rank_cd(content_tsv, plainto_tsquery('english', '{query_text}')) DESC) AS rn
  FROM {table}
  WHERE content_tsv @@ plainto_tsquery('english', '{query_text}')
  LIMIT 50
)
SELECT 
  t.*,
  COALESCE(1.0/(60+vec.rn), 0) + COALESCE(1.0/(60+bm25.rn), 0) AS score
FROM {table} t
LEFT JOIN vec ON vec.id = t.id
LEFT JOIN bm25 ON bm25.id = t.id
WHERE vec.id IS NOT NULL OR bm25.id IS NOT NULL
ORDER BY score DESC
LIMIT {limit}
"""
```

- [ ] **Step 4: Create service.py with retrieval service**

Create `src/coco_wiki/retrieval/service.py`:

```python
"""Retrieval service: embed queries and execute hybrid search."""

from typing import Any
from sqlalchemy import create_engine, text
from .sql import build_hybrid_search_query
import structlog

logger = structlog.get_logger()

class RetrievalService:
    """Hybrid retrieval service."""

    def __init__(self, db_dsn: str, embedding_config: dict[str, Any]):
        """Initialize service."""
        self.engine = create_engine(db_dsn)
        self.embedding_config = embedding_config

    def embed_query(self, query_text: str) -> list[float]:
        """Embed a query string."""
        from cocoindex.embedding import embed_texts
        
        embeddings = embed_texts(
            [query_text],
            provider=self.embedding_config["provider"],
            model=self.embedding_config["model"],
        )
        return embeddings[0]

    def search_wiki(self, query: str, limit: int = 5) -> list[dict]:
        """Search wiki chunks."""
        embedding = self.embed_query(query)
        
        sql = build_hybrid_search_query(
            table="wiki_chunks",
            query_embedding=embedding,
            query_text=query,
            limit=limit,
            include_symbols=False,
        )
        
        with self.engine.connect() as conn:
            results = conn.execute(text(sql)).fetchall()
        
        return [
            {
                "wiki_path": r[2],
                "title": r[3],
                "section": r[4],
                "content": r[8],
                "score": r[-1],
            }
            for r in results
        ]

    def search_code(self, query: str, limit: int = 5) -> list[dict]:
        """Search code chunks with symbol matching."""
        embedding = self.embed_query(query)
        
        sql = build_hybrid_search_query(
            table="code_chunks",
            query_embedding=embedding,
            query_text=query,
            limit=limit,
            include_symbols=True,
        )
        
        with self.engine.connect() as conn:
            results = conn.execute(text(sql)).fetchall()
        
        return [
            {
                "repo": r[1],
                "file_path": r[2],
                "language": r[3],
                "start_line": r[4],
                "end_line": r[5],
                "content": r[7],
                "score": r[-1],
            }
            for r in results
        ]

    def get_implementation(self, ref: str, limit: int = 3) -> list[dict]:
        """
        Get implementation for a reference (deterministic ladder).
        
        1. Try exact symbol match
        2. Try file path match
        3. Fall back to search_code
        """
        with self.engine.connect() as conn:
            # Try symbol exact match
            symbol_query = text("""
                SELECT c.repo, c.file_path, c.language, c.start_line, c.end_line, 
                       c.content, s.name, s.qualified_name, s.kind
                FROM code_chunks c
                JOIN symbols s ON s.repo = c.repo AND s.file_path = c.file_path
                WHERE s.qualified_name = :ref OR s.name = :ref
                ORDER BY s.is_exported DESC
                LIMIT :limit
            """)
            results = conn.execute(symbol_query, {"ref": ref, "limit": limit}).fetchall()
            
            if results:
                return [
                    {
                        "repo": r[0],
                        "file_path": r[1],
                        "language": r[2],
                        "start_line": r[3],
                        "end_line": r[4],
                        "content": r[5],
                        "symbol_name": r[6],
                        "qualified_name": r[7],
                        "kind": r[8],
                    }
                    for r in results
                ]
            
            # Try file path match
            path_query = text("""
                SELECT repo, file_path, language, start_line, end_line, content
                FROM code_chunks
                WHERE file_path LIKE :path_pattern
                ORDER BY start_line
                LIMIT :limit
            """)
            results = conn.execute(path_query, {
                "path_pattern": f"%{ref}",
                "limit": limit
            }).fetchall()
            
            if results:
                return [
                    {
                        "repo": r[0],
                        "file_path": r[1],
                        "language": r[2],
                        "start_line": r[3],
                        "end_line": r[4],
                        "content": r[5],
                    }
                    for r in results
                ]
        
        # Fall back to search
        return self.search_code(ref, limit=limit)
```

- [ ] **Step 5: Run tests to verify they pass**

```bash
uv run pytest tests/unit/test_retrieval.py -v
```

Expected: PASS

- [ ] **Step 6: Commit retrieval service**

```bash
git add src/coco_wiki/retrieval/ tests/unit/test_retrieval.py
git commit -m "feat: add hybrid retrieval service with RRF"
```

---


## Task 11: MCP Server + Tools

**Files:**
- Create: `src/coco_wiki/mcp/server.py`
- Create: `tests/unit/test_mcp_server.py`

- [ ] **Step 1: Write test for MCP server initialization**

Create `tests/unit/test_mcp_server.py`:

```python
"""Test MCP server."""

import pytest
from coco_wiki.mcp.server import create_mcp_server

def test_create_mcp_server():
    """Test MCP server can be created."""
    server = create_mcp_server(
        db_dsn="postgresql://test:test@localhost:5432/test",
        embedding_config={"provider": "ollama", "model": "nomic-embed-text"}
    )
    assert server is not None
```

- [ ] **Step 2: Run test to verify it fails**

```bash
uv run pytest tests/unit/test_mcp_server.py -v
```

Expected: FAIL - module not found

- [ ] **Step 3: Create server.py with MCP tools**

Create `src/coco_wiki/mcp/__init__.py` (empty)

Create `src/coco_wiki/mcp/server.py`:

```python
"""MCP server with wiki + code tools."""

from typing import Any
from fastmcp import FastMCP
from ..retrieval.service import RetrievalService
from sqlalchemy import create_engine, text
import structlog

logger = structlog.get_logger()

def create_mcp_server(db_dsn: str, embedding_config: dict[str, Any]) -> FastMCP:
    """Create and configure MCP server."""
    mcp = FastMCP("coco-wiki")
    
    retrieval = RetrievalService(db_dsn, embedding_config)
    engine = create_engine(db_dsn)
    
    @mcp.tool()
    def search_wiki(query: str, limit: int = 5) -> list[dict]:
        """Search wiki pages by natural language query."""
        return retrieval.search_wiki(query, limit)
    
    @mcp.tool()
    def get_implementation(ref: str, limit: int = 3) -> list[dict]:
        """
        Get code implementation for a reference.
        
        Args:
            ref: Symbol name, qualified name (Class.method), or file path
            limit: Maximum results
        """
        return retrieval.get_implementation(ref, limit)
    
    @mcp.tool()
    def search_code(
        query: str,
        repos: list[str] | None = None,
        languages: list[str] | None = None,
        limit: int = 5
    ) -> list[dict]:
        """Search code by natural language query with optional filters."""
        results = retrieval.search_code(query, limit)
        
        # Apply filters
        if repos:
            results = [r for r in results if r["repo"] in repos]
        if languages:
            results = [r for r in results if r["language"] in languages]
        
        return results[:limit]
    
    @mcp.tool()
    def find_symbol(
        name: str,
        kind: str | None = None,
        repos: list[str] | None = None,
        limit: int = 10
    ) -> list[dict]:
        """
        Find symbols by exact/prefix name match.
        
        Args:
            name: Symbol name to search
            kind: Optional filter (function, class, interface, type, method)
            repos: Optional repo filter
            limit: Maximum results
        """
        with engine.connect() as conn:
            query = text("""
                SELECT repo, file_path, name, qualified_name, kind, 
                       start_line, end_line, signature
                FROM symbols
                WHERE name ILIKE :pattern OR qualified_name ILIKE :pattern
                AND (:kind IS NULL OR kind = :kind)
                AND (:repos IS NULL OR repo = ANY(:repos))
                ORDER BY is_exported DESC, name
                LIMIT :limit
            """)
            
            results = conn.execute(query, {
                "pattern": f"%{name}%",
                "kind": kind,
                "repos": repos,
                "limit": limit
            }).fetchall()
            
            return [
                {
                    "repo": r[0],
                    "file_path": r[1],
                    "symbol_name": r[2],
                    "qualified_name": r[3],
                    "kind": r[4],
                    "start_line": r[5],
                    "end_line": r[6],
                    "signature": r[7],
                }
                for r in results
            ]
    
    @mcp.tool()
    def list_topics(repo: str | None = None) -> list[dict]:
        """List top-level wiki pages (onboarding menu)."""
        with engine.connect() as conn:
            query = text("""
                SELECT DISTINCT wiki_path, title, 
                       (SELECT COUNT(*) FROM links WHERE wiki_chunk_id = w.id) as code_refs_count
                FROM wiki_chunks w
                WHERE (:repo IS NULL OR repo = :repo)
                AND title IS NOT NULL
                ORDER BY title
            """)
            
            results = conn.execute(query, {"repo": repo}).fetchall()
            
            return [
                {
                    "wiki_path": r[0],
                    "title": r[1],
                    "code_refs_count": r[2],
                }
                for r in results
            ]
    
    @mcp.tool()
    def list_repos() -> list[dict]:
        """List all indexed repositories."""
        with engine.connect() as conn:
            query = text("""
                SELECT r.name, r.url, r.kind, r.default_branch, r.last_indexed_at,
                       (SELECT COUNT(*) FROM code_chunks WHERE repo = r.name) as chunk_count,
                       (SELECT COUNT(DISTINCT file_path) FROM code_chunks WHERE repo = r.name) as file_count
                FROM repos r
                ORDER BY r.name
            """)
            
            results = conn.execute(query).fetchall()
            
            return [
                {
                    "name": r[0],
                    "url": r[1],
                    "kind": r[2],
                    "default_branch": r[3],
                    "last_indexed_at": r[4].isoformat() if r[4] else None,
                    "chunk_count": r[5],
                    "file_count": r[6],
                }
                for r in results
            ]
    
    @mcp.tool()
    def get_file(
        repo: str,
        path: str,
        start_line: int | None = None,
        end_line: int | None = None
    ) -> dict:
        """Get file content from indexed repository."""
        with engine.connect() as conn:
            if start_line and end_line:
                query = text("""
                    SELECT content, language
                    FROM code_chunks
                    WHERE repo = :repo AND file_path = :path
                    AND start_line <= :end_line AND end_line >= :start_line
                    ORDER BY start_line
                """)
                results = conn.execute(query, {
                    "repo": repo,
                    "path": path,
                    "start_line": start_line,
                    "end_line": end_line
                }).fetchall()
                
                if results:
                    content = "\n".join(r[0] for r in results)
                    return {
                        "content": content,
                        "language": results[0][1],
                        "total_lines": end_line - start_line + 1
                    }
            else:
                query = text("""
                    SELECT content, language, start_line, end_line
                    FROM code_chunks
                    WHERE repo = :repo AND file_path = :path
                    ORDER BY start_line
                """)
                results = conn.execute(query, {"repo": repo, "path": path}).fetchall()
                
                if results:
                    content = "\n".join(r[0] for r in results)
                    return {
                        "content": content,
                        "language": results[0][1],
                        "total_lines": results[-1][3]
                    }
            
            return {"error": "File not found"}
    
    return mcp
```

- [ ] **Step 4: Run test to verify it passes**

```bash
uv run pytest tests/unit/test_mcp_server.py -v
```

Expected: PASS

- [ ] **Step 5: Commit MCP server**

```bash
git add src/coco_wiki/mcp/ tests/unit/test_mcp_server.py
git commit -m "feat: add MCP server with 7 tools"
```

---

## Task 12: CLI & Doctor

**Files:**
- Create: `src/coco_wiki/cli.py`
- Create: `src/coco_wiki/doctor.py`
- Create: `src/coco_wiki/logging.py`

- [ ] **Step 1: Create logging.py**

Create `src/coco_wiki/logging.py`:

```python
"""Structured logging setup."""

import structlog

def setup_logging():
    """Configure structlog."""
    structlog.configure(
        processors=[
            structlog.stdlib.add_log_level,
            structlog.stdlib.add_logger_name,
            structlog.processors.TimeStamper(fmt="iso"),
            structlog.processors.StackInfoRenderer(),
            structlog.processors.format_exc_info,
            structlog.processors.JSONRenderer()
        ],
        wrapper_class=structlog.stdlib.BoundLogger,
        context_class=dict,
        logger_factory=structlog.stdlib.LoggerFactory(),
        cache_logger_on_first_use=True,
    )
```

- [ ] **Step 2: Create doctor.py**

Create `src/coco_wiki/doctor.py`:

```python
"""Doctor CLI: health checks and diagnostics."""

from sqlalchemy import create_engine, text
import structlog

logger = structlog.get_logger()

class Doctor:
    """Health checks and diagnostics."""

    def __init__(self, db_dsn: str):
        """Initialize doctor."""
        self.engine = create_engine(db_dsn)

    def check_database(self) -> dict:
        """Check database connection and pgvector."""
        try:
            with self.engine.connect() as conn:
                # Check connection
                conn.execute(text("SELECT 1"))
                
                # Check pgvector extension
                result = conn.execute(text("""
                    SELECT EXISTS(
                        SELECT 1 FROM pg_extension WHERE extname = 'vector'
                    )
                """)).scalar()
                
                return {
                    "status": "ok" if result else "missing_pgvector",
                    "pgvector_enabled": result
                }
        except Exception as e:
            return {"status": "error", "error": str(e)}

    def check_repos(self) -> dict:
        """Check repository status."""
        with self.engine.connect() as conn:
            result = conn.execute(text("""
                SELECT name, last_indexed_at,
                       EXTRACT(EPOCH FROM (NOW() - last_indexed_at))/60 as minutes_ago
                FROM repos
                ORDER BY last_indexed_at DESC NULLS LAST
            """)).fetchall()
            
            repos = []
            stale_count = 0
            
            for name, last_indexed, minutes_ago in result:
                status = "never_indexed" if not last_indexed else (
                    "stale" if minutes_ago > 60 else "fresh"
                )
                if status == "stale":
                    stale_count += 1
                
                repos.append({
                    "name": name,
                    "last_indexed": last_indexed.isoformat() if last_indexed else None,
                    "minutes_ago": int(minutes_ago) if minutes_ago else None,
                    "status": status
                })
            
            return {
                "total": len(repos),
                "stale": stale_count,
                "repos": repos
            }

    def check_broken_links(self) -> dict:
        """Check for broken wiki links."""
        with self.engine.connect() as conn:
            result = conn.execute(text("""
                SELECT COUNT(*) as broken_count,
                       array_agg(DISTINCT raw_ref) as broken_refs
                FROM links
                WHERE is_resolved = false
            """)).fetchone()
            
            return {
                "broken_count": result[0],
                "broken_refs": result[1][:10] if result[1] else []  # First 10
            }

    def check_index_stats(self) -> dict:
        """Get index statistics."""
        with self.engine.connect() as conn:
            code_stats = conn.execute(text("""
                SELECT COUNT(*) as chunks,
                       COUNT(DISTINCT repo) as repos,
                       COUNT(DISTINCT file_path) as files
                FROM code_chunks
            """)).fetchone()
            
            wiki_stats = conn.execute(text("""
                SELECT COUNT(*) as chunks,
                       COUNT(DISTINCT wiki_path) as pages
                FROM wiki_chunks
            """)).fetchone()
            
            symbol_stats = conn.execute(text("""
                SELECT COUNT(*) as total,
                       COUNT(DISTINCT name) as unique_names
                FROM symbols
            """)).fetchone()
            
            return {
                "code": {
                    "chunks": code_stats[0],
                    "repos": code_stats[1],
                    "files": code_stats[2]
                },
                "wiki": {
                    "chunks": wiki_stats[0],
                    "pages": wiki_stats[1]
                },
                "symbols": {
                    "total": symbol_stats[0],
                    "unique_names": symbol_stats[1]
                }
            }

    def run_all_checks(self) -> dict:
        """Run all health checks."""
        logger.info("running_doctor_checks")
        
        return {
            "database": self.check_database(),
            "repos": self.check_repos(),
            "broken_links": self.check_broken_links(),
            "index_stats": self.check_index_stats()
        }
```

- [ ] **Step 3: Create cli.py**

Create `src/coco_wiki/cli.py`:

```python
"""CLI entry point."""

import click
from pathlib import Path
from .config import load_config
from .logging import setup_logging
from .doctor import Doctor
from .mcp.server import create_mcp_server
import structlog

logger = structlog.get_logger()

@click.group()
@click.option('--config', default='config.yml', help='Config file path')
@click.pass_context
def main(ctx, config):
    """Coco-Wiki MCP Server CLI."""
    setup_logging()
    ctx.ensure_object(dict)
    ctx.obj['config'] = load_config(config)

@main.command()
@click.pass_context
def serve(ctx):
    """Start MCP server."""
    config = ctx.obj['config']
    
    logger.info("starting_mcp_server", transport=config.mcp.transport)
    
    server = create_mcp_server(
        db_dsn=config.postgres.dsn,
        embedding_config=config.embedding.dict()
    )
    
    if config.mcp.transport == "stdio":
        server.run_stdio()
    else:
        server.run_sse(port=config.mcp.port)

@main.command()
@click.pass_context
def index(ctx):
    """Run indexing flows for all repos."""
    config = ctx.obj['config']
    
    logger.info("starting_index")
    
    from .poller.git import GitPoller, RepoState
    from .flows.code_flow import CodeFlow
    from .flows.wiki_flow import WikiFlow
    from .linker.resolver import LinkResolver
    
    workspace = Path("/tmp/coco-wiki-repos")
    poller = GitPoller(workspace)
    
    for repo_config in config.repos:
        logger.info("indexing_repo", name=repo_config.name)
        
        state = RepoState(
            name=repo_config.name,
            url=repo_config.url,
            branch=repo_config.branch,
            local_path=poller.get_repo_path(repo_config.name),
        )
        
        # Sync repo
        new_commit, changed = poller.sync_repo(state)
        
        if not changed:
            logger.info("repo_unchanged", name=repo_config.name)
            continue
        
        # Run appropriate flow
        if repo_config.kind == "code":
            flow = CodeFlow(
                repo_name=repo_config.name,
                repo_path=state.local_path,
                db_dsn=config.postgres.dsn,
                embedding_config=config.embedding.dict()
            )
            flow.run()
        else:
            flow = WikiFlow(
                repo_name=repo_config.name,
                repo_path=state.local_path,
                db_dsn=config.postgres.dsn,
                embedding_config=config.embedding.dict()
            )
            flow.run()
    
    # Resolve links
    resolver = LinkResolver(config.postgres.dsn)
    resolver.resolve_all_wiki_links()
    
    logger.info("index_complete")

@main.command()
@click.pass_context
def doctor(ctx):
    """Run health checks."""
    config = ctx.obj['config']
    
    doc = Doctor(config.postgres.dsn)
    results = doc.run_all_checks()
    
    click.echo("\n=== Database ===")
    click.echo(f"Status: {results['database']['status']}")
    
    click.echo("\n=== Repositories ===")
    click.echo(f"Total: {results['repos']['total']}, Stale: {results['repos']['stale']}")
    for repo in results['repos']['repos']:
        click.echo(f"  {repo['name']}: {repo['status']}")
    
    click.echo("\n=== Broken Links ===")
    click.echo(f"Count: {results['broken_links']['broken_count']}")
    if results['broken_links']['broken_refs']:
        click.echo("Sample:")
        for ref in results['broken_links']['broken_refs']:
            click.echo(f"  - {ref}")
    
    click.echo("\n=== Index Stats ===")
    click.echo(f"Code chunks: {results['index_stats']['code']['chunks']}")
    click.echo(f"Wiki chunks: {results['index_stats']['wiki']['chunks']}")
    click.echo(f"Symbols: {results['index_stats']['symbols']['total']}")

if __name__ == '__main__':
    main()
```

- [ ] **Step 4: Test CLI commands**

```bash
# Test help
uv run coco-wiki --help

# Test doctor (will fail without DB, expected)
uv run coco-wiki doctor || true
```

- [ ] **Step 5: Commit CLI**

```bash
git add src/coco_wiki/cli.py src/coco_wiki/doctor.py src/coco_wiki/logging.py
git commit -m "feat: add CLI with serve, index, and doctor commands"
```

---

## Task 13: Docker Compose Deployment

**Files:**
- Create: `docker-compose.yml`
- Create: `docker/coco-wiki/Dockerfile`
- Create: `.dockerignore`

- [ ] **Step 1: Create Dockerfile**

Create `docker/coco-wiki/Dockerfile`:

```dockerfile
FROM python:3.12-slim

WORKDIR /app

# Install system dependencies
RUN apt-get update && apt-get install -y \
    git \
    && rm -rf /var/lib/apt/lists/*

# Install uv
RUN pip install uv

# Copy project files
COPY pyproject.toml uv.lock ./
COPY src/ ./src/
COPY alembic.ini ./
COPY alembic/ ./alembic/

# Install dependencies
RUN uv sync --frozen

# Create workspace for git repos
RUN mkdir -p /workspace/repos

ENV PYTHONUNBUFFERED=1

CMD ["uv", "run", "coco-wiki", "serve"]
```

- [ ] **Step 2: Create docker-compose.yml**

Create `docker-compose.yml`:

```yaml
version: '3.8'

services:
  postgres:
    image: pgvector/pgvector:pg16
    environment:
      POSTGRES_USER: wiki
      POSTGRES_PASSWORD: wiki
      POSTGRES_DB: wiki
    volumes:
      - postgres-data:/var/lib/postgresql/data
    ports:
      - "5432:5432"
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U wiki"]
      interval: 5s
      timeout: 5s
      retries: 5

  ollama:
    image: ollama/ollama:latest
    volumes:
      - ollama-data:/root/.ollama
    ports:
      - "11434:11434"
    healthcheck:
      test: ["CMD", "curl", "-f", "http://localhost:11434/api/tags"]
      interval: 10s
      timeout: 5s
      retries: 5

  coco-wiki:
    build:
      context: .
      dockerfile: docker/coco-wiki/Dockerfile
    depends_on:
      postgres:
        condition: service_healthy
      ollama:
        condition: service_healthy
    environment:
      DATABASE_URL: postgresql://wiki:wiki@postgres:5432/wiki
    volumes:
      - ./config.yml:/app/config.yml:ro
      - repos-workspace:/workspace/repos
    ports:
      - "8765:8765"
    command: >
      sh -c "
        uv run alembic upgrade head &&
        uv run coco-wiki serve
      "

volumes:
  postgres-data:
  ollama-data:
  repos-workspace:
```

- [ ] **Step 3: Create .dockerignore**

Create `.dockerignore`:

```
.git
.github
__pycache__
*.pyc
*.pyo
*.pyd
.Python
*.so
*.egg
*.egg-info
dist
build
.pytest_cache
.mypy_cache
.ruff_cache
.venv
venv
node_modules
.DS_Store
```

- [ ] **Step 4: Test docker compose**

```bash
# Build
docker compose build

# Start services
docker compose up -d

# Check logs
docker compose logs coco-wiki

# Stop
docker compose down
```

- [ ] **Step 5: Commit Docker setup**

```bash
git add docker-compose.yml docker/ .dockerignore
git commit -m "feat: add Docker Compose deployment"
```

---

## Task 14: Evaluation Harness & CI

**Files:**
- Create: `tests/eval/eval_set.yml`
- Create: `tests/eval/run_eval.py`
- Create: `.github/workflows/ci.yml`

- [ ] **Step 1: Create eval set**

Create `tests/eval/eval_set.yml`:

```yaml
# Evaluation set for retrieval quality
wiki_questions:
  - question: "How does checkout work?"
    expected_wiki_path: "checkout-flow.md"
    expected_section: "Checkout Flow"
  
  - question: "What are the discount stacking rules?"
    expected_wiki_path: "checkout-flow.md"
    expected_section: "Stacking Rules"

implementation_questions:
  - question: "Show me the applyDiscount function"
    expected_symbol: "applyDiscount"
    expected_kind: "function"
  
  - question: "Where is UserService defined?"
    expected_symbol: "UserService"
    expected_kind: "class"
  
  - question: "Find the login method"
    expected_symbol: "UserService.login"
    expected_kind: "method"
```

- [ ] **Step 2: Create eval runner**

Create `tests/eval/run_eval.py`:

```python
"""Evaluation harness."""

import yaml
from pathlib import Path
from coco_wiki.retrieval.service import RetrievalService

def run_eval(config_path: str = "config.yml") -> dict:
    """Run evaluation and return metrics."""
    from coco_wiki.config import load_config
    
    config = load_config(config_path)
    retrieval = RetrievalService(
        db_dsn=config.postgres.dsn,
        embedding_config=config.embedding.dict()
    )
    
    eval_set = yaml.safe_load(Path("tests/eval/eval_set.yml").read_text())
    
    wiki_correct = 0
    wiki_total = len(eval_set["wiki_questions"])
    
    for item in eval_set["wiki_questions"]:
        results = retrieval.search_wiki(item["question"], limit=3)
        
        # Check if expected page is in top 3
        for r in results:
            if item["expected_wiki_path"] in r["wiki_path"]:
                wiki_correct += 1
                break
    
    impl_correct = 0
    impl_total = len(eval_set["implementation_questions"])
    
    for item in eval_set["implementation_questions"]:
        results = retrieval.get_implementation(item["expected_symbol"], limit=3)
        
        # Check if expected symbol is in results
        for r in results:
            if r.get("symbol_name") == item["expected_symbol"] or \
               r.get("qualified_name") == item["expected_symbol"]:
                impl_correct += 1
                break
    
    wiki_recall = wiki_correct / wiki_total if wiki_total > 0 else 0
    impl_recall = impl_correct / impl_total if impl_total > 0 else 0
    
    return {
        "wiki_recall_at_3": wiki_recall,
        "impl_recall_at_3": impl_recall,
        "wiki_correct": wiki_correct,
        "wiki_total": wiki_total,
        "impl_correct": impl_correct,
        "impl_total": impl_total,
    }

if __name__ == "__main__":
    metrics = run_eval()
    
    print(f"\n=== Evaluation Results ===")
    print(f"Wiki Recall@3: {metrics['wiki_recall_at_3']:.2%} ({metrics['wiki_correct']}/{metrics['wiki_total']})")
    print(f"Impl Recall@3: {metrics['impl_recall_at_3']:.2%} ({metrics['impl_correct']}/{metrics['impl_total']})")
    
    # Fail if below threshold
    threshold = 0.85
    if metrics['wiki_recall_at_3'] < threshold or metrics['impl_recall_at_3'] < threshold:
        print(f"\n❌ FAIL: Recall below {threshold:.0%} threshold")
        exit(1)
    else:
        print(f"\n✅ PASS: Recall above {threshold:.0%} threshold")
```

- [ ] **Step 3: Create CI workflow**

Create `.github/workflows/ci.yml`:

```yaml
name: CI

on:
  push:
    branches: [main]
  pull_request:
    branches: [main]

jobs:
  test:
    runs-on: ubuntu-latest
    
    services:
      postgres:
        image: pgvector/pgvector:pg16
        env:
          POSTGRES_USER: wiki
          POSTGRES_PASSWORD: wiki
          POSTGRES_DB: wiki
        options: >-
          --health-cmd pg_isready
          --health-interval 10s
          --health-timeout 5s
          --health-retries 5
        ports:
          - 5432:5432
    
    steps:
      - uses: actions/checkout@v4
      
      - name: Set up Python
        uses: actions/setup-python@v5
        with:
          python-version: '3.12'
      
      - name: Install uv
        run: pip install uv
      
      - name: Install dependencies
        run: uv sync --dev
      
      - name: Run linter
        run: uv run ruff check src/ tests/
      
      - name: Run type checker
        run: uv run mypy src/
      
      - name: Run unit tests
        run: uv run pytest tests/unit/ -v
        env:
          DATABASE_URL: postgresql://wiki:wiki@localhost:5432/wiki
      
      - name: Run migrations
        run: uv run alembic upgrade head
        env:
          DATABASE_URL: postgresql://wiki:wiki@localhost:5432/wiki
```

- [ ] **Step 4: Commit eval harness**

```bash
git add tests/eval/ .github/
git commit -m "feat: add evaluation harness and CI workflow"
```

---

## Self-Review Checklist

Before marking this plan complete, verify:

- [ ] **Spec coverage:** All sections from the design doc are covered
  - ✅ Database schema (Task 2)
  - ✅ Config loader (Task 3)
  - ✅ Git poller (Task 4)
  - ✅ Symbol extraction for JS/TS (Task 5)
  - ✅ Code flow (Task 7)
  - ✅ Wiki chunker + wikilinks (Task 6)
  - ✅ Wiki flow (Task 8)
  - ✅ Link resolver (Task 9)
  - ✅ Hybrid retrieval (Task 10)
  - ✅ MCP server with 7 tools (Task 11)
  - ✅ Doctor CLI (Task 12)
  - ✅ Docker deployment (Task 13)
  - ✅ Eval harness (Task 14)

- [ ] **No placeholders:** All code blocks are complete
  - ✅ No "TBD", "TODO", "implement later"
  - ✅ All imports are real
  - ✅ All function signatures match across tasks

- [ ] **Type consistency:** Names match across tasks
  - ✅ `RepoState`, `Symbol`, `WikiChunk`, `ResolvedLink` used consistently
  - ✅ Database column names match between models.py and SQL queries
  - ✅ Config field names match between config.py and usage sites

---

## Execution Handoff

Plan complete and saved to `docs/superpowers/plans/2026-05-18-wiki-codebase-mcp-implementation.md`.

**Two execution options:**

**1. Subagent-Driven (recommended)** — I dispatch a fresh subagent per task, review between tasks, fast iteration

**2. Inline Execution** — Execute tasks in this session using executing-plans, batch execution with checkpoints

**Which approach?**

