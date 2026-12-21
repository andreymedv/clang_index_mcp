"""
Query engine for search and analysis operations.

Extracted from CppAnalyzer as part of architecture refactoring.
Manages search operations, class hierarchy analysis, type alias queries,
and file-based symbol lookup.
"""

import re
from typing import TYPE_CHECKING, TypedDict, TypeVar, cast
from typing_extensions import NotRequired

from .._core.type_aliases import JsonValue
from .._search.file_symbol_finder import find_in_file, get_files_containing_symbol
from .._search.hierarchy_analyzer import get_class_hierarchy
from .._search.ports.search_deps import SearchDependencies
from .._search.search_criteria import SearchCriteria
from .._search.search_engine import SearchEngine
from .._search.smart_fallback import FallbackResult, SmartFallback
from .._search.template_analyzer import get_derived_classes
from .._search.type_alias_resolver import get_type_alias_info

if TYPE_CHECKING:
    from pathlib import Path

    from .._compilation.compilation_environment import CompilationEnvironment
    from .._core.concurrency_context import ConcurrencyContext
    from .._persistence.cache_manager import CacheManager
    from .._search.call_graph_service import CallGraphService
    from .._symbols.symbol_index_store import SymbolIndexStore


_T = TypeVar("_T")


class FallbackKwargs(TypedDict):
    """Keyword arguments forwarded to the smart-fallback analysis."""

    file_name: NotRequired[str | None]
    namespace: NotRequired[str | None]
    class_name: NotRequired[str | None]


def _result_is_empty(actual: object) -> bool:
    """Check whether an engine result payload counts as empty.

    Dict payloads (symbol groups) are empty when they hold no symbols;
    other payloads (lists) are empty when falsy.
    """
    if isinstance(actual, dict):
        return sum(len(v) for v in actual.values() if isinstance(v, list)) == 0
    return not actual


