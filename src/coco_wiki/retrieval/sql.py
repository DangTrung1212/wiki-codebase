"""Hybrid retrieval SQL builders.

Pure-Python builders that return ``(sql_text, params)`` tuples for the
two retrieval shapes the MCP server needs:

- :func:`build_wiki_search_query` — vector + BM25 fusion over
  ``wiki_chunks``.
- :func:`build_code_search_query` — vector + BM25 + symbol-name
  fusion over ``code_chunks`` (joined with ``symbols`` for the
  symbol-name leg).

# Why builders, not raw strings inside the service

Keeping the SQL behind two pure functions lets us unit-test the
*shape* of every query (bind params used everywhere, English
``tsquery`` config matching the column, NULL-safe optional filters)
without standing up a Postgres instance. The service module wires
these into ``Engine.connect()``; if either layer regresses, the test
that catches it is small and targeted.

# Score fusion: Reciprocal Rank Fusion (RRF)

The standard RRF score is ``1 / (k + rank)``. We fix ``k = 60`` (see
:data:`RRF_K`) to match the design doc's reference SQL and the
``pgvector-python`` hybrid search example. Each leg (vector, BM25,
optionally symbol-name) contributes independently; we sum.

For code search, the symbol-name leg gets a configurable bonus
multiplier (default 2.0). Direct symbol-name hits are usually exactly
what the user wanted — boosting them avoids burying them under near-
miss vector neighbours.

# SQL safety

Every value, including filter scalars, list filters, the embedding
vector, and even the RRF constant ``k``, is passed as a SQLAlchemy
bind parameter. There is no f-string interpolation of values into SQL
anywhere in this module; the only Python-side string formatting that
touches user input is the pgvector vector literal in
:func:`_vector_literal` (which never reaches the SQL string — it is
the *bind value* of the ``:embedding`` param).

# NULL-safe optional filters

Each builder accepts ``None`` for optional filters. Inside the SQL we
use ``(:p::text IS NULL OR col = :p)`` (and ``::text[]`` for arrays),
mirroring the pattern established in
:mod:`coco_wiki.linker.resolver` so psycopg can infer the bind type
even when the value is NULL.

# LIKE-escape helper

The retrieval service builds the symbol-search ILIKE pattern on the
Python side (using :func:`coco_wiki.linker.resolver._escape_like`) and
binds the pre-escaped value as ``:symbol_pattern``. This module never
calls ``_escape_like`` itself; it just emits ``ILIKE :symbol_pattern
ESCAPE '\\'`` and lets the service supply the value, which keeps SQL
generation pure and matches the LIKE semantics used by the linker.
"""

from __future__ import annotations

from typing import Any

# RRF constant from the standard formula. The 60 here matches the design
# doc's reference SQL and the pgvector-python hybrid_search example.
RRF_K: int = 60

# Per-CTE candidate pool size. Wider than ``limit`` so the fusion has
# something to pick from when only one signal hits.
CANDIDATE_POOL_SIZE: int = 50

# Default RRF bonus multiplier for the symbol-name leg of code search.
DEFAULT_SYMBOL_BONUS: float = 2.0


def _vector_literal(values: list[float]) -> str:
    """Format a Python list as a pgvector literal string.

    pgvector accepts ``"[0.1,0.2,0.3]"``-shaped strings via implicit
    cast to ``vector``. Generating the literal Python-side and binding
    it as a string avoids relying on the engine having pgvector's
    Python adapter registered, while still keeping the value out of
    the SQL string itself.
    """
    return "[" + ",".join(f"{v:.6f}" for v in values) + "]"


def build_wiki_search_query(
    *,
    limit: int = 5,
    repo: str | None = None,
) -> tuple[str, dict[str, Any]]:
    """Build a hybrid wiki search query (vector + BM25) with bind params.

    The caller (``RetrievalService``) must merge the actual
    ``embedding`` (a pgvector literal string from
    :func:`_vector_literal`) and ``query_text`` into the returned
    params dict before executing.

    Args:
        limit: Maximum number of fused rows to return.
        repo: Optional repo filter. When ``None`` the predicate
            evaluates to TRUE via the NULL-safe pattern.

    Returns:
        A ``(sql, params)`` tuple. Required params after the caller
        merges in their values: ``embedding`` (pgvector literal str),
        ``query_text`` (str), ``limit`` (int), ``repo`` (str | None),
        ``pool`` (int), ``rrf_k`` (int).
    """
    sql = """
        WITH vec AS (
            SELECT id,
                   ROW_NUMBER() OVER (
                       ORDER BY embedding <=> CAST(:embedding AS vector)
                   ) AS rn
            FROM wiki_chunks
            WHERE (:repo::text IS NULL OR repo = :repo)
            ORDER BY embedding <=> CAST(:embedding AS vector)
            LIMIT :pool
        ),
        bm25 AS (
            SELECT id,
                   ROW_NUMBER() OVER (
                       ORDER BY ts_rank_cd(
                           content_tsv,
                           plainto_tsquery('english', :query_text)
                       ) DESC
                   ) AS rn
            FROM wiki_chunks
            WHERE content_tsv @@ plainto_tsquery('english', :query_text)
              AND (:repo::text IS NULL OR repo = :repo)
            LIMIT :pool
        )
        SELECT t.id,
               t.repo,
               t.wiki_path,
               t.title,
               t.section,
               t.heading_path,
               t.start_line,
               t.end_line,
               t.content,
               COALESCE(1.0 / (:rrf_k + vec.rn), 0.0)
             + COALESCE(1.0 / (:rrf_k + bm25.rn), 0.0) AS score
        FROM wiki_chunks t
        LEFT JOIN vec ON vec.id = t.id
        LEFT JOIN bm25 ON bm25.id = t.id
        WHERE vec.id IS NOT NULL OR bm25.id IS NOT NULL
        ORDER BY score DESC
        LIMIT :limit
    """
    params: dict[str, Any] = {
        # Caller fills these in; reserved here so the service has a
        # complete param dict to update.
        "embedding": None,
        "query_text": None,
        "repo": repo,
        "limit": limit,
        "pool": CANDIDATE_POOL_SIZE,
        "rrf_k": RRF_K,
    }
    return sql, params


