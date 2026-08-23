"""Small adapter around Classic Bridge's real non-mutating preflight."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any


CHECK_LABEL = "Houdini Local Agent experimental Check"
CONTEXT_CHANGED_MESSAGE = (
    "The Houdini context changed since this PATCH was generated. "
    "Generate a new PATCH before checking, repairing, or reviewing it."
)


class HoudiniContextChangedError(RuntimeError):
    """Raised when a generated PATCH would be checked in another network."""


@dataclass(frozen=True)
class GeneratedPatchContext:
    """The current SOP network identity captured when Generate was pressed."""

    network_path: str


def capture_generated_patch_context(
    *,
    inspect_current_context: Callable[[], Mapping[str, Any]],
    resolve_node: Callable[[str], Any],
) -> GeneratedPatchContext:
    """Capture and verify the execution root while Houdini context is current."""
    network_path = _current_network_path(inspect_current_context())
    if resolve_node(network_path) is None:
        raise RuntimeError("Current Houdini network is no longer available: %s." % network_path)
    return GeneratedPatchContext(network_path=network_path)


def resolve_guarded_execution_root(
    generated_context: GeneratedPatchContext,
    *,
    inspect_current_context: Callable[[], Mapping[str, Any]],
    resolve_node: Callable[[str], Any],
) -> Any:
    """Return the original execution root or reject a changed Houdini context."""
    if _current_network_path(inspect_current_context()) != generated_context.network_path:
        raise HoudiniContextChangedError(CONTEXT_CHANGED_MESSAGE)
    parent = resolve_node(generated_context.network_path)
    if parent is None:
        raise HoudiniContextChangedError(CONTEXT_CHANGED_MESSAGE)
    return parent


def run_bridge_check(
    *,
    parent: Any,
    patch: list[Any],
    execute_operations: Callable[..., dict[str, Any]],
) -> dict[str, Any]:
    """Run Classic Bridge preflight on the exact generated PATCH.

    ``dry_run=True`` is the Classic Bridge Check mechanism. It validates the
    supplied parent and PATCH, then returns before any undo group, snapshot, or
    Houdini action dispatch can occur.
    """
    return execute_operations(parent, patch, label=CHECK_LABEL, dry_run=True)


def _current_network_path(context: Mapping[str, Any]) -> str:
    network = context.get("current_network")
    path = network.get("path") if isinstance(network, Mapping) else None
    if not isinstance(path, str) or not path:
        raise RuntimeError("No current SOP network is available for Houdini Check.")
    return path
