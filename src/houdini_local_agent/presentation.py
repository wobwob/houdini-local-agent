"""Pure-Python parsing and presentation helpers for Local Agent responses."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from html import escape
import json
from typing import Any, Literal


LOCAL_AGENT_URL = "http://127.0.0.1:8765"
ServiceIndicatorState = Literal["unknown", "ready", "busy", "unavailable"]
SERVICE_INDICATOR_COLORS: dict[ServiceIndicatorState, str] = {
    "unknown": "#9b9b9b",
    "ready": "#74b96b",
    "busy": "#d5a84b",
    "unavailable": "#d76464",
}


@dataclass(frozen=True)
class GenerationDisplay:
    """Validated response data ready for the experimental panel."""

    patch: list[Any]
    patch_text: str
    status_text: str
    has_semantic_errors: bool
    semantic_errors: list[str]


@dataclass(frozen=True)
class HoudiniCheckDisplay:
    """Classic Bridge dry-run result ready for display in the panel."""

    status_text: str
    passed: bool


@dataclass(frozen=True)
class IntentReviewDisplay:
    """Structured Intent Review result ready for the panel."""

    status_text: str
    passed: bool
    review_result: dict[str, Any]


@dataclass(frozen=True)
class ExecutionDisplay:
    """The actual structured result returned by Classic Bridge execution."""

    status_text: str
    passed: bool


def format_service_indicator(state: ServiceIndicatorState, message: str) -> str:
    """Return restrained Houdini-compatible rich text with only the dot colored."""
    if state not in SERVICE_INDICATOR_COLORS:
        raise ValueError("Unknown Local Agent indicator state: %s" % state)
    return '<span style="color: %s;">●</span> %s' % (
        SERVICE_INDICATOR_COLORS[state],
        escape(message),
    )


def format_health_status(payload: object) -> str:
    """Return a concise Local Agent health label from a decoded response."""
    if not isinstance(payload, Mapping):
        raise ValueError("Health response must be a JSON object.")
    if payload.get("status") != "ok" or not isinstance(payload.get("model"), str):
        raise ValueError("Health response did not report an available Local Agent model.")
    return "Local Agent ready — %s" % payload["model"]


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
        semantic_errors=list(semantic_errors),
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


def build_execution_display(result: object) -> ExecutionDisplay:
    """Format a compact, truthful status from Classic Bridge's execute result."""
    if not isinstance(result, Mapping):
        raise ValueError("Houdini Execute result must be a structured object.")
    completed = result.get("operations_completed")
    completed_count = len(completed) if isinstance(completed, list) else 0
    if result.get("success") is True:
        return ExecutionDisplay(
            status_text="EXECUTION\n\n✓ Executed %d operation%s." % (
                completed_count,
                "" if completed_count == 1 else "s",
            ),
            passed=True,
        )

    errors = result.get("errors")
    if not isinstance(errors, list) or not errors:
        raise ValueError("Houdini Execute returned no success state or error details.")
    lines = ["EXECUTION", "", "✗ Execution failed", ""]
    partial_note = "Classic Bridge may have partially modified the scene before failure."
    if completed_count:
        partial_note += " It reported %d completed operation(s)." % completed_count
    lines.extend([partial_note + " Use normal Houdini Undo as appropriate.", ""])
    for error in errors:
        if not isinstance(error, Mapping):
            lines.append("- %s" % error)
            continue
        operation_index = error.get("operation_index")
        action = error.get("action")
        message = error.get("message") or "Unknown execution error."
        heading = "Operation %d" % (operation_index + 1) if isinstance(operation_index, int) else "Execute"
        if isinstance(action, str):
            heading += " (%s)" % action
        lines.extend([heading + ":", str(message), ""])
    return ExecutionDisplay(status_text="\n".join(lines).rstrip(), passed=False)


def build_intent_review_display(payload: object) -> IntentReviewDisplay:
    """Validate and present a structured ``/review`` response."""
    if not isinstance(payload, Mapping):
        raise ValueError("Review response must be a JSON object.")
    result = payload.get("result")
    if not isinstance(result, Mapping):
        raise ValueError("Review response is missing its result object.")
    passed = result.get("passed")
    summary = result.get("summary")
    issues = result.get("issues")
    if not isinstance(passed, bool):
        raise ValueError("Review response result is missing its passed boolean.")
    if not isinstance(summary, str):
        raise ValueError("Review response result is missing its summary.")
    if not isinstance(issues, list):
        raise ValueError("Review response result is missing its issues list.")
    if passed and issues:
        raise ValueError("A passing Review response must not include issues.")
    if not passed and not issues:
        raise ValueError("A failing Review response must include at least one issue.")

    issue_messages: list[str] = []
    for issue in issues:
        if not isinstance(issue, Mapping):
            raise ValueError("Review response issues must be objects.")
        category = issue.get("category")
        message = issue.get("message")
        if category not in {
            "missing_requirement",
            "unnecessary_change",
            "semantic_concern",
        } or not isinstance(message, str):
            raise ValueError("Review response contains an invalid issue.")
        issue_messages.append("- %s" % message)

    if passed:
        lines = ["INTENT REVIEW", "", "✓ Passed"]
    else:
        lines = ["INTENT REVIEW", "", "✗ Issues found"]
    if summary:
        lines.extend(["", summary])
    if issue_messages:
        lines.extend(["", *issue_messages])
    return IntentReviewDisplay(
        status_text="\n".join(lines),
        passed=passed,
        review_result=dict(result),
    )
