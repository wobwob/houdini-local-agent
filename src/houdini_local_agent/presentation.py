"""Pure-Python parsing and presentation helpers for Local Agent responses."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import json
from typing import Any


LOCAL_AGENT_URL = "http://127.0.0.1:8765"


@dataclass(frozen=True)
class GenerationDisplay:
    """Validated response data ready for the experimental panel."""

    patch: list[Any]
    patch_text: str
    status_text: str
    has_semantic_errors: bool


@dataclass(frozen=True)
class HoudiniCheckDisplay:
    """Classic Bridge dry-run result ready for display in the panel."""

    status_text: str
    passed: bool


def format_health_status(payload: object) -> str:
    """Return a concise Local Agent health label from a decoded response."""
    if not isinstance(payload, Mapping):
        raise ValueError("Health response must be a JSON object.")
    if payload.get("status") != "ok" or not isinstance(payload.get("model"), str):
        raise ValueError("Health response did not report an available Local Agent model.")
    return "● Local Agent ready — %s" % payload["model"]


def service_unavailable_message() -> str:
    """Return the user-facing message for a failed localhost connection."""
    return "Local Agent service is not reachable at 127.0.0.1:8765."


def build_generation_display(payload: object) -> GenerationDisplay:
    """Validate a decoded ``/generate`` response and format its PATCH output."""
    if not isinstance(payload, Mapping):
        raise ValueError("Generate response must be a JSON object.")
    result = payload.get("result")
    if not isinstance(result, Mapping):
        raise ValueError("Generate response is missing its result object.")
    message = result.get("message")
    patch = result.get("patch")
    semantic_errors = payload.get("semantic_errors")
    if not isinstance(message, str):
        raise ValueError("Generate response result is missing its message.")
    if not isinstance(patch, list):
        raise ValueError("Generate response result is missing its PATCH list.")
    if not isinstance(semantic_errors, list) or not all(
        isinstance(error, str) for error in semantic_errors
    ):
        raise ValueError("Generate response semantic_errors must be a list of strings.")

    patch_text = json.dumps(patch, indent=2, sort_keys=True, ensure_ascii=False)
    status_lines = [
        "STRUCTURED OUTPUT",
        "✓ Valid Pydantic/JSON response",
        "",
        "Agent message",
        message,
        "",
        "LOCAL SEMANTIC VALIDATION",
    ]
    if semantic_errors:
        status_lines.extend(["✗ Reported errors", *["- %s" % error for error in semantic_errors]])
    else:
        status_lines.append("✓ Passed")
    return GenerationDisplay(
        patch=patch,
        patch_text=patch_text,
        status_text="\n".join(status_lines),
        has_semantic_errors=bool(semantic_errors),
    )


def build_houdini_check_display(result: object) -> HoudiniCheckDisplay:
    """Format the detailed result returned by Classic Bridge dry-run preflight."""
    if not isinstance(result, Mapping):
        raise ValueError("Houdini Check result must be a structured object.")
    if result.get("success") is True:
        operations = result.get("operations_requested")
        count = len(operations) if isinstance(operations, list) else 0
        return HoudiniCheckDisplay(
            status_text=(
                "✓ Preflight passed\n\n"
                "Checked %d operation(s). No scene changes were made." % count
            ),
            passed=True,
        )

    errors = result.get("errors")
    if not isinstance(errors, list) or not errors:
        raise ValueError("Houdini Check returned no success state or error details.")
    lines = ["✗ PREFLIGHT FAILED", ""]
    for error in errors:
        if not isinstance(error, Mapping):
            lines.append("- %s" % error)
            continue
        operation_index = error.get("operation_index")
        action = error.get("action")
        message = error.get("message") or "Unknown preflight error."
        heading = "Operation %d" % (operation_index + 1) if isinstance(operation_index, int) else "Check"
        if isinstance(action, str):
            heading += " (%s)" % action
        lines.extend([heading + ":", str(message), ""])
    return HoudiniCheckDisplay(status_text="\n".join(lines).rstrip(), passed=False)
