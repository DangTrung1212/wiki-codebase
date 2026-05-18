# Wiki + Codebase MCP Server — Design

**Date:** 2026-05-18
**Status:** Draft for review
**Owner:** TBD

---

## 1. Goal & non-goals

### Goal

A centralized MCP server that lets a developer's AI agent answer two kinds of questions about your JavaScript / TypeScript codebases, grounded in real artifacts:

1. **Business / onboarding** — "How does checkout work?" → answered from a wiki page with citations.
2. **Implementation** — "Show me the discount logic." → answered with exact code chunks and `file:line` references.

The agent flows wiki → code naturally: it searches the wiki first, follows references into the code, and never fabricates paths or symbols.

### Non-goals (v1)

- Code-review automation (diff analysis, blast radius).
- Call-graph / cross-file find-references.
- Multi-language beyond JavaScript / TypeScript. Architecture must not block adding more.
- Per-repo authorization — all team members see all repos.
- Authoring UI for the wiki — wiki is markdown-in-git, edited like code.

### Success criteria

- Onboarding question answered with a wiki citation in under 3 s (p50).
- Follow-up implementation question returns the exact symbol's chunk in the top 3 results ≥ 90 % of the time on a held-out evaluation set.
- A wiki edit or code push is reflected in agent answers within one poll cycle (≤ 15 min).

---

## 2. Architecture

```
┌────────────────────────────────────────────────────────────────────┐
│                        Centralized server (VM)                      │
│                                                                     │
│  ┌──────────────┐   ┌────────────────────────────────────────┐    │
│  │  Git poller  │──▶│           CocoIndex flows               │    │
│  │  (cron 15m)  │   │                                          │    │
│  │              │   │  ┌──────────────┐  ┌──────────────┐   │    │
│  │ wiki.git     │   │  │ code_flow    │  │ wiki_flow    │   │    │
│  │ app1.git     │   │  │ tree-sitter  │  │ markdown +   │   │    │
│  │ app2.git     │   │  │ + symbols    │  │ frontmatter  │   │    │
│  └──────────────┘   │  └──────┬───────┘  └──────┬───────┘   │    │
│                     │         └─────┬────────────┘            │    │
│                     │               ▼                          │    │
│                     │     Embed (Ollama / LiteLLM)             │    │
│                     │               ▼                          │    │
│                     │  ┌────────────────────────────────────┐ │    │
│                     │  │   link_resolver (frontmatter +     │ │    │
│                     │  │   [[wikilink]] → symbol/path)      │ │    │
│                     │  └────────────────────────────────────┘ │    │
│                     └────────────────┬─────────────────────────┘    │
│                                      ▼                              │
│                  ┌────────────────────────────────────┐            │
│                  │   Postgres + pgvector              │            │
│                  │   code_chunks · wiki_chunks ·      │            │
│                  │   symbols · links                  │            │
│                  └────────────────┬───────────────────┘            │
│                                   ▲                                 │
│                  ┌────────────────┴──────────────┐                 │
│                  │  MCP server (Python, FastMCP) │                 │
│                  │  search_wiki · get_implementation               │
│                  │  search_code · find_symbol                      │
│                  │  list_topics · list_repos · get_file            │
│                  └────────────────┬──────────────┘                 │
└───────────────────────────────────┼────────────────────────────────┘
                                    │  stdio / SSE
                ┌───────────────────┼───────────────────┐
                ▼                   ▼                   ▼
          Dev A's agent       Dev B's agent       Dev C's agent
          (Claude / Cursor / OpenCode / Codex via MCP)
```

### Components

- **Git poller** — small Python service. For each configured repo (wiki + code repos), `git fetch` + `git checkout` on a schedule. Writes the working tree under a known path. CocoIndex's local-file source watches that path.
- **CocoIndex flows** — two declarative Python flows running in the same process:
  - `code_flow` — walks `repos/*/`, applies tree-sitter chunker, extracts symbols (function/class/method/export defs), embeds chunks via LiteLLM (Ollama provider), sinks chunks → `code_chunks` and symbol rows → `symbols`.
  - `wiki_flow` — walks `wiki/`, parses frontmatter, splits markdown by heading, extracts `[[wikilinks]]` and `code_refs` from frontmatter, embeds chunks, sinks → `wiki_chunks`. A second-stage transform (`link_resolver`) joins extracted refs against `symbols` and produces rows in `links`.
- **Postgres + pgvector** — single source of truth. Schema in §4.
- **MCP server** — Python, built on `PrefectHQ/fastmcp`. Stateless, queries Postgres. Exposes the tools listed in §3. Runs as long-lived stdio or SSE.
- **Auth** — for v1 the server is reachable only inside the trusted network (VPN / private subnet). No per-user auth. Documented as a v1 constraint; bearer tokens in v1.1.

