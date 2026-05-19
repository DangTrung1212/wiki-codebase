"""Git repository poller."""

import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
import structlog

logger = structlog.get_logger()

@dataclass
class RepoState:
    """State of a git repository."""
    name: str
    url: str
    branch: str
    local_path: Path
    last_commit: str | None = None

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
        """Clone a repository and return initial commit hash.

        If `state.local_path` already exists and contains a `.git` directory,
        treat it as a previously-cloned repo and return its current commit
        rather than re-cloning. If it exists but is not a git repo (e.g., a
        previous clone was interrupted), remove it and clone fresh.
        """
        if state.local_path.exists():
            if (state.local_path / ".git").is_dir():
                logger.info("clone_repo_already_cloned", name=state.name,
                           path=str(state.local_path))
                return self.get_current_commit(state.local_path)

            logger.warning("clone_repo_removing_stale_path", name=state.name,
                          path=str(state.local_path))
            shutil.rmtree(state.local_path)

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

        Not safe for concurrent calls on the same repo path; the workspace
        directory is owned exclusively by the poller.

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
                           old=old_commit[:7] if old_commit else "(none)",
                           new=new_commit[:7])
            
            return (new_commit, changed)
            
        except subprocess.CalledProcessError as e:
            logger.error(
                "git_operation_failed",
                name=state.name,
                cmd=e.cmd,
                returncode=e.returncode,
                stderr=(e.stderr or "").strip(),
                stdout=(e.stdout or "").strip(),
            )
            raise
