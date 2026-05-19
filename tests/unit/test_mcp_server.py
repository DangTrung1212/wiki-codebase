"""Test MCP server factory and tool registration.

Construction is exercised against a non-running DSN — SQLAlchemy's
``create_engine`` is lazy, so no connection is made until a tool runs
SQL. The 7 tool callables themselves all touch the database and are
covered by integration tests in a later task; here we only assert the
server's public structure.
"""

from __future__ import annotations

import pytest
from fastmcp import FastMCP

from coco_wiki.mcp.server import _slice_content_to_range, create_mcp_server


DUMMY_DSN = "postgresql://test:test@localhost:5432/test"
EMBED_CFG = {"provider": "ollama", "model": "nomic-embed-text"}


@pytest.fixture
def mcp_server() -> FastMCP:
    """Build a server with a non-running DSN."""
    return create_mcp_server(db_dsn=DUMMY_DSN, embedding_config=EMBED_CFG)


def test_create_mcp_server_returns_fastmcp_instance(mcp_server: FastMCP) -> None:
    """Factory produces a FastMCP server."""
    assert isinstance(mcp_server, FastMCP)


def test_create_mcp_server_has_name(mcp_server: FastMCP) -> None:
    """Server is named for downstream clients."""
    assert mcp_server.name == "coco-wiki"


@pytest.mark.asyncio
async def test_all_seven_tools_registered(mcp_server: FastMCP) -> None:
    """The 7 spec-required tools are registered."""
    expected = {
        "search_wiki",
        "get_implementation",
        "search_code",
        "find_symbol",
        "list_topics",
        "list_repos",
        "get_file",
    }
    tools = await mcp_server.list_tools()
    actual = {tool.name for tool in tools}
    assert expected.issubset(actual), (
        f"missing: {expected - actual}, extra: {actual - expected}"
    )


@pytest.mark.asyncio
async def test_tool_descriptions_populated(mcp_server: FastMCP) -> None:
    """Every registered tool has a non-empty description (FastMCP uses docstrings)."""
    tools = await mcp_server.list_tools()
    for tool in tools:
        desc = tool.description
        assert desc and desc.strip(), f"tool {tool.name} has empty description"


@pytest.mark.asyncio
async def test_search_wiki_schema_has_expected_params(mcp_server: FastMCP) -> None:
    """``search_wiki`` exposes ``query``, ``limit``, ``repo`` parameters."""
    tools = {tool.name: tool for tool in await mcp_server.list_tools()}
    schema = tools["search_wiki"].parameters
    properties = schema.get("properties", {})
    assert {"query", "limit", "repo"}.issubset(properties.keys())


@pytest.mark.asyncio
async def test_get_file_schema_has_expected_params(mcp_server: FastMCP) -> None:
    """``get_file`` exposes ``repo``, ``path``, ``start_line``, ``end_line``."""
    tools = {tool.name: tool for tool in await mcp_server.list_tools()}
    schema = tools["get_file"].parameters
    properties = schema.get("properties", {})
    assert {"repo", "path", "start_line", "end_line"}.issubset(properties.keys())


def test_slice_content_trims_leading_lines() -> None:
    """Lines before ``requested_start`` are dropped from the assembled content."""
    content = "L45\nL46\nL47\nL48\nL49\nL50"
    sliced = _slice_content_to_range(
        content=content,
        assembled_start=45,
        requested_start=48,
        requested_end=50,
    )
    assert sliced == "L48\nL49\nL50"


def test_slice_content_trims_trailing_lines() -> None:
    """Lines after ``requested_end`` are dropped from the assembled content."""
    content = "L45\nL46\nL47\nL48\nL49\nL50"
    sliced = _slice_content_to_range(
        content=content,
        assembled_start=45,
        requested_start=45,
        requested_end=47,
    )
    assert sliced == "L45\nL46\nL47"


def test_slice_content_trims_both_ends() -> None:
    """Both leading and trailing lines outside the window are dropped."""
    content = "L45\nL46\nL47\nL48\nL49\nL50\nL51\nL52"
    sliced = _slice_content_to_range(
        content=content,
        assembled_start=45,
        requested_start=47,
        requested_end=49,
    )
    assert sliced == "L47\nL48\nL49"


def test_slice_content_clamps_beyond_file() -> None:
    """Requesting lines past the assembled content yields whatever exists."""
    content = "L1\nL2\nL3"
    sliced = _slice_content_to_range(
        content=content,
        assembled_start=1,
        requested_start=2,
        requested_end=10,
    )
    assert sliced == "L2\nL3"


def test_slice_content_range_entirely_before_window() -> None:
    """A requested range that ends before ``assembled_start`` returns empty."""
    content = "L10\nL11\nL12"
    sliced = _slice_content_to_range(
        content=content,
        assembled_start=10,
        requested_start=1,
        requested_end=5,
    )
    assert sliced == ""


def test_slice_content_reversed_range_returns_empty() -> None:
    """A reversed range (``requested_start > requested_end``) yields empty content."""
    content = "L1\nL2\nL3"
    sliced = _slice_content_to_range(
        content=content,
        assembled_start=1,
        requested_start=3,
        requested_end=1,
    )
    assert sliced == ""


def test_slice_content_range_starts_before_window() -> None:
    """A range that starts before ``assembled_start`` clamps to the window."""
    content = "L10\nL11\nL12"
    sliced = _slice_content_to_range(
        content=content,
        assembled_start=10,
        requested_start=1,
        requested_end=11,
    )
    assert sliced == "L10\nL11"
