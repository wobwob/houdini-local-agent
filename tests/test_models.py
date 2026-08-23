import unittest

from pydantic import ValidationError

from houdini_local_agent.models import (
    AgentResponse,
    IntentReviewResponse,
    validate_local_semantics,
)


class ModelValidationTests(unittest.TestCase):
    def test_patch_models_forbid_unknown_fields(self):
        with self.assertRaises(ValidationError):
            AgentResponse.model_validate(
                {
                    "message": "Create a box.",
                    "patch": [
                        {
                            "action": "create_node",
                            "id": "box",
                            "node_type_name": "box",
                            "unexpected": True,
                        }
                    ],
                }
            )

    def test_created_node_references_can_follow_the_create_operation(self):
        result = AgentResponse.model_validate(
            {
                "message": "Insert a transform.",
                "patch": [
                    {
                        "action": "create_node",
                        "id": "scale_body",
                        "node_type_name": "xform",
                        "name": "SCALE_BODY",
                    },
                    {
                        "action": "set_parameter",
                        "node": {"ref": "scale_body"},
                        "parameter": "scale",
                        "value": 0.75,
                    },
                ],
            }
        )

        self.assertEqual(validate_local_semantics(result), [])

    def test_forward_created_node_reference_is_reported(self):
        result = AgentResponse.model_validate(
            {
                "message": "Create and configure a transform.",
                "patch": [
                    {
                        "action": "set_parameter",
                        "node": {"ref": "scale_body"},
                        "parameter": "scale",
                        "value": 0.75,
                    },
                    {
                        "action": "create_node",
                        "id": "scale_body",
                        "node_type_name": "xform",
                    },
                ],
            }
        )

        self.assertEqual(
            validate_local_semantics(result),
            ["Operation 0: unknown or forward ref 'scale_body'"],
        )

    def test_duplicate_create_ids_are_reported(self):
        result = AgentResponse.model_validate(
            {
                "message": "Create two nodes.",
                "patch": [
                    {
                        "action": "create_node",
                        "id": "duplicate",
                        "node_type_name": "box",
                    },
                    {
                        "action": "create_node",
                        "id": "duplicate",
                        "node_type_name": "null",
                    },
                ],
            }
        )

        self.assertEqual(
            validate_local_semantics(result),
            ["Operation 1: duplicate id 'duplicate'"],
        )

    def test_intent_review_accepts_a_valid_pass(self):
        response = IntentReviewResponse.model_validate(
            {
                "passed": True,
                "summary": "The PATCH satisfies the explicit request.",
                "issues": [],
            }
        )

        self.assertTrue(response.passed)
        self.assertEqual(response.issues, [])

    def test_intent_review_accepts_concrete_issues(self):
        response = IntentReviewResponse.model_validate(
            {
                "passed": False,
                "summary": "The requested layout operation is missing.",
                "issues": [
                    {
                        "category": "missing_requirement",
                        "message": "SCALE_BODY has no Network Editor position.",
                    }
                ],
            }
        )

        self.assertFalse(response.passed)
        self.assertEqual(response.issues[0].category, "missing_requirement")

    def test_intent_review_rejects_inconsistent_or_malformed_responses(self):
        with self.assertRaises(ValidationError):
            IntentReviewResponse.model_validate(
                {
                    "passed": True,
                    "summary": "Looks good.",
                    "issues": [
                        {
                            "category": "missing_requirement",
                            "message": "This cannot accompany a pass.",
                        }
                    ],
                }
            )
        with self.assertRaises(ValidationError):
            IntentReviewResponse.model_validate(
                {
                    "passed": False,
                    "summary": "Problems found.",
                    "issues": [],
                }
            )
        with self.assertRaises(ValidationError):
            IntentReviewResponse.model_validate(
                {
                    "passed": False,
                    "summary": "Problems found.",
                    "issues": [{"category": "unsupported", "message": "Nope."}],
                }
            )


if __name__ == "__main__":
    unittest.main()
