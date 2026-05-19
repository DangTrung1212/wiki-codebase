"""Health checks and diagnostics for the coco-wiki index.

Exposes a :class:`Doctor` with one method per check plus a top-level
:meth:`Doctor.run_all_checks` that aggregates them. The CLI's ``doctor``
command renders the result as plain text.

Checks:
- ``check_database()``: connection ok, pgvector extension installed.
- ``check_repos()``: per-repo last-indexed-at + staleness flag (>60min).
- ``check_broken_links()``: count of unresolved wiki -> code links plus
  a sample of up to 10 distinct ``raw_ref`` values.
- ``check_index_stats()``: row counts for code_chunks, wiki_chunks,
  symbols (plus distinct repos / files / pages / unique symbol names).
"""

from __future__ import annotations

from typing import Any

import structlog
from sqlalchemy import text

from .db import get_engine

logger = structlog.get_logger()


# 60 minutes is the staleness threshold matching the default
# ``poll_interval_minutes`` in :mod:`coco_wiki.config`.
STALENESS_MINUTES = 60


class Doctor:
    """Health checks and diagnostics."""

    def __init__(self, db_dsn: str) -> None:
        """Build a doctor wired to the given Postgres DSN.

        SQLAlchemy's engine is lazy: no connection is opened until a
        method that actually runs SQL is called.
        """
        self.engine = get_engine(db_dsn)

    def check_database(self) -> dict[str, Any]:
        """Verify the database is reachable and pgvector is enabled."""
        try:
            with self.engine.connect() as conn:
                conn.execute(text("SELECT 1"))
                pgvector_enabled = conn.execute(
                    text(
                        "SELECT EXISTS("
                        "SELECT 1 FROM pg_extension WHERE extname = 'vector'"
                        ")"
                    )
                ).scalar()
                return {
                    "status": "ok" if pgvector_enabled else "missing_pgvector",
                    "pgvector_enabled": bool(pgvector_enabled),
                }
        except Exception as exc:  # broad: doctor reports anything that breaks
            logger.warning("doctor_check_database_failed", error=str(exc))
            return {"status": "error", "error": str(exc)}

    def check_repos(self) -> dict[str, Any]:
        """Per-repo last-indexed timestamps + staleness flag."""
        with self.engine.connect() as conn:
            rows = conn.execute(
                text(
                    """
                    SELECT name,
                           last_indexed_at,
                           EXTRACT(EPOCH FROM (NOW() - last_indexed_at))/60
                                AS minutes_ago
                    FROM repos
                    ORDER BY last_indexed_at DESC NULLS LAST, name ASC
                    """
                )
            ).fetchall()

        repos: list[dict[str, Any]] = []
        stale_count = 0
        for row in rows:
            name = row._mapping["name"]
            last_indexed_at = row._mapping["last_indexed_at"]
            minutes_ago = row._mapping["minutes_ago"]
            if last_indexed_at is None:
                status = "never_indexed"
            elif minutes_ago is not None and minutes_ago > STALENESS_MINUTES:
                status = "stale"
                stale_count += 1
            else:
                status = "fresh"
            repos.append({
                "name": name,
                "last_indexed_at": (
                    last_indexed_at.isoformat()
                    if last_indexed_at is not None
                    else None
                ),
                "minutes_ago": int(minutes_ago) if minutes_ago is not None else None,
                "status": status,
            })

        return {"total": len(repos), "stale": stale_count, "repos": repos}

    def check_broken_links(self) -> dict[str, Any]:
        """Count unresolved wiki -> code links and sample some refs."""
        with self.engine.connect() as conn:
            count_row = conn.execute(
                text(
                    """
                    SELECT COUNT(*) AS broken_count
                    FROM links
                    WHERE is_resolved = false
                    """
                )
            ).fetchone()
            broken_count = count_row._mapping["broken_count"] if count_row else 0

            sample_rows = conn.execute(
                text(
                    """
                    SELECT DISTINCT raw_ref
                    FROM links
                    WHERE is_resolved = false
                    ORDER BY raw_ref ASC
                    LIMIT :limit
                    """
                ),
                {"limit": 10},
            ).fetchall()
            sample = [r._mapping["raw_ref"] for r in sample_rows]

        return {"broken_count": int(broken_count), "broken_refs": sample}

    def check_index_stats(self) -> dict[str, Any]:
        """High-level row counts across the indexed tables."""
        with self.engine.connect() as conn:
            code_row = conn.execute(
                text(
                    """
                    SELECT COUNT(*) AS chunks,
                           COUNT(DISTINCT repo) AS repos,
                           COUNT(DISTINCT file_path) AS files
                    FROM code_chunks
                    """
                )
            ).fetchone()
            # COUNT(*) without GROUP BY always returns exactly one row.
            assert code_row is not None
            code = code_row._mapping
            wiki_row = conn.execute(
                text(
                    """
                    SELECT COUNT(*) AS chunks,
                           COUNT(DISTINCT wiki_path) AS pages
                    FROM wiki_chunks
                    """
                )
            ).fetchone()
            assert wiki_row is not None
            wiki = wiki_row._mapping
            sym_row = conn.execute(
                text(
                    """
                    SELECT COUNT(*) AS total,
                           COUNT(DISTINCT name) AS unique_names
                    FROM symbols
                    """
                )
            ).fetchone()
            assert sym_row is not None
            sym = sym_row._mapping

        return {
            "code": {
                "chunks": int(code["chunks"]),
                "repos": int(code["repos"]),
                "files": int(code["files"]),
            },
            "wiki": {
                "chunks": int(wiki["chunks"]),
                "pages": int(wiki["pages"]),
            },
            "symbols": {
                "total": int(sym["total"]),
                "unique_names": int(sym["unique_names"]),
            },
        }

    def run_all_checks(self) -> dict[str, Any]:
        """Run every check and return a single report dict."""
        logger.info("doctor_running_checks")
        return {
            "database": self.check_database(),
            "repos": self.check_repos(),
            "broken_links": self.check_broken_links(),
            "index_stats": self.check_index_stats(),
        }
