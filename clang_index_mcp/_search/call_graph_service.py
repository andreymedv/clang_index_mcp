"""
Call graph analysis service — extracted from CppAnalyzer.

Handles call graph queries: incoming/outgoing calls, call sites,
and call paths between functions.
"""

import json
from typing import Protocol, cast

from .._core import diagnostics
from .._persistence.cache_manager import CacheManager
from .._search.call_graph import CallGraphAnalyzer, CallSite, CallSiteBackend
from .._search.dependency_graph import DependencyGraphBuilder
from .._symbols.model import SymbolInfo, build_location_objects, omit_empty
from .._symbols.ports.parser import CallSiteRecord
from .._symbols.usr_decoder import usr_to_display_name

from .._core.type_aliases import JsonValue


class SymbolLookup(Protocol):
    """Symbol index access used by call graph queries."""

    def contains_usr(self, usr: str) -> bool: ...

    def get_functions_by_name(self, name: str) -> list[SymbolInfo]: ...

    def get_symbol_by_usr(self, usr: str) -> SymbolInfo | None: ...

    def resolve_symbol_info(self, usr: str) -> dict[str, JsonValue] | None: ...


class FunctionSearch(Protocol):
    """Function search surface used by call graph queries."""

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
    ) -> list[dict[str, JsonValue]] | tuple[list[dict[str, JsonValue]], int]: ...


