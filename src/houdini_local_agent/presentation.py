"""Pure-Python parsing and presentation helpers for Local Agent responses."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from html import escape
import json
from typing import Any, Literal

from .staged_generation import GenerationStage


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
    bridge_repair_output_retry: tuple[int, int] | None = None


@dataclass(frozen=True)
class LocalModelsDisplay:
    """A validated, local-only model inventory ready for a non-editable selector."""

    models: list[str]
    default_model: str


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


@dataclass(frozen=True)
class StageGenerationDisplay:
    """One structured stage fragment plus cumulative semantic-validation facts."""

    stage_id: str
    message: str
    operations: list[Any]
    semantic_errors: list[str]


@dataclass(frozen=True)
class StageSplitDisplay:
    """Validated child-stage metadata ready to replace a truncated queue entry."""

    parent_stage_id: str
    stages: list[GenerationStage]


@dataclass(frozen=True)
class FollowupDisplay:
    """Small user-controlled post-execution request suggestions."""

    suggestions: list[tuple[str, str]]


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


def build_local_models_display(payload: object) -> LocalModelsDisplay:
    """Validate the small ``/models`` response without importing service schemas."""
    if not isinstance(payload, Mapping):
        raise ValueError("Model list response must be a JSON object.")
    models = payload.get("models")
    default_model = payload.get("default_model")
    if not isinstance(models, list) or not isinstance(default_model, str):
        raise ValueError("Model list response is missing local model names.")
    if len(models) > 64 or any(
        not isinstance(model, str) or not model.strip() or len(model) > 256
        for model in models
    ):
        raise ValueError("Model list response contains an invalid local model name.")
    if len(set(models)) != len(models):
        raise ValueError("Model list response contains duplicate local model names.")
    return LocalModelsDisplay(models=list(models), default_model=default_model)


def choose_local_model(
    models: list[str], *, persisted_model: str | None, default_model: str
) -> str | None:
    """Choose only from discovered local names, in the panel's restore order."""
    if persisted_model in models:
        return persisted_model
    if default_model in models:
        return default_model
    return models[0] if models else None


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
    retry_payload = payload.get("bridge_repair_output_retry")
    if not isinstance(message, str):
        raise ValueError("Generate response result is missing its message.")
    if not isinstance(patch, list):
        raise ValueError("Generate response result is missing its PATCH list.")
    if not isinstance(semantic_errors, list) or not all(
        isinstance(error, str) for error in semantic_errors
    ):
        raise ValueError("Generate response semantic_errors must be a list of strings.")
    bridge_repair_output_retry: tuple[int, int] | None = None
    if retry_payload is not None:
        if not isinstance(retry_payload, Mapping):
            raise ValueError("Generate response bridge_repair_output_retry must be an object.")
        normal_budget = retry_payload.get("normal_output_token_limit")
        expanded_budget = retry_payload.get("expanded_output_token_limit")
        if (
            isinstance(normal_budget, bool)
            or not isinstance(normal_budget, int)
            or normal_budget <= 0
            or isinstance(expanded_budget, bool)
            or not isinstance(expanded_budget, int)
            or expanded_budget <= normal_budget
        ):
            raise ValueError("Generate response bridge repair retry budgets are invalid.")
        bridge_repair_output_retry = (normal_budget, expanded_budget)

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
    if bridge_repair_output_retry is not None:
        status_lines.extend(
            [
                "",
                "BRIDGE REPAIR OUTPUT RETRY",
                "Bridge Repair output truncated at %d. Retried once with %d."
                % bridge_repair_output_retry,
            ]
        )
    return GenerationDisplay(
        patch=patch,
        patch_text=patch_text,
        status_text="\n".join(status_lines),
        has_semantic_errors=bool(semantic_errors),
        semantic_errors=list(semantic_errors),
        bridge_repair_output_retry=bridge_repair_output_retry,
    )


def build_stage_generation_display(payload: object) -> StageGenerationDisplay:
    """Validate one ``/generate-stage`` or ``/repair-stage`` response."""
    if not isinstance(payload, Mapping):
        raise ValueError("Stage response must be a JSON object.")
    result = payload.get("result")
    semantic_errors = payload.get("semantic_errors")
    if not isinstance(result, Mapping):
        raise ValueError("Stage response is missing its result object.")
    stage_id = result.get("stage_id")
    message = result.get("message")
    operations = result.get("operations")
    if not isinstance(stage_id, str) or not stage_id:
        raise ValueError("Stage response result is missing its stage_id.")
    if not isinstance(message, str) or not isinstance(operations, list):
        raise ValueError("Stage response result is incomplete.")
    if not isinstance(semantic_errors, list) or not all(
        isinstance(error, str) for error in semantic_errors
    ):
        raise ValueError("Stage response semantic_errors must be a list of strings.")
    return StageGenerationDisplay(
        stage_id=stage_id,
        message=message,
        operations=list(operations),
        semantic_errors=list(semantic_errors),
    )


def build_stage_split_display(payload: object) -> StageSplitDisplay:
    """Validate the small ``/split-stage`` response without service imports."""
    if not isinstance(payload, Mapping):
        raise ValueError("Stage split response must be a JSON object.")
    parent_stage_id = payload.get("parent_stage_id")
    stages_payload = payload.get("stages")
    if not isinstance(parent_stage_id, str) or not parent_stage_id:
        raise ValueError("Stage split response is missing its parent stage id.")
    if not isinstance(stages_payload, list) or len(stages_payload) < 2:
        raise ValueError("Stage split response must contain at least two child stages.")
    stages: list[GenerationStage] = []
    seen_ids: set[str] = set()
    for item in stages_payload:
        if not isinstance(item, Mapping):
            raise ValueError("Stage split children must be objects.")
        stage_id = item.get("id")
        title = item.get("title")
        goal = item.get("goal")
        if not all(
            isinstance(value, str) and value.strip()
            for value in (stage_id, title, goal)
        ):
            raise ValueError("Stage split children require non-empty id, title, and goal.")
        if stage_id == parent_stage_id or stage_id in seen_ids:
            raise ValueError("Stage split child ids must be unique and new.")
        seen_ids.add(stage_id)
        stages.append(GenerationStage(id=stage_id, title=title, goal=goal))
    return StageSplitDisplay(parent_stage_id=parent_stage_id, stages=stages)


def build_followup_display(payload: object) -> FollowupDisplay:
    """Validate the deliberately small ``/followups`` response."""
    if not isinstance(payload, Mapping):
        raise ValueError("Follow-up response must be a JSON object.")
    suggestions = payload.get("suggestions")
    if not isinstance(suggestions, list) or len(suggestions) > 3:
        raise ValueError("Follow-up suggestions must contain 0 to 3 items.")
    parsed: list[tuple[str, str]] = []
    for item in suggestions:
        if not isinstance(item, Mapping):
            raise ValueError("Follow-up suggestions must be objects.")
        title = item.get("title")
        prompt = item.get("prompt")
        if not isinstance(title, str) or not title or not isinstance(prompt, str) or not prompt:
            raise ValueError("Follow-up suggestions require title and prompt.")
        parsed.append((title, prompt))
    return FollowupDisplay(suggestions=parsed)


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
