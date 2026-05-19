"""Test retrieval SQL builders.

These tests intentionally exercise only the pure-Python SQL string
builders in :mod:`coco_wiki.retrieval.sql`. They never connect to a
database and never call out to an embedding provider; that is the
job of integration tests.

The asserts target *behavioral* properties of the generated SQL:

- bind parameters used everywhere (no f-string interpolation of values),
- both vector-distance and BM25 CTEs present,
- English ``tsquery`` matches the column's generated language,
- repo / language filters are NULL-safe.
"""

from __future__ import annotations

from coco_wiki.retrieval.sql import (
    CANDIDATE_POOL_SIZE,
    RRF_K,
    build_code_search_query,
    build_wiki_search_query,
)


def test_build_wiki_search_query_no_repo_filter():
    sql, params = build_wiki_search_query(limit=5)
    assert "WITH" in sql
    assert "vec" in sql
    assert "bm25" in sql
    assert "wiki_chunks" in sql
    # Bind params must be present, not f-string interpolated.
    assert ":embedding" in sql
    assert ":query_text" in sql
    assert ":limit" in sql
    assert ":pool" in sql
    assert ":rrf_k" in sql

    # Required params after merge.
    assert "limit" in params
    assert params["limit"] == 5
    assert params["pool"] == CANDIDATE_POOL_SIZE
    assert params["rrf_k"] == RRF_K
    # repo slot should be present (None) so the NULL-safe predicate works.
    assert params.get("repo") is None


def test_build_wiki_search_query_with_repo_filter():
    sql, params = build_wiki_search_query(limit=10, repo="wiki")
    assert ":repo" in sql
    assert params.get("repo") == "wiki"
    assert params["limit"] == 10


def test_build_wiki_search_query_uses_vector_cast():
    sql, _ = build_wiki_search_query(limit=5)
    # The embedding bind must be cast to ``vector`` so pgvector's
    # cosine operator gets a typed operand.
    assert "CAST(:embedding AS vector)" in sql
    # Cosine-distance operator from pgvector.
    assert "<=>" in sql


def test_build_code_search_query_three_ctes():
    sql, params = build_code_search_query(limit=5)
    assert "vec" in sql
    assert "bm25" in sql
    assert "sym" in sql
    assert "symbols" in sql
    assert "code_chunks" in sql
    assert ":symbol_bonus" in sql
    assert params["symbol_bonus"] == 2.0
    assert ":rrf_k" in sql
    assert params["rrf_k"] == RRF_K


def test_build_code_search_query_with_filters():
    sql, params = build_code_search_query(
        limit=5,
        repos=["app", "lib"],
        languages=["typescript", "javascript"],
    )
    assert ":repos" in sql
    assert ":languages" in sql
    assert params["repos"] == ["app", "lib"]
    assert params["languages"] == ["typescript", "javascript"]


def test_build_code_search_query_null_filters():
    sql, params = build_code_search_query(limit=5)
    # NULL-safe filter present even when no list is supplied.
    assert ":repos::text[] IS NULL" in sql
    assert ":languages::text[] IS NULL" in sql
    assert params["repos"] is None
    assert params["languages"] is None


def test_uses_english_tsquery():
    """All BM25 calls must use the English tsquery to match the column language."""
    sql, _ = build_wiki_search_query(limit=5)
    assert "plainto_tsquery('english'" in sql

    sql, _ = build_code_search_query(limit=5)
    assert "plainto_tsquery('english'" in sql


def test_no_string_interpolation_of_values():
    """No f-string interpolation of caller values may leak into SQL output."""
    queries = (
        build_wiki_search_query(limit=5),
        build_wiki_search_query(limit=5, repo="some-repo"),
        build_code_search_query(limit=5),
        build_code_search_query(
            limit=5, repos=["some-repo"], languages=["typescript"]
        ),
        build_code_search_query(limit=5, symbol_bonus=3.5),
    )
    for sql, _ in queries:
        # Vector literal must be a bind param, never inlined.
        assert "[0." not in sql
        # Embedding must always be referenced via the bind.
        assert ":embedding" in sql
        # rrf_k and symbol_bonus must be binds, never literals.
        assert ":rrf_k" in sql
        # No literal numbers like "/ (60 +" sneaking in for rrf_k.
        assert "/ (60 +" not in sql
        assert "/(60 +" not in sql

    # Caller-provided repo string must NOT appear as a literal.
    sql, _ = build_wiki_search_query(limit=5, repo="some-repo")
    assert "'some-repo'" not in sql

    sql, _ = build_code_search_query(limit=5, repos=["some-repo"])
    assert "'some-repo'" not in sql


def test_symbol_bonus_is_configurable():
    sql, params = build_code_search_query(limit=5, symbol_bonus=3.5)
    assert params["symbol_bonus"] == 3.5
    # Still a bind, not interpolated.
    assert "3.5" not in sql


def test_code_search_symbol_pattern_is_bind():
    """The symbol ILIKE pattern is built Python-side and bound, not interpolated."""
    sql, params = build_code_search_query(limit=5)
    assert ":symbol_pattern" in sql
    # The actual pattern value is supplied at runtime by the service,
    # so the builder does not pre-fill it. Document this by asserting
    # the slot is reserved (key present) but value is None.
    assert "symbol_pattern" in params
    assert params["symbol_pattern"] is None


def test_rrf_formula_uses_bound_constant():
    """RRF score must be ``1.0 / (rrf_k + rn)`` with rrf_k bound."""
    sql, _ = build_wiki_search_query(limit=5)
    assert "1.0 / (:rrf_k +" in sql or "1.0/(:rrf_k +" in sql

    sql, _ = build_code_search_query(limit=5)
    assert "1.0 / (:rrf_k +" in sql or "1.0/(:rrf_k +" in sql


def test_vector_literal_format():
    """Embedding floats are formatted with 6 decimal places of precision.

    6 decimals is sufficient for cosine ranking on nomic-embed-text
    (768-dim float32 outputs); locking the format here so it doesn't
    silently shift between releases.
    """
    from coco_wiki.retrieval.sql import _vector_literal
    assert _vector_literal([0.1, -0.2, 0.0]) == "[0.100000,-0.200000,0.000000]"
    assert _vector_literal([1.0]) == "[1.000000]"
    assert _vector_literal([]) == "[]"
