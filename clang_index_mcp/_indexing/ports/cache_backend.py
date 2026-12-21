"""Cache backend port for the indexing use-case layer.

This Protocol defines the interface that persistence backends must implement.
It lives in the indexing layer so that use cases depend on an abstraction rather
than on the persistence implementation.
"""

from pathlib import Path
from typing import Protocol, TypedDict, runtime_checkable

from typing_extensions import NotRequired

from ..._symbols.model import CallSiteDict, SymbolInfo
from ..._symbols.ports.parser import TypeAliasRecord


class CachePayload(TypedDict):
    """Versioned cache payload returned by ``load_cache`` on a validated hit.

    Built by the SQLite backend at payload format ``"2.0"``; the load gate
    (cache-metadata validation) omits the payload wholesale (``None``), never
    per-key, so every key below is guaranteed present on a hit. Key
    guarantees (cache schema versions):
    - ``version``: payload format tag, always ``"2.0"``.
    - ``include_dependencies``: echo of the request (cache_metadata key,
      present since schema v1.0); mismatch is a cache miss.
    - ``config_file_path`` / ``config_file_mtime``: config-change tracking
      metadata (cache_metadata keys); ``None`` when no config file is tracked.
    - ``compile_commands_path`` / ``compile_commands_mtime``:
      compile_commands.json tracking metadata (cache_metadata keys); ``None``
      when not tracked.
    - ``class_index`` / ``function_index``: symbols rebuilt from the symbols
      table (schema v1.0) keyed by name.
    - ``file_hashes``: file_metadata.file_hash (schema v1.0) per file path.
    - ``indexed_file_count``: cache_metadata key; normalized to ``0`` when a
      stale cache predates it.
    - ``timestamp``: load time (``time.time()``).
    """

    version: str
    include_dependencies: bool
    config_file_path: str | None
    config_file_mtime: float | None
    compile_commands_path: str | None
    compile_commands_mtime: float | None
    class_index: dict[str, list[SymbolInfo]]
    function_index: dict[str, list[SymbolInfo]]
    file_hashes: dict[str, str]
    indexed_file_count: int
    timestamp: float


class FileCacheData(TypedDict):
    """Cached per-file parse result loaded from the file cache.

    Key guarantees (file_metadata schema v1.0 columns; ``load_file_cache``
    always sets every key):
    - ``symbols``: symbols parsed for the file (empty when the parse failed).
    - ``success``: file_metadata.success; defaults to ``True`` for rows that
      predate the column.
    - ``error_message``: file_metadata.error_message; ``None`` when unset.
    - ``retry_count``: file_metadata.retry_count; defaults to ``0`` for rows
      that predate the column.
    """

    symbols: list[SymbolInfo]
    success: bool
    error_message: str | None
    retry_count: int


class TypeAliasDetail(TypedDict):
    """Detailed record for one alias name (``get_type_alias_details`` row).

    Key guarantees (type_aliases schema):
    - ``name`` / ``qualified_name`` / ``file`` / ``line``: columns present
      since schema v11.0, always set.
    - ``is_template_alias``: NotRequired — set only for template aliases
      (column added in schema v12.0).
    - ``template_params``: NotRequired — set only when the alias has template
      parameters (column added in schema v12.0); JSON-decoded array of
      ``{"name", "kind"[, "type"]}`` descriptors.
    """

    name: str
    qualified_name: str
    file: str
    line: int
    is_template_alias: NotRequired[bool]
    template_params: NotRequired[list[dict[str, str]]]


class TypeAliasInfo(TypedDict):
    """High-level alias info for a known type name (``get_type_alias_info`` row).

    Key guarantees (type_aliases schema v11.0+): ``canonical_type``,
    ``qualified_name``, ``namespace``, ``file``, ``line`` come from the
    matched row; ``input_was_alias`` is always ``True`` and ``is_ambiguous``
    always ``False`` for rows produced by the repository lookup;
    ``aliases`` lists every alias of the same canonical type.
    """

    canonical_type: str
    qualified_name: str
    namespace: str
    file: str
    line: int
    input_was_alias: bool
    is_ambiguous: bool
    aliases: list[TypeAliasDetail]


