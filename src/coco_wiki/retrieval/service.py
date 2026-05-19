"""Hybrid retrieval service.

Wires the SQL builders in :mod:`coco_wiki.retrieval.sql` to a real
SQLAlchemy engine and an embedding provider, so the MCP server can
ask questions like "search the wiki for X" or "give me the
implementation of UserService.login".

# Public surface

:class:`RetrievalService` exposes three methods:

- :meth:`RetrievalService.search_wiki` — hybrid search across
  ``wiki_chunks`` (vector + BM25, fused with RRF).
- :meth:`RetrievalService.search_code` — hybrid search across
  ``code_chunks`` (vector + BM25 + symbol-name, fused with RRF and a
  symbol-bonus multiplier).
- :meth:`RetrievalService.get_implementation` — deterministic ladder
  for "find the source for this reference": exact symbol match → file
  path suffix match → fall back to :meth:`search_code`.

# Path B deviation from the plan

The original plan referenced ``cocoindex.embedding.embed_texts``, which
does not exist in ``cocoindex==1.0.5``. Same situation as
:mod:`coco_wiki.flows.code_flow` and :mod:`coco_wiki.flows.wiki_flow`:
we route through :func:`coco_wiki.flows.embedding.embed_text`, which
talks to Ollama directly. A future cocoindex version may bring this
back; until then the helper is the source of truth.

# Connection model

Each public method opens a single ``with self.engine.connect() as conn``
block and runs all of its SQL through that connection. No nested
transactions; reads do not need ``engine.begin()``. The engine itself
is held on the instance and reused.

# Return shapes

Each method returns a list of plain ``dict`` rows. Internal columns
that callers shouldn't depend on (``content_hash``, raw ``embedding``,
``content_tsv``) are filtered out before return; ``id`` and ``score``
are kept so callers can deduplicate or sort.
"""

from __future__ import annotations

from typing import Any

import structlog
from sqlalchemy import text

from ..db import get_engine
from ..flows.embedding import embed_text
from ..linker.resolver import _escape_like
from .sql import (
    _vector_literal,
    build_code_search_query,
    build_wiki_search_query,
)

logger = structlog.get_logger()


