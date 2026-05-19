"""Wiki indexing flow.

Walks a wiki repository, chunks markdown by heading section, embeds the
chunks via Ollama, and writes the resulting rows to Postgres.

# Path choice: B (no cocoindex)

Mirrors :mod:`coco_wiki.flows.code_flow` for the same reason: the
plan's draft used a ``cocoindex.Flow`` DSL that does not exist in
``cocoindex==1.0.5``. Direct SQLAlchemy + Ollama is the path that
keeps the existing schema and chunker honest.

Wikilinks are intentionally **not** persisted by this flow. The
``wiki_chunks`` table has no ``wikilinks`` column; the design routes
wikilinks into the ``links`` table via the resolver in Task 9, which
re-runs ``WikiChunker`` against chunk content. Persisting wikilinks
twice (here and in ``links``) would only add divergence risk for v1.
"""

from __future__ import annotations

import datetime
import hashlib
import os
from pathlib import Path
from typing import Any, Iterable, Iterator

import structlog
from sqlalchemy import delete

from ..chunking.wiki import WikiChunk as ParsedWikiChunk, WikiChunker
from ..db import get_engine, get_session_factory
from ..models import WikiChunk as WikiChunkRow
from .embedding import embed_text

logger = structlog.get_logger()


def _json_safe(value: Any) -> Any:
    """Recursively coerce a value to be safe for JSONB serialization.

    PyYAML (used by ``python-frontmatter``) decodes ISO date strings
    into ``datetime.date`` / ``datetime.datetime`` objects, which
    ``json.dumps`` cannot handle. SQLAlchemy's ``JSONB`` column
    serializes via ``json.dumps``, so without this coercion any wiki
    page with ``created: 2024-01-15`` in its frontmatter would crash
    the entire batch commit.

    Datetimes become ISO 8601 strings; ``dict``/``list``/``tuple`` are
    walked recursively. Primitives pass through unchanged. Anything
    else (custom YAML tags, exotic types) is stringified via ``str()``
    so we never raise from inside this helper.

    Always returns a fresh structure, so the caller can safely mutate
    the result without affecting the chunker's frontmatter dict.
    """
    if isinstance(value, (datetime.date, datetime.datetime)):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)

# Directories to skip during repo walk. Same set as the code flow so
# both flows behave consistently when a repo contains both code and
# vendored markdown (README files inside ``node_modules`` etc.).
_SKIP_DIRS = frozenset(
    {".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build",
     ".next", ".nuxt", ".cache", "target", "out", ".idea", ".vscode"}
)

# Only markdown files are indexed by the wiki flow.
_WIKI_EXTENSIONS = frozenset({".md", ".markdown"})

# Skip absurdly large markdown files (1 MB matches the code flow).
_MAX_FILE_BYTES = 1_000_000


class WikiFlow:
    """Index a wiki repository (markdown) into Postgres with embeddings."""

    def __init__(
        self,
        repo_name: str,
        repo_path: Path,
        db_dsn: str,
        embedding_config: dict[str, Any],
    ) -> None:
        self.repo_name = repo_name
        self.repo_path = Path(repo_path)
        self.db_dsn = db_dsn
        self.embedding_config = embedding_config
        self._chunker: WikiChunker | None = None

    # ---- public API -------------------------------------------------------

    def run(self) -> None:
        """Walk the wiki repo, chunk, embed, and write to Postgres.

        Like the code flow this is non-incremental for v1: existing
        ``wiki_chunks`` rows for ``repo_name`` are deleted and replaced
        on each run. The git poller's commit-level change detection
        gates whether ``run()`` is called at all.
        """
        if not self.repo_path.exists():
            raise FileNotFoundError(f"repo_path does not exist: {self.repo_path}")

        self._chunker = WikiChunker()
        engine = get_engine(self.db_dsn)
        session_factory = get_session_factory(engine)

        chunk_rows: list[WikiChunkRow] = []

        for file_path in self._iter_wiki_files():
            rel_path = file_path.relative_to(self.repo_path).as_posix()
            try:
                content = file_path.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError) as exc:
                logger.warning(
                    "wiki_flow_skip_file", path=rel_path, error=str(exc),
                )
                continue

            chunk_rows.extend(self._build_chunk_rows(file_path, rel_path, content))

        with session_factory() as session:
            session.execute(
                delete(WikiChunkRow).where(WikiChunkRow.repo == self.repo_name)
            )
            if chunk_rows:
                session.add_all(chunk_rows)
            session.commit()

        logger.info(
            "wiki_flow_indexed",
            repo=self.repo_name,
            chunks=len(chunk_rows),
        )

    # ---- helpers (instance methods so they can be unit-tested directly) ---

    def _iter_wiki_files(self) -> Iterator[Path]:
        """Yield indexable markdown files under ``self.repo_path``.

        Skips vendored/build/IDE directories and files larger than
        ``_MAX_FILE_BYTES``. Uses ``os.walk`` with ``followlinks=False``
        to avoid infinite recursion on cyclic symlinks (which
        ``Path.rglob`` would happily follow).
        """
        for dirpath, dirnames, filenames in os.walk(
            self.repo_path, followlinks=False,
        ):
            # Prune the descent in place: ``os.walk`` consults the
            # mutated ``dirnames`` list, so removing entries here
            # prevents recursion into them.
            dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS]

            for filename in filenames:
                file_path = Path(dirpath) / filename
                if file_path.suffix.lower() not in _WIKI_EXTENSIONS:
                    continue
                try:
                    if file_path.stat().st_size > _MAX_FILE_BYTES:
                        logger.warning(
                            "wiki_flow_skip_file",
                            path=str(file_path),
                            reason="too_large",
                        )
                        continue
                except OSError:
                    continue
                yield file_path

    # ---- internals --------------------------------------------------------

    def _build_chunk_rows(
        self, file_path: Path, rel_path: str, content: str,
    ) -> Iterable[WikiChunkRow]:
        """Chunk ``content`` and yield ORM rows ready for insertion.

        ``wiki_path`` is stored as a POSIX path relative to the repo
        root, mirroring how the code flow stores ``file_path``.
        Wikilinks from the chunker are intentionally dropped here;
        Task 9's link resolver will re-extract them from chunk content
        when populating the ``links`` table.
        """
        assert self._chunker is not None
        parsed: list[ParsedWikiChunk] = self._chunker.chunk(file_path, content)
        for chunk in parsed:
            embedding = self._embed(chunk.content)
            yield WikiChunkRow(
                repo=self.repo_name,
                wiki_path=rel_path,
                title=chunk.title,
                section=chunk.section,
                heading_path=list(chunk.heading_path),
                start_line=chunk.start_line,
                end_line=chunk.end_line,
                content=chunk.content,
                embedding=embedding,
                frontmatter=_json_safe(chunk.frontmatter),
                content_hash=hashlib.sha256(
                    chunk.content.encode("utf-8")
                ).digest(),
            )

    def _embed(self, text: str) -> list[float]:
        """Embed ``text`` via the configured provider.

        Thin wrapper over :func:`coco_wiki.flows.embedding.embed_text`
        so tests can monkeypatch ``httpx.post`` and so subclasses can
        override embedding behaviour without reaching into a free
        function.
        """
        return embed_text(text, self.embedding_config)
