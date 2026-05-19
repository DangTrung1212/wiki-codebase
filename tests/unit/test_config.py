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


def test_load_config_missing_file(tmp_path: Path):
    """Missing config file raises FileNotFoundError."""
    with pytest.raises(FileNotFoundError):
        load_config(tmp_path / "does_not_exist.yml")


def test_load_config_empty_file(tmp_path: Path):
    """Empty config file raises ValueError, not TypeError."""
    config_file = tmp_path / "config.yml"
    config_file.write_text("")
    with pytest.raises(ValueError):
        load_config(config_file)


def test_load_config_rejects_unknown_keys(tmp_path: Path):
    """Unknown top-level keys are rejected."""
    from pydantic import ValidationError
    config_file = tmp_path / "config.yml"
    config_file.write_text("embeddings:\n  provider: ollama\n")  # note: 'embeddings' not 'embedding'
    with pytest.raises(ValidationError):
        load_config(config_file)


def test_load_config_applies_defaults_for_omitted_sections(tmp_path: Path):
    """Sections not in YAML get their defaults."""
    config_file = tmp_path / "config.yml"
    config_file.write_text("repos: []\n")
    config = load_config(config_file)
    assert config.embedding.provider == "ollama"
    assert config.mcp.port == 8765
    assert config.mcp.transport == "sse"
    assert config.poll_interval_minutes == 15


def test_load_config_workspace_dir(tmp_path: Path):
    """workspace_dir defaults to './repos' and is overridable."""
    cfg_default = tmp_path / "default.yml"
    cfg_default.write_text(
        """
postgres:
  dsn: postgresql://test:test@localhost:5432/test
"""
    )
    config = load_config(cfg_default)
    assert config.workspace_dir == "./repos"  # default

    cfg_custom = tmp_path / "custom.yml"
    cfg_custom.write_text(
        """
postgres:
  dsn: postgresql://test:test@localhost:5432/test
workspace_dir: /var/lib/coco-wiki/repos
"""
    )
    config = load_config(cfg_custom)
    assert config.workspace_dir == "/var/lib/coco-wiki/repos"
