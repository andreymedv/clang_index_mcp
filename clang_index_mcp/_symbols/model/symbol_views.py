"""Presentation/serialization helpers for SymbolInfo.

These functions build response-shaped dictionaries from the domain entity.
They live outside symbol_info.py to keep the entity pure.
"""

from collections.abc import Mapping
from typing import TYPE_CHECKING, TypedDict, TypeVar
from typing_extensions import NotRequired

if TYPE_CHECKING:
    from .symbol_info import SymbolInfo

_T = TypeVar("_T")


class LocationObject(TypedDict):
    """A single declaration or definition location."""

    file: str
    line: int
    start_line: NotRequired[int]
    end_line: NotRequired[int]


class LocationObjects(TypedDict):
    """Declaration and/or definition locations of a symbol."""

    declaration: NotRequired[LocationObject]
    definition: NotRequired[LocationObject]


class SymbolInfoDict(TypedDict):
    """A SymbolInfo serialized for JSON tool responses."""

    name: str
    qualified_name: str
    kind: str
    file: str
    line: int
    column: int
    signature: str
    is_project: bool
    namespace: str
    access: str
    parent_class: str
    base_classes: list[str]
    usr: str
    is_template_specialization: bool
    is_template: bool
    template_kind: str | None
    template_parameters: str | None
    specialization_of: str | None
    start_line: int | None
    end_line: int | None
    header_file: str | None
    header_line: int | None
    header_start_line: int | None
    header_end_line: int | None
    brief: str | None
    doc_comment: str | None
    is_virtual: bool
    is_pure_virtual: bool
    is_const: bool
    is_static: bool
    is_definition: bool


def build_location_objects(info: "SymbolInfo") -> LocationObjects:
    """Build declaration/definition location objects from SymbolInfo for tool responses.

    Replaces flat file/line/start_line/end_line/header_* fields with nested objects.

    When the symbol has a split declaration/definition (e.g., declared in .h, defined in .cpp):
        {"declaration": {"file": ..., "line": ..., "start_line": ..., "end_line": ...},
         "definition":  {"file": ..., "line": ..., "start_line": ..., "end_line": ...}}

    When there is only one location:
        {"definition": {"file": ..., "line": ..., ...}}   -- if is_definition
        {"declaration": {"file": ..., "line": ..., ...}}  -- if only a declaration

    None values for start_line/end_line are omitted.
    """

    def _loc(file: str, line: int, start: "int | None", end: "int | None") -> LocationObject:
        d: LocationObject = {"file": file, "line": line}
        if start is not None:
            d["start_line"] = start
        if end is not None:
            d["end_line"] = end
        return d

    if info.header_file:
        # Split case: info.file = declaration location, info.header_file = definition location
        return {
            "declaration": _loc(info.file, info.line, info.start_line, info.end_line),
            "definition": _loc(
                info.header_file,
                info.header_line,  # type: ignore[arg-type]
                info.header_start_line,
                info.header_end_line,
            ),
        }
    else:
        loc = _loc(info.file, info.line, info.start_line, info.end_line)
        if info.is_definition:
            return {"definition": loc}
        else:
            return {"declaration": loc}


def omit_empty(d: Mapping[str, _T]) -> dict[str, _T]:
    """Filter None values from a response dict.

    Keeps False, 0, empty strings, and empty lists (which may convey
    meaningful information such as namespace="" for global scope).
    Used to reduce token count in MCP tool responses.
    """
    return {k: v for k, v in d.items() if v is not None}


def symbol_info_to_dict(info: "SymbolInfo") -> SymbolInfoDict:
    """Convert a SymbolInfo to a dictionary for JSON serialization."""
    return {
        "name": info.name,
        "qualified_name": info.qualified_name,
        "kind": info.kind,
        "file": info.file,
        "line": info.line,
        "column": info.column,
        "signature": info.signature,
        "is_project": info.is_project,
        "namespace": info.namespace,
        "access": info.access,
        "parent_class": info.parent_class,
        "base_classes": info.base_classes,
        "usr": info.usr,
        "is_template_specialization": info.is_template_specialization,
        "is_template": info.is_template,
        "template_kind": info.template_kind,
        "template_parameters": info.template_parameters,
        "specialization_of": info.primary_template_usr,
        "start_line": info.start_line,
        "end_line": info.end_line,
        "header_file": info.header_file,
        "header_line": info.header_line,
        "header_start_line": info.header_start_line,
        "header_end_line": info.header_end_line,
        "brief": info.brief,
        "doc_comment": info.doc_comment,
        "is_virtual": info.is_virtual,
        "is_pure_virtual": info.is_pure_virtual,
        "is_const": info.is_const,
        "is_static": info.is_static,
        "is_definition": info.is_definition,
    }
