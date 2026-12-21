"""Canonical definition of the worker task result tuple.

The 11-position tuple returned by ``worker_bootstrap.process_file_worker`` in
each spawned worker process and consumed by the parent process (indexing task
submitter, worker result merger, incremental worker orchestrator). Defined
once here so the producer and every consumer describe the same contract.
"""

from typing import TYPE_CHECKING, TypeAlias

if TYPE_CHECKING:
    from .._symbols.model import CallSiteDict, SymbolInfo

WorkerTaskResult: TypeAlias = tuple[
    str,
    bool,
    bool,
    list["SymbolInfo"],
    list["CallSiteDict"],
    dict[str, str],
    str,
    str,
    str | None,
    int,
    bool,
]
