import unittest

from houdini_local_agent.bridge_check import GeneratedPatchContext
from houdini_local_agent.check_state import (
    MAX_MANUAL_REPAIR_ATTEMPTS,
    REPAIR_LIMIT_MESSAGE,
    CheckLifecycle,
)


class CheckLifecycleTests(unittest.TestCase):
    def _record_generated_patch(self, lifecycle, patch=None):
        patch = [] if patch is None else patch
        lifecycle.record_generated_patch(
            patch,
            GeneratedPatchContext("/obj/geo1"),
            original_context="Houdini network context",
            original_request="Set MOVE_BODY ty to 2.5.",
        )

    def test_check_is_disabled_until_a_patch_is_generated(self):
        lifecycle = CheckLifecycle()

        self.assertFalse(lifecycle.can_check)
        self.assertEqual(lifecycle.houdini_check_text, "Not run")

        self._record_generated_patch(lifecycle)

        self.assertTrue(lifecycle.can_check)
        self.assertEqual(lifecycle.houdini_check_text, "Not run")

    def test_new_generation_clears_the_prior_check_result(self):
        lifecycle = CheckLifecycle()
        self._record_generated_patch(lifecycle)
        lifecycle.record_check_result("✓ Preflight passed", passed=True)

        lifecycle.begin_generation()

        self.assertFalse(lifecycle.can_check)
        self.assertEqual(lifecycle.houdini_check_text, "Not run")

    def test_context_change_requires_a_new_generation(self):
        lifecycle = CheckLifecycle()
        self._record_generated_patch(lifecycle)

        lifecycle.invalidate_for_context_change("The Houdini context changed.")

        self.assertFalse(lifecycle.can_check)
        self.assertEqual(lifecycle.houdini_check_text, "The Houdini context changed.")

    def test_repair_is_enabled_only_after_a_failed_check(self):
        lifecycle = CheckLifecycle()
        self._record_generated_patch(lifecycle)

        self.assertFalse(lifecycle.can_repair)
        lifecycle.record_check_result("✓ Preflight passed", passed=True)
        self.assertFalse(lifecycle.can_repair)
        lifecycle.record_check_result("✗ PREFLIGHT FAILED\n\nOperation 2: missing parameter", passed=False)

        self.assertTrue(lifecycle.can_repair)
        self.assertEqual(
            lifecycle.latest_check_error,
            "✗ PREFLIGHT FAILED\n\nOperation 2: missing parameter",
        )

    def test_repair_replaces_the_patch_and_resets_check_without_merging(self):
        lifecycle = CheckLifecycle()
        original = [{"action": "set_parameter", "parameter": "uniform_scale"}]
        repaired = [{"action": "set_parameter", "parameter": "scale"}]
        self._record_generated_patch(lifecycle, original)
        lifecycle.record_check_result("✗ PREFLIGHT FAILED", passed=False)

        self.assertEqual(lifecycle.begin_repair(), 1)
        self.assertFalse(lifecycle.can_repair)
        self.assertIs(lifecycle.patch, original)
        lifecycle.record_repaired_patch(repaired)

        self.assertIs(lifecycle.patch, repaired)
        self.assertEqual(lifecycle.houdini_check_text, "Not run")
        self.assertTrue(lifecycle.can_check)
        self.assertFalse(lifecycle.can_repair)

    def test_failed_repair_keeps_the_proposal_and_check_feedback(self):
        lifecycle = CheckLifecycle()
        original = [{"action": "set_parameter", "parameter": "uniform_scale"}]
        self._record_generated_patch(lifecycle, original)
        lifecycle.record_check_result("✗ PREFLIGHT FAILED", passed=False)

        lifecycle.begin_repair()
        lifecycle.finish_repair_request()

        self.assertIs(lifecycle.patch, original)
        self.assertEqual(lifecycle.latest_check_error, "✗ PREFLIGHT FAILED")
        self.assertTrue(lifecycle.can_repair)

    def test_manual_repair_attempt_limit_is_enforced(self):
        lifecycle = CheckLifecycle()
        self._record_generated_patch(lifecycle)
        lifecycle.record_check_result("✗ PREFLIGHT FAILED", passed=False)

        for expected_attempt in range(1, MAX_MANUAL_REPAIR_ATTEMPTS + 1):
            self.assertEqual(lifecycle.begin_repair(), expected_attempt)
            lifecycle.finish_repair_request()
            lifecycle.record_check_result("✗ PREFLIGHT FAILED", passed=False)

        self.assertFalse(lifecycle.can_repair)
        self.assertIn(REPAIR_LIMIT_MESSAGE, lifecycle.houdini_check_text)

    def test_review_is_enabled_only_after_a_successful_check(self):
        lifecycle = CheckLifecycle()

        self.assertFalse(lifecycle.can_review)
        self._record_generated_patch(lifecycle)
        self.assertFalse(lifecycle.can_review)
        lifecycle.record_check_result("✗ PREFLIGHT FAILED", passed=False)
        self.assertFalse(lifecycle.can_review)
        lifecycle.record_check_result("✓ Preflight passed", passed=True)

        self.assertTrue(lifecycle.can_review)

    def test_check_rerun_and_new_generation_invalidate_review(self):
        lifecycle = CheckLifecycle()
        self._record_generated_patch(lifecycle)
        lifecycle.record_check_result("✓ Preflight passed", passed=True)
        lifecycle.begin_review()
        lifecycle.record_intent_review_result("INTENT REVIEW\n\n✓ Passed", passed=True)

        lifecycle.begin_check()

        self.assertFalse(lifecycle.can_review)
        self.assertEqual(lifecycle.intent_review_text, "Not run")
        lifecycle.record_check_result("✓ Preflight passed", passed=True)
        lifecycle.begin_review()
        lifecycle.record_intent_review_result("INTENT REVIEW\n\n✓ Passed", passed=True)
        lifecycle.begin_generation()

        self.assertFalse(lifecycle.can_review)
        self.assertEqual(lifecycle.intent_review_text, "Not run")

    def test_repair_replaces_patch_and_invalidates_review_state(self):
        lifecycle = CheckLifecycle()
        self._record_generated_patch(lifecycle, [{"action": "old"}])
        lifecycle.record_check_result("✗ PREFLIGHT FAILED", passed=False)
        lifecycle.begin_repair()
        lifecycle.record_repaired_patch([{"action": "new"}])

        self.assertFalse(lifecycle.can_review)
        self.assertEqual(lifecycle.intent_review_text, "Not run")

    def test_context_change_rejects_a_checked_patch_before_review(self):
        lifecycle = CheckLifecycle()
        self._record_generated_patch(lifecycle)
        lifecycle.record_check_result("✓ Preflight passed", passed=True)
        self.assertTrue(lifecycle.can_review)

        lifecycle.invalidate_for_context_change("The Houdini context changed.")

        self.assertFalse(lifecycle.can_review)
        self.assertEqual(lifecycle.intent_review_text, "Not run")


if __name__ == "__main__":
    unittest.main()
