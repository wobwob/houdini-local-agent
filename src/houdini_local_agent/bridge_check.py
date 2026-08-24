"""Small adapter around Classic Bridge's real non-mutating preflight."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
import re
from typing import Any


CHECK_LABEL = "Houdini Local Agent experimental Check"
EXECUTE_LABEL = "Houdini Local Agent Execute"
CONTEXT_CHANGED_MESSAGE = (
    "The Houdini context changed since this PATCH was generated. "
    "Generate a new PATCH before checking, repairing, or reviewing it."
)
EXECUTION_CONTEXT_CHANGED_MESSAGE = (
    "The Houdini context changed since this PATCH was generated. "
    "Generate a new PATCH before executing it."
)


class HoudiniContextChangedError(RuntimeError):
    """Raised when a generated PATCH would be checked in another network."""


@dataclass(frozen=True)
class GeneratedPatchContext:
    """The current SOP network identity captured when Generate was pressed."""

    network_path: str
    network_category: str = "Sop"


@dataclass(frozen=True)
class ManualExecutionResult:
    """The final dry-run and, only when it passes, real Bridge execution result."""

    preflight_result: dict[str, Any]
    execution_result: dict[str, Any] | None


@dataclass(frozen=True)
class BridgeCheckDiagnostic:
    """One preflight fact with a zero-based operation index when available."""

    operation_index: int | None
    action: str | None
    message: str


_ONE_BASED_OPERATION_PATTERN = re.compile(r"\bOperation\s+(\d+)\b")


def extract_bridge_check_diagnostics(result: object) -> list[BridgeCheckDiagnostic]:
    """Read Classic Bridge's structured error records before any text fallback.

    ``execute_operations`` returns ``errors`` records with a zero-based
    ``operation_index``.  The regex exists only for older/adapted results that
    have no such structured index; its displayed numbering is one-based.
    """
    if not isinstance(result, Mapping):
        return []
    errors = result.get("errors")
    if not isinstance(errors, list):
        return []

    structured: list[BridgeCheckDiagnostic] = []
    for error in errors:
        if not isinstance(error, Mapping):
            continue
        operation_index = error.get("operation_index")
        if not isinstance(operation_index, int) or operation_index < 0:
            continue
        action = error.get("action")
        message = error.get("message")
        structured.append(
            BridgeCheckDiagnostic(
                operation_index=operation_index,
                action=action if isinstance(action, str) else None,
                message=str(message) if message is not None else "Unknown preflight error.",
            )
        )
    if structured:
        return structured

    fallback: list[BridgeCheckDiagnostic] = []
    for error in errors:
        if isinstance(error, Mapping):
            action = error.get("action")
            message = error.get("message")
            text = str(message) if message is not None else str(error)
        else:
            action = None
            text = str(error)
        match = _ONE_BASED_OPERATION_PATTERN.search(text)
        fallback.append(
            BridgeCheckDiagnostic(
                operation_index=int(match.group(1)) - 1 if match is not None else None,
                action=action if isinstance(action, str) else None,
                message=text,
            )
        )
    return fallback


def capture_generated_patch_context(
    *,
    inspect_current_context: Callable[[], Mapping[str, Any]],
    resolve_node: Callable[[str], Any],
) -> GeneratedPatchContext:
    """Capture and verify the execution root while Houdini context is current."""
    context = inspect_current_context()
    network_path = _current_network_path(context)
    if resolve_node(network_path) is None:
        raise RuntimeError("Current Houdini network is no longer available: %s." % network_path)
    network = context.get("current_network")
    category = network.get("type_category") if isinstance(network, Mapping) else None
    return GeneratedPatchContext(
        network_path=network_path,
        network_category=category if isinstance(category, str) and category else "Sop",
    )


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


def run_manual_execute(
    *,
    patch: list[Any],
    resolve_execution_root: Callable[[], Any],
    execute_operations: Callable[..., dict[str, Any]],
) -> ManualExecutionResult:
    """Run the explicit final Check, then one Classic Bridge Execute if it passes.

    The caller must invoke this only from a deliberate user Execute action.
    It resolves the guarded SOP root separately before dry-run and mutation so
    a context change in between cannot redirect the PATCH.  The exact PATCH
    object is deliberately forwarded unchanged to both Classic Bridge calls.
    This is not a full same-container scene fingerprint: a fresh preflight can
    still miss semantic staleness that remains valid to Classic Bridge.
    """
    preflight_result = run_bridge_check(
        parent=resolve_execution_root(),
        patch=patch,
        execute_operations=execute_operations,
    )
    if preflight_result.get("success") is not True:
        return ManualExecutionResult(
            preflight_result=preflight_result,
            execution_result=None,
        )
    execution_result = execute_operations(
        resolve_execution_root(),
        patch,
        label=EXECUTE_LABEL,
        dry_run=False,
    )
    return ManualExecutionResult(
        preflight_result=preflight_result,
        execution_result=execution_result,
    )


def _current_network_path(context: Mapping[str, Any]) -> str:
    network = context.get("current_network")
    path = network.get("path") if isinstance(network, Mapping) else None
    if not isinstance(path, str) or not path:
        raise RuntimeError("No current SOP network is available for Houdini Check.")
    return path
