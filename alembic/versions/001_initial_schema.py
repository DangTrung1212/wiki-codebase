"""initial schema

Revision ID: 001
Revises:
Create Date: 2026-05-18

This migration creates the full schema for coco-wiki:

* Enables the ``vector`` extension (pgvector).
* Creates 5 tables: ``repos``, ``code_chunks``, ``symbols``, ``wiki_chunks``,
  ``links``.
* Adds the ``content_tsv`` GENERATED columns on ``code_chunks`` and
  ``wiki_chunks`` (these are not modelled in SQLAlchemy because SQLAlchemy does
  not natively express ``GENERATED ALWAYS AS ... STORED``).
* Adds HNSW indexes on ``embedding`` columns and GIN indexes on the tsvector
  columns. These are required by the BM25 + vector RRF queries in
  ``search_wiki`` / ``search_code`` (see design doc \u00a75).
* Adds the supporting btree indexes from ``models.py``.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
from pgvector.sqlalchemy import Vector


# revision identifiers, used by Alembic.
revision: str = "001"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # ------------------------------------------------------------------
    # Extensions
    # ------------------------------------------------------------------
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    # ------------------------------------------------------------------
    # repos
    # ------------------------------------------------------------------
    op.create_table(
        "repos",
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column(
            "default_branch",
            sa.String(),
            nullable=False,
            server_default=sa.text("'main'"),
        ),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("last_indexed_commit", sa.Text(), nullable=True),
        sa.Column("last_indexed_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("name"),
        sa.CheckConstraint("kind IN ('code', 'wiki')", name="repos_kind_check"),
    )

    # ------------------------------------------------------------------
    # code_chunks
    # ------------------------------------------------------------------
    op.create_table(
        "code_chunks",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("repo", sa.String(), nullable=False),
        sa.Column("file_path", sa.Text(), nullable=False),
        sa.Column("language", sa.String(), nullable=False),
        sa.Column("start_line", sa.Integer(), nullable=False),
        sa.Column("end_line", sa.Integer(), nullable=False),
        sa.Column("symbol_name", sa.Text(), nullable=True),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("embedding", Vector(768), nullable=True),
        sa.Column("content_hash", sa.LargeBinary(), nullable=False),
        sa.ForeignKeyConstraint(["repo"], ["repos.name"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "repo", "file_path", "start_line", "end_line",
            name="uq_code_chunks_repo_file_lines",
        ),
    )
    # GENERATED tsvector column (not expressible via SQLAlchemy ORM; see design doc \u00a74).
    op.execute(
        "ALTER TABLE code_chunks "
        "ADD COLUMN content_tsv tsvector "
        "GENERATED ALWAYS AS (to_tsvector('english', content)) STORED"
    )
    op.create_index(
        "ix_code_chunks_embedding",
        "code_chunks",
        ["embedding"],
        postgresql_using="hnsw",
        postgresql_with={"m": 16, "ef_construction": 64},
        postgresql_ops={"embedding": "vector_cosine_ops"},
    )
    op.create_index(
        "ix_code_chunks_content_tsv",
        "code_chunks",
        ["content_tsv"],
        postgresql_using="gin",
    )
    op.create_index("ix_code_chunks_repo_file", "code_chunks", ["repo", "file_path"])

    # ------------------------------------------------------------------
    # symbols
    # ------------------------------------------------------------------
    op.create_table(
        "symbols",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("repo", sa.String(), nullable=False),
        sa.Column("file_path", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("qualified_name", sa.Text(), nullable=True),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("start_line", sa.Integer(), nullable=False),
        sa.Column("end_line", sa.Integer(), nullable=False),
        sa.Column("signature", sa.Text(), nullable=True),
        sa.Column(
            "is_exported",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.ForeignKeyConstraint(["repo"], ["repos.name"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "repo", "file_path", "qualified_name", "start_line",
            name="uq_symbols_repo_file_qualname_start",
        ),
    )
    op.create_index("ix_symbols_name", "symbols", ["name"])
    op.create_index("ix_symbols_qualified_name", "symbols", ["qualified_name"])
    op.create_index("ix_symbols_repo_file", "symbols", ["repo", "file_path"])

    # ------------------------------------------------------------------
    # wiki_chunks
    # ------------------------------------------------------------------
    op.create_table(
        "wiki_chunks",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("repo", sa.String(), nullable=False),
        sa.Column("wiki_path", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column("section", sa.Text(), nullable=True),
        sa.Column(
            "heading_path",
            postgresql.ARRAY(sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::text[]"),
        ),
        sa.Column("start_line", sa.Integer(), nullable=False),
        sa.Column("end_line", sa.Integer(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("embedding", Vector(768), nullable=True),
        sa.Column(
            "frontmatter",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("content_hash", sa.LargeBinary(), nullable=False),
        sa.ForeignKeyConstraint(["repo"], ["repos.name"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "repo", "wiki_path", "section", "start_line",
            name="uq_wiki_chunks_repo_path_section_start",
        ),
    )
    # GENERATED tsvector column for BM25.
    op.execute(
        "ALTER TABLE wiki_chunks "
        "ADD COLUMN content_tsv tsvector "
        "GENERATED ALWAYS AS (to_tsvector('english', content)) STORED"
    )
    op.create_index(
        "ix_wiki_chunks_embedding",
        "wiki_chunks",
        ["embedding"],
        postgresql_using="hnsw",
        postgresql_with={"m": 16, "ef_construction": 64},
        postgresql_ops={"embedding": "vector_cosine_ops"},
    )
    op.create_index(
        "ix_wiki_chunks_content_tsv",
        "wiki_chunks",
        ["content_tsv"],
        postgresql_using="gin",
    )

    # ------------------------------------------------------------------
    # links
    # ------------------------------------------------------------------
    op.create_table(
        "links",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("wiki_chunk_id", sa.BigInteger(), nullable=False),
        sa.Column("raw_ref", sa.Text(), nullable=False),
        sa.Column("ref_kind", sa.String(), nullable=False),
        sa.Column("resolved_repo", sa.String(), nullable=True),
        sa.Column("resolved_path", sa.Text(), nullable=True),
        sa.Column("resolved_symbol_id", sa.BigInteger(), nullable=True),
        sa.Column("is_resolved", sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(
            ["wiki_chunk_id"], ["wiki_chunks.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["resolved_symbol_id"], ["symbols.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("wiki_chunk_id", "raw_ref", name="uq_links_chunk_raw_ref"),
    )


def downgrade() -> None:
    # Drop in reverse dependency order.
    op.drop_table("links")

    op.drop_index("ix_wiki_chunks_content_tsv", table_name="wiki_chunks")
    op.drop_index("ix_wiki_chunks_embedding", table_name="wiki_chunks")
    op.drop_table("wiki_chunks")

    op.drop_index("ix_symbols_repo_file", table_name="symbols")
    op.drop_index("ix_symbols_qualified_name", table_name="symbols")
    op.drop_index("ix_symbols_name", table_name="symbols")
    op.drop_table("symbols")

    op.drop_index("ix_code_chunks_repo_file", table_name="code_chunks")
    op.drop_index("ix_code_chunks_content_tsv", table_name="code_chunks")
    op.drop_index("ix_code_chunks_embedding", table_name="code_chunks")
    op.drop_table("code_chunks")

    op.drop_table("repos")

    op.execute("DROP EXTENSION IF EXISTS vector")
