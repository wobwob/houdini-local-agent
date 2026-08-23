import unittest

from pydantic import ValidationError

from houdini_local_agent.models import AgentResponse, validate_local_semantics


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


if __name__ == "__main__":
    unittest.main()
