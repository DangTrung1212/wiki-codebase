"""SQLAlchemy ORM models."""

from datetime import datetime
from typing import Any

from sqlalchemy import (
    String, Integer, BigInteger, Text, Boolean, TIMESTAMP, CheckConstraint,
    ForeignKey, UniqueConstraint, Index, ARRAY, LargeBinary, text,
)
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.dialects.postgresql import JSONB
from pgvector.sqlalchemy import Vector  # type: ignore[import-untyped]
from .db import Base


class Repo(Base):
    """A git repository (code or wiki)."""
    __tablename__ = "repos"

    name: Mapped[str] = mapped_column(String, primary_key=True)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    default_branch: Mapped[str] = mapped_column(String, nullable=False, default="main")
    kind: Mapped[str] = mapped_column(String, nullable=False)
    last_indexed_commit: Mapped[str | None] = mapped_column(Text)
    last_indexed_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True))

    __table_args__ = (
        CheckConstraint("kind IN ('code', 'wiki')", name="repos_kind_check"),
    )


class CodeChunk(Base):
    """A code chunk from tree-sitter."""
    __tablename__ = "code_chunks"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    repo: Mapped[str] = mapped_column(String, ForeignKey("repos.name"), nullable=False)
    file_path: Mapped[str] = mapped_column(Text, nullable=False)
    language: Mapped[str] = mapped_column(String, nullable=False)
    start_line: Mapped[int] = mapped_column(Integer, nullable=False)
    end_line: Mapped[int] = mapped_column(Integer, nullable=False)
    symbol_name: Mapped[str | None] = mapped_column(Text)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    embedding: Mapped[list[float] | None] = mapped_column(Vector(768))
    content_hash: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)

    __table_args__ = (
        UniqueConstraint(
            "repo", "file_path", "start_line", "end_line",
            name="uq_code_chunks_repo_file_lines",
        ),
        Index(
            "ix_code_chunks_embedding",
            "embedding",
            postgresql_using="hnsw",
            postgresql_with={"m": 16, "ef_construction": 64},
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
        Index("ix_code_chunks_repo_file", "repo", "file_path"),
    )


class Symbol(Base):
    """A symbol extracted from code."""
    __tablename__ = "symbols"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    repo: Mapped[str] = mapped_column(String, ForeignKey("repos.name"), nullable=False)
    file_path: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    qualified_name: Mapped[str | None] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String, nullable=False)
    start_line: Mapped[int] = mapped_column(Integer, nullable=False)
    end_line: Mapped[int] = mapped_column(Integer, nullable=False)
    signature: Mapped[str | None] = mapped_column(Text)
    is_exported: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    __table_args__ = (
        UniqueConstraint(
            "repo", "file_path", "qualified_name", "start_line",
            name="uq_symbols_repo_file_qualname_start",
        ),
        Index("ix_symbols_name", "name"),
        Index("ix_symbols_qualified_name", "qualified_name"),
        Index("ix_symbols_repo_file", "repo", "file_path"),
    )


class WikiChunk(Base):
    """A wiki chunk from markdown."""
    __tablename__ = "wiki_chunks"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    repo: Mapped[str] = mapped_column(String, ForeignKey("repos.name"), nullable=False)
    wiki_path: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str | None] = mapped_column(Text)
    section: Mapped[str | None] = mapped_column(Text)
    heading_path: Mapped[list[str]] = mapped_column(
        ARRAY(Text),
        nullable=False,
        default=list,
        server_default=text("'{}'::text[]"),
    )
    start_line: Mapped[int] = mapped_column(Integer, nullable=False)
    end_line: Mapped[int] = mapped_column(Integer, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    embedding: Mapped[list[float] | None] = mapped_column(Vector(768))
    frontmatter: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        server_default=text("'{}'::jsonb"),
    )
    content_hash: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)

    __table_args__ = (
        UniqueConstraint(
            "repo", "wiki_path", "section", "start_line",
            name="uq_wiki_chunks_repo_path_section_start",
        ),
        Index(
            "ix_wiki_chunks_embedding",
            "embedding",
            postgresql_using="hnsw",
            postgresql_with={"m": 16, "ef_construction": 64},
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )


class Link(Base):
    """A resolved link from wiki to code."""
    __tablename__ = "links"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    wiki_chunk_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("wiki_chunks.id", ondelete="CASCADE"), nullable=False
    )
    raw_ref: Mapped[str] = mapped_column(Text, nullable=False)
    ref_kind: Mapped[str] = mapped_column(String, nullable=False)
    resolved_repo: Mapped[str | None] = mapped_column(String)
    resolved_path: Mapped[str | None] = mapped_column(Text)
    resolved_symbol_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("symbols.id", ondelete="SET NULL")
    )
    is_resolved: Mapped[bool] = mapped_column(Boolean, nullable=False)

    __table_args__ = (
        UniqueConstraint("wiki_chunk_id", "raw_ref", name="uq_links_chunk_raw_ref"),
    )