def build_code_search_query(
    *,
    limit: int = 5,
    repos: list[str] | None = None,
    languages: list[str] | None = None,
    symbol_bonus: float = DEFAULT_SYMBOL_BONUS,
) -> tuple[str, dict[str, Any]]:
    """Build a hybrid code search query with three fused legs.

    Three CTEs feed RRF: ``vec`` (cosine distance), ``bm25``
    (``ts_rank_cd`` on the English ``tsvector``), and ``sym``
    (symbol-name ILIKE on ``symbols``, joined to ``code_chunks`` by
    line-range overlap). Symbol matches receive ``symbol_bonus`` /
    (rrf_k + rn) instead of the plain RRF score, because direct
    symbol-name hits are usually exactly what the caller wanted.

    The line-range overlap predicate
    (``s.start_line BETWEEN c.start_line AND c.end_line OR ...``) is
    intentionally generous: a symbol whose lines fall within the
    chunk OR whose lines wrap the chunk both count. This narrows
    symbol-rank credit to chunks that actually contain the symbol,
    rather than every chunk in the same file.

    The ``sym`` CTE collapses multiple symbol matches per chunk to a
    single row (``GROUP BY c.id``) before numbering, so the final
    LEFT JOIN against the chunk table is one-to-one.

    Args:
        limit: Maximum number of fused rows to return.
        repos: Optional list of repo names to restrict to. ``None``
            means no filter.
        languages: Optional list of language tags (matching
            ``code_chunks.language``).
        symbol_bonus: Multiplier applied to the symbol-name leg's RRF
            contribution.

    Returns:
        A ``(sql, params)`` tuple. Required params after caller merges
        in values: ``embedding`` (pgvector literal str), ``query_text``
        (str), ``symbol_pattern`` (str — built with
        :func:`_escape_like` plus surrounding ``%`` wildcards),
        ``limit`` (int), ``pool`` (int), ``rrf_k`` (int),
        ``symbol_bonus`` (float), ``repos`` (list[str] | None),
        ``languages`` (list[str] | None).
    """
    sql = r"""
        WITH vec AS (
            SELECT id,
                   ROW_NUMBER() OVER (
                       ORDER BY embedding <=> CAST(:embedding AS vector)
                   ) AS rn
            FROM code_chunks
            WHERE (:repos::text[] IS NULL OR repo = ANY(:repos))
              AND (:languages::text[] IS NULL OR language = ANY(:languages))
            ORDER BY embedding <=> CAST(:embedding AS vector)
            LIMIT :pool
        ),
        bm25 AS (
            SELECT id,
                   ROW_NUMBER() OVER (
                       ORDER BY ts_rank_cd(
                           content_tsv,
                           plainto_tsquery('english', :query_text)
                       ) DESC
                   ) AS rn
            FROM code_chunks
            WHERE content_tsv @@ plainto_tsquery('english', :query_text)
              AND (:repos::text[] IS NULL OR repo = ANY(:repos))
              AND (:languages::text[] IS NULL OR language = ANY(:languages))
            LIMIT :pool
        ),
        sym AS (
            SELECT id,
                   ROW_NUMBER() OVER (ORDER BY rank ASC, id ASC) AS rn
            FROM (
                SELECT c.id,
                       MIN(CASE WHEN s.is_exported THEN 0 ELSE 1 END) AS rank
                FROM code_chunks c
                JOIN symbols s
                  ON s.repo = c.repo
                 AND s.file_path = c.file_path
                 AND (
                       s.start_line BETWEEN c.start_line AND c.end_line
                    OR s.end_line BETWEEN c.start_line AND c.end_line
                    OR (s.start_line <= c.start_line AND s.end_line >= c.end_line)
                 )
                WHERE (s.name ILIKE :symbol_pattern ESCAPE '\'
                       OR s.qualified_name ILIKE :symbol_pattern ESCAPE '\')
                  AND (:repos::text[] IS NULL OR c.repo = ANY(:repos))
                  AND (:languages::text[] IS NULL OR c.language = ANY(:languages))
                GROUP BY c.id
            ) ranked
            LIMIT :pool
        )
        SELECT t.id,
               t.repo,
               t.file_path,
               t.language,
               t.start_line,
               t.end_line,
               t.symbol_name,
               t.content,
               COALESCE(1.0 / (:rrf_k + vec.rn), 0.0)
             + COALESCE(1.0 / (:rrf_k + bm25.rn), 0.0)
             + COALESCE(:symbol_bonus / (:rrf_k + sym.rn), 0.0) AS score
        FROM code_chunks t
        LEFT JOIN vec ON vec.id = t.id
        LEFT JOIN bm25 ON bm25.id = t.id
        LEFT JOIN sym ON sym.id = t.id
        WHERE vec.id IS NOT NULL
           OR bm25.id IS NOT NULL
           OR sym.id IS NOT NULL
        ORDER BY score DESC
        LIMIT :limit
    """
    params: dict[str, Any] = {
        # Caller fills these in.
        "embedding": None,
        "query_text": None,
        "symbol_pattern": None,
        "repos": repos,
        "languages": languages,
        "limit": limit,
        "pool": CANDIDATE_POOL_SIZE,
        "rrf_k": RRF_K,
        "symbol_bonus": symbol_bonus,
    }
    return sql, params