class QueryEngine(SearchDependencies):
    """Manages search queries and analysis operations.

    Explicitly implements the SearchDependencies protocol (the search
    layer's port), so static checkers verify conformance instead of
    relying on implicit structural (duck) typing.
    """

    def __init__(
        self,
        symbol_store: "SymbolIndexStore",
        cache_manager: "CacheManager",
        concurrency: "ConcurrencyContext",
        compilation_env: "CompilationEnvironment",
        call_graph_service: "CallGraphService",
        project_root: "Path",
        search_engine: SearchEngine | None = None,
        smart_fallback: SmartFallback | None = None,
    ) -> None:
        """
        Initialize query engine.

        Args:
            symbol_store: In-memory symbol indexes.
            cache_manager: SQLite-backed cache and persistence.
            concurrency: Concurrency context with index_lock.
            compilation_env: Compilation environment for compile args and file scanning.
            call_graph_service: Call graph and dependency tracking.
            project_root: Project root directory.
            search_engine: Optional pre-built SearchEngine instance.
            smart_fallback: Optional pre-built SmartFallback instance.
        """
        # Stored in private attributes; exposed via the properties below,
        # which implement the SearchDependencies port with concrete types.
        self._symbol_store = symbol_store
        self._cache_manager = cache_manager
        self._concurrency = concurrency
        self._compilation_env = compilation_env
        self._call_graph_service = call_graph_service
        self._project_root = project_root
        self.search_engine = search_engine or SearchEngine(
            symbol_store=symbol_store,
            cache_manager=cache_manager,
        )
        self.smart_fallback = smart_fallback or SmartFallback()
        self._last_fallback: FallbackResult | None = None

    @property
    def symbol_store(self) -> "SymbolIndexStore":
        """In-memory symbol indexes (narrows the port to the concrete type)."""
        return self._symbol_store

    @property
    def cache_manager(self) -> "CacheManager":
        """SQLite-backed cache and persistence."""
        return self._cache_manager

    @property
    def concurrency(self) -> "ConcurrencyContext":
        """Concurrency context with index_lock."""
        return self._concurrency

    @property
    def compilation_env(self) -> "CompilationEnvironment":
        """Compilation environment for compile args and file scanning."""
        return self._compilation_env

    @property
    def call_graph_service(self) -> "CallGraphService":
        """Call graph and dependency tracking."""
        return self._call_graph_service

    @property
    def project_root(self) -> "Path":
        """Project root directory."""
        return self._project_root

    def _as_search_deps(self) -> SearchDependencies:
        """Return self as a SearchDependencies-compatible object.

        QueryEngine implements the SearchDependencies protocol, so it can
        pass itself directly to helper functions.
        """
        return self

    def pop_last_fallback(self) -> FallbackResult | None:
        """Return and clear the last fallback result.

        Called by the MCP server layer to retrieve smart suggestions
        after a search returns empty results.
        """
        result = self._last_fallback
        self._last_fallback = None
        return result

    def _guarded_search(
        self,
        criteria: SearchCriteria,
        engine_method: str,
        tool_name: str,
        fallback_kwargs: FallbackKwargs,
        empty_result: _T,
    ) -> _T:
        """Run an engine search with a regex-error guard and smart fallback on empty results."""
        from .._core import diagnostics

        self._last_fallback = None
        try:
            results = getattr(self.search_engine, engine_method)(criteria)
            actual = cast(object, results[0] if isinstance(results, tuple) else results)
            if _result_is_empty(actual):
                self._last_fallback = self.smart_fallback.analyze_empty_result(
                    pattern=criteria.pattern,
                    tool_name=tool_name,
                    symbol_store=self.symbol_store,
                    **fallback_kwargs,
                )
            return cast(_T, results)
        except re.error as e:
            diagnostics.error(f"Invalid regex pattern: {e}")
            return empty_result

    def search_classes(
        self,
        pattern: str,
        project_only: bool = True,
        file_name: str | None = None,
        namespace: str | None = None,
        max_results: int | None = None,
        include_base_classes: bool = True,
    ) -> list[dict[str, JsonValue]] | tuple[list[dict[str, JsonValue]], int]:
        """Search for classes matching pattern"""
        criteria = SearchCriteria(
            pattern=pattern,
            project_only=project_only,
            file_name=file_name,
            namespace=namespace,
            max_results=max_results,
            include_base_classes=include_base_classes,
        )
        return self._guarded_search(
            criteria,
            "search_classes",
            "search_classes",
            {"file_name": file_name, "namespace": namespace},
            [],
        )

    def search_functions(
        self,
        pattern: str,
        project_only: bool = True,
        class_name: str | None = None,
        file_name: str | None = None,
        namespace: str | None = None,
        max_results: int | None = None,
        signature_pattern: str | None = None,
        include_attributes: bool = False,
    ) -> list[dict[str, JsonValue]] | tuple[list[dict[str, JsonValue]], int]:
        """Search for functions matching pattern, optionally within a specific class"""
        criteria = SearchCriteria(
            pattern=pattern,
            project_only=project_only,
            class_name=class_name,
            file_name=file_name,
            namespace=namespace,
            max_results=max_results,
            signature_pattern=signature_pattern,
            include_attributes=include_attributes,
        )
        return self._guarded_search(
            criteria,
            "search_functions",
            "search_functions",
            {"file_name": file_name, "namespace": namespace, "class_name": class_name},
            [],
        )

    def get_stats(self) -> dict[str, int]:
        """Get indexer statistics"""
        with self.concurrency.index_lock:
            stats: dict[str, object] = {
                "class_count": self.symbol_store.total_class_symbols(),
                "function_count": self.symbol_store.total_function_symbols(),
                "file_count": self.symbol_store.indexed_file_count,
            }

            # Add compile commands statistics if enabled
            # Task 3.2: Skip if CompileCommandsManager not initialized (worker mode)
            if self.compilation_env.has_active_compile_commands():
                stats["compile_commands_stats"] = self.compilation_env.get_compile_commands_stats()

            return cast(dict[str, int], stats)

    def get_class_info(self, class_name: str) -> dict[str, JsonValue] | None:
        """Get detailed information about a specific class, including direct derived classes."""
        result = self.search_engine.get_class_info(class_name)
        if result and "error" not in result:
            # Append direct derived classes (project_only=True by default)
            # Use qualified_name for accurate lookup when available
            lookup_name = result.get("qualified_name") or class_name
            result["derived_classes"] = get_derived_classes(
                lookup_name,
                project_only=True,
                symbol_store=self.symbol_store,
                index_lock=self.concurrency.index_lock,
            )
        return cast(dict[str, JsonValue] | None, cast(object, result))

    def get_function_signature(
        self, function_name: str, class_name: str | None = None
    ) -> list[str]:
        """Get signature details for functions with given name, optionally within a specific class"""
        return self.search_engine.get_function_signature(function_name, class_name)

    def search_symbols(
        self,
        pattern: str,
        project_only: bool = True,
        symbol_types: list[str] | None = None,
        namespace: str | None = None,
        max_results: int | None = None,
        signature_pattern: str | None = None,
    ) -> dict[str, list[dict[str, JsonValue]]] | tuple[dict[str, list[dict[str, JsonValue]]], int]:
        """Search for all symbols (classes and functions) matching pattern."""
        criteria = SearchCriteria(
            pattern=pattern,
            project_only=project_only,
            symbol_types=symbol_types,
            namespace=namespace,
            max_results=max_results,
            signature_pattern=signature_pattern,
        )
        empty_result: dict[str, list[dict[str, JsonValue]]] = {"classes": [], "functions": []}
        return self._guarded_search(
            criteria,
            "search_symbols",
            "search_symbols",
            {"namespace": namespace},
            empty_result,
        )

    def get_type_alias_info(self, type_name: str) -> dict[str, JsonValue]:
        """Get comprehensive type alias information."""
        return get_type_alias_info(type_name, self)

    def find_in_file(self, file_path: str, pattern: str) -> dict[str, JsonValue]:
        """Search for symbols within a specific file or files matching a glob pattern."""
        return find_in_file(file_path, pattern, self, self.search_engine)

    async def get_files_containing_symbol(
        self, symbol_name: str, symbol_kind: str | None = None, project_only: bool = True
    ) -> dict[str, JsonValue]:
        """Get all files that contain references to or define a symbol."""
        return await get_files_containing_symbol(symbol_name, symbol_kind, project_only, self)

    def check_template_param_inheritance(self, base_class: str, target_class: str) -> bool:
        """Check if a class indirectly inherits from target_class through template parameter inheritance."""
        from .._search import template_analyzer

        return template_analyzer.check_template_param_inheritance(
            base_class, target_class, self.symbol_store, self.concurrency.index_lock
        )

    def get_template_param_inheritance_indices(self, template_name: str) -> list[int]:
        """Get the template parameter indices that a template inherits from."""
        from .._search import template_analyzer

        return template_analyzer.get_template_param_inheritance_indices(
            template_name, self.symbol_store, self.concurrency.index_lock
        )

    def parse_template_args(self, args_str: str) -> list[str]:
        """Parse template arguments from a string like 'A, B<C, D>, E'."""
        from .._search import template_analyzer

        return template_analyzer.parse_template_args(args_str)

    def get_derived_classes(
        self, class_name: str, project_only: bool = True
    ) -> list[dict[str, JsonValue]]:
        """Get all classes that derive from the given class."""
        return cast(
            list[dict[str, JsonValue]],
            get_derived_classes(
                class_name,
                project_only=project_only,
                symbol_store=self.symbol_store,
                index_lock=self.concurrency.index_lock,
            ),
        )

    def get_class_hierarchy(
        self,
        class_name: str,
        max_nodes: int | None = 200,
        max_depth: int | None = None,
        direction: str = "both",
        edge_scope: str = "path",
    ) -> dict[str, JsonValue]:
        """Get the inheritance graph for a class as a flat adjacency list."""
        return cast(
            dict[str, JsonValue],
            cast(
                object,
                get_class_hierarchy(
                    class_name,
                    max_nodes=max_nodes,
                    max_depth=max_depth,
                    direction=direction,
                    symbol_store=self.symbol_store,
                    index_lock=self.concurrency.index_lock,
                    edge_scope=edge_scope,
                ),
            ),
        )
