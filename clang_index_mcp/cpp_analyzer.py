"""
C++ Analyzer — Thin Orchestrator Facade

This module provides the CppAnalyzer class, which serves as a thin facade
over the CompositionRoot. CppAnalyzer exposes the public API for code analysis
while delegating component wiring to the CompositionRoot.

CppAnalyzer itself contains only:
- __init__: delegates to CompositionRoot
- Lifecycle: close, __enter__, __exit__, __del__
- Interrupt handling: interrupt, _is_interrupted
- Thin public wrappers that delegate to the appropriate component

External code should access components via analyzer.context (e.g.
analyzer.context.symbol_store) or through the public wrapper methods
(e.g. analyzer.search_classes()).
"""

import sys
from types import TracebackType
from typing import Any, Literal

from ._indexing.indexing_pipeline import IndexingResult
from ._search.smart_fallback import FallbackResult
from ._symbols.indexing_callbacks import IndexingCallbacks
from .composition_root import CompositionRoot

# Handle both package and script imports
try:
    from ._core import diagnostics
    from ._core.libclang_setup import configure_libclang
except ImportError:
    import diagnostics  # type: ignore[no-redef]
    from libclang_setup import configure_libclang  # type: ignore[no-redef]

try:
    from clang.cindex import Index  # noqa: F401
except ImportError:
    diagnostics.fatal("clang package not found. Install with: pip install libclang")
    sys.exit(1)

from ._core.type_aliases import JsonValue


