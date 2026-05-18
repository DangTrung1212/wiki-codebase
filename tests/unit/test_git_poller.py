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
