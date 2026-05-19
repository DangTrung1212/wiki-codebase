"""MCP server: 7 tools that expose wiki + code retrieval over MCP.

Wires together the existing :class:`coco_wiki.retrieval.service.RetrievalService`
(for the three hybrid-search/implementation tools) and direct SQL
queries against ``symbols``, ``wiki_chunks``, ``repos``, and
``code_chunks`` (for the four lookup/listing tools). The result is a
:class:`fastmcp.FastMCP` instance ready for ``mcp.run(...)`` — the
factory itself does not start any transport. The CLI is responsible
for choosing ``stdio`` vs ``http`` and calling ``run`` with the right
arguments.

# FastMCP API choice

We use ``@mcp.tool`` (no parens) on plain Python functions. FastMCP 3.x
infers each tool's input schema from the function's annotations and uses
its docstring as the public description shown to MCP clients, so the
docstrings here are user-facing — keep them tight and descriptive.

# SQL safety

Every SQL value is bound through SQLAlchemy ``text(...)`` parameters;
there are no f-strings interpolating user input into SQL. ``ILIKE``
patterns are built Python-side from
:func:`coco_wiki.linker.resolver._escape_like` so wildcard characters
in user input cannot leak into LIKE semantics.

# Return shapes

All tool returns are JSON-serialisable plain ``dict``/``list``
structures. Datetimes are emitted as ISO 8601 strings; ``bytes``
columns (e.g. ``content_hash``) are never SELECTed.
"""

from __future__ import annotations

from typing import Any

import structlog
from fastmcp import FastMCP
from sqlalchemy import text
from sqlalchemy.engine import Engine

from ..linker.resolver import _escape_like
from ..retrieval.service import RetrievalService

logger = structlog.get_logger()


_INSTRUCTIONS = (
    "coco-wiki: hybrid retrieval over a wiki and one or more code repositories. "
    "Use search_wiki and search_code for natural-language questions, "
    "get_implementation to jump to a symbol's source, find_symbol for exact "
    "name lookups, and list_topics / list_repos / get_file for navigation."
)


def _slice_content_to_range(
    content: str,
    assembled_start: int,
    requested_start: int,
    requested_end: int,
) -> str:
    """Slice ``content`` to the closed inclusive line range.

    ``content`` is the assembled (dedup'd) chunk text whose first line
    corresponds to ``assembled_start``. This trims it to lines
    ``[requested_start, requested_end]`` so the returned text contains
    exactly the lines the caller asked for.

    Lines outside the assembled window are simply absent from the slice;
    callers that asked for lines beyond the file's chunked content get a
    truncated result rather than an error. A reversed range (where
    ``requested_start > requested_end``) yields an empty string.
    """
    if not content:
        return ""
    lines = content.split("\n")
    start_offset = max(0, requested_start - assembled_start)
    end_offset = max(0, requested_end - assembled_start + 1)
    if end_offset <= start_offset:
        return ""
    sliced = lines[start_offset:end_offset]
    return "\n".join(sliced)


