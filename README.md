# Coco-Wiki MCP Server

Centralized MCP server for indexing JavaScript/TypeScript codebases + markdown wiki, with hybrid retrieval (vector + BM25 + symbol) over Postgres + pgvector. Built to ground AI agents in real wiki citations and exact `file:line` code references.

## Status

In active development. Following the implementation plan at [`docs/superpowers/plans/2026-05-18-wiki-codebase-mcp-implementation.md`](docs/superpowers/plans/2026-05-18-wiki-codebase-mcp-implementation.md).

| Task | Component | Status |
|------|-----------|--------|
| 1 | Project scaffolding (uv, pyproject, package layout) | Done |
| 2 | Database schema + alembic migrations (pgvector, HNSW, GIN tsvector) | Done |
| 3 | Configuration loader (Pydantic + YAML, strict validation) | Done |
| 4 | Git poller (clone/fetch/reset, stale-dir recovery) | Done |
| 5 | Symbol extractor (TS + JS via tree-sitter) | Done |
| 6 | Wiki chunker (heading-aware, frontmatter, wikilinks, code-fence safe) | Done |
| 7 | Code indexing flow (walk → chunk → embed → upsert) | Done |
| 8 | Wiki indexing flow (markdown chunks → embed → upsert) | Done |
| 9 | Link resolver (wiki → code symbol/path) | Done |
| 10 | Hybrid retrieval service (RRF over vector + BM25 + symbols) | Pending |
| 11 | MCP server + 7 tools | Pending |
| 12 | CLI (`serve` / `index` / `doctor`) | Pending |
| 13 | Docker Compose deployment (postgres + ollama + coco-wiki) | Pending |
| 14 | Evaluation harness + CI | Pending |

59 unit tests passing. Next up: Task 10 (Hybrid Retrieval Service).

## Resuming Work

If you're picking this up in a fresh session:

1. Read `docs/superpowers/specs/2026-05-18-wiki-codebase-mcp-design.md` for the design and `docs/superpowers/plans/2026-05-18-wiki-codebase-mcp-implementation.md` for the task list.
2. Verify the local toolchain: `uv sync --dev && uv run pytest tests/unit/ -v` should produce 59 passes.
3. Resume execution from Task 10 using the subagent-driven workflow:
   - Implementer subagent → spec compliance review → code quality review
   - Amend until both reviews pass, then move to Task 11
4. Conventions established in Tasks 1-9:
   - Path B (no cocoindex): `src/coco_wiki/flows/embedding.py` shares the Ollama HTTP helper between code and wiki flows
   - `structlog.get_logger()` with snake_case event names + structured kwargs
   - `os.walk(..., followlinks=False)` + `dirnames[:] = [...]` for repo walking
   - SQLAlchemy 2.x ORM (`Mapped[...]`, `mapped_column`) plus alembic migrations
   - Tests under `tests/unit/`, fixtures in `tests/conftest.py` and `tests/fixtures/`
   - Per-task `git commit --amend --no-edit` after review fixes (history stays linear; SHAs change)

## Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│                Centralized server                                │
│                                                                  │
│   git poller ──▶ code flow + wiki flow ──▶ Ollama embed         │
│                                  │                               │
│                                  ▼                               │
│                  Postgres + pgvector                             │
│                  code_chunks · wiki_chunks · symbols · links     │
│                                  ▲                               │
│                  MCP server (FastMCP)                            │
│                  search_wiki · get_implementation · search_code  │
│                  find_symbol · list_topics · list_repos · get_file│
└─────────────────────────────────────────────────────────────────┘
```

See the [design doc](docs/superpowers/specs/2026-05-18-wiki-codebase-mcp-design.md) for the full picture.

## Quick Start

Once Tasks 11-13 land:

1. Copy `config.example.yml` to `config.yml` and edit
2. Start services: `docker compose up -d`
3. Run migrations: `uv run alembic upgrade head`
4. Index repos: `uv run coco-wiki index`
5. Start MCP server: `uv run coco-wiki serve`

## Development

```bash
uv sync --dev
uv run pytest
```

The project uses subagent-driven development per the [`superpowers`](https://github.com/obra/superpowers) workflow: each task is implemented by an isolated subagent with two-stage review (spec compliance + code quality) before moving on.

## Tech Stack

- Python 3.12 (managed via `uv`)
- Postgres + pgvector + HNSW + GIN tsvector
- Ollama (`nomic-embed-text` for embeddings)
- tree-sitter (TS + JS grammars via `tree-sitter-language-pack`)
- SQLAlchemy 2.x + Alembic
- FastMCP for the MCP server
- Pydantic 2.x for config
- structlog for structured logs
