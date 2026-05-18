# Coco-Wiki MCP Server

Centralized MCP server for indexing JavaScript/TypeScript codebases + markdown wiki.

## Quick Start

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
