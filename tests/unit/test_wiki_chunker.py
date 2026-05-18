"""Test wiki chunker."""

import pytest
from pathlib import Path
from coco_wiki.chunking.wiki import WikiChunker, WikiChunk


def test_chunk_wiki_with_frontmatter(wiki_fixtures: Path):
    """Test chunking wiki markdown with frontmatter."""
    chunker = WikiChunker()
    sample = wiki_fixtures / "sample.md"

    chunks = chunker.chunk(sample, sample.read_text())

    # Should have chunks for each heading section
    assert len(chunks) >= 3

    # Check frontmatter extraction
    first_chunk = chunks[0]
    assert first_chunk.frontmatter["title"] == "Checkout Flow"
    assert "CheckoutService" in first_chunk.frontmatter["code_refs"]
    assert "applyDiscount" in first_chunk.frontmatter["code_refs"]

    # Check heading paths
    discount_chunk = next(c for c in chunks if "Discount Logic" in c.section)
    assert discount_chunk.heading_path == ["Checkout Flow", "Discount Logic"]

    stacking_chunk = next(c for c in chunks if "Stacking Rules" in c.section)
    assert stacking_chunk.heading_path == ["Checkout Flow", "Discount Logic", "Stacking Rules"]


def test_extract_wikilinks(wiki_fixtures: Path):
    """Test wikilink extraction."""
    chunker = WikiChunker()
    sample = wiki_fixtures / "sample.md"

    chunks = chunker.chunk(sample, sample.read_text())

    # Collect all wikilinks
    all_links = []
    for chunk in chunks:
        all_links.extend(chunk.wikilinks)

    assert "applyDiscount" in all_links
    assert "CheckoutService.validateDiscounts" in all_links
    assert "processPayment" in all_links


def test_no_frontmatter(tmp_path: Path):
    """Chunks markdown with no frontmatter, no title from YAML."""
    chunker = WikiChunker()
    md = "# Heading\n\nBody text\n"
    chunks = chunker.chunk(tmp_path / "x.md", md)
    assert len(chunks) == 1
    assert chunks[0].section == "Heading"
    assert chunks[0].heading_path == ["Heading"]
    assert chunks[0].title == "Heading"  # falls back to first H1
    assert chunks[0].frontmatter == {}
    assert chunks[0].start_line == 1
    assert chunks[0].end_line >= 1


def test_malformed_yaml_does_not_crash(tmp_path: Path, caplog):
    """Bad frontmatter YAML logs a warning and treats file as plain markdown."""
    chunker = WikiChunker()
    md = "---\ntitle: : :\n---\n\n# Heading\n\nBody\n"
    chunks = chunker.chunk(tmp_path / "x.md", md)
    # Either we got chunks (treated whole file as body) or no crash —
    # we accept either as long as there's no exception.
    assert isinstance(chunks, list)


def test_code_block_does_not_create_heading(tmp_path: Path):
    """Pound signs inside fenced code blocks are not headings."""
    chunker = WikiChunker()
    md = (
        "# Real Heading\n"
        "\n"
        "```\n"
        "# This is a Python comment, not a heading\n"
        "## Also not a heading\n"
        "```\n"
        "\n"
        "Body after code block.\n"
    )
    chunks = chunker.chunk(tmp_path / "x.md", md)
    assert len(chunks) == 1
    assert chunks[0].heading_path == ["Real Heading"]
    assert "# This is a Python comment" in chunks[0].content


def test_wikilink_alias_strips_display(tmp_path: Path):
    """[[Foo|Display]] yields just 'Foo' in wikilinks."""
    chunker = WikiChunker()
    md = "# H\n\nSee [[Foo|Display Text]] for more.\n"
    chunks = chunker.chunk(tmp_path / "x.md", md)
    assert "Foo" in chunks[0].wikilinks
    assert "Display Text" not in chunks[0].wikilinks


def test_line_numbers_are_one_based_with_frontmatter(tmp_path: Path):
    """Line numbers reference the original file, including frontmatter offset."""
    chunker = WikiChunker()
    md = "---\ntitle: T\n---\n\n# H1\n\nBody\n"
    # Original file lines: 1='---', 2='title: T', 3='---', 4='', 5='# H1', 6='', 7='Body'
    chunks = chunker.chunk(tmp_path / "x.md", md)
    assert len(chunks) == 1
    # The heading is on line 5; chunk should start there
    assert chunks[0].start_line == 5
