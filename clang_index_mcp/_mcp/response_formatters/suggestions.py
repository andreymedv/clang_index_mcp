"""Conditional next-step suggestions for MCP tool responses."""

import re
from collections.abc import Mapping, Sequence
from typing import TypedDict
from typing_extensions import NotRequired

from ..._core.type_aliases import JsonValue


class MethodInfo(TypedDict):
    """Method entry in a get_class_info payload."""

    attributes: NotRequired[list[str]]


class ClassInfoResult(TypedDict):
    """Payload returned by get_class_info."""

    error: NotRequired[JsonValue]
    methods: NotRequired[list[MethodInfo]]
    qualified_name: NotRequired[str]
    notes: NotRequired[str]


class SearchHit(TypedDict):
    """Symbol entry in a search result list."""

    name: NotRequired[str]
    qualified_name: NotRequired[str]


def for_get_class_info(result_data: ClassInfoResult) -> list[str]:
    """Generate next-step suggestions for get_class_info results (public: get_class_info).

    Args:
        result_data: The dict returned by get_class_info (must be truthy / non-error)

    Returns:
        List of suggestion strings, empty if none warranted.
    """
    if not result_data or "error" in result_data:
        return []

    hints: list[str] = []

    # Suggest finding implementations of pure virtual methods
    methods: list[MethodInfo] = result_data.get("methods") or []
    has_pure_virtual = any("pure_virtual" in (m.get("attributes") or []) for m in methods)
    if has_pure_virtual:
        class_name = result_data.get("qualified_name") or ""
        hints.append(
            f"get_class_hierarchy('{class_name}') — find concrete implementations of {class_name}"
        )

    notes = result_data.get("notes")
    if isinstance(notes, str):
        match = re.search(r"Private implementation class is ([A-Za-z_][\w:]*)", notes)
        if match:
            impl_class = match.group(1)
            hints.append(
                f"get_class_info('{impl_class}') — inspect the private implementation "
                f"class behind this PIMPL interface"
            )

    # Suggest filtering when there are many methods
    if len(methods) > 10:
        class_name = result_data.get("qualified_name") or ""
        hints.append(
            "find_symbols_by_pattern(symbol_name='...', target_type='functions_and_methods_only') "
            "— filter methods by name pattern"
        )

    return hints


def for_search_classes(
    results: Sequence[SearchHit],
    pattern: str = "",
    file_name: str | None = None,
    namespace: str | None = None,
) -> list[str]:
    """Generate next-step suggestions for search_classes results (public: find_symbols_by_pattern).

    Args:
        results: The list returned by search_classes (non-empty)

    Returns:
        List of suggestion strings, empty if none warranted.
    """
    if not results:
        return []

    if pattern == "" or file_name or namespace:
        return []

    hints: list[str] = []
    if len(results) > 3:
        # Many results — suggest get_class_info for top match only.
        # For small result sets, avoid nudging the model into extra follow-up
        # calls when the search already answered the user's discovery task.
        top = results[0]
        qname = top.get("qualified_name") or top.get("name") or ""
        if qname:
            hints.append(f"get_class_info('{qname}') — get full details for top match")

    return hints


def for_search_functions(results: Sequence[object]) -> list[str]:
    """Generate next-step suggestions for search_functions results (public: find_symbols_by_pattern).

    Args:
        results: The list returned by search_functions (non-empty)

    Returns:
        List of suggestion strings, empty if none warranted.
    """
    if not results:
        return []

    # Function searches often precede call-graph queries. Avoid steering models
    # toward class-info detours unless the user explicitly asked about the class.
    return []


def for_find_incoming_calls(
    function_name: str,
    result_data: Mapping[str, JsonValue],
    qualified_name: str | None = None,
) -> list[str]:
    """Generate next-step suggestions for find_incoming_calls results (public: find_incoming_calls).

    Args:
        function_name: The function name that was queried
        result_data: The full dict returned by find_incoming_calls (with 'callers' list)
        qualified_name: Fully qualified name of the resolved function (preferred for hint)

    Returns:
        List of suggestion strings, empty if none warranted.
    """
    callers: JsonValue = result_data.get("callers") or [] if isinstance(result_data, dict) else []
    if not callers:
        return []
    return []


def for_get_outgoing_calls(
    function_name: str,
    result_data: Mapping[str, JsonValue],
    qualified_name: str | None = None,
) -> list[str]:
    """Generate next-step suggestions for get_outgoing_calls results (public: find_outgoing_calls).

    Args:
        function_name: The function name that was queried
        result_data: The full dict returned by get_outgoing_calls (with 'callees' list)
        qualified_name: Fully qualified name of the resolved function (preferred for hint)

    Returns:
        List of suggestion strings, empty if none warranted.
    """
    callees: JsonValue = result_data.get("callees") or [] if isinstance(result_data, dict) else []
    if not callees:
        return []
    return []


def for_get_call_sites_empty(
    function_name: str,
    class_name: str = "",
) -> list[str]:
    """Suggestion when get_call_sites returns no call sites (via find_outgoing_calls).

    Guides the caller to use find_outgoing_calls to distinguish between 'no body',
    'leaf function', and 'all callees are external'.

    Args:
        function_name: The function name that was queried
        class_name: Optional class name used to build a more specific hint name

    Returns:
        List with one actionable suggestion string.
    """
    name = f"{class_name}::{function_name}" if class_name else function_name
    return [
        (
            f"No call sites found within '{name}'. "
            f"Call find_outgoing_calls('{name}') to check why — "
            "if it reports 'all callees outside project', "
            "the function calls only external libraries; "
            "use search_scope='include_external_libraries' to list them."
        )
    ]


def for_get_call_path_empty(
    from_function: str,
    to_function: str,
    max_depth: int,
) -> list[str]:
    """Suggestion when get_call_path returns no paths (public: trace_execution_path).

    Args:
        from_function: The source function name
        to_function: The target function name
        max_depth: The max depth that was used

    Returns:
        List with one actionable suggestion string.
    """
    return [
        (
            f"No call path found from '{from_function}' to '{to_function}' "
            f"within max_depth={max_depth}. "
            "Try increasing max_depth or verify both functions exist "
            "with find_symbols_by_pattern."
        )
    ]
