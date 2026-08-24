import unittest

from houdini_local_agent.bridge_check import GeneratedPatchContext
from houdini_local_agent.check_state import (
    MAX_AUTO_BRIDGE_REPAIR_ATTEMPTS,
    MAX_AUTO_INTENT_REPAIR_ATTEMPTS,
    MAX_AUTO_REPAIR_OPERATIONS_PER_GENERATION,
    MAX_AUTO_SEMANTIC_REPAIR_ATTEMPTS,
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

    @staticmethod
    def _failed_review_result():
        return {
            "passed": False,
            "summary": "The requested node placement is missing.",
            "issues": [
                {
                    "category": "missing_requirement",
                    "message": "SCALE_BODY has no Network Editor position.",
                }
            ],
        }

    def _start_auto_validation(self, lifecycle, patch=None):
        self._record_generated_patch(lifecycle, patch)
        lifecycle.start_auto_bridge_validation(origin="generated")

    def _authorize_execution(self, lifecycle, patch=None):
        self._record_generated_patch(lifecycle, patch)
        lifecycle.record_check_result("✓ Preflight passed", passed=True)
        lifecycle.begin_review()
        lifecycle.record_intent_review_result(
            "INTENT REVIEW\n\n✓ Passed",
            passed=True,
            review_result={"passed": True, "summary": "Complete.", "issues": []},
        )

    def _complete_auto_review(self, lifecycle, *, passed=True):
        lifecycle.begin_review()
        review_result = (
            {"passed": True, "summary": "Complete.", "issues": []}
            if passed
            else self._failed_review_result()
        )
        lifecycle.record_intent_review_result(
            "INTENT REVIEW\n\n%s" % ("✓ Passed" if passed else "✗ Issues found"),
            passed=passed,
            review_result=review_result,
        )
        lifecycle.record_auto_intent_review_result(review_result, passed=passed)
        return review_result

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
        self.assertEqual(lifecycle.repair_source, "bridge_check")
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
        lifecycle.record_intent_review_result(
            "INTENT REVIEW\n\n✓ Passed",
            passed=True,
            review_result={"passed": True, "summary": "Complete.", "issues": []},
        )

        lifecycle.begin_check()

        self.assertFalse(lifecycle.can_review)
        self.assertEqual(lifecycle.intent_review_text, "Not run")
        lifecycle.record_check_result("✓ Preflight passed", passed=True)
        lifecycle.begin_review()
        lifecycle.record_intent_review_result(
            "INTENT REVIEW\n\n✓ Passed",
            passed=True,
            review_result={"passed": True, "summary": "Complete.", "issues": []},
        )
        lifecycle.begin_generation()

        self.assertFalse(lifecycle.can_review)
        self.assertEqual(lifecycle.intent_review_text, "Not run")

    def test_failed_intent_review_enables_repair_with_structured_feedback(self):
        lifecycle = CheckLifecycle()
        self._record_generated_patch(lifecycle)
        lifecycle.record_check_result("✓ Preflight passed", passed=True)
        lifecycle.begin_review()
        review_result = self._failed_review_result()
        lifecycle.record_intent_review_result(
            "INTENT REVIEW\n\n✗ Issues found",
            passed=False,
            review_result=review_result,
        )

        self.assertTrue(lifecycle.can_repair)
        self.assertEqual(lifecycle.repair_source, "intent_review")
        self.assertEqual(lifecycle.repair_feedback.payload, review_result)

    def test_passing_intent_review_does_not_enable_repair(self):
        lifecycle = CheckLifecycle()
        self._record_generated_patch(lifecycle)
        lifecycle.record_check_result("✓ Preflight passed", passed=True)
        lifecycle.begin_review()
        lifecycle.record_intent_review_result(
            "INTENT REVIEW\n\n✓ Passed",
            passed=True,
            review_result={"passed": True, "summary": "Complete.", "issues": []},
        )

        self.assertFalse(lifecycle.can_repair)
        self.assertIsNone(lifecycle.repair_source)

    def test_intent_review_repair_replaces_patch_and_resets_both_diagnoses(self):
        lifecycle = CheckLifecycle()
        original = [{"action": "create_node", "position": None}]
        repaired = [{"action": "create_node", "position": [0.0, -1.0]}]
        self._record_generated_patch(lifecycle, original)
        lifecycle.record_check_result("✓ Preflight passed", passed=True)
        lifecycle.begin_review()
        lifecycle.record_intent_review_result(
            "INTENT REVIEW\n\n✗ Issues found",
            passed=False,
            review_result=self._failed_review_result(),
        )

        self.assertEqual(lifecycle.begin_repair(), 1)
        lifecycle.record_repaired_patch(repaired)

        self.assertIs(lifecycle.patch, repaired)
        self.assertEqual(lifecycle.houdini_check_text, "Not run")
        self.assertEqual(lifecycle.intent_review_text, "Not run")
        self.assertTrue(lifecycle.can_check)
        self.assertFalse(lifecycle.can_repair)
        self.assertFalse(lifecycle.can_review)

    def test_new_generation_resets_combined_repair_attempt_count(self):
        lifecycle = CheckLifecycle()
        self._record_generated_patch(lifecycle)
        lifecycle.record_check_result("✗ PREFLIGHT FAILED", passed=False)
        lifecycle.begin_repair()
        lifecycle.finish_repair_request()
        self.assertEqual(lifecycle.repair_attempts, 1)

        lifecycle.begin_generation()

        self.assertEqual(lifecycle.repair_attempts, 0)
        self.assertIsNone(lifecycle.repair_source)

    def test_bridge_and_intent_repairs_share_one_attempt_count(self):
        lifecycle = CheckLifecycle()
        self._record_generated_patch(lifecycle)
        lifecycle.record_check_result("✗ PREFLIGHT FAILED", passed=False)
        self.assertEqual(lifecycle.begin_repair(), 1)
        lifecycle.finish_repair_request()

        lifecycle.record_check_result("✓ Preflight passed", passed=True)
        lifecycle.begin_review()
        lifecycle.record_intent_review_result(
            "INTENT REVIEW\n\n✗ Issues found",
            passed=False,
            review_result=self._failed_review_result(),
        )

        self.assertEqual(lifecycle.begin_repair(), 2)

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

    def test_context_change_blocks_intent_review_repair(self):
        lifecycle = CheckLifecycle()
        self._record_generated_patch(lifecycle)
        lifecycle.record_check_result("✓ Preflight passed", passed=True)
        lifecycle.begin_review()
        lifecycle.record_intent_review_result(
            "INTENT REVIEW\n\n✗ Issues found",
            passed=False,
            review_result=self._failed_review_result(),
        )
        self.assertTrue(lifecycle.can_repair)

        lifecycle.invalidate_for_context_change("The Houdini context changed.")

        self.assertFalse(lifecycle.can_repair)
        self.assertIsNone(lifecycle.repair_source)

    def test_auto_validation_check_pass_automatically_continues_to_ready(self):
        lifecycle = CheckLifecycle()
        self._start_auto_validation(lifecycle)

        lifecycle.record_check_result("✓ Preflight passed", passed=True)
        lifecycle.record_auto_bridge_check_result("✓ Preflight passed", passed=True)
        self._complete_auto_review(lifecycle)
        lifecycle.mark_auto_preparation_ready()

        self.assertFalse(lifecycle.auto_validation_active)
        self.assertEqual(lifecycle.auto_bridge_repair_attempts, 0)
        self.assertFalse(lifecycle.can_repair)
        self.assertTrue(lifecycle.can_execute)
        self.assertIn("Check 1 passed", lifecycle.auto_validation_text)
        self.assertIn("Intent Review passed", lifecycle.auto_validation_text)

    def test_auto_validation_repairs_a_failed_check_then_checks_replacement(self):
        lifecycle = CheckLifecycle()
        original = [{"action": "set_parameter", "parameter": "uniform_scale"}]
        repaired = [{"action": "set_parameter", "parameter": "scale"}]
        self._start_auto_validation(lifecycle, original)
        exact_error = "✗ PREFLIGHT FAILED\n\nOperation 2: parameter uniform_scale does not exist"

        lifecycle.record_check_result(exact_error, passed=False)
        lifecycle.record_auto_bridge_check_result(exact_error, passed=False)

        self.assertTrue(lifecycle.can_auto_bridge_repair)
        self.assertEqual(lifecycle.repair_feedback.payload, exact_error)
        self.assertEqual(lifecycle.begin_auto_bridge_repair(), 1)
        lifecycle.record_repaired_patch(repaired)
        lifecycle.record_auto_bridge_repair_success()
        lifecycle.record_check_result("✓ Preflight passed", passed=True)
        lifecycle.record_auto_bridge_check_result("✓ Preflight passed", passed=True)
        self._complete_auto_review(lifecycle)
        lifecycle.mark_auto_preparation_ready()

        self.assertIs(lifecycle.patch, repaired)
        self.assertFalse(lifecycle.auto_validation_active)
        self.assertEqual(lifecycle.auto_bridge_repair_attempts, 1)
        self.assertTrue(lifecycle.can_execute)
        self.assertFalse(lifecycle.can_repair)

    def test_auto_validation_stops_after_two_repairs_and_keeps_manual_fallback(self):
        lifecycle = CheckLifecycle()
        self._start_auto_validation(lifecycle)
        failure = "✗ PREFLIGHT FAILED\n\nOperation 2: invalid parameter"

        for index in range(MAX_AUTO_BRIDGE_REPAIR_ATTEMPTS):
            lifecycle.record_check_result(failure, passed=False)
            lifecycle.record_auto_bridge_check_result(failure, passed=False)
            self.assertTrue(lifecycle.can_auto_bridge_repair)
            self.assertEqual(lifecycle.begin_auto_bridge_repair(), index + 1)
            lifecycle.record_repaired_patch([{"action": "set_parameter", "parameter": index}])
            lifecycle.record_auto_bridge_repair_success()

        lifecycle.record_check_result(failure, passed=False)
        lifecycle.record_auto_bridge_check_result(failure, passed=False)
        self.assertFalse(lifecycle.can_auto_bridge_repair)
        lifecycle.finish_auto_bridge_validation_failure()

        self.assertFalse(lifecycle.auto_validation_active)
        self.assertEqual(lifecycle.auto_bridge_repair_attempts, 2)
        self.assertTrue(lifecycle.can_repair)
        self.assertIn("Automatic Bridge Repair limit reached", lifecycle.auto_validation_text)

    def test_stage_bridge_repair_uses_global_guard_without_consuming_full_patch_budget(self):
        lifecycle = CheckLifecycle()
        lifecycle.record_generated_patch(
            [{"action": "create_node", "id": "asset", "node_type_name": "subnet"}],
            GeneratedPatchContext(network_path="/obj/geo1"),
            original_context="Empty SOP",
            original_request="Create an asset.",
        )
        lifecycle.start_auto_bridge_validation(origin="generated")
        lifecycle.record_check_result("Operation 1 failed", passed=False)
        lifecycle.record_auto_bridge_check_result("Operation 1 failed", passed=False)

        self.assertTrue(lifecycle.can_auto_stage_bridge_repair)
        self.assertEqual(
            lifecycle.begin_auto_stage_bridge_repair(
                stage_title="Geometry", stage_attempt=1, stage_limit=2
            ),
            1,
        )
        self.assertEqual(lifecycle.auto_stage_bridge_repairs, 1)
        self.assertEqual(lifecycle.auto_bridge_repair_attempts, 0)
        self.assertEqual(lifecycle.auto_repair_operations, 1)
        lifecycle.finish_repair_request()
        lifecycle.auto_repair_operations = MAX_AUTO_REPAIR_OPERATIONS_PER_GENERATION
        self.assertFalse(lifecycle.can_auto_stage_bridge_repair)

    def test_auto_validation_stops_after_two_repairs_then_passes(self):
        lifecycle = CheckLifecycle()
        self._start_auto_validation(lifecycle)

        for index in range(MAX_AUTO_BRIDGE_REPAIR_ATTEMPTS):
            lifecycle.record_check_result("✗ PREFLIGHT FAILED", passed=False)
            lifecycle.record_auto_bridge_check_result("✗ PREFLIGHT FAILED", passed=False)
            lifecycle.begin_auto_bridge_repair()
            lifecycle.record_repaired_patch([{"action": "set_parameter", "parameter": index}])
            lifecycle.record_auto_bridge_repair_success()

        lifecycle.record_check_result("✓ Preflight passed", passed=True)
        lifecycle.record_auto_bridge_check_result("✓ Preflight passed", passed=True)
        self._complete_auto_review(lifecycle)
        lifecycle.mark_auto_preparation_ready()

        self.assertFalse(lifecycle.auto_validation_active)
        self.assertEqual(lifecycle.auto_bridge_repair_attempts, 2)
        self.assertTrue(lifecycle.can_execute)
        self.assertFalse(lifecycle.can_repair)

    def test_new_generation_resets_auto_validation_attempts_and_progress(self):
        lifecycle = CheckLifecycle()
        self._start_auto_validation(lifecycle)
        lifecycle.record_check_result("✗ PREFLIGHT FAILED", passed=False)
        lifecycle.record_auto_bridge_check_result("✗ PREFLIGHT FAILED", passed=False)
        lifecycle.begin_auto_bridge_repair()

        lifecycle.begin_generation()

        self.assertEqual(lifecycle.auto_semantic_repair_attempts, 0)
        self.assertEqual(lifecycle.auto_bridge_repair_attempts, 0)
        self.assertFalse(lifecycle.auto_validation_active)
        self.assertEqual(lifecycle.auto_validation_text, "Waiting for generated PATCH.")

    def test_context_change_aborts_auto_validation(self):
        lifecycle = CheckLifecycle()
        self._start_auto_validation(lifecycle)

        lifecycle.invalidate_for_context_change("The Houdini context changed.")

        self.assertFalse(lifecycle.auto_validation_active)
        self.assertFalse(lifecycle.can_check)
        self.assertIn("The Houdini context changed.", lifecycle.auto_validation_text)

    def test_local_semantic_errors_block_bridge_check_but_start_repair_lineage(self):
        lifecycle = CheckLifecycle()
        lifecycle.record_generated_patch(
            [],
            GeneratedPatchContext("/obj/geo1"),
            original_context="Houdini network context",
            original_request="Set MOVE_BODY ty.",
            semantic_errors=["Operation 0: unknown ref"],
        )

        self.assertFalse(lifecycle.can_check)
        self.assertTrue(lifecycle.can_repair)
        self.assertEqual(lifecycle.repair_source, "local_semantic_validation")
        with self.assertRaisesRegex(RuntimeError, "automatic Houdini validation"):
            lifecycle.start_auto_bridge_validation(origin="generated")
        lifecycle.start_auto_semantic_repair(origin="generated")
        self.assertTrue(lifecycle.can_auto_semantic_repair)
        self.assertIn("Local semantic validation 1 failed", lifecycle.auto_validation_text)

    def test_semantic_repair_revalidates_before_entering_bridge_check(self):
        lifecycle = CheckLifecycle()
        lifecycle.record_generated_patch(
            [{"action": "set_parameter", "parameter": "bad"}],
            GeneratedPatchContext("/obj/geo1"),
            original_context="Houdini network context",
            original_request="Set MOVE_BODY ty.",
            semantic_errors=["Operation 0: unknown reference"],
        )
        lifecycle.start_auto_semantic_repair(origin="generated")
        self.assertEqual(lifecycle.begin_auto_semantic_repair(), 1)
        lifecycle.record_repaired_patch(
            [{"action": "set_parameter", "parameter": "bad"}],
            semantic_errors=["Operation 0: unknown reference"],
        )
        lifecycle.record_auto_semantic_repair_success()
        lifecycle.start_auto_semantic_repair(origin="repaired")
        self.assertEqual(lifecycle.begin_auto_semantic_repair(), 2)
        lifecycle.record_repaired_patch([{"action": "set_parameter", "parameter": "ty"}])
        lifecycle.record_auto_semantic_repair_success()
        lifecycle.record_auto_semantic_validation_passed()
        lifecycle.start_auto_bridge_validation(origin="semantic_repair")

        self.assertTrue(lifecycle.can_check)
        self.assertFalse(lifecycle.can_repair)
        self.assertEqual(lifecycle.auto_semantic_repair_attempts, 2)
        self.assertEqual(lifecycle.auto_repair_operations, 2)
        self.assertIn("Local semantic validation 2 failed", lifecycle.auto_validation_text)
        self.assertIn("Local semantic validation 3 passed", lifecycle.auto_validation_text)

    def test_repeated_normalized_semantic_errors_are_detectable_before_retrying(self):
        lifecycle = CheckLifecycle()
        lifecycle.record_generated_patch(
            [],
            GeneratedPatchContext("/obj/geo1"),
            original_context="Houdini network context",
            original_request="Create a simple chain.",
            semantic_errors=["Operation 1: unknown or forward ref 'move_body'"],
        )
        lifecycle.start_auto_semantic_repair(origin="generated")
        lifecycle.begin_auto_semantic_repair()

        repeated = lifecycle.record_repaired_patch(
            [], semantic_errors=["Operation 4: unknown or forward ref 'move_body'"]
        )

        self.assertTrue(repeated)
        self.assertTrue(lifecycle.semantic_repair_repeated)
        self.assertFalse(lifecycle.can_check)

    def test_bridge_diagnostics_are_retained_for_direct_metadata_grounding(self):
        lifecycle = CheckLifecycle()
        self._record_generated_patch(lifecycle)

        lifecycle.record_check_result(
            "✗ PREFLIGHT FAILED",
            passed=False,
            diagnostics=[
                {
                    "operation_index": 1,
                    "action": "set_parameter",
                    "message": "Unknown parameter.",
                }
            ],
        )
        lifecycle.record_houdini_capability_grounding(
            ["box — 3 parameter tuples inspected"]
        )

        self.assertEqual(lifecycle.bridge_diagnostics[0]["operation_index"], 1)
        self.assertIn("box — 3 parameter tuples inspected", lifecycle.houdini_capability_summaries)

    def test_direct_bridge_repair_output_retry_is_visible_without_consuming_semantic_attempts(self):
        lifecycle = CheckLifecycle()
        self._record_generated_patch(lifecycle)
        lifecycle.start_auto_bridge_validation(origin="generated")
        lifecycle.record_check_result("✗ PREFLIGHT FAILED", passed=False)
        lifecycle.record_auto_bridge_check_result("✗ PREFLIGHT FAILED", passed=False)
        lifecycle.begin_auto_bridge_repair()

        lifecycle.record_bridge_repair_output_retry(normal_budget=4200, expanded_budget=7200)

        self.assertEqual(lifecycle.auto_bridge_repair_attempts, 1)
        self.assertEqual(lifecycle.auto_semantic_repair_attempts, 0)
        self.assertIn("Bridge Repair output truncated at 4200", lifecycle.auto_validation_text)
        self.assertIn("Retrying once with 7200", lifecycle.auto_validation_text)

    def test_one_semantic_repair_then_pass_enters_bridge_check(self):
        lifecycle = CheckLifecycle()
        lifecycle.record_generated_patch(
            [],
            GeneratedPatchContext("/obj/geo1"),
            original_context="Houdini network context",
            original_request="Create an HDA.",
            semantic_errors=["Operation 0: ref 'asset_box' is not a node"],
        )
        lifecycle.start_auto_semantic_repair(origin="generated")
        self.assertEqual(lifecycle.begin_auto_semantic_repair(), 1)
        lifecycle.record_repaired_patch([{"action": "create_node", "id": "asset"}])
        lifecycle.record_auto_semantic_repair_success()
        lifecycle.record_auto_semantic_validation_passed()
        lifecycle.start_auto_bridge_validation(origin="semantic_repair")

        self.assertTrue(lifecycle.can_check)
        self.assertEqual(lifecycle.auto_semantic_repair_attempts, 1)
        self.assertIn("Local semantic validation 2 passed", lifecycle.auto_validation_text)

    def test_two_semantic_repairs_stop_with_manual_fallback_and_exact_errors(self):
        lifecycle = CheckLifecycle()
        semantic_errors = ["Operation 1: ref 'asset_box' is not a node"]
        lifecycle.record_generated_patch(
            [{"action": "create_network_box", "id": "asset_box"}],
            GeneratedPatchContext("/obj/geo1"),
            original_context="Houdini network context",
            original_request="Create an HDA.",
            semantic_errors=semantic_errors,
        )
        lifecycle.start_auto_semantic_repair(origin="generated")

        for expected_attempt in range(1, MAX_AUTO_SEMANTIC_REPAIR_ATTEMPTS + 1):
            self.assertEqual(lifecycle.begin_auto_semantic_repair(), expected_attempt)
            lifecycle.record_repaired_patch([], semantic_errors=semantic_errors)
            lifecycle.record_auto_semantic_repair_success()
            lifecycle.start_auto_semantic_repair(origin="repaired")

        self.assertFalse(lifecycle.can_auto_semantic_repair)
        lifecycle.finish_auto_preparation_failure(
            lifecycle.auto_repair_limit_detail("local_semantic_validation")
        )

        self.assertFalse(lifecycle.auto_validation_active)
        self.assertTrue(lifecycle.can_repair)
        self.assertEqual(lifecycle.repair_feedback.payload, {"errors": semantic_errors})
        self.assertIn("Local Semantic Repair limit reached", lifecycle.auto_validation_text)

    def test_semantic_repair_counts_toward_global_automatic_repair_guard(self):
        lifecycle = CheckLifecycle()
        lifecycle.record_generated_patch(
            [],
            GeneratedPatchContext("/obj/geo1"),
            original_context="Houdini network context",
            original_request="Set MOVE_BODY ty.",
            semantic_errors=["Operation 0: unknown reference"],
        )
        lifecycle.start_auto_semantic_repair(origin="generated")
        lifecycle.auto_repair_operations = MAX_AUTO_REPAIR_OPERATIONS_PER_GENERATION

        self.assertFalse(lifecycle.can_auto_semantic_repair)
        self.assertIn(
            "safety limit reached",
            lifecycle.auto_repair_limit_detail("local_semantic_validation"),
        )

    def test_manual_intent_repair_can_reenter_automatic_bridge_validation(self):
        lifecycle = CheckLifecycle()
        self._record_generated_patch(lifecycle)
        lifecycle.record_check_result("✓ Preflight passed", passed=True)
        lifecycle.begin_review()
        lifecycle.record_intent_review_result(
            "INTENT REVIEW\n\n✗ Issues found",
            passed=False,
            review_result=self._failed_review_result(),
        )
        lifecycle.begin_repair()
        lifecycle.record_repaired_patch([{"action": "set_node_position"}])

        lifecycle.start_auto_bridge_validation(origin="manual_repair")

        self.assertTrue(lifecycle.auto_validation_active)
        self.assertFalse(lifecycle.can_review)
        self.assertIn("Manual Repair generated", lifecycle.auto_validation_text)

    def test_failed_auto_intent_review_starts_bounded_intent_repair(self):
        lifecycle = CheckLifecycle()
        self._start_auto_validation(lifecycle)
        lifecycle.record_check_result("✓ Preflight passed", passed=True)
        lifecycle.record_auto_bridge_check_result("✓ Preflight passed", passed=True)
        review_result = self._complete_auto_review(lifecycle, passed=False)

        self.assertTrue(lifecycle.can_auto_intent_repair)
        self.assertEqual(lifecycle.begin_auto_intent_repair(), 1)
        lifecycle.record_repaired_patch([{"action": "set_node_position"}])
        lifecycle.record_auto_intent_repair_success()
        lifecycle.start_auto_bridge_validation(origin="intent_repair")

        self.assertEqual(lifecycle.auto_intent_repair_attempts, 1)
        self.assertEqual(lifecycle.auto_bridge_repair_attempts, 0)
        self.assertEqual(lifecycle.repair_feedback, None)
        self.assertEqual(review_result["passed"], False)
        self.assertIn("Intent Repair 1", lifecycle.auto_validation_text)

    def test_one_and_two_auto_intent_repairs_can_reach_ready(self):
        for repairs in (1, 2):
            with self.subTest(repairs=repairs):
                lifecycle = CheckLifecycle()
                self._start_auto_validation(lifecycle)
                for index in range(repairs):
                    lifecycle.record_check_result("✓ Preflight passed", passed=True)
                    lifecycle.record_auto_bridge_check_result("✓ Preflight passed", passed=True)
                    self._complete_auto_review(lifecycle, passed=False)
                    self.assertEqual(lifecycle.begin_auto_intent_repair(), index + 1)
                    lifecycle.record_repaired_patch([{"action": "repair", "index": index}])
                    lifecycle.record_auto_intent_repair_success()
                    lifecycle.start_auto_bridge_validation(origin="intent_repair")

                lifecycle.record_check_result("✓ Preflight passed", passed=True)
                lifecycle.record_auto_bridge_check_result("✓ Preflight passed", passed=True)
                self._complete_auto_review(lifecycle, passed=True)
                lifecycle.mark_auto_preparation_ready()

                self.assertTrue(lifecycle.can_execute)
                self.assertEqual(lifecycle.auto_intent_repair_attempts, repairs)
                self.assertIn("Ready to execute", lifecycle.main_status_text)

    def test_two_auto_intent_repairs_then_failure_stops_without_third(self):
        lifecycle = CheckLifecycle()
        self._start_auto_validation(lifecycle)
        for index in range(MAX_AUTO_INTENT_REPAIR_ATTEMPTS):
            lifecycle.record_check_result("✓ Preflight passed", passed=True)
            lifecycle.record_auto_bridge_check_result("✓ Preflight passed", passed=True)
            self._complete_auto_review(lifecycle, passed=False)
            self.assertTrue(lifecycle.can_auto_intent_repair)
            self.assertEqual(lifecycle.begin_auto_intent_repair(), index + 1)
            lifecycle.record_repaired_patch([{"action": "repair", "index": index}])
            lifecycle.record_auto_intent_repair_success()
            lifecycle.start_auto_bridge_validation(origin="intent_repair")

        lifecycle.record_check_result("✓ Preflight passed", passed=True)
        lifecycle.record_auto_bridge_check_result("✓ Preflight passed", passed=True)
        self._complete_auto_review(lifecycle, passed=False)

        self.assertFalse(lifecycle.can_auto_intent_repair)
        lifecycle.finish_auto_preparation_failure(
            lifecycle.auto_repair_limit_detail("intent_review")
        )
        self.assertFalse(lifecycle.auto_validation_active)
        self.assertTrue(lifecycle.can_repair)
        self.assertIn("Intent Repair limit reached", lifecycle.main_status_text)
        with self.assertRaisesRegex(RuntimeError, "not eligible"):
            lifecycle.begin_auto_intent_repair()

    def test_global_automatic_repair_guard_stops_new_repairs(self):
        lifecycle = CheckLifecycle()
        self._start_auto_validation(lifecycle)
        lifecycle.record_check_result("✗ PREFLIGHT FAILED", passed=False)
        lifecycle.record_auto_bridge_check_result("✗ PREFLIGHT FAILED", passed=False)
        lifecycle.auto_repair_operations = MAX_AUTO_REPAIR_OPERATIONS_PER_GENERATION

        self.assertFalse(lifecycle.can_auto_bridge_repair)
        self.assertIn("safety limit reached", lifecycle.auto_repair_limit_detail("bridge_check"))

    def test_auto_review_requires_current_bridge_pass(self):
        lifecycle = CheckLifecycle()
        self._start_auto_validation(lifecycle)
        lifecycle.record_check_result("✗ PREFLIGHT FAILED", passed=False)
        lifecycle.record_auto_bridge_check_result("✗ PREFLIGHT FAILED", passed=False)

        with self.assertRaisesRegex(RuntimeError, "not eligible"):
            lifecycle.begin_review()

    def test_execute_is_disabled_initially_and_after_check_only(self):
        lifecycle = CheckLifecycle()

        self.assertFalse(lifecycle.can_execute)
        self._record_generated_patch(lifecycle)
        lifecycle.record_check_result("✓ Preflight passed", passed=True)

        self.assertFalse(lifecycle.can_execute)

    def test_current_review_pass_enables_execute(self):
        lifecycle = CheckLifecycle()

        self._authorize_execution(lifecycle)

        self.assertTrue(lifecycle.can_execute)

    def test_review_failure_keeps_execute_disabled(self):
        lifecycle = CheckLifecycle()
        self._record_generated_patch(lifecycle)
        lifecycle.record_check_result("✓ Preflight passed", passed=True)
        lifecycle.begin_review()
        lifecycle.record_intent_review_result(
            "INTENT REVIEW\n\n✗ Issues found",
            passed=False,
            review_result=self._failed_review_result(),
        )

        self.assertFalse(lifecycle.can_execute)

    def test_repair_and_generation_invalidate_execute(self):
        lifecycle = CheckLifecycle()
        self._authorize_execution(lifecycle, [{"action": "old"}])
        self.assertTrue(lifecycle.can_execute)

        lifecycle.record_check_result("✗ PREFLIGHT FAILED", passed=False)
        lifecycle.begin_repair()
        lifecycle.record_repaired_patch([{"action": "new"}])

        self.assertFalse(lifecycle.can_execute)
        self._authorize_execution(lifecycle)
        self.assertTrue(lifecycle.can_execute)
        lifecycle.begin_generation()
        self.assertFalse(lifecycle.can_execute)

    def test_check_rerun_and_context_change_invalidate_execute(self):
        lifecycle = CheckLifecycle()
        self._authorize_execution(lifecycle)

        lifecycle.begin_review()
        self.assertFalse(lifecycle.can_execute)
        lifecycle.record_intent_review_result(
            "INTENT REVIEW\n\n✓ Passed",
            passed=True,
            review_result={"passed": True, "summary": "Complete.", "issues": []},
        )
        self.assertTrue(lifecycle.can_execute)
        lifecycle.begin_check()
        self.assertFalse(lifecycle.can_execute)
        lifecycle.record_check_result("✓ Preflight passed", passed=True)
        lifecycle.begin_review()
        lifecycle.record_intent_review_result(
            "INTENT REVIEW\n\n✓ Passed",
            passed=True,
            review_result={"passed": True, "summary": "Complete.", "issues": []},
        )
        self.assertTrue(lifecycle.can_execute)
        lifecycle.invalidate_for_context_change("The Houdini context changed.")

        self.assertFalse(lifecycle.can_execute)

    def test_replaced_proposal_cannot_use_prior_authorization(self):
        lifecycle = CheckLifecycle()
        self._authorize_execution(lifecycle, [{"action": "old"}])
        authorized_revision = lifecycle.proposal_revision

        lifecycle.record_repaired_patch([{"action": "replacement"}])

        self.assertGreater(lifecycle.proposal_revision, authorized_revision)
        self.assertFalse(lifecycle.is_current_proposal(authorized_revision))
        self.assertFalse(lifecycle.can_execute)
        self.assertIsNone(lifecycle.checked_revision)
        self.assertIsNone(lifecycle.reviewed_revision)

    def test_final_preflight_failure_invalidates_review_and_enables_manual_repair(self):
        lifecycle = CheckLifecycle()
        self._authorize_execution(lifecycle)
        lifecycle.begin_execution()

        lifecycle.record_execution_preflight_failure("✗ PREFLIGHT FAILED\n\nOperation 2: missing node")

        self.assertFalse(lifecycle.can_execute)
        self.assertFalse(lifecycle.houdini_check_passed)
        self.assertIsNone(lifecycle.intent_review_passed)
        self.assertTrue(lifecycle.can_repair)
        self.assertIn("FINAL PRE-EXECUTION CHECK", lifecycle.execution_text)

    def test_successful_execution_is_terminal_and_cannot_repeat(self):
        lifecycle = CheckLifecycle()
        self._authorize_execution(lifecycle)
        revision = lifecycle.begin_execution()

        self.assertTrue(lifecycle.is_current_execution(revision))
        self.assertFalse(lifecycle.can_execute)
        lifecycle.record_execution_success("EXECUTION\n\n✓ Executed 6 operation(s).")

        self.assertTrue(lifecycle.execution_attempted)
        self.assertFalse(lifecycle.can_execute)
        self.assertFalse(lifecycle.can_check)
        self.assertFalse(lifecycle.can_review)
        self.assertFalse(lifecycle.can_repair)
        self.assertIn("Executed 6 operation(s)", lifecycle.main_status_text)
        with self.assertRaisesRegex(RuntimeError, "not eligible for Execute"):
            lifecycle.begin_execution()

    def test_execution_failure_is_terminal_without_auto_repair_or_retry(self):
        lifecycle = CheckLifecycle()
        self._authorize_execution(lifecycle)
        lifecycle.begin_execution()

        lifecycle.record_execution_failure("EXECUTION\n\n✗ Execution failed\n\nRuntime error")

        self.assertTrue(lifecycle.execution_attempted)
        self.assertFalse(lifecycle.can_execute)
        self.assertFalse(lifecycle.can_auto_bridge_repair)
        self.assertFalse(lifecycle.auto_validation_active)
        self.assertFalse(lifecycle.can_repair)


if __name__ == "__main__":
    unittest.main()
