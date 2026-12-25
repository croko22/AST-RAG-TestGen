"""Java declarations without their implementation, as written in the source.

The text is cut from the syntax tree instead of rebuilt from the parsed model, so
generics, arrays, varargs, ``throws`` and modifiers are kept exactly.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from functools import lru_cache
from typing import Any

from core.parsing.models import ParsedJavaClass
from core.parsing.parser import JavaParser

_TYPES = {
    "class_declaration",
    "interface_declaration",
    "enum_declaration",
    "record_declaration",
    "annotation_type_declaration",
}
_BODIES = {"class_body", "interface_body", "enum_body", "annotation_type_body"}
_FIELDS = {"field_declaration", "constant_declaration"}
_ANNOTATION_ELEMENT = "annotation_type_element_declaration"
_CALLABLES = {"constructor_declaration", "method_declaration", _ANNOTATION_ELEMENT}
_IMPLICITLY_PUBLIC = {"interface_declaration", "annotation_type_declaration"}

_COMMENTS = {"line_comment", "block_comment"}
_ANNOTATIONS = {"marker_annotation", "annotation"}
_CODE = {"block", "constructor_body"}
_INDENT = "    "


@lru_cache(maxsize=1)
def _parser() -> Any:
    return JavaParser().parser


def outline(source: str) -> str:
    """Return the types of a file with the members a test could need.

    Private methods, fields and types are left out. Private constructors are kept,
    because without them the class would seem to have a default constructor.
    """
    lines: list[str] = []
    for node in _top_level_types(source):
        lines.extend(_type_lines(node))
    return "\n".join(lines)


def public_methods(source: str) -> list[str]:
    """Return the public method signatures of a file.

    The methods of each nested type follow a ``// Outer.Nested`` line.
    """
    lines: list[str] = []
    for node in _top_level_types(source):
        lines.extend(_public_method_lines(node, _name(node)))
    return lines


def format_declarations(parsed: ParsedJavaClass, title: str | None = None) -> str:
    """Render a class as its declarations, without its implementation."""
    lines = [f"// {title or parsed.name}"]
    if parsed.package:
        lines += [f"package {parsed.package};", ""]
    lines += [outline(parsed.content), ""]
    return "\n".join(lines)


def _top_level_types(source: str) -> list[Any]:
    root = _parser().parse(source.encode("utf-8")).root_node
    return [node for node in root.children if node.type in _TYPES]


def _type_lines(node: Any) -> list[str]:
    lines = [f"{_cut(node, _COMMENTS | _BODIES)} {{"]
    constants = [_name(member) for member in _members(node) if member.type == "enum_constant"]
    if constants:
        lines.append(f"{_INDENT}{', '.join(constants)};")
    for member in _members(node):
        private = "private" in _modifiers(member)
        if member.type in _TYPES and not private:
            lines.extend(_INDENT + line for line in _type_lines(member))
        elif member.type in _FIELDS and not private:
            lines.append(_INDENT + _signature(member))
        elif member.type in _CALLABLES and (
            not private or member.type == "constructor_declaration"
        ):
            lines.append(_INDENT + _signature(member))
    lines.append("}")
    return lines


def _public_method_lines(node: Any, title: str) -> list[str]:
    lines: list[str] = []
    nested: list[str] = []
    for member in _members(node):
        modifiers = _modifiers(member)
        implicit = node.type in _IMPLICITLY_PUBLIC and "private" not in modifiers
        if member.type == "method_declaration" and ("public" in modifiers or implicit):
            lines.append(_signature(member))
        elif member.type in _TYPES and "private" not in modifiers:
            name = f"{title}.{_name(member)}"
            methods = _public_method_lines(member, name)
            if methods and not methods[0].startswith("// "):
                methods.insert(0, f"// {name}")
            nested.extend(methods)
    return lines + nested


def _members(node: Any) -> Iterator[Any]:
    """Yield the direct members of a type, including those after enum constants."""
    for body in node.children:
        if body.type in _BODIES:
            for member in body.children:
                if member.type == "enum_body_declarations":
                    yield from member.children
                else:
                    yield member


def _name(node: Any) -> str:
    return node.child_by_field_name("name").text.decode("utf-8")


def _modifiers(node: Any) -> set[str]:
    return {
        modifier.type
        for child in node.children
        if child.type == "modifiers"
        for modifier in child.children
    }


def _signature(node: Any) -> str:
    # Annotations are part of the default value in ``Level level() default @Level``.
    dropped = _COMMENTS if node.type == _ANNOTATION_ELEMENT else _COMMENTS | _ANNOTATIONS | _CODE
    return _cut(node, dropped).rstrip("; ") + ";"


def _cut(node: Any, dropped: set[str]) -> str:
    """Return the source of ``node`` on one line, without the given node types."""
    start = node.start_byte
    source = node.text
    kept: list[bytes] = []
    position = start
    for from_byte, to_byte in _ranges(node, dropped):
        kept.append(source[position - start : from_byte - start])
        position = to_byte
    kept.append(source[position - start :])
    text = re.sub(r"\s+", " ", b" ".join(kept).decode("utf-8")).strip()
    return re.sub(r" (?=[,;)\]])|(?<=[(\[]) ", "", text)


def _ranges(node: Any, dropped: set[str]) -> Iterator[tuple[int, int]]:
    """Yield the byte ranges to remove, in source order."""
    for child in node.children:
        if child.type in dropped:
            yield child.start_byte, child.end_byte
        elif child.type == "variable_declarator":
            value = child.child_by_field_name("value")
            if value is None:
                yield from _ranges(child, dropped)
            else:
                equals = next(part for part in child.children if part.type == "=")
                yield equals.start_byte, child.end_byte
        else:
            yield from _ranges(child, dropped)
