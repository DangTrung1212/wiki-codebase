"""Configuration loading and validation."""

from pathlib import Path
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field
import yaml

class EmbeddingConfig(BaseModel):
    """Embedding model configuration."""
    model_config = ConfigDict(extra='forbid')

    provider: str = "ollama"
    model: str = "nomic-embed-text"
    base_url: str = "http://localhost:11434"
    # NOTE: schema uses hardcoded Vector(768) in models.py and the migration.
    # Changing this value alone will produce a config/schema mismatch — the
    # ORM column type and the HNSW index must be migrated together.
    # See docs/superpowers/specs/2026-05-18-wiki-codebase-mcp-design.md §4.
    dimensions: int = 768

class PostgresConfig(BaseModel):
    """Postgres connection configuration."""
    model_config = ConfigDict(extra='forbid')

    dsn: str = "postgresql://wiki:wiki@localhost:5432/wiki"

class MCPConfig(BaseModel):
    """MCP server configuration."""
    model_config = ConfigDict(extra='forbid')

    transport: Literal["stdio", "sse"] = "sse"
    port: int = 8765

class RepoConfig(BaseModel):
    """Repository configuration."""
    model_config = ConfigDict(extra='forbid')

    name: str
    kind: Literal["code", "wiki"]
    url: str
    branch: str = "main"

class Config(BaseModel):
    """Root configuration."""
    model_config = ConfigDict(extra='forbid')

    embedding: EmbeddingConfig = Field(default_factory=EmbeddingConfig)
    postgres: PostgresConfig = Field(default_factory=PostgresConfig)
    mcp: MCPConfig = Field(default_factory=MCPConfig)
    poll_interval_minutes: int = 15
    # Local directory where the GitPoller clones repositories. Resolved
    # relative to the current working directory when relative. Default
    # ``./repos`` so the value is portable across operating systems —
    # an absolute path like ``/tmp/coco-wiki-repos`` would be wrong on
    # Windows.
    workspace_dir: str = "./repos"
    repos: list[RepoConfig] = Field(default_factory=list)

def load_config(path: Path | str) -> Config:
    """Load and validate configuration from YAML file.

    Raises:
        FileNotFoundError: if `path` does not exist.
        ValueError: if the YAML content is not a mapping at the root.
        pydantic.ValidationError: if the config fails validation.
        yaml.YAMLError: if the YAML is malformed.
    """
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"Config file not found: {path}")

    with open(path, encoding="utf-8") as f:
        data = yaml.safe_load(f)

    if not isinstance(data, dict):
        raise ValueError(
            f"Config root must be a mapping, got {type(data).__name__}: {path}"
        )

    return Config(**data)
