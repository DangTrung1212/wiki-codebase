"""Test CLI command parsing and structure."""

from __future__ import annotations

from pathlib import Path

import pytest
from click.testing import CliRunner

from coco_wiki.cli import main


@pytest.fixture
def example_config(tmp_path: Path) -> Path:
    config = tmp_path / "config.yml"
    config.write_text(
        """
embedding:
  provider: ollama
  model: nomic-embed-text
postgres:
  dsn: postgresql://test:test@localhost:5432/test
mcp:
  transport: stdio
  port: 8765
poll_interval_minutes: 15
workspace_dir: ./repos
repos:
  - name: app
    kind: code
    url: git@github.com:org/app.git
    branch: main
"""
    )
    return config


def test_main_help() -> None:
    runner = CliRunner()
    result = runner.invoke(main, ["--help"])
    assert result.exit_code == 0
    assert "serve" in result.output
    assert "index" in result.output
    assert "doctor" in result.output


def test_main_subcommands_listed() -> None:
    runner = CliRunner()
    result = runner.invoke(main, ["--help"])
    for cmd in ("serve", "index", "doctor"):
        assert cmd in result.output


def test_main_loads_config(example_config: Path) -> None:
    """Without a subcommand, click prints help and exits zero."""
    runner = CliRunner()
    result = runner.invoke(main, ["--config", str(example_config), "--help"])
    assert result.exit_code == 0


def test_main_log_level_choice(example_config: Path) -> None:
    runner = CliRunner()
    result = runner.invoke(
        main, ["--config", str(example_config), "--log-level", "DEBUG", "--help"]
    )
    assert result.exit_code == 0


def test_load_repo_states_helper_exists() -> None:
    """Helper is importable so the index command can seed RepoState."""
    from coco_wiki.cli import _load_repo_states

    assert callable(_load_repo_states)
