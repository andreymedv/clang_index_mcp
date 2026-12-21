"""
Session Manager - Persists MCP server session across restarts

Saves last project directory and config to a session file,
allowing automatic resume on server restart.
"""

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import TypedDict, cast
from typing_extensions import NotRequired

from .._core import diagnostics


class SessionData(TypedDict):
    """Session state persisted to disk."""

    config_file: str
    last_accessed: NotRequired[str]
    version: NotRequired[str]


def _as_session_data(payload: object) -> SessionData | None:
    """Validate a decoded session payload against ``SessionData``'s declared shape.

    Declared fields must have the exact runtime types the ``SessionData``
    TypedDict declares (``NotRequired`` fields may be absent, but not mistyped);
    unknown extra keys are ignored. Returns the validated fields as
    ``SessionData``, or ``None`` with a warning if the payload does not match.
    """
    if not isinstance(payload, dict):
        diagnostics.warning("Invalid session file format")
        return None

    if "config_file" not in payload:
        diagnostics.warning("Session missing config_file")
        return None
    if not isinstance(payload["config_file"], str):
        diagnostics.warning("Session config_file is not a string")
        return None

    # JSON -> SessionData boundary: deliberately no cast here. ``dict`` and
    # ``TypedDict`` are mutually unassignable, and a single ``cast()`` across
    # them is rejected by reportInvalidCast (only the double hop
    # ``cast(SessionData, cast(object, ...))`` type-checks). Instead every
    # declared field is runtime-checked above and the typed dict is assembled
    # from the checked subscripts, so the result is validated, not asserted.
    session: SessionData = {"config_file": payload["config_file"]}

    if "last_accessed" in payload:
        if not isinstance(payload["last_accessed"], str):
            diagnostics.warning("Session last_accessed is not a string")
            return None
        session["last_accessed"] = payload["last_accessed"]

    if "version" in payload:
        if not isinstance(payload["version"], str):
            diagnostics.warning("Session version is not a string")
            return None
        session["version"] = payload["version"]

    return session


class SessionManager:
    """Manages persistent session state across server restarts"""

    def __init__(self, cache_dir: str = ".mcp_cache"):
        """Initialize session manager

        Args:
            cache_dir: Directory to store session file (default: .mcp_cache)
        """
        self.cache_dir = Path(cache_dir)
        self.session_file = self.cache_dir / "session.json"

    def save_session(self, config_file: str) -> None:
        """Save current session to disk

        Args:
            config_file: Absolute path to the configuration file
        """
        try:
            # Ensure cache directory exists
            self.cache_dir.mkdir(parents=True, exist_ok=True)

            session_data = {
                "config_file": str(config_file),
                "last_accessed": datetime.now(timezone.utc).isoformat(),
                "version": "2.0",  # Bump version due to schema change
            }

            # Atomic write via temp file
            temp_file = self.session_file.with_suffix(".tmp")
            with open(temp_file, "w", encoding="utf-8") as f:
                json.dump(session_data, f, indent=2)

            # Atomic rename
            temp_file.replace(self.session_file)

            diagnostics.debug(f"Session saved: {config_file}")

        except Exception as e:
            diagnostics.warning(f"Failed to save session: {e}")

    def load_session(self) -> SessionData | None:
        """Load last session from disk

        Returns:
            Session data dict if valid session exists, None otherwise
            Dict contains: config_file, last_accessed
        """
        try:
            if not self.session_file.exists():
                diagnostics.debug("No saved session found")
                return None

            with open(self.session_file, "r", encoding="utf-8") as f:
                # The one boundary cast: stdlib types json.load as returning Any,
                # and an Any expression is only absorbable via a cast operand
                # (binding or passing it reports reportAny). Nothing is asserted
                # blindly here -- _as_session_data validates the payload at
                # runtime before it is typed as SessionData.
                session = _as_session_data(cast(object, json.load(f)))
            if session is None:
                return None

            # Check if config file still exists
            config_file = Path(session["config_file"])
            if not config_file.exists() or not config_file.is_file():
                diagnostics.info(f"Saved config file no longer exists: {config_file}")
                return None

            diagnostics.debug(f"Loaded session: {session['config_file']}")
            return session

        except Exception as e:
            diagnostics.warning(f"Failed to load session: {e}")
            return None

    def clear_session(self) -> None:
        """Clear saved session"""
        try:
            if self.session_file.exists():
                self.session_file.unlink()
                diagnostics.debug("Session cleared")
        except Exception as e:
            diagnostics.warning(f"Failed to clear session: {e}")

    def has_session(self) -> bool:
        """Check if a saved session exists

        Returns:
            True if session file exists and is readable
        """
        return self.session_file.exists()