class RetrievalService:
    """Hybrid retrieval over wiki and code chunks.

    Constructed once per MCP server lifetime. Reuses a single
    SQLAlchemy engine for all queries.
    """

    def __init__(self, db_dsn: str, embedding_config: dict[str, Any]) -> None:
        """Build the service against a Postgres DSN and embedding config.

        Args:
            db_dsn: Postgres DSN (any form accepted by
                :func:`coco_wiki.db.get_engine`).
            embedding_config: Provider settings forwarded verbatim to
                :func:`coco_wiki.flows.embedding.embed_text`.
        """
        self.engine = get_engine(db_dsn)
        self.embedding_config = embedding_config

    # ---- helpers ----------------------------------------------------------

    def _embed_query(self, query_text: str) -> list[float]:
        """Embed a query string using the configured provider.

        Routed through the shared helper so monkeypatching ``httpx`` in
        tests is consistent with the indexing flows.
        """
        return embed_text(query_text, self.embedding_config)

    @staticmethod
    def _wiki_row_to_dict(row: Any) -> dict[str, Any]:
        """Project a wiki search result row to the public return shape."""
        m = row._mapping
        return {
            "id": m["id"],
            "repo": m["repo"],
            "wiki_path": m["wiki_path"],
            "title": m["title"],
            "section": m["section"],
            "heading_path": list(m["heading_path"]) if m["heading_path"] else [],
            "start_line": m["start_line"],
            "end_line": m["end_line"],
            "content": m["content"],
            "score": float(m["score"]) if m["score"] is not None else 0.0,
        }

    @staticmethod
    def _code_row_to_dict(row: Any) -> dict[str, Any]:
        """Project a code search result row to the public return shape."""
        m = row._mapping
        return {
            "id": m["id"],
            "repo": m["repo"],
            "file_path": m["file_path"],
            "language": m["language"],
            "start_line": m["start_line"],
            "end_line": m["end_line"],
            "symbol_name": m["symbol_name"],
            "content": m["content"],
            "score": float(m["score"]) if m["score"] is not None else 0.0,
        }

    # ---- public API -------------------------------------------------------

    def search_wiki(
        self,
        query: str,
        limit: int = 5,
        repo: str | None = None,
    ) -> list[dict[str, Any]]:
        """Hybrid search over ``wiki_chunks``.

        Embeds the query, runs the wiki-search SQL builder, and
        returns rows ordered by RRF score (highest first).
        """
        embedding = self._embed_query(query)
        sql_text, params = build_wiki_search_query(limit=limit, repo=repo)
        params["embedding"] = _vector_literal(embedding)
        params["query_text"] = query

        with self.engine.connect() as conn:
            rows = conn.execute(text(sql_text), params).fetchall()

        results = [self._wiki_row_to_dict(r) for r in rows]
        logger.info(
            "retrieval_search_wiki",
            query=query,
            limit=limit,
            repo=repo,
            result_count=len(results),
        )
        return results

    def search_code(
        self,
        query: str,
        limit: int = 5,
        repos: list[str] | None = None,
        languages: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Hybrid search over ``code_chunks`` (with symbol-name fusion).

        Builds the symbol ILIKE pattern Python-side using
        :func:`_escape_like` so user input cannot leak LIKE wildcards
        into the SQL pattern; the pattern is passed in as a bind param.
        """
        embedding = self._embed_query(query)
        sql_text, params = build_code_search_query(
            limit=limit, repos=repos, languages=languages
        )
        params["embedding"] = _vector_literal(embedding)
        params["query_text"] = query
        params["symbol_pattern"] = f"%{_escape_like(query)}%"

        with self.engine.connect() as conn:
            rows = conn.execute(text(sql_text), params).fetchall()

        results = [self._code_row_to_dict(r) for r in rows]
        logger.info(
            "retrieval_search_code",
            query=query,
            limit=limit,
            repos=repos,
            languages=languages,
            result_count=len(results),
        )
        return results

    def get_implementation(
        self,
        ref: str,
        limit: int = 3,
    ) -> list[dict[str, Any]]:
        """Deterministic implementation lookup.

        Three-step ladder, stopping at the first step that produces
        results:

        1. **Exact symbol match.** Try ``symbols.qualified_name = :ref``
           first, then ``symbols.name = :ref`` (ordered by
           ``is_exported DESC`` so exported symbols win when names
           collide). Joined to ``code_chunks`` on ``(repo, file_path)``
           plus the same line-range overlap predicate used by the
           code-search ``sym`` CTE, so the returned chunk is the one
           that actually contains the symbol.

        2. **File path suffix match.** ``code_chunks.file_path LIKE
           :pattern ESCAPE '\\'`` with the same anchoring rules as
           :meth:`coco_wiki.linker.resolver.LinkResolver.resolve_path`
           (slash → anchor at separator, bare filename → unanchored).
           Ordered by ``start_line`` so a file's top chunks come first.

        3. **Search fallback.** Delegate to :meth:`search_code` with
           the raw ``ref`` as the query.

        The ladder is deterministic in the sense that step 1's result
        is preferred over step 2's even if step 2 would have been more
        relevant — this is the contract callers rely on for
        "navigate to definition" semantics.

        Returns a list of dicts with the unified shape::

            {id, repo, file_path, language, start_line, end_line, content,
             symbol_name, score, ...}

        Step 1 (symbol match) additionally populates ``qualified_name``
        and ``kind``. Step 2 (path match) does not populate
        ``qualified_name`` / ``kind``. ``score`` is ``None`` for the
        deterministic steps (1 and 2) and a positive RRF score when the
        fallback to ``search_code`` is used.

        Note: ``ref`` is matched across all repos. To disambiguate when
        the same symbol name appears in multiple repos, prefix with
        ``repo:NAME/`` (e.g., ``repo:app/UserService``) — though the
        current implementation does not yet parse this prefix; pass a
        path-like ref or query :mod:`coco_wiki.linker.resolver` if
        needed. v1 limitation.
        """
        # Step 1: exact symbol match.
        symbol_sql = text(
            r"""
            SELECT s.id AS symbol_id,
                   s.name,
                   s.qualified_name,
                   s.kind,
                   s.is_exported,
                   c.id AS chunk_id,
                   c.repo,
                   c.file_path,
                   c.language,
                   c.start_line,
                   c.end_line,
                   c.content
            FROM symbols s
            JOIN code_chunks c
              ON c.repo = s.repo
             AND c.file_path = s.file_path
             AND (
                   s.start_line BETWEEN c.start_line AND c.end_line
                OR s.end_line BETWEEN c.start_line AND c.end_line
                OR (s.start_line <= c.start_line AND s.end_line >= c.end_line)
             )
            WHERE s.qualified_name = :ref OR s.name = :ref
            ORDER BY (s.qualified_name = :ref) DESC,
                     s.is_exported DESC,
                     c.start_line ASC
            LIMIT :limit
            """
        )

        with self.engine.connect() as conn:
            rows = conn.execute(
                symbol_sql, {"ref": ref, "limit": limit}
            ).fetchall()

            if rows:
                results = [
                    {
                        "id": r._mapping["chunk_id"],
                        "repo": r._mapping["repo"],
                        "file_path": r._mapping["file_path"],
                        "language": r._mapping["language"],
                        "start_line": r._mapping["start_line"],
                        "end_line": r._mapping["end_line"],
                        "content": r._mapping["content"],
                        "symbol_name": r._mapping["name"],
                        "qualified_name": r._mapping["qualified_name"],
                        "kind": r._mapping["kind"],
                        "score": None,
                    }
                    for r in rows
                ]
                logger.info(
                    "retrieval_get_implementation",
                    ref=ref,
                    limit=limit,
                    step="symbol",
                    result_count=len(results),
                )
                return results

            # Step 2: file path suffix match.
            path = ref[1:] if ref.startswith("/") else ref
            escaped = _escape_like(path)
            pattern = f"%/{escaped}" if "/" in path else f"%{escaped}"

            path_sql = text(
                r"""
                SELECT id, repo, file_path, language,
                       start_line, end_line, symbol_name, content
                FROM code_chunks
                WHERE file_path LIKE :pattern ESCAPE '\'
                ORDER BY repo, file_path, start_line ASC
                LIMIT :limit
                """
            )
            rows = conn.execute(
                path_sql, {"pattern": pattern, "limit": limit}
            ).fetchall()

            if rows:
                results = [
                    {
                        "id": r._mapping["id"],
                        "repo": r._mapping["repo"],
                        "file_path": r._mapping["file_path"],
                        "language": r._mapping["language"],
                        "start_line": r._mapping["start_line"],
                        "end_line": r._mapping["end_line"],
                        "content": r._mapping["content"],
                        "symbol_name": r._mapping["symbol_name"],
                        "score": None,
                    }
                    for r in rows
                ]
                logger.info(
                    "retrieval_get_implementation",
                    ref=ref,
                    limit=limit,
                    step="path",
                    result_count=len(results),
                )
                return results

        # Step 3: fall back to hybrid code search.
        results = self.search_code(ref, limit=limit)
        logger.info(
            "retrieval_get_implementation",
            ref=ref,
            limit=limit,
            step="fallback",
            result_count=len(results),
        )
        return results