class CallGraphService:
    """
    Manages call graph analysis: incoming/outgoing calls, call sites,
    and call path queries.
    """

    def __init__(self, cache_manager: CacheManager):
        """
        Initialize CallGraphService.

        Args:
            cache_manager: Cache manager for persistent call site storage.
        """
        self.cache_manager = cache_manager

        # Dependencies set after construction to break the circular dependency
        # between CallGraphService and SymbolIndexStore/QueryEngine.
        self.symbol_store: SymbolLookup = cast(SymbolLookup, cast(object, None))
        self.query_engine: FunctionSearch = cast(FunctionSearch, cast(object, None))

        self.call_graph_analyzer = CallGraphAnalyzer()
        self.dependency_graph: DependencyGraphBuilder | None = None

    def set_dependencies(self, symbol_store: SymbolLookup, query_engine: FunctionSearch) -> None:
        """Wire symbol store and query engine after they are created."""
        self.symbol_store = symbol_store
        self.query_engine = query_engine

    def set_dependency_graph(self, builder: DependencyGraphBuilder | None) -> None:
        """Set the dependency graph builder, wired by the composition root."""
        self.dependency_graph = builder
        if builder is not None:
            diagnostics.debug("Dependency graph builder initialized")
        else:
            diagnostics.debug("Dependency graph not available (non-SQLite backend)")

    def setup_cache_backend(self) -> None:
        """Wire the call graph analyzer to the SQLite cache backend."""
        self.call_graph_analyzer.cache_backend = cast(
            CallSiteBackend, cast(object, self.cache_manager.backend)
        )

    # ------------------------------------------------------------------
    # Call site streaming (used during indexing)
    # ------------------------------------------------------------------

    def _process_call_buffer(self, calls_buffer: list[CallSiteRecord]) -> None:
        """Process the call buffer and add relationships to the call graph analyzer."""
        if not calls_buffer:
            return

        diagnostics.debug(f"Processing {len(calls_buffer)} calls from buffer")
        diagnostics.debug(f"First call format: {calls_buffer[0]}")

        self.call_graph_analyzer.process_call_buffer(calls_buffer)

    def stream_call_sites(self, file_path: str, call_sites: list[dict[str, object]]) -> None:
        """Stream call sites to SQLite and update in-memory call graph."""
        diagnostics.debug(f"Streaming {len(call_sites)} call sites from {file_path} to SQLite")
        cache_manager = self.cache_manager
        if cache_manager and cache_manager.backend:
            cache_manager.backend.delete_call_sites_by_file(file_path)
            cache_manager.backend.save_call_sites_batch(call_sites)

        for cs_dict in call_sites:
            self.call_graph_analyzer.add_call(
                cast(str, cs_dict["caller_usr"]),
                cast(str, cs_dict["callee_usr"]),
                cast(str, cs_dict["file"]),
                cast(int, cs_dict["line"]),
                cast(int | None, cs_dict.get("column")),
                store_call_site=False,
            )

    # ------------------------------------------------------------------
    # Public query methods
    # ------------------------------------------------------------------

    def find_incoming_calls(
        self,
        function_name: str,
        class_name: str = "",
        include_call_sites: bool = True,
        project_only: bool = True,
    ) -> dict[str, JsonValue]:
        """
        Find all functions that call the specified function.

        Args:
            function_name: Name of the target function
            class_name: Optional class name to disambiguate methods
            include_call_sites: Whether to include call site locations (Phase 3)
            project_only: When True (default), only return callers from project files.
                When False, also include callers from external dependencies (shown as
                {"usr": "<USR>", "is_project": false} entries since no metadata is indexed).

        Returns:
            Dictionary with:
                - callers: List of caller function info (backward compatible)
                - call_sites: List of call site locations (Phase 3, if include_call_sites=True)
        """
        callers_list: list[dict[str, JsonValue]] = []
        call_sites_list: list[dict[str, JsonValue]] = []

        target_functions = cast(
            list[dict[str, JsonValue]],
            self.query_engine.search_functions(
                function_name, project_only=False, class_name=class_name
            ),
        )

        target_usrs = self._collect_target_usrs(target_functions)

        total_raw_callers = 0
        for usr in target_usrs:
            callers = self.call_graph_analyzer.find_incoming_calls(usr)
            total_raw_callers += len(callers)
            for caller_usr in callers:
                self._add_caller(caller_usr, callers_list, project_only)

            if include_call_sites:
                call_sites = self.call_graph_analyzer.get_call_sites_for_callee(usr)
                for call_site in call_sites:
                    self._add_call_site(call_site, call_sites_list, project_only)

        target_qualified_name = (
            target_functions[0]["qualified_name"] if target_functions else function_name
        )
        result: dict[str, object] = {
            "function": function_name,
            "callers": callers_list,
            "_function_found": len(target_usrs) > 0,
            "_has_any_in_graph": total_raw_callers > 0,
            "_target_qualified_name": target_qualified_name,
        }

        if include_call_sites:
            call_sites_list.sort(key=lambda cs: (cs["file"], cs["line"]))
            result["call_sites"] = call_sites_list
            result["total_call_sites"] = len(call_sites_list)

        return cast(dict[str, JsonValue], result)

    def find_callees(
        self, function_name: str, class_name: str = "", project_only: bool = True
    ) -> dict[str, JsonValue]:
        """
        Find all functions called by the specified function.

        Args:
            function_name: Name of the source function
            class_name: Optional class name to disambiguate methods
            project_only: When True (default), only return callees from project files.
                When False, also include callees from external dependencies.

        Returns:
            Dictionary with:
                - function: The source function name
                - callees: List of callee function info
        """
        callees_list: list[dict[str, JsonValue]] = []

        target_functions = cast(
            list[dict[str, JsonValue]],
            self.query_engine.search_functions(
                function_name, project_only=False, class_name=class_name
            ),
        )

        target_usrs = self._collect_target_usrs(target_functions)

        total_raw_callees = 0
        for usr in target_usrs:
            callees = self.call_graph_analyzer.find_callees(usr)
            total_raw_callees += len(callees)
            for callee_usr in callees:
                self._add_callee(callee_usr, callees_list, project_only, target_usrs)

        target_qualified_name = (
            target_functions[0]["qualified_name"] if target_functions else function_name
        )
        payload: dict[str, object] = {
            "function": function_name,
            "callees": callees_list,
            "_function_found": len(target_usrs) > 0,
            "_has_any_in_graph": total_raw_callees > 0,
            "_target_qualified_name": target_qualified_name,
        }
        return cast(dict[str, JsonValue], payload)

    def get_call_sites(
        self, function_name: str, class_name: str = ""
    ) -> list[dict[str, JsonValue]]:
        """
        Get all call sites FROM a specific function with line-level precision (Phase 3).

        Args:
            function_name: Name of the source function
            class_name: Optional class name to disambiguate methods

        Returns:
            List of call site dictionaries with exact file:line:column locations
        """
        call_sites_list: list[dict[str, JsonValue]] = []

        source_functions = cast(
            list[dict[str, JsonValue]],
            self.query_engine.search_functions(
                function_name, project_only=False, class_name=class_name
            ),
        )

        source_usrs = self._collect_target_usrs(source_functions)

        for usr in source_usrs:
            call_sites = self.call_graph_analyzer.get_call_sites_for_caller(usr)
            for call_site in call_sites:
                if self.symbol_store.contains_usr(call_site.callee_usr):
                    call_sites_list.append(self._build_call_site_entry(call_site))
                else:
                    self._add_external_call_site(call_site, call_sites_list)

        call_sites_list.sort(key=lambda cs: (cs["file"], cs["line"]))

        return call_sites_list

    def get_call_path(
        self, from_function: str, to_function: str, max_depth: int = 10
    ) -> list[list[str]]:
        """Find call paths from one function to another using BFS"""
        from_funcs = self.query_engine.search_functions(from_function, project_only=False)
        to_funcs = self.query_engine.search_functions(to_function, project_only=False)

        if not from_funcs or not to_funcs:
            return []

        from_usrs = self._collect_target_usrs(cast(list[dict[str, JsonValue]], from_funcs))
        to_usrs = self._collect_target_usrs(cast(list[dict[str, JsonValue]], to_funcs))

        return self._find_paths_bfs(from_usrs, to_usrs, max_depth)

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _collect_target_usrs(self, target_functions: list[dict[str, JsonValue]]) -> set[str]:
        """Collect USRs for target functions by matching file/line metadata."""
        target_usrs: set[str] = set()
        for func in target_functions:
            _loc = cast(
                dict[str, str | int],
                cast(object, func.get("definition") or func.get("declaration") or {}),
            )
            _func_file = _loc.get("file")
            _func_line = _loc.get("line")
            for symbol in self.symbol_store.get_functions_by_name(
                cast(str, func["qualified_name"]).split("::")[-1]
            ):
                if symbol.usr and symbol.file == _func_file and symbol.line == _func_line:
                    target_usrs.add(symbol.usr)
        return target_usrs

    def _add_known_symbol(self, usr: str, out_list: list[dict[str, JsonValue]]) -> bool:
        """Append the project-index entry for usr if known. Returns True if added."""
        info = self.symbol_store.get_symbol_by_usr(usr)
        if info is None:
            return False
        entry: dict[str, object] = {
            "qualified_name": info.qualified_name or info.name,
            "kind": info.kind,
            "signature": info.signature,
            "parent_class": info.parent_class or None,
            "is_project": info.is_project,
            **build_location_objects(info),
        }
        out_list.append(cast(dict[str, JsonValue], cast(object, omit_empty(entry))))
        return True

    def _add_external_symbol(self, usr: str, out_list: list[dict[str, JsonValue]]) -> None:
        """Append a fallback entry for a usr that has no project-index metadata."""
        rich = self.symbol_store.resolve_symbol_info(usr)
        if rich is not None:
            out_list.append(rich)
        else:
            out_list.append(
                {
                    "qualified_name": usr_to_display_name(usr),
                    "is_project": False,
                }
            )

    def _add_caller(
        self, caller_usr: str, callers_list: list[dict[str, JsonValue]], project_only: bool
    ) -> None:
        """Add a single caller to the callers list, respecting project_only filter."""
        if self._add_known_symbol(caller_usr, callers_list):
            return
        if not project_only:
            self._add_external_symbol(caller_usr, callers_list)

    def _add_call_site(
        self, call_site: CallSite, call_sites_list: list[dict[str, JsonValue]], project_only: bool
    ) -> None:
        """Add a single call site to the call sites list, respecting project_only filter."""
        caller_info = self.symbol_store.get_symbol_by_usr(call_site.caller_usr)
        if caller_info is not None:
            call_sites_list.append(
                {
                    "file": call_site.file,
                    "line": call_site.line,
                    "column": call_site.column,
                    "caller": caller_info.name,
                    "caller_file": caller_info.file,
                    "caller_signature": caller_info.signature,
                }
            )
        elif not project_only:
            call_sites_list.append(
                {
                    "file": call_site.file,
                    "line": call_site.line,
                    "column": call_site.column,
                    "caller": usr_to_display_name(call_site.caller_usr),
                }
            )

    def _build_call_site_entry(self, call_site: CallSite) -> dict[str, JsonValue]:
        """Build a call site entry for a callee that exists in the project index."""
        target_info = self.symbol_store.get_symbol_by_usr(call_site.callee_usr)
        assert target_info is not None
        entry: dict[str, JsonValue] = {
            "target": target_info.name,
            "target_signature": target_info.signature,
            "target_file": target_info.file,
            "target_kind": target_info.kind,
            "file": call_site.file,
            "line": call_site.line,
            "column": call_site.column,
        }
        if call_site.display_name:
            entry["target"] = call_site.display_name
        return entry

    def _add_external_call_site(
        self, call_site: CallSite, call_sites_list: list[dict[str, JsonValue]]
    ) -> None:
        """Add an external call site if it is template-mediated."""
        if not (call_site.display_name and call_site.template_project_types):
            return
        try:
            tmpl_types = json.loads(call_site.template_project_types)
        except (json.JSONDecodeError, TypeError):
            tmpl_types = []
        call_sites_list.append(
            {
                "target": call_site.display_name,
                "target_kind": "function",
                "file": call_site.file,
                "line": call_site.line,
                "column": call_site.column,
                "is_template_mediated": True,
                "template_types": tmpl_types,
            }
        )

    def _add_callee(
        self,
        callee_usr: str,
        callees_list: list[dict[str, JsonValue]],
        project_only: bool,
        target_usrs: set[str],
    ) -> None:
        """Add a single callee to the callees list, respecting project_only filter."""
        if self._add_known_symbol(callee_usr, callees_list):
            return

        tmpl_info = self._get_template_mediated_info(target_usrs, callee_usr)
        if tmpl_info:
            callees_list.append(tmpl_info)
            return

        if not project_only:
            self._add_external_symbol(callee_usr, callees_list)

    def _find_paths_bfs(
        self, from_usrs: set[str], to_usrs: set[str], max_depth: int
    ) -> list[list[str]]:
        """Perform BFS to find paths between sets of USRs."""
        paths: list[list[str]] = []
        for from_usr in from_usrs:
            queue = [(from_usr, [from_usr])]
            visited = {from_usr}
            depth = 0

            while queue and depth < max_depth:
                next_queue: list[tuple[str, list[str]]] = []
                for current_usr, path in queue:
                    if current_usr in to_usrs:
                        name_path: list[str] = []
                        for usr in path:
                            info = self.symbol_store.get_symbol_by_usr(usr)
                            if info is not None:
                                name_path.append(
                                    f"{info.parent_class}::{info.name}"
                                    if info.parent_class
                                    else info.name
                                )
                        paths.append(name_path)
                        continue

                    for callee_usr in self.call_graph_analyzer.find_callees(current_usr):
                        if callee_usr not in visited:
                            visited.add(callee_usr)
                            next_queue.append((callee_usr, path + [callee_usr]))

                queue = next_queue
                depth += 1

        return paths

    def _get_template_mediated_info(
        self, target_usrs: set[str], callee_usr: str
    ) -> dict[str, JsonValue] | None:
        """Check if a callee has template-mediated project type relevance.

        When an external template function (e.g. std::make_shared) is called with a
        project type as a template argument, this returns a result dict that surfaces
        the call even when project_only=True.

        Returns None if no project-type template args are found.
        """
        backend = self.cache_manager.backend
        if backend is None or not hasattr(backend, "get_template_mediated_call_sites"):
            return None
        rows = backend.get_template_mediated_call_sites(list(target_usrs), callee_usr)
        if not rows:
            return None
        row = rows[0]
        display_name = row.get("display_name") or usr_to_display_name(callee_usr)
        try:
            project_types = json.loads(row["template_project_types"])
        except (json.JSONDecodeError, TypeError):
            project_types = []
        return {
            "qualified_name": display_name,
            "is_project": False,
            "is_template_mediated": True,
            "template_types": project_types,
        }