### Why Python end-to-end

CocoIndex is Python-native and `fastmcp` is the most-used MCP server framework. Mixing JavaScript / TypeScript for the MCP wrapper would buy nothing and add IPC. Your team's source code stays JS / TS; the indexer is a separate operational tool.

### Deployment shape

Single `docker-compose.yml` with three services:

- `postgres` — pgvector image, persistent volume for data
- `ollama` — model server, persistent volume for model cache
- `coco-wiki` — Python image running git poller + CocoIndex flows + MCP server in one process

Splitting MCP server out of `coco-wiki` is straightforward later if it needs to scale separately.

---

## 3. MCP tools

Each tool is a Python function decorated with `@mcp.tool()`. Args and return shapes:

```
search_wiki(query: str, limit: int = 5)
  → [{ wiki_path, title, section, content, code_refs[], score }]
  Hybrid (vector + BM25) over wiki_chunks. Used first by the agent.

get_implementation(ref: str, limit: int = 3)
  → [{ repo, file_path, language, symbol_name, kind, lines, content }]
  ref accepts:
    - "src/auth/middleware.ts"        (file path, suffix match)
    - "UserService"                   (symbol name)
    - "UserService.login"             (qualified symbol)
    - "repo:app1/UserService"         (repo-scoped)
  Resolution ladder: symbol exact → file path → search_code fallback.

search_code(query: str, repos?: list[str], languages?: list[str], limit: int = 5)
  → [{ repo, file_path, language, lines, content, score }]
  Hybrid retrieval (vector + BM25 + symbol) with reciprocal rank fusion.

find_symbol(name: str, kind?: str, repos?: list[str], limit: int = 10)
  → [{ repo, file_path, symbol_name, qualified_name, kind, lines, signature }]
  Exact / prefix lookup against symbols table.
  kind ∈ {function, class, interface, type, method, export}.

list_topics(repo?: str)
  → [{ wiki_path, title, summary, code_refs_count }]
  Top-level wiki pages — onboarding menu.

list_repos()
  → [{ name, url, kind, default_branch, last_indexed_at, file_count, chunk_count }]

get_file(repo: str, path: str, start_line?: int, end_line?: int)
  → { content, language, total_lines }
  Fetch raw source from the indexed working tree.
```

**Why this set:** mirrors the wiki → code agent flow. `search_wiki` is the entry point; `get_implementation` is the deterministic bridge from a wiki reference to actual code; `search_code` / `find_symbol` are the agent's fallbacks when the wiki doesn't cover something.

---

## 4. Data model (Postgres)

