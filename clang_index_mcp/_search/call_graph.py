"""Call graph analysis for C++ code."""

from typing import Protocol, TypedDict, cast
from typing_extensions import NotRequired

from .._symbols.model import SymbolInfo
from .._symbols.ports.parser import CallSiteRecord


class CallSiteDict(TypedDict):
    """Call site payload stored in and restored from SQLite."""

    caller_usr: str
    callee_usr: str
    file: str
    line: int
    column: int | None
    display_name: NotRequired[str | None]
    template_project_types: NotRequired[str | None]


class CallStatistics(TypedDict):
    """Placeholder call graph statistics (deprecated)."""

    total_functions_with_calls: int
    total_functions_being_called: int
    total_unique_calls: int
    most_called_functions: list[str]
    functions_with_most_calls: list[str]
    note: str


class CallSiteBackend(Protocol):
    """Backend interface used for lazy call site loading."""

    def delete_call_sites_by_usr(self, usr: str) -> None: ...

    def get_call_sites_for_caller(self, caller_usr: str) -> list[CallSiteDict]: ...

    def get_call_sites_for_callee(self, callee_usr: str) -> list[CallSiteDict]: ...


class CallSite:
    """Represents a single call site with location information."""

    __slots__ = (
        "callee_usr",
        "caller_usr",
        "column",
        "display_name",
        "file",
        "line",
        "template_project_types",
    )

    def __init__(
        self,
        caller_usr: str,
        callee_usr: str,
        file: str,
        line: int,
        column: int | None = None,
        display_name: str | None = None,
        template_project_types: str | None = None,
    ):
        self.caller_usr = caller_usr
        self.callee_usr = callee_usr
        self.file = file
        self.line = line
        self.column = column
        self.display_name = display_name
        self.template_project_types = template_project_types

    def to_dict(self) -> CallSiteDict:
        """Convert to dictionary for storage."""
        result: CallSiteDict = {
            "caller_usr": self.caller_usr,
            "callee_usr": self.callee_usr,
            "file": self.file,
            "line": self.line,
            "column": self.column,
        }
        if self.display_name:
            result["display_name"] = self.display_name
        if self.template_project_types:
            result["template_project_types"] = self.template_project_types
        return result

    def __eq__(self, other: object):
        if not isinstance(other, CallSite):
            return False
        return (
            self.caller_usr == other.caller_usr
            and self.callee_usr == other.callee_usr
            and self.file == other.file
            and self.line == other.line
        )

    def __hash__(self):
        return hash((self.caller_usr, self.callee_usr, self.file, self.line))

    def __repr__(self):
        return f"CallSite({self.caller_usr} -> {self.callee_usr} at {self.file}:{self.line})"


