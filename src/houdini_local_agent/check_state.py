"""Small, testable lifecycle state for the experimental Check button."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from .bridge_check import GeneratedPatchContext


MAX_MANUAL_REPAIR_ATTEMPTS = 3
MAX_AUTO_BRIDGE_REPAIR_ATTEMPTS = 2
REPAIR_LIMIT_MESSAGE = "Repair attempt limit reached. Generate a fresh proposal or adjust the request."
RepairSource = Literal["bridge_check", "intent_review"]


@dataclass(frozen=True)
class RepairFeedback:
    """The concrete diagnosis that a single manual Repair must address."""

    source: RepairSource
    payload: str | dict[str, Any]


@dataclass
class CheckLifecycle:
    """Tracks one proposal through manual Check and Repair interactions."""

    patch: list[Any] | None = None
    generated_context: GeneratedPatchContext | None = None
    original_context: str | None = None
    original_request: str | None = None
    latest_check_error: str | None = None
    repair_feedback: RepairFeedback | None = None
    local_semantic_errors: list[str] = field(default_factory=list)
    repair_attempts: int = 0
    auto_bridge_repair_attempts: int = 0
    auto_validation_active: bool = False
    auto_validation_text: str = "Waiting for generated PATCH."
    auto_validation_events: list[str] = field(default_factory=list)
    last_auto_bridge_error: str | None = None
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
            self.can_check
            and self.original_context is not None
            and self.original_request is not None
            and self.repair_feedback is not None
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
    def can_auto_bridge_repair(self) -> bool:
        return (
            self.auto_validation_active
            and self.repair_feedback is not None
            and self.repair_feedback.source == "bridge_check"
            and self.auto_bridge_repair_attempts < MAX_AUTO_BRIDGE_REPAIR_ATTEMPTS
            and not self.repair_in_progress
        )

    def begin_generation(self) -> None:
        """Clear the prior proposal and Check result before a new request."""
        self.proposal_revision += 1
        self.patch = None
        self.generated_context = None
        self.original_context = None
        self.original_request = None
        self.latest_check_error = None
        self.repair_feedback = None
        self.local_semantic_errors = []
        self.repair_attempts = 0
        self.auto_bridge_repair_attempts = 0
        self.auto_validation_active = False
        self.auto_validation_text = "Waiting for generated PATCH."
        self.auto_validation_events = []
        self.last_auto_bridge_error = None
        self.repair_in_progress = False
        self.houdini_check_text = "Not run"
        self.houdini_check_passed = False
        self.checked_revision = None
        self.execution_in_progress = False
        self.execution_attempted = False
        self.execution_text = "Not run"
        self._reset_intent_review()

    def record_generated_patch(
        self,
        patch: list[Any],
        generated_context: GeneratedPatchContext,
        *,
        original_context: str,
        original_request: str,
        semantic_errors: list[str] | None = None,
    ) -> None:
        """Enable Check only after a structured response has been received."""
        self.patch = patch
        self.generated_context = generated_context
        self.original_context = original_context
        self.original_request = original_request
        self.latest_check_error = None
        self.repair_feedback = None
        self.local_semantic_errors = list(semantic_errors or [])
        self.houdini_check_text = "Not run"
        self.houdini_check_passed = False
        self.checked_revision = None
        self.execution_in_progress = False
        self.execution_attempted = False
        self.execution_text = "Not run"
        self._reset_intent_review()

    def start_auto_bridge_validation(self, *, origin: str) -> None:
        """Begin the bounded automatic Bridge Check/Bridge Repair cycle."""
        if not self.can_check:
            raise RuntimeError("The current PATCH is not eligible for automatic Houdini validation.")
        self.auto_validation_active = True
        if origin == "generated":
            self.auto_bridge_repair_attempts = 0
            self.last_auto_bridge_error = None
            self.auto_validation_events = ["✓ Generated proposal", "Running Check 1…"]
            self._render_auto_validation_text()
            return
        self.last_auto_bridge_error = None
        self.auto_validation_events = [
            "✓ Manual Repair generated",
            "Running automatic Bridge Check…",
        ]
        self._render_auto_validation_text()

    def record_auto_bridge_check_result(self, text: str, *, passed: bool) -> None:
        """Append an operational Check event without exposing model reasoning."""
        check_number = self.auto_bridge_repair_attempts + 1
        if passed:
            self.auto_validation_events.extend(
                ["✓ Check %d passed" % check_number, "Ready for manual Intent Review."]
            )
            self.auto_validation_active = False
            self._render_auto_validation_text()
            return
        self.last_auto_bridge_error = text
        self.auto_validation_events.append("✗ Check %d failed" % check_number)
        self._render_auto_validation_text()

    def begin_auto_bridge_repair(self) -> int:
        """Start one bounded automatic Bridge-error repair request."""
        if not self.can_auto_bridge_repair:
            raise RuntimeError("The current PATCH is not eligible for automatic Bridge Repair.")
        self.auto_bridge_repair_attempts += 1
        self.repair_in_progress = True
        self.auto_validation_events.append(
            "Running automatic Bridge Repair %d…" % self.auto_bridge_repair_attempts
        )
        self._render_auto_validation_text()
        return self.auto_bridge_repair_attempts

    def record_auto_bridge_repair_success(self) -> None:
        self.auto_validation_events.append(
            "✓ Automatic Bridge Repair %d generated"
            % self.auto_bridge_repair_attempts
        )
        self._render_auto_validation_text()

    def finish_auto_bridge_validation_failure(
        self,
        detail: str | None = None,
        *,
        allow_manual_repair: bool = True,
    ) -> None:
        """Stop automation and preserve the latest Bridge feedback for manual Repair."""
        self.auto_validation_active = False
        message = "✗ Automatic validation failed after %d repair attempts." % (
            self.auto_bridge_repair_attempts,
        )
        if detail:
            message += "\n\n%s" % detail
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
        self._reset_intent_review()

    def record_check_result(self, text: str, *, passed: bool) -> None:
        self.latest_check_error = None if passed else text
        self.repair_feedback = (
            None if passed else RepairFeedback(source="bridge_check", payload=text)
        )
        self.houdini_check_passed = passed
        self.checked_revision = self.proposal_revision if passed else None
        self._reset_intent_review()
        if not passed and self.repair_attempts >= MAX_MANUAL_REPAIR_ATTEMPTS:
            self.houdini_check_text = "%s\n\n%s" % (text, REPAIR_LIMIT_MESSAGE)
            return
        self.houdini_check_text = text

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
    ) -> None:
        """Replace the proposal exactly as returned by Qwen and reset Check."""
        if self.generated_context is None or self.original_context is None or self.original_request is None:
            raise RuntimeError("Cannot store a repaired PATCH without original proposal context.")
        self.patch = patch
        self.proposal_revision += 1
        self.latest_check_error = None
        self.repair_feedback = None
        self.local_semantic_errors = list(semantic_errors or [])
        self.repair_in_progress = False
        self.houdini_check_text = "Not run"
        self.houdini_check_passed = False
        self.checked_revision = None
        self._reset_intent_review()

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
        self._append_repair_limit_message()

    def finish_review_request(self) -> None:
        """Re-enable the manual Review button if its request did not complete."""
        self.review_in_progress = False

    def invalidate_for_context_change(self, text: str) -> None:
        """Require a fresh generation after the active Houdini network changes."""
        self.patch = None
        self.generated_context = None
        self.original_context = None
        self.original_request = None
        self.latest_check_error = None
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
        self.execution_in_progress = False
        self.execution_attempted = False
        self.execution_text = "Not run"
        self._reset_intent_review()

    def begin_execution(self) -> int:
        """Reserve one explicit, current proposal for the manual Execute flow."""
        if not self.can_execute:
            raise RuntimeError("The current PATCH is not eligible for Execute.")
        self.execution_in_progress = True
        self.execution_text = "Running final Classic Bridge preflight…"
        return self.proposal_revision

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
        self.latest_check_error = None
        self.repair_feedback = None
        self.houdini_check_passed = False
        self.checked_revision = None
        self.houdini_check_text = "Authorization invalidated after execution. Generate a new PATCH."
        self.auto_validation_active = False
        self.auto_validation_events = ["Execution is terminal for this proposal."]
        self.auto_validation_text = "HOUDINI VALIDATION\n\nExecution is terminal for this proposal."
        self.last_auto_bridge_error = None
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
