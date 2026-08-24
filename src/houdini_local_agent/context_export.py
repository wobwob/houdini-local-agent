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
        raise RuntimeError(
            "No node is selected. Select a node, or choose Current Network "
            "to generate in the current SOP network."
        )

    node = resolve_node(selected_path)
    if node is None:
        raise RuntimeError("Selected node is no longer available: %s." % selected_path)

    return format_context(inspect_upstream_network(node))


def export_current_network_context(
    *,
    inspect_current_network: Callable[[], Mapping[str, Any]],
    format_context: Callable[[Mapping[str, Any]], str],
) -> str:
    """Return read-only whole-network context, including an explicit empty state.

    Classic Bridge owns the actual Houdini inspection and formatting. This
    small Local Agent wrapper only makes the current SOP container and empty
    network facts unambiguous to the local model; it neither resolves selected
    nodes nor performs scene mutation.
    """
    context = inspect_current_network()
    if not isinstance(context, Mapping):
        raise RuntimeError("Could not inspect the current Houdini SOP network.")
    network = context.get("current_network")
    network_path = network.get("path") if isinstance(network, Mapping) else None
    if not isinstance(network_path, str) or not network_path:
        raise RuntimeError("No current SOP network is available for Local Agent generation.")
    nodes = context.get("nodes")
    if not isinstance(nodes, list):
        raise RuntimeError("Could not inspect child nodes in the current SOP network.")

    lines = [format_context(context), "", "Current Network Summary"]
    lines.append("Current SOP container: %s" % network_path)
    lines.append("Network type: SOP")
    lines.append("Nodes: %d" % len(nodes))
    if context.get("display_node") is None:
        lines.append("Display node: none")
    if context.get("render_node") is None:
        lines.append("Render node: none")
    if not nodes:
        lines.append("The current SOP network is empty.")
    return "\n".join(lines)
