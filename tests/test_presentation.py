import unittest

from houdini_local_agent.presentation import (
    build_execution_display,
    build_generation_display,
    build_houdini_check_display,
    build_intent_review_display,
    format_health_status,
    format_service_indicator,
    service_unavailable_message,
)


class PresentationTests(unittest.TestCase):
    def test_formats_patch_and_successful_semantic_validation(self):
        display = build_generation_display(
            {
                "result": {
                    "message": "PATCH",
                    "patch": [{"action": "set_parameter", "parameter": "ty", "value": 2.5}],
                },
                "semantic_errors": [],
            }
        )

        self.assertIn('"action": "set_parameter"', display.patch_text)
        self.assertIn("PATCH", display.status_text)
        self.assertIn("STRUCTURED OUTPUT", display.status_text)
        self.assertIn("✓ Passed", display.status_text)
        self.assertFalse(display.has_semantic_errors)

    def test_formats_semantic_errors_without_hiding_the_patch(self):
        display = build_generation_display(
            {
                "result": {"message": "PATCH", "patch": []},
                "semantic_errors": ["Operation 3: unknown or forward ref 'new_node'"],
            }
        )

        self.assertEqual(display.patch_text, "[]")
        self.assertIn("LOCAL SEMANTIC VALIDATION", display.status_text)
        self.assertIn("unknown or forward ref", display.status_text)
        self.assertTrue(display.has_semantic_errors)

    def test_formats_one_successful_direct_bridge_repair_output_retry(self):
        display = build_generation_display(
            {
                "result": {"message": "Repaired the affected parameters.", "patch": []},
                "semantic_errors": [],
                "bridge_repair_output_retry": {
                    "normal_output_token_limit": 4200,
                    "expanded_output_token_limit": 7200,
                },
            }
        )

        self.assertEqual(display.bridge_repair_output_retry, (4200, 7200))
        self.assertIn("Bridge Repair output truncated at 4200", display.status_text)
        self.assertIn("Retried once with 7200", display.status_text)

    def test_health_and_unavailable_messages_are_user_facing(self):
        self.assertEqual(
            format_health_status({"status": "ok", "model": "qwen3.5:9b"}),
            "Local Agent ready — qwen3.5:9b",
        )
        self.assertEqual(
            service_unavailable_message(),
            "Local Agent service is not reachable at 127.0.0.1:8765.",
        )

    def test_service_indicator_colors_only_the_status_dot(self):
        self.assertIn("#74b96b", format_service_indicator("ready", "Local Agent ready"))
        self.assertIn("#d5a84b", format_service_indicator("busy", "Local Agent working"))
        self.assertIn("#d76464", format_service_indicator("unavailable", "Unavailable"))
        self.assertIn("#9b9b9b", format_service_indicator("unknown", "Unknown"))
        self.assertIn("&lt;model&gt;", format_service_indicator("ready", "<model>"))

    def test_formats_successful_houdini_preflight(self):
        display = build_houdini_check_display(
            {"success": True, "operations_requested": [{"action": "set_parameter"}]}
        )

        self.assertTrue(display.passed)
        self.assertIn("Preflight passed", display.status_text)
        self.assertIn("No scene changes were made.", display.status_text)

    def test_preserves_detailed_houdini_preflight_errors(self):
        display = build_houdini_check_display(
            {
                "success": False,
                "errors": [
                    {
                        "operation_index": 1,
                        "action": "set_parameter",
                        "message": "Parameter 'uniform_scale' does not exist on /obj/geo1/SCALE_BODY.",
                    }
                ],
            }
        )

        self.assertFalse(display.passed)
        self.assertIn("Operation 2 (set_parameter)", display.status_text)
        self.assertIn("uniform_scale", display.status_text)

    def test_formats_actual_successful_execution_result(self):
        display = build_execution_display(
            {
                "success": True,
                "operations_completed": [
                    {"action": "create_node"},
                    {"action": "set_parameter"},
                ],
            }
        )

        self.assertTrue(display.passed)
        self.assertIn("EXECUTION", display.status_text)
        self.assertIn("Executed 2 operations.", display.status_text)

    def test_execution_failure_preserves_bridge_error_and_partial_change_warning(self):
        display = build_execution_display(
            {
                "success": False,
                "operations_completed": [{"action": "create_node"}],
                "errors": [
                    {
                        "operation_index": 1,
                        "action": "set_parameter",
                        "message": "Parameter is locked.",
                    }
                ],
            }
        )

        self.assertFalse(display.passed)
        self.assertIn("Execution failed", display.status_text)
        self.assertIn("partially modified", display.status_text)
        self.assertIn("Operation 2 (set_parameter)", display.status_text)
        self.assertIn("Parameter is locked.", display.status_text)

    def test_formats_a_passing_intent_review(self):
        display = build_intent_review_display(
            {
                "result": {
                    "passed": True,
                    "summary": "All explicit requirements are satisfied.",
                    "issues": [],
                }
            }
        )

        self.assertTrue(display.passed)
        self.assertIn("INTENT REVIEW", display.status_text)
        self.assertIn("✓ Passed", display.status_text)
        self.assertIn("All explicit requirements", display.status_text)
        self.assertEqual(display.review_result["issues"], [])

    def test_preserves_multiple_intent_review_issues(self):
        display = build_intent_review_display(
            {
                "result": {
                    "passed": False,
                    "summary": "The PATCH is incomplete and contains an unnecessary flag.",
                    "issues": [
                        {
                            "category": "missing_requirement",
                            "message": "Requested Network Editor positioning is missing.",
                        },
                        {
                            "category": "semantic_concern",
                            "message": "replace_existing is unnecessary on the new node input.",
                        },
                    ],
                }
            }
        )

        self.assertFalse(display.passed)
        self.assertIn("✗ Issues found", display.status_text)
        self.assertIn("Requested Network Editor positioning is missing.", display.status_text)
        self.assertIn("replace_existing is unnecessary", display.status_text)
        self.assertEqual(len(display.review_result["issues"]), 2)


if __name__ == "__main__":
    unittest.main()
