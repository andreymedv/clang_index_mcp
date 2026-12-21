"""Port defining the dependencies needed by search layer components.

This module defines the minimal interface that search functions require
from outer layers (compilation, persistence, symbols). This keeps the
search layer decoupled from concrete implementations.
"""

from collections.abc import Iterable, Sequence
from pathlib import Path
from types import TracebackType
from typing import Protocol, runtime_checkable

from ..._core.type_aliases import JsonObject, JsonValue


class IndexClassInfo(Protocol):
    """Symbol attributes accessed by search helpers."""

    name: str
    qualified_name: str


class SearchLock(Protocol):
    """Context-manager lock protocol used by the symbol index."""

    def __enter__(self) -> bool: ...

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
        /,
    ) -> None: ...


@runtime_checkable
class SearchIndexStore(Protocol):
    """Minimal interface for symbol index access used by search."""

    def iter_class_items(self) -> Iterable[tuple[str, Sequence[IndexClassInfo]]]: ...

    def iter_file_paths(self) -> Iterable[str]: ...

    def get_classes_by_name(self, name: str) -> Sequence[IndexClassInfo]: ...

    def get_functions_by_name(self, name: str) -> Sequence[IndexClassInfo]: ...

    def iter_file_items(self) -> Iterable[tuple[str, Sequence[IndexClassInfo]]]: ...

    def contains_usr(self, usr: str) -> bool: ...

    def get_symbol_by_usr(self, usr: str) -> IndexClassInfo | None: ...


@runtime_checkable
class SearchConcurrency(Protocol):
    """Minimal interface for concurrency primitives used by search."""

    @property
    def index_lock(self) -> SearchLock: ...


@runtime_checkable
class SearchCacheManager(Protocol):
    """Minimal interface for cache access used by search type alias resolution."""

    def get_canonical_for_alias(self, alias_name: str) -> str | None: ...

    def get_type_alias_info(self, type_name: str) -> JsonObject | None: ...

    def get_aliases_for_canonical(self, canonical_type: str) -> list[str]: ...

    def get_type_alias_details(self, alias_names: list[str]) -> Sequence[JsonValue]: ...


@runtime_checkable
class SearchCompilationEnv(Protocol):
    """Minimal interface for compilation environment used by search."""

    def is_project_file(self, file_path: str) -> bool: ...


@runtime_checkable
class SearchCallGraphService(Protocol):
    """Minimal interface for call graph service used by search."""

    @property
    def call_graph_analyzer(self) -> object: ...


@runtime_checkable
class SearchDependencies(Protocol):
    """Combined protocol for all search-layer dependencies.

    Components in _search accept this protocol instead of the full
    ProjectContext, ensuring they depend only on the interfaces they need.
    """

    @property
    def symbol_store(self) -> SearchIndexStore: ...

    @property
    def concurrency(self) -> SearchConcurrency: ...

    @property
    def cache_manager(self) -> SearchCacheManager: ...

    @property
    def compilation_env(self) -> SearchCompilationEnv: ...

    @property
    def call_graph_service(self) -> SearchCallGraphService: ...

    @property
    def project_root(self) -> Path: ...
