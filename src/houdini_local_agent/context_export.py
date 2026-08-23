"""Read-only assembly of Local Agent context from Classic Bridge helpers."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any


def export_selected_upstream_context(
    *,
    inspect_selected_nodes: Callable[[], Mapping[str, Any]],
    resolve_node: Callable[[str], Any],
    inspect_upstream_network: Callable[[Any], Mapping[str, Any]],
    format_context: Callable[[Mapping[str, Any]], str],
) -> str:
    """Return formatted context for the first selected node and its inputs.

    The caller supplies Classic Bridge's read-only context functions and the
    Houdini ``hou.node`` resolver. This module intentionally has no ``hou``
    import and does not perform any scene mutation.
    """
    selected = inspect_selected_nodes().get("selected_nodes")
    if not isinstance(selected, list):
        raise RuntimeError("Could not inspect the current Houdini selection.")

    selected_path = next(
        (
            item.get("path")
            for item in selected
            if isinstance(item, Mapping) and isinstance(item.get("path"), str)
        ),
        None,
    )
    if selected_path is None:
        raise RuntimeError("Select a node before generating a Local Agent PATCH.")

    node = resolve_node(selected_path)
    if node is None:
        raise RuntimeError("Selected node is no longer available: %s." % selected_path)

    return format_context(inspect_upstream_network(node))
