"""Symbol extraction from code using tree-sitter."""

from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import tree_sitter_language_pack as tslp
from tree_sitter import Node, Parser, Query, QueryCursor

from .queries import LANGUAGE_QUERIES


@dataclass
class Symbol:
    """A code symbol."""

    name: str
    kind: str  # function, class, interface, type, method, field, enum
    start_line: int
    end_line: int
    qualified_name: Optional[str] = None
    # TODO: populated by code flow analyzer (Task 7+); currently always None.
    signature: Optional[str] = None
    is_exported: bool = False


# Node types that count as a symbol definition (for walking up from a @name
# capture to the enclosing definition).
_DEFINITION_NODE_TYPES = frozenset(
    {
        "function_declaration",
        "generator_function_declaration",
        "class_declaration",
        "interface_declaration",
        "type_alias_declaration",
        "enum_declaration",
        "method_definition",
        "public_field_definition",
        "field_definition",
        "variable_declarator",
    }
)

# Mapping from definition node type to the Symbol.kind string.
_KIND_MAPPING = {
    "function_declaration": "function",
    "generator_function_declaration": "function",
    "class_declaration": "class",
    "interface_declaration": "interface",
    "type_alias_declaration": "type",
    "enum_declaration": "enum",
    "method_definition": "method",
    "public_field_definition": "field",
    "field_definition": "field",
    # variable_declarator only matches our query when its value is an
    # arrow/function/class expression, so treat it as a function.
    "variable_declarator": "function",
}

# Identifier node types that hold the name of a definition.
_NAME_NODE_TYPES = frozenset({"identifier", "type_identifier", "property_identifier"})

# Declaration node types that an export_statement may wrap.
_EXPORTABLE_DECL_TYPES = frozenset(
    {
        "function_declaration",
        "generator_function_declaration",
        "class_declaration",
        "interface_declaration",
        "type_alias_declaration",
        "enum_declaration",
        "lexical_declaration",
        "variable_declaration",
    }
)

# tree-sitter-language-pack does not provide a separate "jsx" grammar; the
# "javascript" grammar parses JSX correctly.
_EXTENSION_TO_LANGUAGE = {
    ".ts": "typescript",
    ".tsx": "tsx",
    ".js": "javascript",
    ".jsx": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
}


class SymbolExtractor:
    """Extract symbols from code files."""

    def __init__(self) -> None:
        """Initialize extractor with language parsers and queries."""
        self.parsers: dict[str, Parser] = {}
        self.queries: dict[str, Query] = {}

        for lang_name in ("typescript", "tsx", "javascript"):
            lang = tslp.get_language(lang_name)
            self.parsers[lang_name] = Parser(lang)
            self.queries[lang_name] = Query(lang, LANGUAGE_QUERIES[lang_name])

    def detect_language(self, file_path: Path) -> Optional[str]:
        """Detect language from file extension."""
        return _EXTENSION_TO_LANGUAGE.get(file_path.suffix.lower())

    def extract(self, file_path: Path, content: str) -> list[Symbol]:
        """Extract symbols from a file."""
        lang = self.detect_language(file_path)
        if lang is None:
            return []

        parser = self.parsers[lang]
        query = self.queries[lang]

        tree = parser.parse(bytes(content, "utf8"))
        root = tree.root_node

        # tree-sitter 0.25: captures() returns dict[str, list[Node]].
        captures = QueryCursor(query).captures(root)

        # First pass: collect names of exported declarations by walking the
        # children of every export_statement.
        exports: set[str] = set()
        for export_node in captures.get("export", []):
            for child in export_node.children:
                if child.type in _EXPORTABLE_DECL_TYPES:
                    for name in self._collect_decl_names(child):
                        exports.add(name)

        # Second pass: collect definitions. For each @name capture, walk up to
        # the enclosing definition node and record a Symbol.
        symbols: list[Symbol] = []
        seen: set[tuple[int, int, str]] = set()
        for name_node in captures.get("name", []):
            def_node = self._find_definition_ancestor(name_node)
            if def_node is None:
                continue

            # ``Node.text`` is typed as ``bytes | None`` because tree-sitter
            # streams text lazily, but a captured name node always has the
            # source bytes attached for a parse rooted in our buffer.
            assert name_node.text is not None
            name = name_node.text.decode("utf8")
            kind = _KIND_MAPPING.get(def_node.type, "unknown")

            qualified_name = name
            if kind == "method":
                class_node = self._find_parent_class(def_node)
                if class_node is not None:
                    class_name_node = self._find_name_node(class_node)
                    if class_name_node is not None:
                        # Same invariant as above: a captured node always
                        # carries its source bytes.
                        assert class_name_node.text is not None
                        class_name = class_name_node.text.decode("utf8")
                        qualified_name = f"{class_name}.{name}"

            # Dedupe: a single definition may be captured more than once if it
            # matches multiple query patterns.
            key = (def_node.start_byte, def_node.end_byte, name)
            if key in seen:
                continue
            seen.add(key)

            symbols.append(
                Symbol(
                    name=name,
                    kind=kind,
                    start_line=def_node.start_point[0] + 1,
                    end_line=def_node.end_point[0] + 1,
                    qualified_name=qualified_name,
                    is_exported=name in exports,
                )
            )

        return symbols

    # ---- helpers -----------------------------------------------------------

    def _find_definition_ancestor(self, node: Node) -> Optional[Node]:
        """Walk up from a name node to the enclosing definition node."""
        current = node.parent
        while current is not None:
            if current.type in _DEFINITION_NODE_TYPES:
                return current
            current = current.parent
        return None

    def _find_name_node(self, node: Node) -> Optional[Node]:
        """Find the name identifier within a definition node."""
        for child in node.children:
            if child.type in _NAME_NODE_TYPES:
                return child
        return None

    def _find_parent_class(self, node: Node) -> Optional[Node]:
        """Find the nearest enclosing class declaration."""
        current = node.parent
        while current is not None:
            if current.type == "class_declaration":
                return current
            current = current.parent
        return None

    def _collect_decl_names(self, decl_node: Node) -> list[str]:
        """Collect all top-level names declared by an exportable declaration.

        For a function/class/interface/type/enum declaration this returns a
        single name. For a lexical/variable declaration (``export const x = ...,
        y = ...``) it returns one name per declarator.
        """
        names: list[str] = []

        if decl_node.type in {"lexical_declaration", "variable_declaration"}:
            for child in decl_node.children:
                if child.type == "variable_declarator":
                    name_node = self._find_name_node(child)
                    if name_node is not None:
                        # Captured nodes always carry their source bytes; the
                        # ``bytes | None`` type is just tree-sitter's default.
                        assert name_node.text is not None
                        names.append(name_node.text.decode("utf8"))
            return names

        name_node = self._find_name_node(decl_node)
        if name_node is not None:
            # Same invariant as above.
            assert name_node.text is not None
            names.append(name_node.text.decode("utf8"))
        return names
