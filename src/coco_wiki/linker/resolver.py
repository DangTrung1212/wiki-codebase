"""Link resolver: wiki refs to code symbols/paths.

Parses wikilink-style references found in wiki chunks and resolves
them against the ``symbols`` and ``code_chunks`` tables. The resolved
rows are written to the ``links`` table so MCP tools can render
"this wiki page references this symbol/file" relationships.

# Reference grammar

The wiki author writes one of:

- ``UserService``                — bare symbol
- ``UserService.login``          — qualified symbol (``Foo.bar``)
- ``src/auth/middleware.ts``     — file path (slash + dotted last segment)
- ``repo:app/UserService``       — repo-scoped bare symbol
- ``repo:app/UserService.login`` — repo-scoped qualified symbol
- ``repo:app/src/auth/mw.ts``    — repo-scoped path

# Why this re-extracts wikilinks

The plan's first draft read a ``wikilinks`` column from ``wiki_chunks``,
but :mod:`coco_wiki.flows.wiki_flow` intentionally does **not** persist
wikilinks (see that module's docstring). Wikilinks live only in
``wiki_chunks.content`` as ``[[...]]`` literals. We re-run
:data:`coco_wiki.chunking.wiki.WIKILINK_PATTERN` here to extract them.
Persisting wikilinks twice (once on the chunk, once on the link row)
would only create divergence risk for v1.

# SQL safety

Every value is passed through SQLAlchemy bind parameters; there is no
f-string interpolation into SQL anywhere in this module.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import structlog
from sqlalchemy import text

from ..chunking.wiki import WIKILINK_PATTERN
from ..db import get_engine

logger = structlog.get_logger()


def _escape_like(value: str) -> str:
    """Escape LIKE wildcards (``%``, ``_``) and the escape character itself.

    Postgres' default ``LIKE`` has no escape character; we declare ``\\``
    via ``ESCAPE '\\'`` in the query so that backslash, percent, and
    underscore in user input cannot match wildcard semantics.
    """
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


@dataclass
class ResolvedLink:
    """A wiki reference and its resolution against the code index."""

    raw_ref: str
    """The original reference string from the wiki chunk."""

    ref_kind: str
    """Either ``'symbol'`` or ``'path'`` (matches the ``links.ref_kind`` column)."""

    resolved_repo: str | None
    """Repo name the reference resolved into, if any."""

    resolved_path: str | None
    """File path the reference resolved into, if any."""

    resolved_symbol_id: int | None
    """``symbols.id`` the reference resolved into, if any."""

    is_resolved: bool
    """``True`` iff the resolver matched the ref to a row in ``symbols`` or ``code_chunks``."""


class LinkResolver:
    """Resolve wiki references to code symbols and file paths."""

    def __init__(self, db_dsn: str) -> None:
        """Build a resolver wired to the given Postgres DSN.

        ``get_engine`` is reused (rather than calling ``create_engine``
        directly) so DSN normalization stays consistent with the rest
        of the codebase.

        SQLAlchemy's engine is lazy: no connection is opened until a
        method that actually runs SQL is called. This means
        ``parse_ref`` can be exercised in unit tests with a DSN that
        does not point at a running database.
        """
        self.engine = get_engine(db_dsn)

    # ---- parsing ----------------------------------------------------------

    def parse_ref(self, raw_ref: str) -> dict[str, Any]:
        """Classify a raw reference string.

        Returns a dict shaped like one of:

        - ``{"kind": "symbol", "name": <bare>}``
        - ``{"kind": "symbol", "qualified_name": <Foo.bar>}``
        - ``{"kind": "symbol", "repo": <repo>, "name": <bare>}``
        - ``{"kind": "symbol", "repo": <repo>, "qualified_name": <Foo.bar>}``
        - ``{"kind": "path", "path": <path>}``
        - ``{"kind": "path", "repo": <repo>, "path": <path>}``

        Whitespace surrounding ``raw_ref`` is stripped before parsing.

        Note: ``foo.md`` (dot, no slash) is classified as a qualified
        symbol, not a path. Without a slash we cannot tell ``foo.md``
        apart from ``Module.method``; the path branch requires both.
        """
        ref = raw_ref.strip()

        # repo:<repo>/<rest> must come first so a slash inside ``rest``
        # is not misread as the path heuristic at the top level.
        if ref.startswith("repo:"):
            after_prefix = ref[len("repo:"):]
            repo, _sep, rest = after_prefix.partition("/")
            return self._classify_rest(rest, repo=repo)

        return self._classify_rest(ref, repo=None)

    @staticmethod
    def _classify_rest(rest: str, repo: str | None) -> dict[str, Any]:
        """Classify the non-prefix portion of a reference.

        Same heuristic at the top level and inside the ``repo:`` branch:
        a slash plus a dotted last segment means file path; a dot
        without a slash means qualified symbol; otherwise it's a bare
        symbol name.
        """
        # Path heuristic: must contain '/' AND the last segment must
        # contain a '.' (extension). Both halves of the heuristic are
        # required so that ``Foo.bar`` doesn't get misread as a path.
        if "/" in rest:
            last_segment = rest.rsplit("/", 1)[-1]
            if "." in last_segment:
                result: dict[str, Any] = {"kind": "path", "path": rest}
                if repo is not None:
                    result["repo"] = repo
                return result

        # Symbol branch.
        if "." in rest:
            result = {"kind": "symbol", "qualified_name": rest}
        else:
            result = {"kind": "symbol", "name": rest}
        if repo is not None:
            result["repo"] = repo
        return result

    # ---- resolution -------------------------------------------------------

    def resolve_symbol(
        self,
        name: str | None = None,
        qualified_name: str | None = None,
        repo: str | None = None,
    ) -> dict[str, Any] | None:
        """Look up a symbol in the ``symbols`` table.

        ``qualified_name`` wins when provided; otherwise we match on
        ``name`` and prefer exported symbols. Returns
        ``{"symbol_id", "repo", "path"}`` or ``None``.

        The ``:repo::text IS NULL OR repo = :repo`` predicate uses an
        explicit cast because psycopg refuses to infer a type for an
        untyped NULL bind parameter.
        """
        if qualified_name:
            stmt = text(
                """
                SELECT id, repo, file_path
                FROM symbols
                WHERE qualified_name = :qname
                  AND (:repo::text IS NULL OR repo = :repo)
                LIMIT 1
                """
            )
            params: dict[str, Any] = {"qname": qualified_name, "repo": repo}
        elif name:
            stmt = text(
                """
                SELECT id, repo, file_path
                FROM symbols
                WHERE name = :name
                  AND (:repo::text IS NULL OR repo = :repo)
                ORDER BY is_exported DESC
                LIMIT 1
                """
            )
            params = {"name": name, "repo": repo}
        else:
            return None

        with self.engine.connect() as conn:
            row = conn.execute(stmt, params).fetchone()

        if row is None:
            return None
        return {"symbol_id": row[0], "repo": row[1], "path": row[2]}

    def resolve_path(
        self,
        path: str,
        repo: str | None = None,
    ) -> dict[str, Any] | None:
        """Suffix-match ``path`` against ``code_chunks.file_path``.

        Builds a ``LIKE :pattern ESCAPE '\\'`` predicate. The pattern
        is constructed Python-side from ``path`` after running it
        through :func:`_escape_like`, so ``_`` and ``%`` characters in
        user input cannot leak into LIKE wildcard semantics (otherwise
        ``user_service.py`` would also match ``userXservice.py`` and
        the silent ``LIMIT 1`` could pick the wrong file).

        A single leading ``/`` on ``path`` is stripped (callers may
        write either ``src/auth.ts`` or ``/src/auth.ts``). When
        ``path`` contains a slash we anchor the suffix at a path
        separator (``%/<escaped>``) so ``auth.ts`` cannot match
        ``oauth.ts``. For a bare filename with no slash we fall back
        to an unanchored ``%<escaped>`` so a top-level file like
        ``README.md`` still matches.
        """
        if path.startswith("/"):
            path = path[1:]

        escaped = _escape_like(path)
        if "/" in path:
            pattern = f"%/{escaped}"
        else:
            # Bare filename: must match end-of-path, anchored at separator
            # OR file root.
            pattern = f"%{escaped}"

        stmt = text(
            r"""
            SELECT DISTINCT repo, file_path
            FROM code_chunks
            WHERE file_path LIKE :pattern ESCAPE '\'
              AND (:repo::text IS NULL OR repo = :repo)
            LIMIT 1
            """
        )
        params = {"pattern": pattern, "repo": repo}

        with self.engine.connect() as conn:
            row = conn.execute(stmt, params).fetchone()

        if row is None:
            return None
        return {"repo": row[0], "path": row[1]}

    def resolve(self, raw_ref: str) -> ResolvedLink:
        """Parse + resolve a single reference.

        Always returns a :class:`ResolvedLink`. ``is_resolved`` is
        ``False`` when no row matched; the link row is still recorded
        so the wiki UI can surface "broken reference" warnings.
        """
        parsed = self.parse_ref(raw_ref)
        kind = parsed["kind"]

        if kind == "symbol":
            resolved = self.resolve_symbol(
                name=parsed.get("name"),
                qualified_name=parsed.get("qualified_name"),
                repo=parsed.get("repo"),
            )
            if resolved is not None:
                return ResolvedLink(
                    raw_ref=raw_ref,
                    ref_kind="symbol",
                    resolved_repo=resolved["repo"],
                    resolved_path=resolved["path"],
                    resolved_symbol_id=resolved["symbol_id"],
                    is_resolved=True,
                )

        elif kind == "path":
            resolved = self.resolve_path(
                path=parsed["path"],
                repo=parsed.get("repo"),
            )
            if resolved is not None:
                return ResolvedLink(
                    raw_ref=raw_ref,
                    ref_kind="path",
                    resolved_repo=resolved["repo"],
                    resolved_path=resolved["path"],
                    resolved_symbol_id=None,
                    is_resolved=True,
                )

        logger.debug(
            "link_resolver_unresolved",
            raw_ref=raw_ref,
            ref_kind=kind,
        )
        return ResolvedLink(
            raw_ref=raw_ref,
            ref_kind=kind,
            resolved_repo=None,
            resolved_path=None,
            resolved_symbol_id=None,
            is_resolved=False,
        )

    # ---- batch resolution -------------------------------------------------

    def resolve_all_wiki_links(self) -> int:
        """Resolve every wikilink across all wiki chunks.

        Iterates ``wiki_chunks``, re-extracts ``[[...]]`` references
        from each chunk's ``content`` using
        :data:`coco_wiki.chunking.wiki.WIKILINK_PATTERN`, also reads
        ``frontmatter.code_refs`` (when present and shaped like a list
        of strings), resolves each ref, and upserts a row into
        ``links``. Returns the number of resolved (not total) refs.

        The whole pass runs inside a single transaction so a failure
        partway through cannot leave the ``links`` table half-updated.

        Idempotency contract: this method assumes ``wiki_chunks`` was
        just re-populated by the wiki flow. The wiki flow deletes all
        chunks for the repo before re-inserting, and the foreign key
        ``links.wiki_chunk_id -> wiki_chunks.id ON DELETE CASCADE``
        removes the chunk's old links along with it. Running this
        method in isolation against unchanged chunks is safe (the
        upsert is no-op for unchanged refs). Running it after a
        partial chunk update can leave stale rows for refs that the
        author has since removed; if that becomes a real workflow we
        will need to delete-then-upsert per chunk_id.
        """
        logger.info("link_resolver_resolving")

        select_chunks = text(
            """
            SELECT id, content, frontmatter
            FROM wiki_chunks
            """
        )
        upsert_link = text(
            """
            INSERT INTO links
                (wiki_chunk_id, raw_ref, ref_kind, resolved_repo,
                 resolved_path, resolved_symbol_id, is_resolved)
            VALUES (:chunk_id, :raw_ref, :ref_kind, :repo,
                    :path, :symbol_id, :is_resolved)
            ON CONFLICT (wiki_chunk_id, raw_ref) DO UPDATE
            SET ref_kind = EXCLUDED.ref_kind,
                resolved_repo = EXCLUDED.resolved_repo,
                resolved_path = EXCLUDED.resolved_path,
                resolved_symbol_id = EXCLUDED.resolved_symbol_id,
                is_resolved = EXCLUDED.is_resolved
            """
        )

        resolved_count = 0
        with self.engine.begin() as conn:
            chunks = conn.execute(select_chunks).fetchall()
            for chunk_id, content, frontmatter_value in chunks:
                refs = self._collect_refs(content, frontmatter_value)
                for raw_ref in refs:
                    resolved = self.resolve(raw_ref)
                    conn.execute(
                        upsert_link,
                        {
                            "chunk_id": chunk_id,
                            "raw_ref": resolved.raw_ref,
                            "ref_kind": resolved.ref_kind,
                            "repo": resolved.resolved_repo,
                            "path": resolved.resolved_path,
                            "symbol_id": resolved.resolved_symbol_id,
                            "is_resolved": resolved.is_resolved,
                        },
                    )
                    if resolved.is_resolved:
                        resolved_count += 1

        logger.info("link_resolver_complete", resolved=resolved_count)
        return resolved_count

    @staticmethod
    def _collect_refs(content: str | None, frontmatter_value: Any) -> list[str]:
        """Gather every ref to resolve for a single wiki chunk.

        Combines ``[[wikilink]]`` matches in ``content`` with any
        ``code_refs`` entries in ``frontmatter`` (when shaped like a
        list of strings). Frontmatter is parsed defensively because
        ``frontmatter`` is JSONB — an upstream author can put anything
        in there. We never raise from this helper.

        The result preserves first-seen order while de-duplicating, so
        ``ON CONFLICT`` doesn't fire for repeated refs in the same
        chunk.
        """
        refs: list[str] = []
        seen: set[str] = set()

        if content:
            for match in WIKILINK_PATTERN.findall(content):
                ref = match.strip()
                if ref and ref not in seen:
                    seen.add(ref)
                    refs.append(ref)

        if isinstance(frontmatter_value, dict):
            code_refs = frontmatter_value.get("code_refs")
            if isinstance(code_refs, list):
                for entry in code_refs:
                    if not isinstance(entry, str):
                        continue
                    ref = entry.strip()
                    if ref and ref not in seen:
                        seen.add(ref)
                        refs.append(ref)

        return refs