```sql
-- A repo registered in config.yml
CREATE TABLE repos (
  name           TEXT PRIMARY KEY,
  url            TEXT NOT NULL,
  default_branch TEXT NOT NULL DEFAULT 'main',
  kind           TEXT NOT NULL CHECK (kind IN ('code','wiki')),
  last_indexed_commit TEXT,
  last_indexed_at     TIMESTAMPTZ
);

-- Code chunk = a tree-sitter span (function / class / top-level block)
CREATE TABLE code_chunks (
  id            BIGSERIAL PRIMARY KEY,
  repo          TEXT NOT NULL REFERENCES repos(name),
  file_path     TEXT NOT NULL,
  language      TEXT NOT NULL,
  start_line    INT  NOT NULL,
  end_line      INT  NOT NULL,
  symbol_name   TEXT,                    -- enclosing symbol if any
  content       TEXT NOT NULL,
  content_tsv   tsvector
                GENERATED ALWAYS AS (to_tsvector('english', content)) STORED,
  embedding     VECTOR(768),             -- nomic-embed-text default
  content_hash  BYTEA NOT NULL,
  UNIQUE (repo, file_path, start_line, end_line)
);
CREATE INDEX ON code_chunks USING hnsw (embedding vector_cosine_ops);
CREATE INDEX ON code_chunks USING gin  (content_tsv);
CREATE INDEX ON code_chunks (repo, file_path);

-- Symbols extracted from JS / TS via tree-sitter queries
CREATE TABLE symbols (
  id             BIGSERIAL PRIMARY KEY,
  repo           TEXT NOT NULL REFERENCES repos(name),
  file_path      TEXT NOT NULL,
  name           TEXT NOT NULL,
  qualified_name TEXT,                   -- e.g. "UserService.login"
  kind           TEXT NOT NULL,          -- function|class|interface|type|export|method
  start_line     INT  NOT NULL,
  end_line       INT  NOT NULL,
  signature      TEXT,
  is_exported    BOOLEAN NOT NULL DEFAULT FALSE,
  UNIQUE (repo, file_path, qualified_name, start_line)
);
CREATE INDEX ON symbols (name);
CREATE INDEX ON symbols (qualified_name);
CREATE INDEX ON symbols (repo, file_path);

-- Wiki chunk = heading-split markdown section
CREATE TABLE wiki_chunks (
  id            BIGSERIAL PRIMARY KEY,
  repo          TEXT NOT NULL REFERENCES repos(name),
  wiki_path     TEXT NOT NULL,
  title         TEXT,                    -- H1 or filename
  section       TEXT,                    -- nearest heading
  heading_path  TEXT[],                  -- ["Checkout","Discounts","Stacking rules"]
  start_line    INT  NOT NULL,
  end_line      INT  NOT NULL,
  content       TEXT NOT NULL,
  content_tsv   tsvector
                GENERATED ALWAYS AS (to_tsvector('english', content)) STORED,
  embedding     VECTOR(768),
  frontmatter   JSONB NOT NULL DEFAULT '{}',
  content_hash  BYTEA NOT NULL,
  UNIQUE (repo, wiki_path, section, start_line)
);
CREATE INDEX ON wiki_chunks USING hnsw (embedding vector_cosine_ops);
CREATE INDEX ON wiki_chunks USING gin  (content_tsv);

-- Resolved links from wiki to code
CREATE TABLE links (
  id              BIGSERIAL PRIMARY KEY,
  wiki_chunk_id   BIGINT NOT NULL REFERENCES wiki_chunks(id) ON DELETE CASCADE,
  raw_ref         TEXT NOT NULL,         -- "[[UserService.login]]" or "src/x.ts"
  ref_kind        TEXT NOT NULL,         -- 'symbol' | 'path'
  resolved_repo   TEXT,
  resolved_path   TEXT,
  resolved_symbol_id BIGINT REFERENCES symbols(id) ON DELETE SET NULL,
  is_resolved     BOOLEAN NOT NULL,      -- false = broken link, surface in doctor
  UNIQUE (wiki_chunk_id, raw_ref)
);
```

Embedding dim 768 is the default for `nomic-embed-text`. We pin it in config so changing models forces a re-index. CocoIndex catches dimension changes anyway.

---

## 5. Retrieval

### `search_wiki` — RRF over two CTEs

```sql
WITH vec AS (
  SELECT id, ROW_NUMBER() OVER (ORDER BY embedding <=> :q_emb) rn
  FROM wiki_chunks ORDER BY embedding <=> :q_emb LIMIT 50
),
bm25 AS (
  SELECT id, ROW_NUMBER() OVER (ORDER BY ts_rank_cd(content_tsv, :q_tsq) DESC) rn
  FROM wiki_chunks WHERE content_tsv @@ :q_tsq LIMIT 50
)
SELECT w.*,
       COALESCE(1.0/(60+vec.rn),0) + COALESCE(1.0/(60+bm25.rn),0) AS score
FROM wiki_chunks w
LEFT JOIN vec  ON vec.id  = w.id
LEFT JOIN bm25 ON bm25.id = w.id
WHERE vec.id IS NOT NULL OR bm25.id IS NOT NULL
ORDER BY score DESC LIMIT :limit;
```

### `search_code` — RRF over three CTEs

Same shape with three CTEs: `vec`, `bm25`, `sym` (where `sym` joins `symbols.name ILIKE :q OR qualified_name ILIKE :q`). RRF fuses all three. Symbol matches receive a configurable score bonus.

### `get_implementation(ref)` — deterministic ladder, no fusion

1. If `ref` matches `symbols.qualified_name` (or `name`) exactly → return that symbol's chunk.
2. Else if `ref` matches `code_chunks.file_path` (suffix match) → return the file's top-level chunks.
3. Else fall back to `search_code(ref)`.

Wiki → code navigation is **deterministic** when the wiki author wrote `[[UserService.login]]` and a `UserService.login` symbol exists. No fuzzy guesses for known refs.

### Reranking

Deferred. If RRF metrics prove insufficient on the eval set, drop in `AnswerDotAI/rerankers` with a small cross-encoder for a final reranking pass over top-k candidates.

---

## 6. Chunking & symbol extraction

### Code chunks

CocoIndex's tree-sitter splitter produces structural chunks (function bodies, class bodies, top-level blocks). Fall back to line-window for unknown extensions. Default size: 800 tokens, 100 overlap.

### Symbol extraction

A tree-sitter query per language. v1 ships queries for JavaScript and TypeScript (the four grammars `javascript`, `jsx`, `typescript`, `tsx`).

