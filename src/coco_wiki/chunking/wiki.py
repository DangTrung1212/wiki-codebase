"""Wiki markdown chunker.

Chunks a wiki markdown document by heading structure. Each chunk
corresponds to a heading and the body text that follows it (until
the next heading at the same or shallower level). The chunk's
``heading_path`` is the list of heading texts from the document
root down to and including the chunk's own heading.

The chunker also extracts:
- YAML frontmatter (attached to every chunk so consumers always
  have access to page-level metadata).
- ``[[wikilink]]`` references inside the chunk body. The pipe form
  ``[[target|alias]]`` is supported; only the target is captured.

Fenced code blocks (```` ``` ```` or ``~~~``) are respected: lines
beginning with ``#`` inside a fence are treated as content, not as
headings.

Malformed YAML frontmatter does not crash the chunker. The error
is logged and the file is processed as plain markdown body.
"""

from dataclasses import dataclass, field
from pathlib import Path
import re
from typing import Any, Optional

import frontmatter
import structlog

logger = structlog.get_logger()

# Match [[target]] or [[target|alias]]. Capture the target only.
WIKILINK_PATTERN = re.compile(r"\[\[([^\]\|]+)(?:\|[^\]]+)?\]\]")

# ATX heading: 1-6 leading '#' followed by whitespace and the heading text.
HEADING_PATTERN = re.compile(r"^(#{1,6})\s+(.+?)\s*$")

# Fenced code block delimiter: ``` or ~~~ (optionally indented).
FENCE_PATTERN = re.compile(r"^\s*(```|~~~)")


@dataclass
class WikiChunk:
    """A chunk from a wiki page.

    Line numbers are 1-based and reference the original file content
    (including the frontmatter block if present). ``end_line`` is
    inclusive: it is the line number of the last line of ``content``.
    For a chunk consisting of only a heading, ``end_line == start_line``.
    """

    wiki_path: str
    title: Optional[str]
    section: Optional[str]
    heading_path: list[str]
    content: str
    start_line: int
    end_line: int
    frontmatter: dict[str, Any] = field(default_factory=dict)
    wikilinks: list[str] = field(default_factory=list)


class WikiChunker:
    """Chunk wiki markdown by headings."""

    def chunk(self, file_path: Path, content: str) -> list[WikiChunk]:
        """Chunk a wiki markdown file.

        Args:
            file_path: Path to the source file (used for ``wiki_path``).
            content: Full file contents, including any frontmatter.

        Returns:
            One ``WikiChunk`` per heading section. Line numbers are
            1-based and refer to the original ``content`` (frontmatter
            offset is applied). If the YAML frontmatter is malformed,
            the file is treated as plain markdown and a warning is
            logged.
        """
        # Parse frontmatter, but never let bad YAML take down the sync.
        # ``python-frontmatter`` surfaces several different YAML error
        # types (ScannerError, ParserError, ...) so we catch broadly.
        try:
            post = frontmatter.loads(content)
            fm: dict[str, Any] = dict(post.metadata) if post.metadata else {}
            body: str = post.content
        except Exception as e:
            logger.warning(
                "wiki_frontmatter_parse_failed",
                path=str(file_path),
                error=str(e),
                error_type=type(e).__name__,
            )
            fm = {}
            body = content

        # Compute offset so body line numbers map back to the
        # original ``content`` line numbers. ``frontmatter`` strips
        # the YAML block from the body, and the difference in line
        # counts is the size of that stripped block.
        content_lines = content.splitlines()
        body_lines = body.splitlines()
        line_offset = len(content_lines) - len(body_lines)

        wiki_path = str(file_path)
        title: Optional[str] = fm.get("title")

        chunks: list[WikiChunk] = []
        heading_stack: list[tuple[int, str]] = []  # (level, text)
        buffer: list[str] = []
        # Body line index (0-based) where the current chunk's heading sits.
        chunk_body_start: int = 0
        in_section = False  # True once we've seen the first heading.
        in_code_block = False

        def flush() -> None:
            """Emit a chunk for the currently-open section, if any.

            ``end_line`` is computed from the kept content (after
            trailing-blank stripping) so all chunks use the same
            contract regardless of whether they are mid-document or
            the final section.
            """
            if not in_section:
                return
            section_text = heading_stack[-1][1] if heading_stack else None
            heading_path = [text for _level, text in heading_stack]
            chunk_content = "\n".join(buffer).rstrip("\n")
            start_line = chunk_body_start + 1 + line_offset
            n_kept = len(chunk_content.splitlines())
            end_line = start_line + n_kept - 1 if n_kept > 0 else start_line
            chunks.append(
                WikiChunk(
                    wiki_path=wiki_path,
                    title=title,
                    section=section_text,
                    heading_path=heading_path,
                    content=chunk_content,
                    start_line=start_line,
                    end_line=end_line,
                    frontmatter=fm,
                    wikilinks=self._extract_wikilinks(chunk_content),
                )
            )

        for idx, line in enumerate(body_lines):
            # Track fenced code blocks. Fence lines themselves are part
            # of the chunk body; they just toggle whether '#' lines
            # inside should be parsed as headings.
            if FENCE_PATTERN.match(line):
                in_code_block = not in_code_block
                if in_section:
                    buffer.append(line)
                continue

            if not in_code_block:
                match = HEADING_PATTERN.match(line)
                if match:
                    level = len(match.group(1))
                    text = match.group(2).strip()

                    # Title fallback: first H1 wins.
                    if title is None and level == 1:
                        title = text

                    # Close out the previous section (if any).
                    flush()

                    # Update the heading path: pop entries at >= this
                    # level, then push the new heading.
                    while heading_stack and heading_stack[-1][0] >= level:
                        heading_stack.pop()
                    heading_stack.append((level, text))

                    # Start a new buffer. Include the heading line itself
                    # so the chunk content shows what section it belongs
                    # to.
                    buffer = [line]
                    chunk_body_start = idx
                    in_section = True
                    continue

            if in_section:
                buffer.append(line)
            # Pre-heading content is intentionally dropped (v1).

        # Flush the final section.
        flush()

        return chunks

    def _extract_wikilinks(self, content: str) -> list[str]:
        """Extract ``[[wikilinks]]`` from content."""
        matches = WIKILINK_PATTERN.findall(content)
        return [m.strip() for m in matches]
