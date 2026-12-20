"""Shared base class for SQLite-backed repositories."""

import sqlite3
from collections.abc import Callable
from typing import TypeAlias

# Mirrors typeshed's _SqliteData (PEP 249 adapted scalars): the exact set
# sqlite3 accepts as bound parameters. bytearray/memoryview spelled out
# instead of ReadableBuffer because that alias is typing-only before 3.12.
SqliteParameter: TypeAlias = str | bytes | bytearray | memoryview | int | float | None


class BaseRepository:
    """Provides common connection access for SQLite-backed repositories."""

    def __init__(self, conn_getter: Callable[[], sqlite3.Connection | None]):
        """
        Args:
            conn_getter: Callable returning the current SQLite connection.
                         Survives cache reconnections.
        """
        self._conn_getter = conn_getter

    @property
    def conn(self) -> sqlite3.Connection:
        """Get the current database connection."""
        connection = self._conn_getter()
        assert connection is not None, "Database connection not initialized"
        return connection

    def _count_and_delete(
        self, table: str, condition: str, params: tuple[SqliteParameter, ...]
    ) -> int:
        """Count rows matching ``condition`` in ``table``, then delete them.

        Returns the number of deleted rows (0 when nothing matched).
        """
        cursor = self.conn.execute(f"SELECT COUNT(*) FROM {table} WHERE {condition}", params)
        count: int = cursor.fetchone()[0]
        if count == 0:
            return 0
        with self.conn:
            self.conn.execute(f"DELETE FROM {table} WHERE {condition}", params)
        return count