@runtime_checkable
class CacheBackend(Protocol):
    """Protocol defining the interface for cache backends."""

    def save_cache(
        self,
        class_index: dict[str, list[SymbolInfo]],
        function_index: dict[str, list[SymbolInfo]],
        file_hashes: dict[str, str],
        indexed_file_count: int,
        include_dependencies: bool = False,
        config_file_path: Path | None = None,
        config_file_mtime: float | None = None,
        compile_commands_path: Path | None = None,
        compile_commands_mtime: float | None = None,
    ) -> bool:
        """Save indexes to cache with configuration metadata."""
        ...

    def load_cache(
        self,
        include_dependencies: bool = False,
        config_file_path: Path | None = None,
        config_file_mtime: float | None = None,
        compile_commands_path: Path | None = None,
        compile_commands_mtime: float | None = None,
    ) -> CachePayload | None:
        """Load cache if it exists and is valid."""
        ...

    def save_file_cache(
        self,
        file_path: str,
        symbols: list[SymbolInfo],
        file_hash: str,
        compile_args_hash: str | None = None,
        success: bool = True,
        error_message: str | None = None,
        retry_count: int = 0,
    ) -> bool:
        """Save parsed symbols for a single file."""
        ...

    def load_file_cache(
        self, file_path: str, current_hash: str, compile_args_hash: str | None = None
    ) -> FileCacheData | None:
        """Load cached data for a file if hash matches."""
        ...

    def remove_file_cache(self, file_path: str) -> bool:
        """Remove cached data for a deleted file."""
        ...

    def save_type_aliases_batch(self, aliases: list[TypeAliasRecord]) -> int:
        """Batch insert type aliases using transaction."""
        ...

    def get_aliases_for_canonical(self, canonical_type: str) -> list[str]:
        """Get all alias names that resolve to a given canonical type."""
        ...

    def get_canonical_for_alias(self, alias_name: str) -> str | None:
        """Get canonical type for a given alias name."""
        ...

    def get_all_alias_mappings(self) -> dict[str, str]:
        """Get all alias -> canonical mappings."""
        ...

    def get_type_alias_info(self, type_name: str) -> TypeAliasInfo | None:
        """Get high-level information for a known type alias."""
        ...

    def get_type_alias_details(self, alias_names: list[str]) -> list[TypeAliasDetail]:
        """Get detailed records for a list of alias names."""
        ...

    def get_all_cached_file_paths(self) -> set[str]:
        """Return all file paths stored in file_metadata table."""
        ...

    def load_symbol_by_usr(self, usr: str) -> SymbolInfo | None:
        """Load a single symbol by its USR from persistent storage.

        Used to resolve external (non-project) symbols that are not held
        in the in-memory index.
        """
        ...

    def set_compile_args_hash(self, file_path: str, args_hash: str) -> bool:
        """Store or update the compile arguments hash for a file."""
        ...

    def get_compile_args_hash(self, file_path: str) -> str | None:
        """Return the stored compile arguments hash for a file."""
        ...

    def clear_compile_args_hashes(self) -> int:
        """Clear all stored compile arguments hashes from file_metadata."""
        ...

    def delete_call_sites_by_file(self, file_path: str) -> int:
        """Delete all call sites from a specific file."""
        ...

    def delete_call_sites_by_usr(self, usr: str) -> int:
        """Delete all call sites where the given USR appears as caller or callee."""
        ...

    def save_call_sites_batch(self, call_sites: list[CallSiteDict]) -> int:
        """Batch insert call sites using transaction."""
        ...

    def get_call_sites_for_caller(self, caller_usr: str) -> list[CallSiteDict]:
        """Get all call sites from a specific caller function."""
        ...

    def get_call_sites_for_callee(self, callee_usr: str) -> list[CallSiteDict]:
        """Get all call sites to a specific callee function."""
        ...

    def load_all_call_sites(self) -> list[CallSiteDict]:
        """Load all call sites from the database."""
        ...

    def rebuild_fts(self) -> bool:
        """Rebuild FTS5 index from scratch."""
        ...

    def ensure_schema_current(self) -> bool:
        """Ensure database schema is current before spawning workers."""
        ...

    def close(self) -> None:
        """Close the backend and release resources."""
        ...
