"""Tree-sitter queries for symbol extraction."""

# TypeScript / TSX queries
TS_QUERY = """
(function_declaration
  name: (identifier) @name) @def

(class_declaration
  name: (type_identifier) @name) @def

(interface_declaration
  name: (type_identifier) @name) @def

(type_alias_declaration
  name: (type_identifier) @name) @def

(enum_declaration
  name: (identifier) @name) @def

(method_definition
  name: (property_identifier) @name) @def

(public_field_definition
  name: (property_identifier) @name) @def

(export_statement) @export
"""

# JavaScript / JSX queries
JS_QUERY = """
(function_declaration
  name: (identifier) @name) @def

(generator_function_declaration
  name: (identifier) @name) @def

(class_declaration
  name: (identifier) @name) @def

(method_definition
  name: (property_identifier) @name) @def

(field_definition
  (property_identifier) @name) @def

(variable_declarator
  name: (identifier) @name
  value: [(arrow_function) (function_expression) (class)]) @def

(export_statement) @export
"""

# Note: tree-sitter-language-pack does not ship a separate "jsx" grammar.
# The "javascript" grammar parses JSX without errors, so .jsx files are mapped
# to the "javascript" parser/query in extractor.py.
LANGUAGE_QUERIES = {
    "typescript": TS_QUERY,
    "tsx": TS_QUERY,
    "javascript": JS_QUERY,
}