**TypeScript / TSX (`.ts`, `.tsx`):**

```scheme
(function_declaration name: (identifier) @name) @def
(class_declaration name: (type_identifier) @name) @def
(interface_declaration name: (type_identifier) @name) @def
(type_alias_declaration name: (type_identifier) @name) @def
(enum_declaration name: (identifier) @name) @def
(method_definition name: (property_identifier) @name) @def
(public_field_definition name: (property_identifier) @name) @def
(export_statement) @export
```

**JavaScript / JSX (`.js`, `.jsx`, `.mjs`, `.cjs`):**

```scheme
(function_declaration name: (identifier) @name) @def
(generator_function_declaration name: (identifier) @name) @def
(class_declaration name: (identifier) @name) @def
(method_definition name: (property_identifier) @name) @def
(field_definition name: (property_identifier) @name) @def

;; const / let / var foo = function/arrow/class
(variable_declarator
  name: (identifier) @name
  value: [(arrow_function) (function_expression) (class)] ) @def

(export_statement) @export
```

The JS query covers the common idioms TS doesn't have to deal with: arrow-function exports, generator functions, and `module.exports` patterns (handled by walking `assignment_expression` nodes whose left side is `module.exports` or `exports.foo` — added as a fallback pass after the query runs).

Walked in Python with `py-tree-sitter` (grammars from `kreuzberg-dev/tree-sitter-language-pack`). Qualified names built by walking the parent chain (`Class.method`). About 150 LOC for both languages combined.

**Language detection:** by extension first (`.ts` → typescript, `.tsx` → tsx, `.js` → javascript, `.jsx` → jsx, `.mjs`/`.cjs` → javascript). For `.js` files containing JSX, the `javascript` grammar parses them with `expression_statement` errors around JSX — we detect this and re-parse with the `jsx` grammar. Files that fail both are stored as chunks with no symbols extracted.

### Wiki chunks

`markdown-it-py` token stream split on headings. Each chunk keeps `heading_path` (breadcrumb of ancestors). Frontmatter parsed via `python-frontmatter`.

### Wikilink extraction

Single regex run over chunk content:

```python
WIKILINK = re.compile(r'\[\[([^\]\|]+)(?:\|[^\]]+)?\]\]')
```

Each match becomes a `links` row. `code_refs:` from frontmatter does the same. Resolution against `symbols` happens in a second-stage CocoIndex transform after both flows finish.

---

## 7. Operational concerns

### Configuration (`config.yml`)

```yaml
embedding:
  provider: ollama
  model: nomic-embed-text
  base_url: http://ollama:11434

postgres:
  dsn: postgres://wiki:wiki@postgres:5432/wiki

poll_interval_minutes: 15

mcp:
  transport: sse        # or stdio
  port: 8765

repos:
  - name: wiki
    kind: wiki
    url: git@github.com:org/wiki.git
    branch: main
  - name: app
    kind: code
    url: git@github.com:org/app.git
    branch: main
```

### Deployment

Single `docker-compose.yml`:

- `postgres` — pgvector image, persistent volume.
- `ollama` — model server, persistent volume for model cache.
- `coco-wiki` — Python image running poller + flows + MCP server.

### Health & observability

- `/healthz` HTTP endpoint (DB ping, Ollama ping, last successful poll).
- Structured JSON logs via `structlog`.
- `coco-wiki doctor` CLI command — prints broken-link count, stale repos, last-indexed lag, embedding model check.
- Prometheus metrics endpoint deferred to v1.1.

### Failure modes

- **Broken `[[link]]`** — `links.is_resolved = false`, surfaced by `doctor`.
- **Repo fetch failure** — retry with backoff, log, skip this poll cycle, continue with other repos.
- **Embedding dimension mismatch** — caught by CocoIndex; flow refuses to start until config or schema match.
- **Ollama unreachable** — flows pause; MCP server keeps serving the last good index.

### Auth (v1)

None. Server bound to private network only. Documented as a constraint at the top of the README. Bearer tokens added in v1.1 if the network boundary changes.

### MCP transport

- **stdio** — for local dev (`docker exec -i coco-wiki mcp-server`).
- **SSE / HTTP** — for remote agents pointing at the central server.

---

## 8. Testing & evaluation

### Unit tests

- Symbol extractor — golden JS / TS files → expected symbol rows. Cover both languages with separate fixtures (`fixtures/symbols/ts/`, `fixtures/symbols/js/`).
- Wikilink regex — boundary cases (`[[a|b]]`, `[[a.b]]`, nested brackets).
- Link resolver — exact / qualified / path lookups.
- Retrieval SQL — fixture rows, expected ordering.

