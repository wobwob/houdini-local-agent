"""Small, testable lifecycle state for the experimental Check button."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .bridge_check import GeneratedPatchContext


@dataclass
class CheckLifecycle:
    """Tracks whether the currently displayed PATCH is eligible for Check."""

    patch: list[Any] | None = None
    generated_context: GeneratedPatchContext | None = None
    houdini_check_text: str = "Not run"

    @property
    def can_check(self) -> bool:
        return self.patch is not None and self.generated_context is not None

    def begin_generation(self) -> None:
        """Clear the prior proposal and Check result before a new request."""
        self.patch = None
        self.generated_context = None
        self.houdini_check_text = "Not run"

    def record_generated_patch(
        self, patch: list[Any], generated_context: GeneratedPatchContext
    ) -> None:
        """Enable Check only after a structured response has been received."""
        self.patch = patch
        self.generated_context = generated_context
        self.houdini_check_text = "Not run"

    def record_check_result(self, text: str) -> None:
        self.houdini_check_text = text

    def invalidate_for_context_change(self, text: str) -> None:
        """Require a fresh generation after the active Houdini network changes."""
        self.patch = None
        self.generated_context = None
        self.houdini_check_text = text
