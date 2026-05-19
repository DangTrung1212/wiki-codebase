# syntax=docker/dockerfile:1.7
# ----- stage 1: build the resolved venv with uv -----
FROM ghcr.io/astral-sh/uv:0.5-python3.12-bookworm-slim AS builder

WORKDIR /app

# Copy only the lockfile + manifest first to maximise Docker layer cache hits
# when source code changes but dependencies haven't.
COPY pyproject.toml uv.lock ./

# Install runtime deps only (no dev) into /app/.venv. ``uv sync`` honours
# ``UV_PROJECT_ENVIRONMENT`` and creates ``.venv`` by default.
RUN uv sync --frozen --no-dev --no-install-project

# Now copy the source and install the project itself, so editable-install of
# coco_wiki picks up our package without redoing the dependency layer.
COPY src/ ./src/
COPY alembic.ini ./
COPY alembic/ ./alembic/
RUN uv sync --frozen --no-dev

# ----- stage 2: minimal runtime image -----
FROM python:3.12-slim AS runtime

# git is required by the poller (`coco-wiki index` runs ``git clone``/``fetch``).
# All other system deps are statically linked into the wheels we copied.
RUN apt-get update \
    && apt-get install --yes --no-install-recommends git ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Copy the resolved venv and source from the builder.
COPY --from=builder /app/.venv ./.venv
COPY --from=builder /app/src ./src
COPY --from=builder /app/alembic.ini ./alembic.ini
COPY --from=builder /app/alembic ./alembic

ENV PATH="/app/.venv/bin:${PATH}"
ENV PYTHONUNBUFFERED=1
# structlog uses the LOG_FORMAT env var (Task 12). JSON in containers makes
# log shippers (loki/cloudwatch/etc.) happy.
ENV LOG_FORMAT=json

# Workspace for cloned repos. Operators mount a volume here for
# persistence; ``config.yml`` must point ``workspace_dir`` at this
# path (the bundled ``config.example.yml`` does so by default).
RUN mkdir -p /workspace/repos

# Default command: start the MCP server. The compose file overrides this for
# the migrate / index profiles.
CMD ["coco-wiki", "serve"]
