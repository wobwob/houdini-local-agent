"""Small, testable lifecycle state for the experimental Check button."""

from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Any, Literal, Mapping

from .bridge_check import GeneratedPatchContext
from .requirements import HdaEnvironment, RequirementSelection


MAX_MANUAL_REPAIR_ATTEMPTS = 3
MAX_AUTO_SEMANTIC_REPAIR_ATTEMPTS = 2
MAX_AUTO_BRIDGE_REPAIR_ATTEMPTS = 2
MAX_AUTO_INTENT_REPAIR_ATTEMPTS = 2
MAX_AUTO_REPAIR_OPERATIONS_PER_GENERATION = 6
REPAIR_LIMIT_MESSAGE = "Repair attempt limit reached. Generate a fresh proposal or adjust the request."
RepairSource = Literal["local_semantic_validation", "bridge_check", "intent_review"]
ProposalStatus = Literal["idle", "preparing", "ready", "needs_attention", "executed", "execution_failed"]


def _semantic_error_signature(errors: list[str]) -> tuple[str, ...]:
    """Normalize only volatile operation prefixes for a bounded repeat guard."""
    return tuple(
        sorted(
            {
                re.sub(r"^Operation\s+\d+:\s*", "", error).strip()
                for error in errors
                if isinstance(error, str) and error.strip()
            }
        )
    )


@dataclass(frozen=True)
class RepairFeedback:
    """The concrete diagnosis that a single manual Repair must address."""

    source: RepairSource
    payload: str | dict[str, Any]


