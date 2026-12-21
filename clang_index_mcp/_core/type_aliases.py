"""Shared type aliases used across package boundaries."""

from typing import TypeAlias

JsonValue: TypeAlias = dict[str, "JsonValue"] | list["JsonValue"] | str | int | float | bool | None

# JsonObject names the JSON-object representation (first member of the JsonValue union).
JsonObject: TypeAlias = dict[str, JsonValue]
