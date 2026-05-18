"""Test code flow."""

from pathlib import Path

import httpx
import pytest

from coco_wiki.flows.code_flow import CodeFlow


def _make_flow(tmp_path: Path) -> CodeFlow:
    return CodeFlow(
        repo_name="test",
        repo_path=tmp_path,
        db_dsn="postgresql://test:test@localhost:5432/test",
        embedding_config={"provider": "ollama", "model": "nomic-embed-text"},
    )


def test_code_flow_initialization():
    """Test code flow can be initialized."""
    flow = CodeFlow(
        repo_name="test-repo",
        repo_path=Path("/tmp/test-repo"),
        db_dsn="postgresql://test:test@localhost:5432/test",
        embedding_config={"provider": "ollama", "model": "nomic-embed-text"},
    )
    assert flow.repo_name == "test-repo"


def test_chunk_lines_empty_content(tmp_path: Path):
    """Empty content produces no chunks."""
    flow = _make_flow(tmp_path)
    chunks = flow._chunk_lines("")
    assert chunks == []


def test_chunk_lines_single_chunk(tmp_path: Path):
    """Content shorter than chunk_size produces one chunk."""
    flow = _make_flow(tmp_path)
    text = "\n".join(f"line {i}" for i in range(10))
    chunks = flow._chunk_lines(text)
    assert len(chunks) == 1
    assert chunks[0].start_line == 1
    assert chunks[0].end_line == 10
    assert "line 0" in chunks[0].content
    assert "line 9" in chunks[0].content


def test_chunk_lines_overlap(tmp_path: Path):
    """Multi-chunk content has correct overlap and line numbers."""
    flow = _make_flow(tmp_path)
    # 200 lines: with chunk_size=80, overlap=10, expect chunks at:
    #   1..80, 71..150, 141..200
    text = "\n".join(f"line {i}" for i in range(200))
    chunks = flow._chunk_lines(text)
    assert len(chunks) >= 2
    # First chunk starts at line 1
    assert chunks[0].start_line == 1
    # Each subsequent chunk should overlap with the previous one
    for i in range(1, len(chunks)):
        assert chunks[i].start_line < chunks[i - 1].end_line
        # Strictly increasing start line
        assert chunks[i].start_line > chunks[i - 1].start_line


def test_detect_language_javascript_typescript(tmp_path: Path):
    """JS/TS extensions map to canonical language names."""
    flow = _make_flow(tmp_path)
    assert flow._detect_language(Path("foo.ts")) == "typescript"
    assert flow._detect_language(Path("foo.tsx")) == "tsx"
    assert flow._detect_language(Path("foo.js")) == "javascript"
    assert flow._detect_language(Path("foo.mjs")) == "javascript"
    assert flow._detect_language(Path("foo.cjs")) == "javascript"


def test_detect_language_unknown_extension(tmp_path: Path):
    """Unknown extension returns None."""
    flow = _make_flow(tmp_path)
    assert flow._detect_language(Path("foo.unknown")) is None


def test_iter_code_files_skips_node_modules(tmp_path: Path):
    """File walker skips node_modules and similar vendored dirs."""
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "foo.ts").write_text("export {};\n")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "x.ts").write_text("export {};\n")
    (tmp_path / "dist").mkdir()
    (tmp_path / "dist" / "bundle.ts").write_text("export {};\n")

    flow = _make_flow(tmp_path)
    files = list(flow._iter_code_files())
    rel_files = [f.relative_to(tmp_path).as_posix() for f in files]
    assert "src/foo.ts" in rel_files
    assert not any("node_modules" in f for f in rel_files)
    assert not any("dist/" in f for f in rel_files)


def test_iter_code_files_filters_by_extension(tmp_path: Path):
    """Only known code extensions are returned."""
    (tmp_path / "code.ts").write_text("export {};\n")
    (tmp_path / "doc.md").write_text("# heading\n")
    (tmp_path / "image.png").write_bytes(b"\x89PNG\r\n\x1a\n")

    flow = _make_flow(tmp_path)
    files = list(flow._iter_code_files())
    rel_files = [f.name for f in files]
    assert "code.ts" in rel_files
    assert "doc.md" not in rel_files
    assert "image.png" not in rel_files


def test_iter_code_files_skips_large_files(tmp_path: Path):
    """Files over 1MB are skipped."""
    (tmp_path / "small.ts").write_text("export {};\n")
    big = tmp_path / "big.ts"
    big.write_text("// " + ("x" * (1024 * 1024 + 100)) + "\n")

    flow = _make_flow(tmp_path)
    files = list(flow._iter_code_files())
    names = [f.name for f in files]
    assert "small.ts" in names
    assert "big.ts" not in names


class _FakeResponse:
    def __init__(self, payload: dict) -> None:
        self._payload = payload
        self.status_code = 200

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict:
        return self._payload


def test_embed_dimension_mismatch_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
):
    """_embed raises if Ollama returns the wrong number of dimensions."""
    flow = _make_flow(tmp_path)

    def fake_post(url: str, json: dict, timeout: float) -> _FakeResponse:
        return _FakeResponse({"embedding": [0.1, 0.2, 0.3]})

    monkeypatch.setattr(httpx, "post", fake_post)

    with pytest.raises(RuntimeError, match="dimension"):
        flow._embed("hello")


def test_embed_empty_response_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
):
    """_embed raises if Ollama returns no embedding."""
    flow = _make_flow(tmp_path)

    def fake_post(url: str, json: dict, timeout: float) -> _FakeResponse:
        return _FakeResponse({})

    monkeypatch.setattr(httpx, "post", fake_post)

    with pytest.raises(RuntimeError):
        flow._embed("hello")
