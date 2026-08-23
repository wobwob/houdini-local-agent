"""Small, testable lifecycle state for the experimental Check button."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .bridge_check import GeneratedPatchContext


MAX_MANUAL_REPAIR_ATTEMPTS = 3
REPAIR_LIMIT_MESSAGE = "Repair attempt limit reached. Generate a fresh proposal or adjust the request."


@dataclass
class CheckLifecycle:
    """Tracks one proposal through manual Check and Repair interactions."""

    patch: list[Any] | None = None
    generated_context: GeneratedPatchContext | None = None
    original_context: str | None = None
    original_request: str | None = None
    latest_check_error: str | None = None
    repair_attempts: int = 0
    repair_in_progress: bool = False
    houdini_check_text: str = "Not run"

    @property
    def can_check(self) -> bool:
        return self.patch is not None and self.generated_context is not None

    @property
    def can_repair(self) -> bool:
        return (
            self.can_check
            and self.original_context is not None
            and self.original_request is not None
            and self.latest_check_error is not None
            and self.repair_attempts < MAX_MANUAL_REPAIR_ATTEMPTS
            and not self.repair_in_progress
        )

    def begin_generation(self) -> None:
        """Clear the prior proposal and Check result before a new request."""
        self.patch = None
        self.generated_context = None
        self.original_context = None
        self.original_request = None
        self.latest_check_error = None
        self.repair_attempts = 0
        self.repair_in_progress = False
        self.houdini_check_text = "Not run"

    def record_generated_patch(
        self,
        patch: list[Any],
        generated_context: GeneratedPatchContext,
        *,
        original_context: str,
        original_request: str,
    ) -> None:
        """Enable Check only after a structured response has been received."""
        self.patch = patch
        self.generated_context = generated_context
        self.original_context = original_context
        self.original_request = original_request
        self.latest_check_error = None
        self.houdini_check_text = "Not run"

    def record_check_result(self, text: str, *, passed: bool) -> None:
        self.latest_check_error = None if passed else text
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

    def record_repaired_patch(self, patch: list[Any]) -> None:
        """Replace the proposal exactly as returned by Qwen and reset Check."""
        if self.generated_context is None or self.original_context is None or self.original_request is None:
            raise RuntimeError("Cannot store a repaired PATCH without original proposal context.")
        self.patch = patch
        self.latest_check_error = None
        self.repair_in_progress = False
        self.houdini_check_text = "Not run"

    def finish_repair_request(self) -> None:
        """Re-enable a remaining manual repair attempt after a request completes."""
        self.repair_in_progress = False
        if (
            self.latest_check_error is not None
            and self.repair_attempts >= MAX_MANUAL_REPAIR_ATTEMPTS
            and REPAIR_LIMIT_MESSAGE not in self.houdini_check_text
        ):
            self.houdini_check_text = "%s\n\n%s" % (
                self.houdini_check_text,
                REPAIR_LIMIT_MESSAGE,
            )

    def invalidate_for_context_change(self, text: str) -> None:
        """Require a fresh generation after the active Houdini network changes."""
        self.patch = None
        self.generated_context = None
        self.original_context = None
        self.original_request = None
        self.latest_check_error = None
        self.repair_in_progress = False
        self.houdini_check_text = text
