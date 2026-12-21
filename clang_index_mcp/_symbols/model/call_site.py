"""Call site payload model shared by the storage and call-graph layers."""

from typing import TypedDict

from typing_extensions import NotRequired


class CallSiteDict(TypedDict):
    """Call site payload stored in and restored from SQLite.

    Mirrors the ``call_sites`` table row (schema v8.0; key guarantees):
    - ``caller_usr`` / ``callee_usr``: NOT NULL columns, always present.
    - ``file`` / ``line``: NOT NULL columns (schema v8.0), always present.
    - ``column``: always present; ``None`` when the call has no column info
      (nullable column).
    - ``display_name`` / ``template_project_types``: NotRequired — added in
      schema v17.0 and omitted by producers when empty (see
      ``CallSite.to_dict``); ``None`` when the column is NULL.
    """

    caller_usr: str
    callee_usr: str
    file: str
    line: int
    column: int | None
    display_name: NotRequired[str | None]
    template_project_types: NotRequired[str | None]