class CallGraphAnalyzer:
    """Manages call graph analysis for C++ code with line-level precision."""

    def __init__(self, cache_backend: CallSiteBackend | None = None) -> None:
        """
        Initialize CallGraphAnalyzer.

        Args:
            cache_backend: SQLiteCacheBackend for lazy loading call graph data.
                          Required for Task 4.3 memory optimization (~2 GB savings).
                          Call graph relationships are stored ONLY in SQLite,
                          not in memory.
        """
        # Phase 4: Task 4.3 - Remove in-memory call_graph and reverse_call_graph dicts
        # All call graph queries now go directly to SQLite (~2 GB memory savings)
        # The call_graph and reverse_call_graph dicts have been removed

        # Phase 3: Line-level call site tracking
        # Only stores call sites from CURRENT indexing session
        # Historical call sites are loaded on-demand from SQLite via cache_backend
        self.call_sites: set[CallSite] = (
            set()
        )  # Current session call sites (using set to avoid duplicates)

        # Memory optimization: ALL call graph data stored in SQLite
        self.cache_backend: CallSiteBackend | None = cache_backend

    def add_call(
        self,
        caller_usr: str,
        callee_usr: str,
        file: str | None = None,
        line: int | None = None,
        column: int | None = None,
        store_call_site: bool = True,
        display_name: str | None = None,
        template_project_types: str | None = None,
    ):
        """
        Add a function call relationship with optional location information.

        Args:
            caller_usr: USR of calling function
            callee_usr: USR of called function
            file: Source file containing call (Phase 3)
            line: Line number of call (Phase 3)
            column: Column number of call (Phase 3, optional)
            store_call_site: If True, store CallSite in memory (default).
                           Set to False when main process saves directly to SQLite
                           to avoid memory accumulation (~1.9 GB for large projects).
            display_name: Specialized display name (e.g. "std::make_shared<Sensor>")
            template_project_types: JSON array of project types in template args
        """
        if caller_usr and callee_usr:
            # Phase 4: Task 4.3 - Removed in-memory call_graph and reverse_call_graph
            # Call graph relationships are now stored ONLY in SQLite via call_sites table

            # Phase 3: Store call site with location if provided
            # Phase 4: Only store in memory if store_call_site=True
            # Main process should set store_call_site=False and save directly to SQLite
            if store_call_site and file and line:
                call_site = CallSite(
                    caller_usr,
                    callee_usr,
                    file,
                    line,
                    column,
                    display_name,
                    template_project_types,
                )
                self.call_sites.add(call_site)  # Using set.add() to automatically deduplicate

    def clear(self):
        """
        Clear all call graph data.

        Phase 4: Task 4.3 - Only clears current session call_sites.
        Historical call graph data in SQLite is not affected.
        """
        # Phase 4: Task 4.3 - Removed in-memory call_graph and reverse_call_graph
        # Only clear current session call sites
        self.call_sites.clear()

    def remove_symbol(self, usr: str):
        """
        Remove a symbol from the call graph completely.

        Phase 4: Task 4.3 - Deletes call sites from SQLite where USR appears as caller or callee.
        """
        # Phase 4: Task 4.3 - Delete from SQLite instead of in-memory dicts
        if self.cache_backend:
            try:
                self.cache_backend.delete_call_sites_by_usr(usr)
                # Silently ignore if no call sites found (not an error)
            except Exception:
                pass  # Silently ignore deletion errors

        # Also remove from current session call_sites (if any)
        self.call_sites = {
            cs for cs in self.call_sites if cs.caller_usr != usr and cs.callee_usr != usr
        }

    def rebuild_from_symbols(self, symbols: list[SymbolInfo]):
        """
        Rebuild call graph from symbol list.

        DEPRECATED (v9.0): This method is now a no-op.
        Call graph data is loaded lazily from SQLite via find_incoming_calls/find_callees.
        The calls/called_by fields were removed from SymbolInfo in v9.0.

        For backward compatibility, this method is kept but does nothing.
        """
        # v9.0: No-op - call graph is now loaded lazily from SQLite
        # The calls/called_by fields were removed from SymbolInfo

    def process_call_buffer(self, calls_buffer: list[CallSiteRecord]) -> None:
        """Process buffered call records produced during indexing."""
        if not calls_buffer:
            return

        for record in calls_buffer:
            self.add_call(
                record.caller_usr,
                record.callee_usr,
                record.file,
                record.line,
                record.column,
                display_name=record.display_name,
                template_project_types=record.template_project_types,
            )

    def restore_call_sites(self, call_sites_data: list[CallSiteDict]):
        """
        Restore call sites from database-loaded dictionaries.

        Args:
            call_sites_data: List of dicts with keys: caller_usr, callee_usr, file, line, column,
                            display_name (optional), template_project_types (optional)
        """
        for cs_dict in call_sites_data:
            call_site = CallSite(
                caller_usr=cs_dict["caller_usr"],
                callee_usr=cs_dict["callee_usr"],
                file=cs_dict["file"],
                line=cs_dict["line"],
                column=cs_dict.get("column"),
                display_name=cs_dict.get("display_name"),
                template_project_types=cs_dict.get("template_project_types"),
            )
            self.call_sites.add(call_site)  # Using set.add() to automatically deduplicate

    def _find_related_usrs(self, function_usr: str, incoming: bool) -> set[str]:
        """USRs connected to function_usr (incoming=True: callers, False: callees).

        Queries SQLite exclusively (no in-memory dicts); all call graph data is
        stored exclusively in the call_sites table. Current-session call sites
        are also checked before they are saved to SQLite.
        """
        result: set[str] = set()

        if self.cache_backend:
            try:
                db_results = (
                    self.cache_backend.get_call_sites_for_callee(function_usr)
                    if incoming
                    else self.cache_backend.get_call_sites_for_caller(function_usr)
                )
                key = "caller_usr" if incoming else "callee_usr"
                for cs_dict in db_results:
                    usr = cast(str, cs_dict.get(key))
                    if usr:
                        result.add(usr)
            except Exception:
                pass  # Silently ignore DB errors, return empty set

        # Also check current session call_sites (before they're saved to SQLite)
        for cs in self.call_sites:
            if (cs.callee_usr if incoming else cs.caller_usr) == function_usr:
                result.add(cs.caller_usr if incoming else cs.callee_usr)

        return result

    def find_incoming_calls(self, function_usr: str) -> set[str]:
        """
        Find all functions that call the specified function.

        Phase 4: Task 4.3 - Queries ONLY SQLite (no in-memory dicts).
        All call graph data is now stored exclusively in the call_sites table.
        """
        return self._find_related_usrs(function_usr, incoming=True)

    def find_callees(self, function_usr: str) -> set[str]:
        """
        Find all functions called by the specified function.

        Phase 4: Task 4.3 - Queries ONLY SQLite (no in-memory dicts).
        All call graph data is now stored exclusively in the call_sites table.
        """
        return self._find_related_usrs(function_usr, incoming=False)

    def get_call_paths(self, from_usr: str, to_usr: str, max_depth: int = 10) -> list[list[str]]:
        """Find all call paths from one function to another"""
        if from_usr == to_usr:
            return [[from_usr]]

        if max_depth <= 0:
            return []

        paths: list[list[str]] = []

        # Get direct callees
        callees = self.find_callees(from_usr)

        for callee in callees:
            if callee == to_usr:
                # Direct call found
                paths.append([from_usr, to_usr])
            else:
                # Recursively search for paths
                sub_paths = self.get_call_paths(callee, to_usr, max_depth - 1)
                for sub_path in sub_paths:
                    paths.append([from_usr] + sub_path)

        return paths

    def get_call_statistics(self) -> CallStatistics:
        """
        Get statistics about the call graph.

        DEPRECATED (Phase 4, Task 4.3): This method is now deprecated.
        The in-memory call_graph and reverse_call_graph dicts were removed
        to save ~2 GB of memory. Statistics would require expensive SQLite queries.

        Returns placeholder data for backward compatibility.
        """
        # Phase 4: Task 4.3 - Return placeholder data (method deprecated)
        return {
            "total_functions_with_calls": 0,
            "total_functions_being_called": 0,
            "total_unique_calls": 0,
            "most_called_functions": [],
            "functions_with_most_calls": [],
            "note": "DEPRECATED: get_call_statistics() is deprecated in Phase 4 (Task 4.3). "
            "Use SQLite queries directly for call graph statistics if needed.",
        }

    def _get_most_called_functions(self, limit: int) -> list[tuple[str, int]]:
        """
        Get the most frequently called functions.

        DEPRECATED (Phase 4, Task 4.3): Placeholder for backward compatibility.
        """
        return []

    def _get_functions_with_most_calls(self, limit: int) -> list[tuple[str, int]]:
        """
        Get functions that make the most calls.

        DEPRECATED (Phase 4, Task 4.3): Placeholder for backward compatibility.
        """
        return []

    # Phase 3: Line-level call site methods

    def _get_call_sites_for(self, usr: str, incoming: bool) -> list[CallSite]:
        """Call sites connected to usr, merged from session and SQLite, sorted.

        Uses lazy loading: first checks in-memory call_sites (current session),
        then queries SQLite for historical call sites. ``incoming=True`` returns
        call sites where usr is the callee; False where usr is the caller.
        """
        # First, get call sites from current session (in-memory)
        current_session = [
            cs for cs in self.call_sites if (cs.callee_usr if incoming else cs.caller_usr) == usr
        ]

        # Then, get historical call sites from SQLite (lazy loading)
        if self.cache_backend:
            try:
                db_results = (
                    self.cache_backend.get_call_sites_for_callee(usr)
                    if incoming
                    else self.cache_backend.get_call_sites_for_caller(usr)
                )
                for cs_dict in db_results:
                    call_site = CallSite(
                        caller_usr=cs_dict["caller_usr"] if incoming else usr,
                        callee_usr=usr if incoming else cs_dict["callee_usr"],
                        file=cs_dict["file"],
                        line=cs_dict["line"],
                        column=cs_dict.get("column"),
                        display_name=cs_dict.get("display_name"),
                        template_project_types=cs_dict.get("template_project_types"),
                    )
                    # Avoid duplicates (current session may have same call sites)
                    if call_site not in current_session:
                        current_session.append(call_site)
            except Exception:
                pass  # SQLite errors shouldn't break the query

        return sorted(current_session, key=lambda cs: (cs.file, cs.line))

    def get_call_sites_for_caller(self, caller_usr: str) -> list[CallSite]:
        """
        Get all call sites from a specific caller function.

        Uses lazy loading: first checks in-memory call_sites (current session),
        then queries SQLite for historical call sites.

        Args:
            caller_usr: USR of the calling function

        Returns:
            List of CallSite objects for this caller
        """
        return self._get_call_sites_for(caller_usr, incoming=False)

    def get_call_sites_for_callee(self, callee_usr: str) -> list[CallSite]:
        """
        Get all call sites to a specific callee function.

        Uses lazy loading: first checks in-memory call_sites (current session),
        then queries SQLite for historical call sites.

        Args:
            callee_usr: USR of the called function

        Returns:
            List of CallSite objects for this callee
        """
        return self._get_call_sites_for(callee_usr, incoming=True)

    def get_all_call_sites(self) -> list[CallSiteDict]:
        """
        Get all call sites as dictionaries for storage.

        Returns:
            List of call site dictionaries (sorted by file and line)
        """
        sorted_call_sites = sorted(self.call_sites, key=lambda cs: (cs.file, cs.line))
        return [cs.to_dict() for cs in sorted_call_sites]
