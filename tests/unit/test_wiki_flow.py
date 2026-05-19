"""Test wiki flow."""

import datetime
import json
from pathlib import Path

from coco_wiki.flows.wiki_flow import WikiFlow, _json_safe


def _make_flow(tmp_path: Path) -> WikiFlow:
    return WikiFlow(
        repo_name="test",
        repo_path=tmp_path,
        db_dsn="postgresql://test:test@localhost:5432/test",
        embedding_config={"provider": "ollama", "model": "nomic-embed-text"},
    )


def test_wiki_flow_initialization():
    """Test wiki flow can be initialized."""
    flow = WikiFlow(
        repo_name="wiki",
        repo_path=Path("/tmp/wiki"),
        db_dsn="postgresql://test:test@localhost:5432/test",
        embedding_config={"provider": "ollama", "model": "nomic-embed-text"},
    )
    assert flow.repo_name == "wiki"


def test_iter_wiki_files_skips_vendored_dirs(tmp_path: Path):
    """File walker skips node_modules, .git, etc."""
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "intro.md").write_text("# Intro\n")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "x.md").write_text("# X\n")
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "y.md").write_text("# Y\n")

    flow = _make_flow(tmp_path)
    files = [f.relative_to(tmp_path).as_posix() for f in flow._iter_wiki_files()]
    assert "docs/intro.md" in files
    assert not any("node_modules" in f for f in files)
    assert not any(f.startswith(".git/") for f in files)


def test_iter_wiki_files_filters_by_extension(tmp_path: Path):
    """Only .md and .markdown files are returned."""
    (tmp_path / "page.md").write_text("# H\n")
    (tmp_path / "page.markdown").write_text("# H\n")
    (tmp_path / "code.ts").write_text("export {};\n")
    (tmp_path / "image.png").write_bytes(b"\x89PNG\r\n\x1a\n")

    flow = _make_flow(tmp_path)
    names = sorted(f.name for f in flow._iter_wiki_files())
    assert names == ["page.markdown", "page.md"]


def test_iter_wiki_files_skips_large_files(tmp_path: Path):
    """Files over 1MB are skipped."""
    (tmp_path / "small.md").write_text("# H\n")
    big = tmp_path / "big.md"
    big.write_text("# Big\n\n" + ("x" * (1024 * 1024 + 100)) + "\n")

    flow = _make_flow(tmp_path)
    names = [f.name for f in flow._iter_wiki_files()]
    assert "small.md" in names
    assert "big.md" not in names


def test_json_safe_coerces_dates(tmp_path: Path):
    """Frontmatter with datetime values doesn't crash JSONB serialization."""
    fm = {
        "title": "Foo",
        "created": datetime.date(2024, 1, 15),
        "updated": datetime.datetime(2024, 1, 15, 12, 30, 45),
        "tags": ["a", "b"],
        "nested": {"date": datetime.date(2024, 2, 1)},
    }
    safe = _json_safe(fm)
    # Round-trip through JSON to confirm everything is serializable.
    serialized = json.dumps(safe)
    deserialized = json.loads(serialized)
    assert deserialized["created"] == "2024-01-15"
    assert deserialized["updated"] == "2024-01-15T12:30:45"
    assert deserialized["tags"] == ["a", "b"]
    assert deserialized["nested"]["date"] == "2024-02-01"