class CppAnalyzer:
    """
    Pure Python C++ code analyzer using libclang.

    This class provides code analysis functionality including:
    - Class and struct discovery
    - Function and method discovery
    - Symbol search with regex patterns
    - File-based filtering
    """

    def __init__(
        self,
        project_root: str,
        config_file: str | None = None,
        skip_schema_recreation: bool = False,
        use_compile_commands_manager: bool = True,
    ) -> None:
        """
        Initialize C++ Analyzer.

        Args:
            project_root: Path to project source directory
            config_file: Optional path to configuration file for project identity
            skip_schema_recreation: If True, skip database recreation on schema mismatch.
                                   Used by worker processes to avoid race conditions.
                                   Workers should rely on main process to ensure schema is current.
            use_compile_commands_manager: If False, skip CompileCommandsManager initialization.
                                         Used by worker processes that receive precomputed compile args.

        Note:
            Project identity is determined by (source_directory, config_file) pair.
            Different config_file values create separate cache directories.
        """
        self._skip_schema_recreation = skip_schema_recreation

        # Ensure libclang is configured before any parsing.  This used to be
        # triggered only by importing the MCP server module, which made analyzer
        # tests fail when run in isolation.
        configure_libclang()

        # Delegate all wiring to CompositionRoot
        self._root = CompositionRoot(
            project_root,
            config_file=config_file,
            skip_schema_recreation=skip_schema_recreation,
            use_compile_commands_manager=use_compile_commands_manager,
        )

        # Public facade attributes — only those needed by external callers.
        # Internal code should use analyzer.context.* to access components.
        self.context = self._root.context
        self.project_root = self._root.project_root
        self.project_identity = self._root.project_identity
        self.config = self._root.config
        self.cache_manager = self._root.cache_manager
        self.cache_dir = self._root.cache_manager.cache_dir
        self.cache_orchestrator = self._root.cache_orchestrator

    def interrupt(self) -> None:
        """
        Interrupt any ongoing indexing operations.
        Sets the interrupted flag which is checked by indexing loops.
        """
        self._root.cancellation.interrupt()

    def _is_interrupted(self) -> bool:
        """Check if indexing has been interrupted."""
        return self._root.cancellation.is_interrupted()

    def close(self) -> None:
        """
        Close the analyzer and release all resources.

        This should be called when the CppAnalyzer is no longer needed
        to properly close database connections and avoid resource leaks.
        """
        if hasattr(self, "_root") and self._root is not None:
            if (
                hasattr(self._root, "worker_result_merger")
                and self._root.worker_result_merger is not None
            ):
                self._root.worker_result_merger.close()
        if hasattr(self, "cache_manager") and self.cache_manager is not None:
            self.cache_manager.close()

    def __enter__(self) -> "CppAnalyzer":
        """Context manager entry."""
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> Literal[False]:
        """Context manager exit."""
        self.close()
        return False

    def __del__(self) -> None:
        """Destructor to ensure resources are released on garbage collection."""
        # During Python shutdown, modules may be None. Suppress all errors.
        try:
            # Check if we're shutting down - skip cleanup if so
            if sys is None or sys.meta_path is None:
                return
            self.close()
        except (ImportError, AttributeError, TypeError):
            # Suppress errors during shutdown - resources will be cleaned up by OS
            pass

    def get_compile_commands_stats(self) -> dict[str, JsonValue]:
        """Get compile commands statistics (delegates to compilation_env)."""
        return self._root.compilation_env.get_compile_commands_stats()

    def index_file(self, file_path: str, force: bool = False) -> tuple[bool, bool]:
        """Index a single C++ file.

        Returns:
            (success, was_cached) - success indicates if indexing succeeded,
                                   was_cached indicates if it was loaded from cache
        """
        return self._root.indexing_pipeline.index_file(file_path, force)

    def index_file_with_result(
        self, file_path: str, force: bool = False, write_cache: bool = True
    ) -> IndexingResult:
        """Index a single C++ file and return a structured result.

        When *write_cache* is False, the caller is responsible for persisting
        the per-file cache. This is used by worker processes so that all SQLite
        writes can be serialized through the main process.
        """
        return self._root.indexing_pipeline.index_file_with_result(
            file_path, force=force, write_cache=write_cache
        )

    def index_project(
        self,
        force: bool = False,
        include_dependencies: bool = True,
        callbacks: IndexingCallbacks | None = None,
    ) -> int:
        """
        Index all C++ files in the project.

        Args:
            force: Force re-indexing even if cache exists
            include_dependencies: Include dependency files in indexing
            callbacks: Optional IndexingCallbacks with progress and wait_for_tools callbacks

        Returns:
            Number of files indexed
        """
        self._root.compilation_env.include_dependencies = include_dependencies
        return self._root.indexing_orchestrator.index_project(
            include_dependencies,
            force=force,
            callbacks=callbacks,
        )

    def pop_last_fallback(self) -> FallbackResult | None:
        """Return and clear the last fallback result (delegates to query_engine)."""
        return self._root.query_engine.pop_last_fallback()

    def search_classes(
        self,
        pattern: str,
        project_only: bool = True,
        file_name: str | None = None,
        namespace: str | None = None,
        max_results: int | None = None,
        include_base_classes: bool = True,
    ) -> list[dict[str, JsonValue]] | tuple[list[dict[str, JsonValue]], int]:
        """Search for classes matching pattern (delegates to query_engine)."""
        return self._root.query_engine.search_classes(
            pattern, project_only, file_name, namespace, max_results, include_base_classes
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
        """Search for functions matching pattern (delegates to query_engine)."""
        return self._root.query_engine.search_functions(
            pattern,
            project_only,
            class_name,
            file_name,
            namespace,
            max_results,
            signature_pattern,
            include_attributes,
        )

    def get_stats(self) -> dict[str, int]:
        """Get indexer statistics (delegates to query_engine)."""
        return self._root.query_engine.get_stats()

    def refresh_if_needed(
        self,
        callbacks: IndexingCallbacks | None = None,
    ) -> int:
        """
        Refresh index for changed files and remove deleted files.

        Args:
            callbacks: Optional IndexingCallbacks with progress and wait_for_tools callbacks

        Returns:
            Number of files refreshed
        """
        return self._root.refresh_pipeline.refresh_if_needed(
            self._root.compilation_env.include_dependencies,
            callbacks=callbacks,
        )

    def get_class_info(self, class_name: str) -> dict[str, JsonValue] | None:
        """Get detailed information about a specific class (delegates to query_engine)."""
        return self._root.query_engine.get_class_info(class_name)

    def get_function_signature(
        self, function_name: str, class_name: str | None = None
    ) -> list[str]:
        """Get signature details for functions (delegates to query_engine)."""
        return self._root.query_engine.get_function_signature(function_name, class_name)

    def get_type_alias_info(self, type_name: str) -> dict[str, JsonValue]:
        """Get comprehensive type alias information (delegates to query_engine)."""
        return self._root.query_engine.get_type_alias_info(type_name)

    def search_symbols(
        self,
        pattern: str,
        project_only: bool = True,
        symbol_types: list[str] | None = None,
        namespace: str | None = None,
        max_results: int | None = None,
        signature_pattern: str | None = None,
    ) -> dict[str, list[dict[str, JsonValue]]] | tuple[dict[str, list[dict[str, JsonValue]]], int]:
        """Search for all symbols (classes and functions) matching pattern (delegates to query_engine)."""
        return self._root.query_engine.search_symbols(
            pattern, project_only, symbol_types, namespace, max_results, signature_pattern
        )

    def get_derived_classes(
        self, class_name: str, project_only: bool = True
    ) -> list[dict[str, JsonValue]]:
        """Get all classes that derive from the given class (delegates to query_engine)."""
        return self._root.query_engine.get_derived_classes(class_name, project_only)

    def check_template_param_inheritance(self, base_class: str, target_class: str) -> bool:
        """Check indirect inheritance through template parameters (delegates to query_engine)."""
        return self._root.query_engine.check_template_param_inheritance(base_class, target_class)

    def get_template_param_inheritance_indices(self, template_name: str) -> list[int]:
        """Get template parameter indices that a template inherits from (delegates to query_engine)."""
        return self._root.query_engine.get_template_param_inheritance_indices(template_name)

    def parse_template_args(self, args_str: str) -> list[str]:
        """Parse template arguments from a string (delegates to query_engine)."""
        return self._root.query_engine.parse_template_args(args_str)

    def get_class_hierarchy(
        self,
        class_name: str,
        max_nodes: int | None = 200,
        max_depth: int | None = None,
        direction: str = "both",
        edge_scope: str = "path",
    ) -> dict[str, Any]:
        """Get the inheritance graph for a class as a flat adjacency list (delegates to query_engine)."""
        return self._root.query_engine.get_class_hierarchy(
            class_name, max_nodes, max_depth, direction, edge_scope
        )

    def find_incoming_calls(
        self,
        function_name: str,
        class_name: str = "",
        include_call_sites: bool = True,
        project_only: bool = True,
    ) -> dict[str, JsonValue]:
        """Find all functions that call the specified function."""
        return self._root.call_graph_service.find_incoming_calls(
            function_name, class_name, include_call_sites, project_only
        )

    def find_callees(
        self, function_name: str, class_name: str = "", project_only: bool = True
    ) -> dict[str, JsonValue]:
        """Find all functions called by the specified function."""
        return self._root.call_graph_service.find_callees(function_name, class_name, project_only)

    def get_call_sites(
        self, function_name: str, class_name: str = ""
    ) -> list[dict[str, JsonValue]]:
        """Get all call sites FROM a specific function."""
        return self._root.call_graph_service.get_call_sites(function_name, class_name)

    def get_call_path(
        self, from_function: str, to_function: str, max_depth: int = 10
    ) -> list[list[str]]:
        """Find call paths from one function to another using BFS."""
        return self._root.call_graph_service.get_call_path(from_function, to_function, max_depth)

    def find_in_file(self, file_path: str, pattern: str) -> dict[str, JsonValue]:
        """Search for symbols within a specific file or files matching a glob pattern (delegates to query_engine)."""
        return self._root.query_engine.find_in_file(file_path, pattern)

    async def get_files_containing_symbol(
        self, symbol_name: str, symbol_kind: str | None = None, project_only: bool = True
    ) -> dict[str, JsonValue]:
        """Get all files that contain references to or define a symbol (delegates to query_engine)."""
        return await self._root.query_engine.get_files_containing_symbol(
            symbol_name, symbol_kind, project_only
        )

    def get_parse_errors(
        self, limit: int | None = None, file_path_filter: str | None = None
    ) -> list[dict[str, JsonValue]]:
        """Get parse errors from the error log (for developer analysis).

        Args:
            limit: Maximum number of errors to return (most recent first)
            file_path_filter: Only return errors for files matching this path

        Returns:
            List of error entries
        """
        return self.cache_manager.get_parse_errors(limit, file_path_filter)

    def get_error_summary(self) -> dict[str, JsonValue]:
        """Get a summary of parse errors for developer analysis.

        Returns:
            Dict with error statistics and recent errors
        """
        return self.cache_manager.get_error_summary()

    def clear_error_log(self, older_than_days: int | None = None) -> int:
        """Clear the error log, optionally keeping recent errors.

        Args:
            older_than_days: If specified, only clear errors older than this many days

        Returns:
            Number of errors cleared
        """
        return self.cache_manager.clear_error_log(older_than_days)


# Create factory function for compatibility
def create_analyzer(project_root: str) -> CppAnalyzer:
    """Factory function to create a C++ analyzer"""
    return CppAnalyzer(project_root)


# Test function
if __name__ == "__main__":
    diagnostics.debug("Testing Python CppAnalyzer...")
    analyzer = CppAnalyzer(".")

    # Try to load from cache first
    assert analyzer.cache_orchestrator is not None
    if not analyzer.cache_orchestrator.load_cache():
        analyzer.index_project()

    stats = analyzer.get_stats()
    diagnostics.debug(f"Stats: {stats}")

    classes = analyzer.search_classes(".*", project_only=True)
    diagnostics.debug(f"Found {len(classes)} project classes")

    functions = analyzer.search_functions(".*", project_only=True)
    diagnostics.debug(f"Found {len(functions)} project functions")
