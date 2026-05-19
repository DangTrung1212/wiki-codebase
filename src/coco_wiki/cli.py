"""Click-based CLI entry point.

Three commands:
- ``coco-wiki serve``: starts the MCP server (stdio or HTTP per config).
- ``coco-wiki index``: syncs every configured repo and runs the
  appropriate flow, then resolves wiki -> code links.
- ``coco-wiki doctor``: prints a health-check report (db, repos,
  broken links, index stats).

The ``--config`` option points at the YAML file (default ``config.yml``).
"""

from __future__ import annotations

import datetime
from pathlib import Path
from typing import Any

import click
import structlog
from sqlalchemy import text

from .config import Config, load_config
from .db import get_engine
from .doctor import Doctor
from .flows.code_flow import CodeFlow
from .flows.wiki_flow import WikiFlow
from .linker.resolver import LinkResolver
from .logging import setup_logging
from .mcp.server import create_mcp_server
from .poller.git import GitPoller, RepoState

logger = structlog.get_logger()


@click.group()
@click.option(
    "--config",
    "config_path",
    default="config.yml",
    type=click.Path(),
    help="Path to YAML config file.",
)
@click.option(
    "--log-level",
    default="INFO",
    type=click.Choice(["DEBUG", "INFO", "WARNING", "ERROR"], case_sensitive=False),
    help="Log level.",
)
@click.pass_context
def main(ctx: click.Context, config_path: str, log_level: str) -> None:
    """Coco-Wiki MCP Server CLI."""
    setup_logging(level=log_level)
    ctx.ensure_object(dict)
    ctx.obj["config"] = load_config(config_path)


@main.command()
@click.pass_context
def serve(ctx: click.Context) -> None:
    """Start the MCP server."""
    config: Config = ctx.obj["config"]
    server = create_mcp_server(
        db_dsn=config.postgres.dsn,
        embedding_config=config.embedding.model_dump(),
    )

    logger.info(
        "cli_serve_starting",
        transport=config.mcp.transport,
        port=config.mcp.port,
    )

    if config.mcp.transport == "stdio":
        server.run(transport="stdio")
    else:  # "sse" -> use HTTP transport (FastMCP 3 supersedes SSE with HTTP).
        server.run(transport="http", host="0.0.0.0", port=config.mcp.port)


@main.command()
@click.pass_context
def index(ctx: click.Context) -> None:
    """Sync every repo and run its indexing flow, then resolve wikilinks."""
    config: Config = ctx.obj["config"]
    workspace = Path(config.workspace_dir).expanduser().resolve()
    poller = GitPoller(workspace)

    logger.info(
        "cli_index_starting",
        repos=len(config.repos),
        workspace=str(workspace),
    )

    # Seed ``last_commit`` from the DB so ``sync_repo`` can detect
    # unchanged repos and let the ``CodeFlow``/``WikiFlow`` short-circuit
    # below actually fire. Without this, ``needs_clone`` is always True.
    existing = _load_repo_states(config.postgres.dsn)

    for repo_cfg in config.repos:
        local_path = poller.get_repo_path(repo_cfg.name)
        state = RepoState(
            name=repo_cfg.name,
            url=repo_cfg.url,
            branch=repo_cfg.branch,
            local_path=local_path,
            last_commit=existing.get(repo_cfg.name),
        )
        new_commit, changed = poller.sync_repo(state)

        if not changed:
            logger.info("cli_index_repo_unchanged", name=repo_cfg.name)
            # Still upsert so doctor's ``last_indexed_at`` advances even
            # when no chunks were re-written.
            _upsert_repo_state(
                config.postgres.dsn,
                repo_cfg.name,
                repo_cfg.url,
                repo_cfg.branch,
                repo_cfg.kind,
                new_commit,
            )
            continue

        if repo_cfg.kind == "code":
            CodeFlow(
                repo_name=repo_cfg.name,
                repo_path=local_path,
                db_dsn=config.postgres.dsn,
                embedding_config=config.embedding.model_dump(),
            ).run()
        else:
            WikiFlow(
                repo_name=repo_cfg.name,
                repo_path=local_path,
                db_dsn=config.postgres.dsn,
                embedding_config=config.embedding.model_dump(),
            ).run()

        _upsert_repo_state(
            config.postgres.dsn,
            repo_cfg.name,
            repo_cfg.url,
            repo_cfg.branch,
            repo_cfg.kind,
            new_commit,
        )

    # Resolve wikilinks once after every repo is up to date so the
    # link table sees both the latest wiki content and the latest code
    # symbols at the same point in time.
    LinkResolver(config.postgres.dsn).resolve_all_wiki_links()

    logger.info("cli_index_complete")


def _load_repo_states(dsn: str) -> dict[str, str | None]:
    """Read ``repos.last_indexed_commit`` for every recorded repo.

    Returns a name -> commit mapping. Missing entries (new repos) won't
    appear, so callers should use ``.get()``.
    """
    engine = get_engine(dsn)
    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT name, last_indexed_commit FROM repos")
        ).fetchall()
    return {r._mapping["name"]: r._mapping["last_indexed_commit"] for r in rows}


def _upsert_repo_state(
    dsn: str,
    name: str,
    url: str,
    branch: str,
    kind: str,
    last_indexed_commit: str,
) -> None:
    """Insert or update a row in the ``repos`` table after a sync."""
    engine = get_engine(dsn)
    now = datetime.datetime.now(datetime.timezone.utc)
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO repos (
                    name, url, default_branch, kind,
                    last_indexed_commit, last_indexed_at
                ) VALUES (
                    :name, :url, :branch, :kind,
                    :commit, :indexed_at
                )
                ON CONFLICT (name) DO UPDATE SET
                    url = EXCLUDED.url,
                    default_branch = EXCLUDED.default_branch,
                    kind = EXCLUDED.kind,
                    last_indexed_commit = EXCLUDED.last_indexed_commit,
                    last_indexed_at = EXCLUDED.last_indexed_at
                """
            ),
            {
                "name": name,
                "url": url,
                "branch": branch,
                "kind": kind,
                "commit": last_indexed_commit,
                "indexed_at": now,
            },
        )


@main.command()
@click.pass_context
def doctor(ctx: click.Context) -> None:
    """Print a health-check report (db, repos, broken links, index stats)."""
    config: Config = ctx.obj["config"]
    results = Doctor(config.postgres.dsn).run_all_checks()
    _render_doctor_report(results)


def _render_doctor_report(results: dict[str, Any]) -> None:
    """Render the doctor report to stdout via ``click.echo``."""
    click.echo("=== Database ===")
    click.echo(f"Status: {results['database']['status']}")
    if results["database"].get("error"):
        click.echo(f"Error: {results['database']['error']}")

    click.echo("")
    click.echo("=== Repositories ===")
    repos = results["repos"]
    click.echo(f"Total: {repos['total']}, Stale: {repos['stale']}")
    for repo in repos["repos"]:
        click.echo(f"  {repo['name']}: {repo['status']}")

    click.echo("")
    click.echo("=== Broken Links ===")
    click.echo(f"Count: {results['broken_links']['broken_count']}")
    if results["broken_links"]["broken_refs"]:
        click.echo("Sample:")
        for ref in results["broken_links"]["broken_refs"]:
            click.echo(f"  - {ref}")

    click.echo("")
    click.echo("=== Index Stats ===")
    click.echo(f"Code chunks: {results['index_stats']['code']['chunks']}")
    click.echo(f"Wiki chunks: {results['index_stats']['wiki']['chunks']}")
    click.echo(f"Symbols: {results['index_stats']['symbols']['total']}")


if __name__ == "__main__":
    main()