@dataclass
class CheckLifecycle:
    """Tracks one bounded automatic proposal-preparation lineage and manual fallbacks.

    A generation may make at most two automatic local-semantic and Intent
    Repairs. Each current PATCH revision may make at most two automatic Bridge
    Repairs. The total automatic repairs across the generation is capped at
    six as a final runaway-loop guard.
    """

    patch: list[Any] | None = None
    generated_context: GeneratedPatchContext | None = None
    original_context: str | None = None
    original_context_mode: str | None = None
    original_proposal_scope: dict[str, str] | None = None
    original_request: str | None = None
    original_model: str | None = None
    original_requirements: RequirementSelection | None = None
    original_hda_environment: HdaEnvironment | None = None
    latest_check_error: str | None = None
    bridge_diagnostics: list[dict[str, Any]] = field(default_factory=list)
    houdini_capability_summaries: list[str] = field(default_factory=list)
    repair_feedback: RepairFeedback | None = None
    local_semantic_errors: list[str] = field(default_factory=list)
    repair_attempts: int = 0
    auto_semantic_repair_attempts: int = 0
    auto_bridge_repair_attempts: int = 0
    auto_stage_bridge_repairs: int = 0
    auto_intent_repair_attempts: int = 0
    auto_repair_operations: int = 0
    auto_validation_active: bool = False
    auto_validation_text: str = "Waiting for generated PATCH."
    auto_validation_events: list[str] = field(default_factory=list)
    last_auto_bridge_error: str | None = None
    last_semantic_error_signature: tuple[str, ...] | None = None
    semantic_repair_repeated: bool = False
    repair_in_progress: bool = False
    houdini_check_text: str = "Not run"
    houdini_check_passed: bool = False
    review_in_progress: bool = False
    intent_review_text: str = "Not run"
    intent_review_passed: bool | None = None
    proposal_revision: int = 0
    checked_revision: int | None = None
    reviewed_revision: int | None = None
    execution_in_progress: bool = False
    execution_attempted: bool = False
    execution_text: str = "Not run"
    execution_succeeded: bool | None = None
    proposal_status: ProposalStatus = "idle"
    proposal_status_detail: str = "Enter a request and generate a proposal."

    @property
    def can_check(self) -> bool:
        return (
            self.patch is not None
            and self.generated_context is not None
            and not self.local_semantic_errors
            and not self.execution_attempted
        )

    @property
    def can_repair(self) -> bool:
        return (
            self.patch is not None
            and self.generated_context is not None
            and not self.execution_attempted
            and self.original_context is not None
            and self.original_request is not None
            and self.repair_feedback is not None
            and (
                self.can_check
                or self.repair_feedback.source == "local_semantic_validation"
            )
            and self.repair_attempts < MAX_MANUAL_REPAIR_ATTEMPTS
            and not self.repair_in_progress
        )

    @property
    def repair_source(self) -> RepairSource | None:
        return self.repair_feedback.source if self.repair_feedback is not None else None

    @property
    def can_review(self) -> bool:
        return (
            self.can_check
            and self.original_context is not None
            and self.original_request is not None
            and self.houdini_check_passed
            and self.latest_check_error is None
            and not self.review_in_progress
        )

    @property
    def can_execute(self) -> bool:
        """Whether this exact proposal has both current execution authorizations."""
        return (
            self.can_check
            and not self.execution_in_progress
            and not self.repair_in_progress
            and not self.review_in_progress
            and not self.auto_validation_active
            and self.houdini_check_passed
            and self.latest_check_error is None
            and self.intent_review_passed is True
            and self.checked_revision == self.proposal_revision
            and self.reviewed_revision == self.proposal_revision
        )

    @property
    def main_status_text(self) -> str:
        """Compact normal-mode summary; full facts remain in Diagnostics."""
        if self.proposal_status == "ready":
            repairs = self.auto_repair_operations
            repair_text = "%d automatic repair%s" % (
                repairs,
                "" if repairs == 1 else "s",
            )
            return "✓ Ready to execute\nChecked against Houdini\nIntent verified\n%s" % repair_text
        if self.proposal_status == "preparing":
            return "Preparing proposal…\n%s" % self.proposal_status_detail
        if self.proposal_status == "needs_attention":
            if self.proposal_status_detail.startswith("✗ Houdini context changed"):
                return self.proposal_status_detail
            if self.proposal_status_detail.startswith("Generation failed"):
                return "✗ %s\nOpen Diagnostics for details." % self.proposal_status_detail
            return "✗ Proposal needs attention\n%s\nOpen Diagnostics for details." % (
                self.proposal_status_detail,
            )
        if self.proposal_status == "executed":
            return "%s\nThe proposal is now terminal." % self.proposal_status_detail
        if self.proposal_status == "execution_failed":
            return "✗ Execution failed\nThe proposal is now terminal. Open Diagnostics for details."
        return self.proposal_status_detail

    @property
    def can_auto_bridge_repair(self) -> bool:
        return (
            self.auto_validation_active
            and self.repair_feedback is not None
            and self.repair_feedback.source == "bridge_check"
            and self.auto_bridge_repair_attempts < MAX_AUTO_BRIDGE_REPAIR_ATTEMPTS
            and self.auto_repair_operations < MAX_AUTO_REPAIR_OPERATIONS_PER_GENERATION
            and not self.repair_in_progress
        )

    @property
    def can_auto_stage_bridge_repair(self) -> bool:
        """Stage-local Bridge repairs use their own per-fragment limit.

        The global automatic repair guard remains authoritative here; the
        ``StagedGenerationLifecycle`` owns the two-attempt limit for the
        particular fragment being replaced.
        """
        return (
            self.auto_validation_active
            and self.repair_feedback is not None
            and self.repair_feedback.source == "bridge_check"
            and self.auto_repair_operations < MAX_AUTO_REPAIR_OPERATIONS_PER_GENERATION
            and not self.repair_in_progress
        )

    @property
    def can_auto_semantic_repair(self) -> bool:
        return (
            self.auto_validation_active
            and self.repair_feedback is not None
            and self.repair_feedback.source == "local_semantic_validation"
            and self.auto_semantic_repair_attempts < MAX_AUTO_SEMANTIC_REPAIR_ATTEMPTS
            and self.auto_repair_operations < MAX_AUTO_REPAIR_OPERATIONS_PER_GENERATION
            and not self.repair_in_progress
        )

    @property
    def can_auto_intent_repair(self) -> bool:
        return (
            self.auto_validation_active
            and self.repair_feedback is not None
            and self.repair_feedback.source == "intent_review"
            and self.auto_intent_repair_attempts < MAX_AUTO_INTENT_REPAIR_ATTEMPTS
            and self.auto_repair_operations < MAX_AUTO_REPAIR_OPERATIONS_PER_GENERATION
            and not self.repair_in_progress
        )

    def auto_repair_limit_detail(self, source: RepairSource) -> str:
        """Explain the precise bound that stopped automatic preparation."""
        if self.auto_repair_operations >= MAX_AUTO_REPAIR_OPERATIONS_PER_GENERATION:
            return (
                "Automatic repair safety limit reached (%d operations per generation)."
                % MAX_AUTO_REPAIR_OPERATIONS_PER_GENERATION
            )
        if source == "bridge_check":
            return (
                "Automatic Bridge Repair limit reached (%d for this PATCH revision)."
                % MAX_AUTO_BRIDGE_REPAIR_ATTEMPTS
            )
        if source == "local_semantic_validation":
            return (
                "Automatic Local Semantic Repair limit reached (%d for this generation)."
                % MAX_AUTO_SEMANTIC_REPAIR_ATTEMPTS
            )
        return (
            "Automatic Intent Repair limit reached (%d for this generation)."
            % MAX_AUTO_INTENT_REPAIR_ATTEMPTS
        )

    def begin_generation(self) -> None:
        """Clear the prior proposal and Check result before a new request."""
        self.proposal_revision += 1
        self.patch = None
        self.generated_context = None
        self.original_context = None
        self.original_context_mode = None
        self.original_proposal_scope = None
        self.original_request = None
        self.original_model = None
        self.original_requirements = None
        self.original_hda_environment = None
        self.latest_check_error = None
        self.bridge_diagnostics = []
        self.houdini_capability_summaries = []
        self.repair_feedback = None
        self.local_semantic_errors = []
        self.repair_attempts = 0
        self.auto_semantic_repair_attempts = 0
        self.auto_bridge_repair_attempts = 0
        self.auto_stage_bridge_repairs = 0
        self.auto_intent_repair_attempts = 0
        self.auto_repair_operations = 0
        self.auto_validation_active = False
        self.auto_validation_text = "Waiting for generated PATCH."
        self.auto_validation_events = []
        self.last_auto_bridge_error = None
        self.last_semantic_error_signature = None
        self.semantic_repair_repeated = False
        self.repair_in_progress = False
        self.houdini_check_text = "Not run"
        self.houdini_check_passed = False
        self.checked_revision = None
        self.execution_in_progress = False
        self.execution_attempted = False
        self.execution_text = "Not run"
        self.execution_succeeded = None
        self.proposal_status = "preparing"
        self.proposal_status_detail = "Generating PATCH…"
        self._reset_intent_review()

    def record_generation_progress(self, detail: str) -> None:
        """Render non-mutating plan/stage progress before a final PATCH exists."""
        if self.execution_attempted:
            raise RuntimeError("Cannot update generation progress after execution.")
        self.proposal_status = "preparing"
        self.proposal_status_detail = detail

    def record_generated_patch(
        self,
        patch: list[Any],
        generated_context: GeneratedPatchContext,
        *,
        original_context: str,
        original_context_mode: str | None = None,
        original_proposal_scope: Mapping[str, str] | None = None,
        original_request: str,
        original_model: str | None = None,
        original_requirements: Mapping[str, bool] | RequirementSelection | None = None,
        original_hda_environment: Mapping[str, str] | HdaEnvironment | None = None,
        semantic_errors: list[str] | None = None,
    ) -> None:
        """Enable Check only after a structured response has been received."""
        self.patch = patch
        self.generated_context = generated_context
        self.original_context = original_context
        self.original_context_mode = original_context_mode
        self.original_proposal_scope = (
            dict(original_proposal_scope) if original_proposal_scope is not None else None
        )
        self.original_request = original_request
        self.original_model = original_model
        self.original_requirements = RequirementSelection.from_mapping(original_requirements)
        self.original_hda_environment = HdaEnvironment.from_mapping(original_hda_environment)
        if self.original_requirements.create_hda and self.original_hda_environment is None:
            raise ValueError("Create HDA proposals require trusted Houdini extension metadata.")
        self.latest_check_error = None
        self.local_semantic_errors = list(semantic_errors or [])
        self.last_semantic_error_signature = _semantic_error_signature(
            self.local_semantic_errors
        ) or None
        self.semantic_repair_repeated = False
        self.bridge_diagnostics = []
        self.houdini_capability_summaries = []
        self.houdini_check_text = "Not run"
        self.houdini_check_passed = False
        self.checked_revision = None
        self.execution_in_progress = False
        self.execution_attempted = False
        self.execution_text = "Not run"
        self.execution_succeeded = None
        if self.local_semantic_errors:
            self.repair_feedback = RepairFeedback(
                source="local_semantic_validation",
                payload={"errors": list(self.local_semantic_errors)},
            )
            self.proposal_status = "preparing"
            self.proposal_status_detail = "Repairing local proposal structure…"
        else:
            self.repair_feedback = None
            self.proposal_status = "preparing"
            self.proposal_status_detail = "Preparing proposal…"
        self._reset_intent_review()

    def start_auto_semantic_repair(self, *, origin: str) -> None:
        """Enter bounded repair after local PATCH semantic validation failed."""
        if (
            self.patch is None
            or self.generated_context is None
            or not self.local_semantic_errors
            or self.repair_feedback is None
            or self.repair_feedback.source != "local_semantic_validation"
        ):
            raise RuntimeError("The current PATCH is not eligible for automatic semantic repair.")
        self.auto_validation_active = True
        if origin == "generated":
            self.auto_semantic_repair_attempts = 0
            self.auto_bridge_repair_attempts = 0
            self.auto_stage_bridge_repairs = 0
            self.auto_intent_repair_attempts = 0
            self.auto_repair_operations = 0
            self.last_auto_bridge_error = None
            self.auto_validation_events = ["✓ Generated proposal"]
        validation_number = self.auto_semantic_repair_attempts + 1
        self.auto_validation_events.append(
            "✗ Local semantic validation %d failed" % validation_number
        )
        self.auto_validation_events.extend(
            "  - %s" % error for error in self.local_semantic_errors
        )
        self.proposal_status = "preparing"
        self.proposal_status_detail = "Repairing local proposal structure — %d/%d" % (
            validation_number,
            MAX_AUTO_SEMANTIC_REPAIR_ATTEMPTS,
        )
        self._render_auto_validation_text()

    def begin_auto_semantic_repair(self) -> int:
        """Start one bounded automatic repair from local semantic diagnostics."""
        if not self.can_auto_semantic_repair:
            raise RuntimeError("The current PATCH is not eligible for automatic Local Semantic Repair.")
        self.auto_semantic_repair_attempts += 1
        self.auto_repair_operations += 1
        self.repair_in_progress = True
        self.auto_validation_events.append(
            "Running automatic Local Semantic Repair %d/%d…"
            % (self.auto_semantic_repair_attempts, MAX_AUTO_SEMANTIC_REPAIR_ATTEMPTS)
        )
        self.proposal_status = "preparing"
        self.proposal_status_detail = "Repairing local proposal structure — %d/%d" % (
            self.auto_semantic_repair_attempts,
            MAX_AUTO_SEMANTIC_REPAIR_ATTEMPTS,
        )
        self._render_auto_validation_text()
        return self.auto_semantic_repair_attempts

    def record_auto_semantic_repair_success(self) -> None:
        self.auto_validation_events.append(
            "✓ Automatic Local Semantic Repair %d generated"
            % self.auto_semantic_repair_attempts
        )
        self._render_auto_validation_text()

    def record_auto_semantic_validation_passed(self) -> None:
        validation_number = self.auto_semantic_repair_attempts + 1
        self.auto_validation_events.append(
            "✓ Local semantic validation %d passed" % validation_number
        )
        self._render_auto_validation_text()

    def start_auto_bridge_validation(self, *, origin: str) -> None:
        """Begin or resume bounded automatic Bridge validation for this PATCH."""
        if not self.can_check:
            raise RuntimeError("The current PATCH is not eligible for automatic Houdini validation.")
        self.auto_validation_active = True
        if origin == "generated":
            self.auto_semantic_repair_attempts = 0
            self.auto_bridge_repair_attempts = 0
            self.auto_stage_bridge_repairs = 0
            self.auto_intent_repair_attempts = 0
            self.auto_repair_operations = 0
            self.last_auto_bridge_error = None
            self.auto_validation_events = ["✓ Generated proposal"]
            self.proposal_status = "preparing"
            self.proposal_status_detail = "Checking against Houdini — attempt 1"
            self._render_auto_validation_text()
            return
        self.auto_bridge_repair_attempts = 0
        self.last_auto_bridge_error = None
        if origin == "intent_repair":
            self.auto_validation_events.extend(
                ["✓ Intent Repair %d generated" % self.auto_intent_repair_attempts]
            )
        elif origin == "semantic_repair":
            pass
        else:
            self.auto_validation_events.append("✓ Manual Repair generated")
        self.proposal_status = "preparing"
        self.proposal_status_detail = "Checking against Houdini — attempt 1"
        self._render_auto_validation_text()

    def begin_auto_bridge_check(self) -> None:
        """Record the next real automatic Check without simulating a UI click."""
        if not self.auto_validation_active:
            raise RuntimeError("Automatic Houdini validation is not active.")
        check_number = self.auto_bridge_repair_attempts + 1
        self.auto_validation_events.append("Running Check %d…" % check_number)
        self.proposal_status = "preparing"
        self.proposal_status_detail = "Checking against Houdini — attempt %d" % check_number
        self._render_auto_validation_text()

    def record_auto_bridge_check_result(self, text: str, *, passed: bool) -> None:
        """Append an operational Check event without exposing model reasoning."""
        check_number = self.auto_bridge_repair_attempts + 1
        if passed:
            self.auto_validation_events.append("✓ Check %d passed" % check_number)
            self.proposal_status = "preparing"
            self.proposal_status_detail = "Reviewing intent…"
            self._render_auto_validation_text()
            return
        self.last_auto_bridge_error = text
        self.auto_validation_events.append("✗ Check %d failed" % check_number)
        self.proposal_status = "preparing"
        self.proposal_status_detail = "Houdini validation needs repair."
        self._render_auto_validation_text()

    def begin_auto_bridge_repair(self) -> int:
        """Start one bounded automatic Bridge-error repair request."""
        if not self.can_auto_bridge_repair:
            raise RuntimeError("The current PATCH is not eligible for automatic Bridge Repair.")
        self.auto_bridge_repair_attempts += 1
        self.auto_repair_operations += 1
        self.repair_in_progress = True
        self.auto_validation_events.append(
            "Running automatic Bridge Repair %d/%d…"
            % (self.auto_bridge_repair_attempts, MAX_AUTO_BRIDGE_REPAIR_ATTEMPTS)
        )
        self.proposal_status = "preparing"
        self.proposal_status_detail = "Repairing Houdini validation issue — %d/%d" % (
            self.auto_bridge_repair_attempts,
            MAX_AUTO_BRIDGE_REPAIR_ATTEMPTS,
        )
        self._render_auto_validation_text()
        return self.auto_bridge_repair_attempts

    def record_auto_bridge_repair_success(self) -> None:
        self.auto_validation_events.append(
            "✓ Automatic Bridge Repair %d generated"
            % self.auto_bridge_repair_attempts
        )
        self._render_auto_validation_text()

    def begin_auto_stage_bridge_repair(
        self, *, stage_title: str, stage_attempt: int, stage_limit: int
    ) -> int:
        """Count one stage-local Bridge repair without invoking full PATCH repair."""
        if not self.can_auto_stage_bridge_repair:
            raise RuntimeError("The current PATCH is not eligible for automatic stage Bridge Repair.")
        self.auto_stage_bridge_repairs += 1
        self.auto_repair_operations += 1
        self.repair_in_progress = True
        self.auto_validation_events.append(
            "Repairing %s — %d/%d" % (stage_title, stage_attempt, stage_limit)
        )
        self.proposal_status = "preparing"
        self.proposal_status_detail = "Repairing %s — %d/%d" % (
            stage_title,
            stage_attempt,
            stage_limit,
        )
        self._render_auto_validation_text()
        return stage_attempt

    def record_auto_stage_bridge_repair_success(self, stage_title: str) -> None:
        self.auto_validation_events.append("✓ %s stage replacement generated" % stage_title)
        self._render_auto_validation_text()

    def record_stage_bridge_mapping(
        self, *, stage_title: str, operation_indices: list[int]
    ) -> None:
        """Expose concise operational routing facts without model reasoning."""
        if operation_indices:
            operations = ", ".join("Operation %d" % (index + 1) for index in operation_indices)
            self.auto_validation_events.append("%s mapped to stage: %s" % (operations, stage_title))
        else:
            self.auto_validation_events.append("Bridge failure mapped to stage: %s" % stage_title)
        self._render_auto_validation_text()

    def begin_auto_intent_repair(self) -> int:
        """Start one bounded automatic Intent Review repair request."""
        if not self.can_auto_intent_repair:
            raise RuntimeError("The current PATCH is not eligible for automatic Intent Repair.")
        self.auto_intent_repair_attempts += 1
        self.auto_repair_operations += 1
        self.repair_in_progress = True
        self.auto_validation_events.append(
            "Running automatic Intent Repair %d/%d…"
            % (self.auto_intent_repair_attempts, MAX_AUTO_INTENT_REPAIR_ATTEMPTS)
        )
        self.proposal_status = "preparing"
        self.proposal_status_detail = "Repairing intent issue — %d/%d" % (
            self.auto_intent_repair_attempts,
            MAX_AUTO_INTENT_REPAIR_ATTEMPTS,
        )
        self._render_auto_validation_text()
        return self.auto_intent_repair_attempts

    def record_auto_intent_repair_success(self) -> None:
        self.auto_validation_events.append(
            "✓ Automatic Intent Repair %d generated"
            % self.auto_intent_repair_attempts
        )
        self._render_auto_validation_text()

    def record_auto_intent_review_result(self, review_result: dict[str, Any], *, passed: bool) -> None:
        """Record review outcome facts without retaining model reasoning."""
        if passed:
            self.auto_validation_events.append("✓ Intent Review passed")
            self._render_auto_validation_text()
            return
        issues = review_result.get("issues")
        count = len(issues) if isinstance(issues, list) else 0
        self.auto_validation_events.append("✗ Intent Review found %d issue(s)" % count)
        self._render_auto_validation_text()

    def mark_auto_preparation_ready(self) -> None:
        """Expose Execute only after current Check and Review approvals match."""
        self.auto_validation_active = False
        if not self.can_execute:
            self.finish_auto_preparation_failure(
                "The current PATCH did not retain both required approvals."
            )
            return
        self.auto_validation_events.append("✓ Proposal ready to execute")
        self.proposal_status = "ready"
        self.proposal_status_detail = "Ready"
        self._render_auto_validation_text()

    def finish_auto_bridge_validation_failure(
        self,
        detail: str | None = None,
        *,
        allow_manual_repair: bool = True,
    ) -> None:
        """Backward-compatible Bridge-specific automatic preparation stop."""
        bridge_detail = detail or self.auto_repair_limit_detail("bridge_check")
        self.finish_auto_preparation_failure(
            bridge_detail,
            allow_manual_repair=allow_manual_repair,
        )

    def finish_auto_preparation_failure(
        self,
        detail: str,
        *,
        allow_manual_repair: bool = True,
    ) -> None:
        """Stop automation and retain the exact manual fallback diagnosis."""
        self.auto_validation_active = False
        self.proposal_status = "needs_attention"
        self.proposal_status_detail = detail
        message = "✗ Proposal needs attention\n\n%s" % detail
        message += (
            "\n\nYou can Repair manually or generate a new proposal."
            if allow_manual_repair
            else "\n\nGenerate a new proposal before running Bridge Check."
        )
        self.auto_validation_events.append(message)
        self._render_auto_validation_text()

    def begin_check(self) -> None:
        """Invalidate prior review before one manually initiated preflight."""
        if not self.can_check:
            raise RuntimeError("The current PATCH is not eligible for Check.")
        self.latest_check_error = None
        self.repair_feedback = None
        self.houdini_check_passed = False
        self.checked_revision = None
        if not self.auto_validation_active:
            self.proposal_status = "preparing"
            self.proposal_status_detail = "Checking against Houdini…"
        self._reset_intent_review()

    def record_check_result(
        self,
        text: str,
        *,
        passed: bool,
        diagnostics: list[dict[str, Any]] | None = None,
    ) -> None:
        self.latest_check_error = None if passed else text
        self.bridge_diagnostics = [] if passed else list(diagnostics or [])
        self.repair_feedback = (
            None if passed else RepairFeedback(source="bridge_check", payload=text)
        )
        self.houdini_check_passed = passed
        self.checked_revision = self.proposal_revision if passed else None
        if not self.auto_validation_active:
            if passed:
                self.proposal_status = "needs_attention"
                self.proposal_status_detail = "Houdini Check passed. Run Intent Review in Diagnostics."
            else:
                self.proposal_status = "needs_attention"
                self.proposal_status_detail = "Houdini Check failed."
        self._reset_intent_review()
        if not passed and self.repair_attempts >= MAX_MANUAL_REPAIR_ATTEMPTS:
            self.houdini_check_text = "%s\n\n%s" % (text, REPAIR_LIMIT_MESSAGE)
            return
        self.houdini_check_text = text

    def record_houdini_capability_grounding(self, summaries: list[str]) -> None:
        """Retain concise read-only discovery facts for Diagnostics only."""
        self.houdini_capability_summaries = list(summaries)
        if not summaries:
            return
        self.auto_validation_events.append("Installed Houdini grounding:")
        self.auto_validation_events.extend("  - %s" % summary for summary in summaries)
        self._render_auto_validation_text()

    def record_bridge_repair_output_retry(
        self, *, normal_budget: int, expanded_budget: int
    ) -> None:
        """Show a bounded transport retry without retaining model output."""
        self.auto_validation_events.append(
            "Bridge Repair output truncated at %d. Retrying once with %d."
            % (normal_budget, expanded_budget)
        )
        self._render_auto_validation_text()

    def begin_repair(self) -> int:
        """Record one user-initiated repair request and return its attempt number."""
        if not self.can_repair:
            raise RuntimeError("The current PATCH is not eligible for Repair.")
        self.repair_attempts += 1
        self.repair_in_progress = True
        return self.repair_attempts

    def record_repaired_patch(
        self,
        patch: list[Any],
        *,
        semantic_errors: list[str] | None = None,
    ) -> bool:
        """Replace the proposal exactly as returned by Qwen and reset Check."""
        if (
            self.generated_context is None
            or self.original_context is None
            or self.original_request is None
            or self.original_requirements is None
            or (
                self.original_requirements.create_hda
                and self.original_hda_environment is None
            )
        ):
            raise RuntimeError("Cannot store a repaired PATCH without original proposal context.")
        self.patch = patch
        self.proposal_revision += 1
        self.latest_check_error = None
        self.local_semantic_errors = list(semantic_errors or [])
        signature = _semantic_error_signature(self.local_semantic_errors)
        self.semantic_repair_repeated = bool(
            signature
            and self.last_semantic_error_signature is not None
            and signature == self.last_semantic_error_signature
        )
        self.last_semantic_error_signature = signature or None
        self.bridge_diagnostics = []
        self.houdini_capability_summaries = []
        self.repair_feedback = (
            RepairFeedback(
                source="local_semantic_validation",
                payload={"errors": list(self.local_semantic_errors)},
            )
            if self.local_semantic_errors
            else None
        )
        self.repair_in_progress = False
        self.houdini_check_text = "Not run"
        self.houdini_check_passed = False
        self.checked_revision = None
        self.proposal_status = "preparing"
        self.proposal_status_detail = (
            "Repairing local proposal structure…"
            if self.local_semantic_errors
            else "Preparing repaired PATCH…"
        )
        self._reset_intent_review()
        return self.semantic_repair_repeated

    def finish_repair_request(self) -> None:
        """Re-enable a remaining manual repair attempt after a request completes."""
        self.repair_in_progress = False
        self._append_repair_limit_message()

    def begin_review(self) -> None:
        """Mark one user-initiated intent review as in progress."""
        if not self.can_review:
            raise RuntimeError("The current PATCH is not eligible for Intent Review.")
        # A new review request supersedes any prior approval until it returns.
        self._reset_intent_review()
        self.review_in_progress = True
        if self.auto_validation_active:
            self.auto_validation_events.append("Running Intent Review…")
            self.proposal_status = "preparing"
            self.proposal_status_detail = "Reviewing intent…"
            self._render_auto_validation_text()
        else:
            self.proposal_status = "preparing"
            self.proposal_status_detail = "Reviewing intent…"

    def record_intent_review_result(
        self,
        text: str,
        *,
        passed: bool,
        review_result: dict[str, Any],
    ) -> None:
        self.intent_review_text = text
        self.intent_review_passed = passed
        self.reviewed_revision = self.proposal_revision if passed else None
        self.review_in_progress = False
        self.repair_feedback = (
            None
            if passed
            else RepairFeedback(source="intent_review", payload=dict(review_result))
        )
        if not self.auto_validation_active:
            if passed and self.can_execute:
                self.proposal_status = "ready"
                self.proposal_status_detail = "Ready"
            elif not passed:
                self.proposal_status = "needs_attention"
                self.proposal_status_detail = "Intent Review found issues."
        self._append_repair_limit_message()

    def finish_review_request(self) -> None:
        """Re-enable the manual Review button if its request did not complete."""
        self.review_in_progress = False

    def invalidate_for_context_change(self, text: str) -> None:
        """Require a fresh generation after the active Houdini network changes."""
        self.patch = None
        self.generated_context = None
        self.original_context = None
        self.original_context_mode = None
        self.original_request = None
        self.original_requirements = None
        self.original_hda_environment = None
        self.latest_check_error = None
        self.bridge_diagnostics = []
        self.houdini_capability_summaries = []
        self.repair_feedback = None
        self.local_semantic_errors = []
        self.repair_in_progress = False
        self.houdini_check_text = text
        self.houdini_check_passed = False
        self.checked_revision = None
        self.auto_validation_active = False
        self.auto_validation_events = [text]
        self.auto_validation_text = "HOUDINI VALIDATION\n\n%s" % text
        self.last_auto_bridge_error = None
        self.last_semantic_error_signature = None
        self.semantic_repair_repeated = False
        self.execution_in_progress = False
        self.execution_attempted = False
        self.execution_text = "Not run"
        self.execution_succeeded = None
        self.proposal_status = "needs_attention"
        self.proposal_status_detail = "✗ Houdini context changed\nGenerate a new proposal."
        self._reset_intent_review()

    def begin_execution(self) -> int:
        """Reserve one explicit, current proposal for the manual Execute flow."""
        if not self.can_execute:
            raise RuntimeError("The current PATCH is not eligible for Execute.")
        self.execution_in_progress = True
        self.execution_text = "Running final Classic Bridge preflight…"
        self.proposal_status = "preparing"
        self.proposal_status_detail = "Running final Houdini preflight…"
        return self.proposal_revision

    def is_current_proposal(self, proposal_revision: int) -> bool:
        """Guard asynchronous Check, Repair, and Review callbacks by PATCH revision."""
        return self.proposal_revision == proposal_revision and self.patch is not None

    def is_current_execution(self, proposal_revision: int) -> bool:
        """Reject a queued Execute callback after proposal state has changed."""
        return (
            self.execution_in_progress
            and not self.execution_attempted
            and self.proposal_revision == proposal_revision
            and self.patch is not None
        )

    def record_execution_preflight_failure(self, text: str) -> None:
        """Abort before mutation and expose the normal manual Bridge Repair path."""
        self.execution_in_progress = False
        self.execution_text = "FINAL PRE-EXECUTION CHECK\n\n%s" % text
        self.record_check_result(text, passed=False)
        self.proposal_status = "needs_attention"
        self.proposal_status_detail = "Final Houdini preflight failed."

    def record_execution_success(self, text: str) -> None:
        """Enter a terminal state after Classic Bridge has applied the PATCH."""
        self._record_execution_terminal(text)

    def record_execution_failure(self, text: str) -> None:
        """Enter a terminal state after a non-atomic Classic Bridge failure."""
        self._record_execution_terminal(text)

    def _record_execution_terminal(self, text: str) -> None:
        self.execution_in_progress = False
        self.execution_attempted = True
        self.execution_text = text
        self.execution_succeeded = "✓ Executed" in text
        self.latest_check_error = None
        self.repair_feedback = None
        self.houdini_check_passed = False
        self.checked_revision = None
        self.houdini_check_text = "Authorization invalidated after execution. Generate a new PATCH."
        self.auto_validation_active = False
        self.auto_validation_events = ["Execution is terminal for this proposal."]
        self.auto_validation_text = "HOUDINI VALIDATION\n\nExecution is terminal for this proposal."
        self.last_auto_bridge_error = None
        if self.execution_succeeded:
            self.proposal_status = "executed"
            self.proposal_status_detail = next(
                (line for line in text.splitlines() if line.startswith("✓ Executed")),
                "✓ Executed",
            )
        else:
            self.proposal_status = "execution_failed"
            self.proposal_status_detail = "Execution failed"
        self._reset_intent_review()

    def _reset_intent_review(self) -> None:
        self.review_in_progress = False
        self.intent_review_text = "Not run"
        self.intent_review_passed = None
        self.reviewed_revision = None

    def _append_repair_limit_message(self) -> None:
        if self.repair_attempts < MAX_MANUAL_REPAIR_ATTEMPTS or self.repair_feedback is None:
            return
        if self.repair_feedback.source == "bridge_check":
            if REPAIR_LIMIT_MESSAGE not in self.houdini_check_text:
                self.houdini_check_text = "%s\n\n%s" % (
                    self.houdini_check_text,
                    REPAIR_LIMIT_MESSAGE,
                )
            return
        if self.repair_feedback.source == "local_semantic_validation":
            if REPAIR_LIMIT_MESSAGE not in self.auto_validation_events:
                self.auto_validation_events.append(REPAIR_LIMIT_MESSAGE)
                self._render_auto_validation_text()
            return
        if REPAIR_LIMIT_MESSAGE not in self.intent_review_text:
            self.intent_review_text = "%s\n\n%s" % (
                self.intent_review_text,
                REPAIR_LIMIT_MESSAGE,
            )

    def _render_auto_validation_text(self) -> None:
        lines = ["HOUDINI VALIDATION", "", *self.auto_validation_events]
        if self.last_auto_bridge_error:
            lines.extend(["", "Last preflight failure:", self.last_auto_bridge_error])
        self.auto_validation_text = "\n".join(lines)
