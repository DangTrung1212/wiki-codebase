"""Code indexing flow.

Walks a code repository, extracts symbols, chunks files, embeds the chunks via
Ollama, and writes everything to Postgres.

# Path choice: B (no cocoindex)

The plan suggested using ``cocoindex.Flow`` with ``LocalFile`` source, ``Postgres``
sink, ``chunk_code`` and ``embed_texts`` helpers. None of those exist in
``cocoindex==1.0.5``; the package is a reactive component framework
(``cocoindex.App`` + components/target-states), not the dataflow DSL the plan's
draft assumed. Adapting our model-driven SQLAlchemy schema and Ollama-based
embedding to that framework would require significantly more wrappers than the
direct implementation below.

The git poller already detects changes at the commit level, so re-indexing the
whole repo on each commit change is acceptable for v1; we lose cocoindex's
incremental indexing but that trade is documented in the plan.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Iterator

import httpx
import structlog
from sqlalchemy import delete

from ..db import get_engine, get_session_factory
from ..models import CodeChunk, Symbol as SymbolModel
from ..symbols.extractor import SymbolExtractor

logger = structlog.get_logger()

# Canonical language name per file extension. Values match the labels used by
# ``SymbolExtractor.detect_language`` for JS/TS so that filters like
# ``WHERE language = 'typescript'`` line up across the chunks and symbols
# tables. Any extension not listed here is treated as unsupported.
_LANGUAGE_BY_EXTENSION: dict[str, str] = {
    ".ts": "typescript",
    ".tsx": "tsx",
    ".js": "javascript",
    ".jsx": "javascript",  # JS grammar parses JSX (per Task 5 deviation).
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".py": "python",
    ".go": "go",
    ".rs": "rust",
    ".java": "java",
    ".rb": "ruby",
    ".php": "php",
    ".c": "c",
    ".h": "c",
    ".cpp": "cpp",
    ".hpp": "cpp",
    ".cc": "cpp",
    ".cs": "csharp",
    ".swift": "swift",
    ".kt": "kotlin",
    ".scala": "scala",
    ".sh": "shell",
    ".sql": "sql",
}

# Directories to skip during repo walk.
_SKIP_DIRS = frozenset(
    {".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build",
     ".next", ".nuxt", ".cache", "target", "out", ".idea", ".vscode"}
)

# Line-window chunker parameters. The plan's design doc references ~800 tokens
# with 100-token overlap; assuming a rough 10-tokens-per-line average for
# source code, 80 lines / 10 lines overlap is a reasonable line-based proxy.
_CHUNK_LINES = 80
_CHUNK_OVERLAP_LINES = 10
_MAX_FILE_BYTES = 1_000_000  # skip files larger than 1 MB


@dataclass(frozen=True)
class _Chunk:
    """A line-window chunk of a source file."""

    start_line: int  # 1-indexed, inclusive
    end_line: int    # 1-indexed, inclusive
    content: str


class CodeFlow:
    """Index a code repository into Postgres with embeddings."""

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
        self._extractor: SymbolExtractor | None = None

    # ---- public API -------------------------------------------------------

    def run(self) -> None:
        """Walk the repo, extract symbols, chunk, embed, write to Postgres.

        For v1 this is non-incremental: existing rows for ``repo_name`` are
        deleted and replaced. The git poller's commit-level change detection
        is what gates whether ``run()`` is called at all.
        """
        if not self.repo_path.exists():
            raise FileNotFoundError(f"repo_path does not exist: {self.repo_path}")

        self._extractor = SymbolExtractor()
        engine = get_engine(self.db_dsn)
        session_factory = get_session_factory(engine)

        chunk_rows: list[CodeChunk] = []
        symbol_rows: list[SymbolModel] = []

        for file_path in self._iter_code_files():
            rel_path = file_path.relative_to(self.repo_path).as_posix()
            try:
                content = file_path.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError) as exc:
                logger.warning(
                    "code_flow_skip_file", path=rel_path, error=str(exc),
                )
                continue

            chunk_rows.extend(self._build_chunk_rows(rel_path, content))
            symbol_rows.extend(self._build_symbol_rows(file_path, rel_path, content))

        with session_factory() as session:
            session.execute(
                delete(CodeChunk).where(CodeChunk.repo == self.repo_name)
            )
            session.execute(
                delete(SymbolModel).where(SymbolModel.repo == self.repo_name)
            )
            if chunk_rows:
                session.add_all(chunk_rows)
            if symbol_rows:
                session.add_all(symbol_rows)
            session.commit()

        logger.info(
            "code_flow_indexed",
            repo=self.repo_name,
            chunks=len(chunk_rows),
            symbols=len(symbol_rows),
        )

    # ---- helpers (instance methods so they can be unit-tested directly) ---

    def _detect_language(self, path: Path) -> str | None:
        """Map a file path's extension to a canonical language name.

        Returns ``None`` for unsupported extensions.
        """
        return _LANGUAGE_BY_EXTENSION.get(path.suffix.lower())

    def _chunk_lines(self, content: str) -> list[_Chunk]:
        """Split ``content`` into overlapping line-window chunks.

        Lines are 1-indexed. Returns at least one chunk for non-empty input;
        empty input returns an empty list.
        """
        if not content:
            return []

        lines = content.splitlines()
        if not lines:
            return []

        chunks: list[_Chunk] = []
        step = max(1, _CHUNK_LINES - _CHUNK_OVERLAP_LINES)
        i = 0
        n = len(lines)
        while i < n:
            end = min(i + _CHUNK_LINES, n)
            chunk_text = "\n".join(lines[i:end])
            chunks.append(_Chunk(start_line=i + 1, end_line=end, content=chunk_text))
            if end == n:
                break
            i += step
        return chunks

    def _iter_code_files(self) -> Iterator[Path]:
        """Yield indexable code files under ``self.repo_path``.

        Skips vendored/build/IDE directories and files larger than
        ``_MAX_FILE_BYTES``.
        """
        root = self.repo_path
        for entry in root.rglob("*"):
            if not entry.is_file():
                continue
            try:
                rel_parts = entry.relative_to(root).parts
            except ValueError:
                continue
            if any(part in _SKIP_DIRS for part in rel_parts):
                continue
            if entry.suffix.lower() not in _LANGUAGE_BY_EXTENSION:
                continue
            try:
                if entry.stat().st_size > _MAX_FILE_BYTES:
                    continue
            except OSError:
                continue
            yield entry

    # ---- internals --------------------------------------------------------

    def _build_chunk_rows(self, rel_path: str, content: str) -> Iterable[CodeChunk]:
        language = self._detect_language(Path(rel_path))
        # _iter_code_files only yields supported extensions, so language is
        # always set in the normal path. Defensive fallback for callers that
        # bypass the iterator.
        language_label = language or "unknown"
        for chunk in self._chunk_lines(content):
            embedding = self._embed(chunk.content)
            yield CodeChunk(
                repo=self.repo_name,
                file_path=rel_path,
                language=language_label,
                start_line=chunk.start_line,
                end_line=chunk.end_line,
                symbol_name=None,
                content=chunk.content,
                embedding=embedding,
                content_hash=hashlib.sha256(chunk.content.encode("utf-8")).digest(),
            )

    def _build_symbol_rows(
        self, file_path: Path, rel_path: str, content: str,
    ) -> Iterable[SymbolModel]:
        assert self._extractor is not None
        for sym in self._extractor.extract(file_path, content):
            yield SymbolModel(
                repo=self.repo_name,
                file_path=rel_path,
                name=sym.name,
                qualified_name=sym.qualified_name,
                kind=sym.kind,
                start_line=sym.start_line,
                end_line=sym.end_line,
                signature=sym.signature,
                is_exported=sym.is_exported,
            )

    def _embed(self, text: str) -> list[float]:
        """Embed ``text`` via the configured provider.

        Currently only ``provider=ollama`` is implemented. A simple per-text
        request loop; batching/retries are intentionally out of scope for v1.

        Raises:
            NotImplementedError: if the provider is not ``ollama``.
            RuntimeError: if Ollama returns no embedding, or returns one of
                the wrong dimensionality. The schema's ``Vector(768)`` column
                would otherwise fail mid-commit after embedding many chunks.
        """
        provider = self.embedding_config.get("provider", "ollama")
        if provider != "ollama":
            raise NotImplementedError(f"unsupported embedding provider: {provider}")

        base_url = self.embedding_config.get(
            "base_url", "http://localhost:11434"
        ).rstrip("/")
        model = self.embedding_config.get("model", "nomic-embed-text")
        expected_dims = self.embedding_config.get("dimensions", 768)

        response = httpx.post(
            f"{base_url}/api/embeddings",
            json={"model": model, "prompt": text},
            timeout=60.0,
        )
        response.raise_for_status()
        data = response.json()
        embedding = data.get("embedding")
        if not embedding:
            raise RuntimeError(f"Ollama returned empty embedding for model {model!r}")

        if len(embedding) != expected_dims:
            raise RuntimeError(
                f"Embedding dimension mismatch: model {model!r} returned "
                f"{len(embedding)} dimensions, but schema expects {expected_dims}. "
                f"Update Vector(...) in models.py and the migration before "
                f"changing models."
            )

        return embedding