### Integration tests

CI spins up Postgres + Ollama in containers, indexes a fixture repo + fixture wiki, then:

- Calls every MCP tool, asserts shapes.
- Verifies a known wiki page can be found via `search_wiki`.
- Verifies `get_implementation` returns the expected symbol for a known `[[link]]`.

### Eval set

30 hand-written `(question, expected_wiki_path | expected_symbol)` pairs.

- CI fails if recall@3 drops below 0.85 on either set.
- Pairs grow over time; team adds one whenever a poor answer surfaces in real use.

### MCP smoke test

Connect with the official `mcp` Python client, list tools, call each one, verify tool names + arg schemas match the spec.

---

## 9. Open-source dependencies

| Concern | Library / Project | License | Notes |
|---|---|---|---|
| Indexing engine | `cocoindex` | Apache-2.0 | Incremental, AST chunking, Ollama via LiteLLM |
| Code flow seed | `cocoindex-io/realtime-codebase-indexing` | Apache-2.0 | Smallest reference; fork the flow file |
| JS / TS grammars | `tree-sitter-language-pack` (kreuzberg-dev) | MIT | Pre-compiled wheels; ships `javascript`, `jsx`, `typescript`, `tsx` |
| JS / TS parsing | `tree-sitter` (PyPI; upstream repo `tree-sitter/py-tree-sitter`) | MIT | Official Python bindings |
| MCP framework | `PrefectHQ/fastmcp` | Apache-2.0 | Active standalone, weekly releases |
| Frontmatter | `python-frontmatter` | MIT | Standard YAML frontmatter |
| Markdown tokenize | `markdown-it-py` + `mdit_py_plugins` | MIT | Heading-aware splitting |
| Wikilinks | hand-rolled regex | — | One line; no good lib exists |
| Postgres + vector | `pgvector` + `pgvector-python` | PostgreSQL / MIT | Vector + tsvector hybrid |
| Migrations | `alembic` + `pgvector.sqlalchemy` | MIT | Standard SQLAlchemy migrations |
| Hybrid retrieval | custom SQL CTE | — | Reference: `pgvector-python/examples/hybrid_search/rrf.py` |
| Reranker (optional) | `AnswerDotAI/rerankers` | Apache-2.0 | Deferred to v1.1 if needed |
| Logging | `structlog` | MIT | Structured JSON logs |
| Git operations | stdlib `subprocess` (preferred) | — | `GitPython` is in maintenance mode |

---

## 10. Risks & mitigations

| Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|
| Recall too low on real onboarding queries | Medium | High | Eval set in CI; reranker on standby |
| Wiki authors don't write `[[links]]` consistently | High | Medium | `doctor` reports unlinked pages; wiki-side lint hook |
| Embedding model swap forces full re-index | Medium | Medium | CocoIndex incrementality limits cost; document procedure |
| Postgres becomes single point of failure | Low | High | Standard Postgres backup + restore; HA out of scope for v1 |
| Tree-sitter symbol query misses JS / TS edge cases (decorators, generics, dynamic `module.exports`) | Medium | Low | Golden tests per language; add cases as found |
| GitPython resource leaks if used long-running | Low | Low | Use subprocess instead; cap at one-shot fetches |
| Trusted-network assumption violated | Low | High | Document; add bearer-token auth in v1.1 before exposing |

---

## 11. Out of scope (deferred, listed so we don't accidentally do them)

- Multi-language support beyond JavaScript / TypeScript.
- Cross-file find-references (would need SCIP / `scip-typescript`).
- Code-review / diff-aware tools (`explain_change`, blast-radius).
- Per-user / per-repo authorization.
- LLM-driven auto-extraction of wiki ↔ code links.
- A web UI for the wiki.
- Streaming / incremental responses from MCP tools.
- Webhook-driven indexing.

---

## 12. Rollout plan

1. **Phase 0 — sanity check:** Deploy `cocoindex-code` (`ccc mcp`) locally, validate the basic code-search experience.
2. **Phase 1 — code-only flow:** Postgres + pgvector + `code_flow` + `search_code` + `find_symbol`. Single repo. Local dev.
3. **Phase 2 — wiki flow:** `wiki_flow` + `search_wiki` + `get_implementation` + `links` + resolver. Multi-repo. Docker compose.
4. **Phase 3 — production deploy:** VM in trusted network, scheduled poller, MCP SSE endpoint, agent docs distributed to team.
5. **Phase 4 — hardening:** Eval CI, `doctor` polish, broken-link reporting, runbook.

Implementation plan to follow in a separate document via the `writing-plans` skill.
