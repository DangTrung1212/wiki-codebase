"""Embedding helper shared across indexing flows.

Both ``CodeFlow`` and ``WikiFlow`` need to turn a chunk of text into a
fixed-dimensional embedding vector and persist it. The HTTP request,
provider switch, and dimension guard are identical across them, so
they live here. Each flow keeps a thin ``_embed`` instance method that
delegates to :func:`embed_text` so monkeypatching ``httpx.post`` in
tests keeps working.

Currently only ``provider=ollama`` is implemented; batching, retries,
and concurrency are intentionally out of scope for v1.
"""

from __future__ import annotations

from typing import Any

import httpx


def embed_text(text: str, embedding_config: dict[str, Any]) -> list[float]:
    """Embed ``text`` using the provider described by ``embedding_config``.

    Args:
        text: The raw text to embed.
        embedding_config: Provider settings. Recognised keys:
            ``provider`` (default ``"ollama"``), ``base_url``
            (default ``"http://localhost:11434"``), ``model``
            (default ``"nomic-embed-text"``), ``dimensions``
            (default ``768``).

    Returns:
        The embedding vector as a list of floats.

    Raises:
        NotImplementedError: if the provider is not ``ollama``.
        RuntimeError: if Ollama returns no embedding, or returns one of
            the wrong dimensionality. The schema's ``Vector(768)``
            column would otherwise fail mid-commit after embedding many
            chunks, so we fail fast on the first chunk instead.
    """
    provider = embedding_config.get("provider", "ollama")
    if provider != "ollama":
        raise NotImplementedError(f"unsupported embedding provider: {provider}")

    base_url = embedding_config.get(
        "base_url", "http://localhost:11434"
    ).rstrip("/")
    model = embedding_config.get("model", "nomic-embed-text")
    expected_dims = embedding_config.get("dimensions", 768)

    response = httpx.post(
        f"{base_url}/api/embeddings",
        json={"model": model, "prompt": text},
        timeout=60.0,
    )
    response.raise_for_status()
    data = response.json()
    embedding = data.get("embedding")
    if not isinstance(embedding, list) or not embedding:
        raise RuntimeError(f"Ollama returned empty embedding for model {model!r}")
    if not all(isinstance(v, (int, float)) for v in embedding):
        raise RuntimeError(
            f"Ollama returned non-numeric embedding for model {model!r}"
        )

    if len(embedding) != expected_dims:
        raise RuntimeError(
            f"Embedding dimension mismatch: model {model!r} returned "
            f"{len(embedding)} dimensions, but schema expects {expected_dims}. "
            f"Update Vector(...) in models.py and the migration before "
            f"changing models."
        )

    return [float(v) for v in embedding]