def create_mcp_server(
    db_dsn: str,
    embedding_config: dict[str, Any],
) -> FastMCP:
    """Build a configured MCP server.

    Constructs a single :class:`RetrievalService` (and reuses its
    SQLAlchemy engine) for all 7 tools, registers each tool, and
    returns the :class:`FastMCP` instance. The factory does **not**
    call ``mcp.run`` — that is the CLI's job (Task 12).

    Args:
        db_dsn: Postgres DSN. Lazy: no connection is opened here.
        embedding_config: Forwarded to :class:`RetrievalService` and
            ultimately to :func:`coco_wiki.flows.embedding.embed_text`.

    Returns:
        A :class:`FastMCP` instance with 7 tools registered.
    """
    mcp: FastMCP = FastMCP(name="coco-wiki", instructions=_INSTRUCTIONS)
    retrieval = RetrievalService(db_dsn=db_dsn, embedding_config=embedding_config)
    engine: Engine = retrieval.engine

    @mcp.tool
    def search_wiki(
        query: str,
        limit: int = 5,
        repo: str | None = None,
    ) -> list[dict[str, Any]]:
        """Hybrid (vector + BM25) search across wiki chunks.

        Use this when the agent has a natural-language question that is
        likely answered by prose documentation. Returns the top ``limit``
        chunks ordered by RRF score: each row contains
        ``{id, repo, wiki_path, title, section, heading_path, start_line,
        end_line, content, score}``. Filter to a single repo by passing
        its name as ``repo``.
        """
        logger.info("mcp_tool_search_wiki", query=query, limit=limit, repo=repo)
        return retrieval.search_wiki(query=query, limit=limit, repo=repo)

    @mcp.tool
    def get_implementation(ref: str, limit: int = 3) -> list[dict[str, Any]]:
        """Locate the source for a symbol or file reference.

        Deterministic ladder: exact symbol match (``name`` or
        ``qualified_name``) -> file path suffix match -> hybrid code
        search fallback. Use this when an agent already has a name like
        ``UserService.login`` or a path like ``src/auth/middleware.ts``
        and wants the implementation. Returns
        ``[{id, repo, file_path, language, start_line, end_line, content,
        symbol_name, score, ...}]``.
        """
        logger.info("mcp_tool_get_implementation", ref=ref, limit=limit)
        return retrieval.get_implementation(ref=ref, limit=limit)

    @mcp.tool
    def search_code(
        query: str,
        repos: list[str] | None = None,
        languages: list[str] | None = None,
        limit: int = 5,
    ) -> list[dict[str, Any]]:
        """Hybrid (vector + BM25 + symbol-name) search across code chunks.

        Use this for natural-language questions about how something is
        implemented. Optional ``repos`` / ``languages`` filters narrow
        the search; both default to "no filter" when omitted. Returns
        ``[{id, repo, file_path, language, start_line, end_line,
        symbol_name, content, score}]`` ordered by RRF score.
        """
        logger.info(
            "mcp_tool_search_code",
            query=query,
            repos=repos,
            languages=languages,
            limit=limit,
        )
        return retrieval.search_code(
            query=query,
            limit=limit,
            repos=repos,
            languages=languages,
        )

    @mcp.tool
    def find_symbol(
        name: str,
        kind: str | None = None,
        repos: list[str] | None = None,
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        """Look up symbols by name or qualified name (case-insensitive).

        Matches both ``symbols.name`` and ``symbols.qualified_name``
        with ILIKE so partial names work (``UserSer`` finds
        ``UserService``). Use this when an agent wants every place a
        symbol is defined rather than a single best match. Optional
        ``kind`` filters to e.g. ``"function"``, ``"class"``,
        ``"method"``; optional ``repos`` filters to a list of repos.
        Returns ``[{repo, file_path, symbol_name, qualified_name, kind,
        start_line, end_line, signature}]`` ordered exported-first then
        by name.
        """
        pattern = f"%{_escape_like(name)}%"
        stmt = text(
            r"""
            SELECT repo,
                   file_path,
                   name AS symbol_name,
                   qualified_name,
                   kind,
                   start_line,
                   end_line,
                   signature
            FROM symbols
            WHERE (name ILIKE :pattern ESCAPE '\'
                   OR qualified_name ILIKE :pattern ESCAPE '\')
              AND (:kind::text IS NULL OR kind = :kind)
              AND (:repos::text[] IS NULL OR repo = ANY(:repos))
            ORDER BY is_exported DESC, name ASC
            LIMIT :limit
            """
        )
        params: dict[str, Any] = {
            "pattern": pattern,
            "kind": kind,
            "repos": repos,
            "limit": limit,
        }

        with engine.connect() as conn:
            rows = conn.execute(stmt, params).fetchall()

        results = [
            {
                "repo": r._mapping["repo"],
                "file_path": r._mapping["file_path"],
                "symbol_name": r._mapping["symbol_name"],
                "qualified_name": r._mapping["qualified_name"],
                "kind": r._mapping["kind"],
                "start_line": r._mapping["start_line"],
                "end_line": r._mapping["end_line"],
                "signature": r._mapping["signature"],
            }
            for r in rows
        ]
        logger.info(
            "mcp_tool_find_symbol",
            name=name,
            kind=kind,
            repos=repos,
            limit=limit,
            result_count=len(results),
        )
        return results

    @mcp.tool
    def list_topics(repo: str | None = None) -> list[dict[str, Any]]:
        """List top-level wiki pages with reference counts.

        One row per ``(repo, wiki_path)``; ``code_refs_count`` is the
        number of resolved links pointing out of any chunk on that
        page. Use this to give an agent a table of contents for a wiki.
        Returns ``[{repo, wiki_path, title, code_refs_count}]`` ordered
        by title. Pass ``repo`` to scope to a single wiki.
        """
        stmt = text(
            """
            SELECT
              w.repo,
              w.wiki_path,
              MAX(w.title) AS title,
              COALESCE(SUM(link_counts.cnt), 0) AS code_refs_count
            FROM wiki_chunks w
            LEFT JOIN (
              SELECT wiki_chunk_id, COUNT(*) AS cnt
              FROM links WHERE is_resolved = true
              GROUP BY wiki_chunk_id
            ) link_counts ON link_counts.wiki_chunk_id = w.id
            WHERE (:repo::text IS NULL OR w.repo = :repo)
            GROUP BY w.repo, w.wiki_path
            HAVING MAX(w.title) IS NOT NULL
            ORDER BY MAX(w.title) ASC
            """
        )

        with engine.connect() as conn:
            rows = conn.execute(stmt, {"repo": repo}).fetchall()

        results = [
            {
                "repo": r._mapping["repo"],
                "wiki_path": r._mapping["wiki_path"],
                "title": r._mapping["title"],
                "code_refs_count": int(r._mapping["code_refs_count"] or 0),
            }
            for r in rows
        ]
        logger.info(
            "mcp_tool_list_topics",
            repo=repo,
            result_count=len(results),
        )
        return results

    @mcp.tool
    def list_repos() -> list[dict[str, Any]]:
        """List every indexed repository with size statistics.

        Use this to discover what repos are available. Returns
        ``[{name, url, kind, default_branch, last_indexed_at,
        last_indexed_commit, chunk_count, file_count}]`` ordered by
        name. ``last_indexed_at`` is an ISO 8601 string when present.
        ``chunk_count`` and ``file_count`` are computed against the
        appropriate table for ``kind`` (``code_chunks`` for code,
        ``wiki_chunks`` for wiki).
        """
        stmt = text(
            """
            SELECT
              r.name,
              r.url,
              r.kind,
              r.default_branch,
              r.last_indexed_at,
              r.last_indexed_commit,
              CASE
                WHEN r.kind = 'code' THEN
                  (SELECT COUNT(*) FROM code_chunks c WHERE c.repo = r.name)
                WHEN r.kind = 'wiki' THEN
                  (SELECT COUNT(*) FROM wiki_chunks w WHERE w.repo = r.name)
                ELSE 0
              END AS chunk_count,
              CASE
                WHEN r.kind = 'code' THEN
                  (SELECT COUNT(DISTINCT file_path) FROM code_chunks c
                   WHERE c.repo = r.name)
                WHEN r.kind = 'wiki' THEN
                  (SELECT COUNT(DISTINCT wiki_path) FROM wiki_chunks w
                   WHERE w.repo = r.name)
                ELSE 0
              END AS file_count
            FROM repos r
            ORDER BY r.name ASC
            """
        )

        with engine.connect() as conn:
            rows = conn.execute(stmt).fetchall()

        results = [
            {
                "name": r._mapping["name"],
                "url": r._mapping["url"],
                "kind": r._mapping["kind"],
                "default_branch": r._mapping["default_branch"],
                "last_indexed_at": (
                    r._mapping["last_indexed_at"].isoformat()
                    if r._mapping["last_indexed_at"] is not None
                    else None
                ),
                "last_indexed_commit": r._mapping["last_indexed_commit"],
                "chunk_count": int(r._mapping["chunk_count"] or 0),
                "file_count": int(r._mapping["file_count"] or 0),
            }
            for r in rows
        ]
        logger.info("mcp_tool_list_repos", result_count=len(results))
        return results

    @mcp.tool
    def get_file(
        repo: str,
        path: str,
        start_line: int | None = None,
        end_line: int | None = None,
    ) -> dict[str, Any]:
        """Reconstruct file content from chunks, optionally a line range.

        When ``start_line`` and ``end_line`` are **both** provided, the
        SQL pulls every chunk overlapping that window and the assembled
        content is then sliced to ``[start_line, end_line]``. If part of
        that window falls past the file's chunked content the slice is
        truncated, so ``content`` may be shorter than ``total_lines``
        lines (or empty) — callers should use ``len(content.splitlines())``
        if they need the actual returned line count.

        When either bound is omitted the whole file is reconstructed.
        Adjacent chunks overlap by 10 lines (see
        ``_CHUNK_OVERLAP_LINES`` in :mod:`coco_wiki.flows.code_flow`);
        this tool deduplicates that overlap so the same source line
        never appears twice.

        Returns ``{repo, file_path, language, content, start_line,
        end_line, total_lines}`` on hit, or ``{"error": ...}`` when no
        chunks match the file path or the requested range is reversed
        (``start_line > end_line``).
        """
        if (
            start_line is not None
            and end_line is not None
            and start_line > end_line
        ):
            logger.info(
                "mcp_tool_get_file",
                repo=repo,
                path=path,
                start_line=start_line,
                end_line=end_line,
                result="invalid_range",
            )
            return {"error": "start_line must be <= end_line"}
        params: dict[str, Any] = {"repo": repo, "path": path}
        if start_line is not None and end_line is not None:
            stmt = text(
                """
                SELECT language, start_line, end_line, content
                FROM code_chunks
                WHERE repo = :repo
                  AND file_path = :path
                  AND start_line <= :end_line
                  AND end_line >= :start_line
                ORDER BY start_line ASC
                """
            )
            params["start_line"] = start_line
            params["end_line"] = end_line
        else:
            stmt = text(
                """
                SELECT language, start_line, end_line, content
                FROM code_chunks
                WHERE repo = :repo AND file_path = :path
                ORDER BY start_line ASC
                """
            )

        with engine.connect() as conn:
            rows = conn.execute(stmt, params).fetchall()

        if not rows:
            logger.info(
                "mcp_tool_get_file",
                repo=repo,
                path=path,
                start_line=start_line,
                end_line=end_line,
                result="not_found",
            )
            return {"error": "File not found"}

        # Dedupe the 10-line chunk overlap. Each chunk's ``content`` is a
        # newline-joined source slice; chunks share lines when chunk
        # N+1's start_line <= chunk N's end_line. Trim chunk N+1's lines
        # from the front by ``(prev_end - cur_start + 1)`` so the
        # boundary is contiguous, not duplicated.
        language = rows[0]._mapping["language"]
        content_pieces: list[str] = []
        prev_end_line: int | None = None
        for row in rows:
            cur_start = row._mapping["start_line"]
            cur_end = row._mapping["end_line"]
            cur_content = row._mapping["content"]
            cur_lines = cur_content.split("\n")
            if prev_end_line is not None and cur_start <= prev_end_line:
                drop = prev_end_line - cur_start + 1
                if drop < len(cur_lines):
                    cur_lines = cur_lines[drop:]
                else:
                    cur_lines = []
            if cur_lines:
                content_pieces.append("\n".join(cur_lines))
            prev_end_line = cur_end

        full_content = "\n".join(content_pieces)

        if start_line is not None and end_line is not None:
            assembled_start = rows[0]._mapping["start_line"]
            full_content = _slice_content_to_range(
                content=full_content,
                assembled_start=assembled_start,
                requested_start=start_line,
                requested_end=end_line,
            )
            out_start = start_line
            out_end = end_line
        else:
            out_start = rows[0]._mapping["start_line"]
            out_end = rows[-1]._mapping["end_line"]

        result = {
            "repo": repo,
            "file_path": path,
            "language": language,
            "content": full_content,
            "start_line": out_start,
            "end_line": out_end,
            "total_lines": out_end - out_start + 1,
        }
        logger.info(
            "mcp_tool_get_file",
            repo=repo,
            path=path,
            start_line=out_start,
            end_line=out_end,
            total_lines=result["total_lines"],
        )
        return result

    return mcp
