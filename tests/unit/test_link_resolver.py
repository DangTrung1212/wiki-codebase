"""Test link resolver parser.

Only ``parse_ref`` is exercised here; ``resolve_*`` methods hit the
database and are covered by integration tests in a later task. The
DSN used to instantiate the resolver does not need to point at a
running database — SQLAlchemy's ``create_engine`` is lazy, so no
connection is made until a method that runs SQL is called.
"""

from __future__ import annotations

import pytest

from coco_wiki.linker.resolver import LinkResolver, ResolvedLink, _escape_like

DUMMY_DSN = "postgresql://test:test@localhost:5432/test"


@pytest.fixture
def resolver() -> LinkResolver:
    """Return a resolver wired to a non-running DSN.

    Tests in this file never call methods that hit the database, so a
    DSN that points nowhere is fine: ``create_engine`` is lazy.
    """
    return LinkResolver(db_dsn=DUMMY_DSN)


def test_parse_ref_bare_identifier(resolver: LinkResolver) -> None:
    """A bare identifier is a symbol reference."""
    ref = resolver.parse_ref("UserService")
    assert ref == {"kind": "symbol", "name": "UserService"}


def test_parse_ref_qualified_symbol(resolver: LinkResolver) -> None:
    """``Foo.bar`` is a qualified symbol reference."""
    ref = resolver.parse_ref("UserService.login")
    assert ref == {"kind": "symbol", "qualified_name": "UserService.login"}


def test_parse_ref_file_path(resolver: LinkResolver) -> None:
    """A ref with a slash AND a dotted last segment is a path."""
    ref = resolver.parse_ref("src/auth/middleware.ts")
    assert ref == {"kind": "path", "path": "src/auth/middleware.ts"}


def test_parse_ref_repo_scoped_bare(resolver: LinkResolver) -> None:
    """``repo:<repo>/<bare>`` is a repo-scoped symbol."""
    ref = resolver.parse_ref("repo:app/UserService")
    assert ref == {"kind": "symbol", "repo": "app", "name": "UserService"}


def test_parse_ref_repo_scoped_qualified(resolver: LinkResolver) -> None:
    """``repo:<repo>/<Foo.bar>`` is a repo-scoped qualified symbol."""
    ref = resolver.parse_ref("repo:app/UserService.login")
    assert ref == {
        "kind": "symbol",
        "repo": "app",
        "qualified_name": "UserService.login",
    }


def test_parse_ref_repo_scoped_path(resolver: LinkResolver) -> None:
    """``repo:<repo>/<src/file.ts>`` is a repo-scoped path.

    The repo-scoped branch must apply the same path-vs-symbol heuristic
    as the unscoped branch (slash + dotted last segment), otherwise
    callers cannot scope path lookups by repo.
    """
    ref = resolver.parse_ref("repo:foo/src/auth.ts")
    assert ref == {"kind": "path", "repo": "foo", "path": "src/auth.ts"}


def test_parse_ref_strips_whitespace(resolver: LinkResolver) -> None:
    """Surrounding whitespace is trimmed before parsing."""
    ref = resolver.parse_ref("  UserService  ")
    assert ref == {"kind": "symbol", "name": "UserService"}


def test_parse_ref_dot_without_slash_is_symbol(resolver: LinkResolver) -> None:
    """``foo.md`` has a dot but no slash → treat as a qualified symbol.

    This is a deliberate design choice: a ref like ``foo.md`` is
    ambiguous, but without a slash we cannot distinguish it from
    ``Module.method``. The path branch requires a slash so single-
    segment dotted refs fall through to the qualified-symbol branch.
    Callers that mean "the file ``foo.md`` at the repo root" should
    use ``./foo.md`` or ``repo:<repo>/foo.md``... but even the latter
    has no slash in ``rest``, so it also classifies as a symbol. This
    test pins the current behaviour so it doesn't change silently.
    """
    ref = resolver.parse_ref("foo.md")
    assert ref == {"kind": "symbol", "qualified_name": "foo.md"}


def test_parse_ref_repo_scoped_empty_rest(resolver: LinkResolver) -> None:
    """``repo:foo/`` (empty rest) parses as a repo with empty symbol name.

    The resolver treats this as an unresolvable symbol; the database
    lookup will simply find nothing.
    """
    ref = resolver.parse_ref("repo:foo/")
    assert ref == {"kind": "symbol", "repo": "foo", "name": ""}


def test_parse_ref_repo_scoped_no_slash(resolver: LinkResolver) -> None:
    """``repo:foo`` (no slash after the prefix) → repo with empty rest."""
    ref = resolver.parse_ref("repo:foo")
    assert ref == {"kind": "symbol", "repo": "foo", "name": ""}


