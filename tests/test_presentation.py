import unittest

from houdini_local_agent.presentation import (
    build_generation_display,
    format_health_status,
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
        self.assertIn("Local semantic validation passed.", display.status_text)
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

    def test_health_and_unavailable_messages_are_user_facing(self):
        self.assertEqual(
            format_health_status({"status": "ok", "model": "qwen3.5:9b"}),
            "● Local Agent ready — qwen3.5:9b",
        )
        self.assertEqual(
            service_unavailable_message(),
            "Local Agent service is not reachable at 127.0.0.1:8765.",
        )


if __name__ == "__main__":
    unittest.main()