def test_resolved_link_dataclass_fields() -> None:
    """ResolvedLink must expose the documented public fields."""
    link = ResolvedLink(
        raw_ref="X",
        ref_kind="symbol",
        resolved_repo=None,
        resolved_path=None,
        resolved_symbol_id=None,
        is_resolved=False,
    )
    assert link.raw_ref == "X"
    assert link.ref_kind == "symbol"
    assert link.resolved_repo is None
    assert link.resolved_path is None
    assert link.resolved_symbol_id is None
    assert link.is_resolved is False


# ---- _escape_like helper -------------------------------------------------


def test_escape_like_escapes_underscore() -> None:
    """``_`` is a LIKE wildcard and must be escaped."""
    assert _escape_like("user_service.py") == r"user\_service.py"


def test_escape_like_escapes_percent() -> None:
    """``%`` is a LIKE wildcard and must be escaped."""
    assert _escape_like("100%off.md") == r"100\%off.md"


def test_escape_like_escapes_backslash_first() -> None:
    """The escape character itself must be doubled before escaping wildcards."""
    assert _escape_like(r"a\b") == r"a\\b"


def test_escape_like_passthrough_for_plain_strings() -> None:
    """Strings without metacharacters are returned unchanged."""
    assert _escape_like("plain") == "plain"


# ---- additional parse_ref edge cases -------------------------------------


def test_parse_ref_empty_string() -> None:
    """Empty string is classified as a symbol with empty name (pin behavior)."""
    resolver = LinkResolver(db_dsn=DUMMY_DSN)
    ref = resolver.parse_ref("")
    assert ref == {"kind": "symbol", "name": ""}


def test_parse_ref_whitespace_only() -> None:
    """Whitespace-only input strips to an empty-name symbol."""
    resolver = LinkResolver(db_dsn=DUMMY_DSN)
    ref = resolver.parse_ref("   ")
    assert ref == {"kind": "symbol", "name": ""}


def test_parse_ref_repo_scoped_multi_segment_path() -> None:
    """repo:foo/a/b/c.ts -> path scoped to repo foo."""
    resolver = LinkResolver(db_dsn=DUMMY_DSN)
    ref = resolver.parse_ref("repo:foo/a/b/c.ts")
    assert ref == {"kind": "path", "repo": "foo", "path": "a/b/c.ts"}


def test_parse_ref_multi_dot_qualified_name() -> None:
    """Foo.bar.baz is treated as a fully qualified symbol name."""
    resolver = LinkResolver(db_dsn=DUMMY_DSN)
    ref = resolver.parse_ref("Foo.bar.baz")
    assert ref == {"kind": "symbol", "qualified_name": "Foo.bar.baz"}


# ---- _collect_refs helper ------------------------------------------------


def test_collect_refs_extracts_wikilinks_from_content() -> None:
    """Wikilinks inside chunk content become refs."""
    refs = LinkResolver._collect_refs(
        content="See [[UserService]] and [[CheckoutService.run]] for details.",
        frontmatter_value={},
    )
    assert "UserService" in refs
    assert "CheckoutService.run" in refs


def test_collect_refs_merges_frontmatter_code_refs() -> None:
    """code_refs from frontmatter are included alongside wikilinks."""
    refs = LinkResolver._collect_refs(
        content="No links here.",
        frontmatter_value={"code_refs": ["Foo", "Bar.baz"]},
    )
    assert set(refs) >= {"Foo", "Bar.baz"}


def test_collect_refs_dedupes_preserving_first_seen_order() -> None:
    """Duplicates are removed; first occurrence wins."""
    refs = LinkResolver._collect_refs(
        content="[[A]] [[B]] [[A]]",
        frontmatter_value={"code_refs": ["B", "C"]},
    )
    assert refs == ["A", "B", "C"]


def test_collect_refs_ignores_non_string_code_refs() -> None:
    """Non-string entries in code_refs are silently dropped."""
    refs = LinkResolver._collect_refs(
        content="",
        frontmatter_value={"code_refs": ["Good", 42, None, {"x": 1}]},
    )
    assert refs == ["Good"]


def test_collect_refs_handles_non_dict_frontmatter() -> None:
    """Non-dict frontmatter (e.g., None) yields only content wikilinks."""
    refs = LinkResolver._collect_refs(
        content="[[Only]]",
        frontmatter_value=None,
    )
    assert refs == ["Only"]


def test_collect_refs_handles_non_list_code_refs() -> None:
    """code_refs that isn't a list (typo: code_refs: 'Foo') is dropped silently."""
    refs = LinkResolver._collect_refs(
        content="",
        frontmatter_value={"code_refs": "Foo"},
    )
    assert refs == []
